"""A reworded copy of a video he already filmed must not be offered to him again.

5-Dec (T-27672), Ziv: "Tce is asking me to do a video i already did". He filmed
"When a lead goes quiet, send one question they can answer in a second" on 18 Oct
and it went out on 4 Nov. On 30 Nov the selector made "Your next leads may already
be in your inbox: people who asked for a quote and never booked" from a later call,
the same advice in new words. The word check scored it title 0.0, lesson 0.16
against the filmed one, so it passed and became his next "Start recording".

Words cannot catch a rewording, so every selection now asks one model question
before it saves: which of these new ideas would make a video he already filmed
again. The filmed list comes from the one test for "filmed" (lineup), not from the
topic's status: the filmed topic above still read "proposed" a month after it went
out.
"""

# ruff: noqa: F811 - a fixture taken as a test parameter shadows its import

from __future__ import annotations

import uuid
from datetime import date, datetime

from sqlalchemy import select

from tce.editorial import selector
from tce.editorial.dedupe import find_duplicate
from tce.llm import LLMUnavailable
from tce.models.editorial import RecordingUpload, TopicCandidate
from tests.unit.test_editorial_coverage_status import (  # noqa: F401 - fixtures
    add_moments,
    add_source,
    gates_all_pass,
    rows_for,
)
from tests.unit.test_editorial_global_rank import (  # noqa: F401,F811 - fixture
    FILMED_CHECK,
    cand,
    editor,
    filmed_check_calls,
)

WEEK = date(2026, 11, 30)
FILMED_WEEK = datetime(2026, 9, 21)

# His real pair, word for word.
FILMED = {
    "title": "When a lead goes quiet, send one question they can answer in a second",
    "lesson": (
        "A follow-up to a quiet lead should be easy to reply to: one direct yes-or-no "
        "question, one simple next step, and an invitation framed around their schedule "
        "rather than around whether you can 'help'."
    ),
}
REWORDED = {
    "title": (
        "Your next leads may already be in your inbox: people who asked for a quote and "
        "never booked"
    ),
    "lesson": (
        "Before you pay for new leads, go back to the people who already asked you for a "
        "quote. Send them a very short, plain email, written like a note to someone you "
        "know, that ends in one easy yes-or-no question."
    ),
}
A_NEW_VIDEO = {
    "title": "When your AI gets better, delete the rules it no longer needs",
    "lesson": (
        "Every rule you wrote for a weaker model costs attention. When the model improves, "
        "read the rules again and delete the ones it now follows without being told."
    ),
}


async def add_topic(sm, ws, idea, *, status="proposed", origin="selector", week=FILMED_WEEK):
    now = datetime(2026, 9, 27, 11)
    row = TopicCandidate(
        workspace_id=ws,
        week_start=week,
        moment_ids=[str(uuid.uuid4())],
        title=idea["title"],
        lesson=idea["lesson"],
        audience="both",
        reasons_to_care=[],
        public_angle="Angle",
        gates=gates_all_pass(),
        freshness_role="evergreen",
        citations_private=[],
        status=status,
        origin=origin,
        created_at=now,
        updated_at=now,
    )
    async with sm() as s:
        s.add(row)
        await s.commit()
    return row


async def add_take(sm, ws, topic, *, status="edited", archived=False):
    async with sm() as s:
        s.add(
            RecordingUpload(
                workspace_id=ws,
                candidate_id=topic.id,
                original_filename="walk.mp4",
                storage_path="/tmp/walk.mp4",
                sha256=uuid.uuid4().hex * 2,
                duration_s=58.0,
                transcript=[{"start_s": 0.0, "end_s": 1.0, "text": "hi"}],
                status=status,
                edited_path="/tmp/walk-edit.mp4" if status == "edited" else None,
                archived_at=datetime(2026, 10, 20) if archived else None,
            )
        )
        await s.commit()


async def filmed(sm, ws, idea=FILMED, **over):
    """A topic he filmed: its take was cut and edited. Its status stays "proposed",
    as his real one did."""
    topic = await add_topic(sm, ws, idea, **over)
    await add_take(sm, ws, topic)
    return topic


async def run_proposing(editor, sm, ws, ideas, **kw):
    async with sm() as s:
        source = await add_source(s, ws, occurred_at=datetime(2026, 11, 26, 16))
        moments = await add_moments(s, ws, source, len(ideas))
    editor["proposals"] = {
        str(m.id): cand(m.id, idea["title"], idea["lesson"], 5)
        for m, idea in zip(moments, ideas, strict=True)
    }
    return await selector.select_candidates(sm, ws, WEEK, max_candidates=4, **kw)


def test_the_word_check_cannot_see_this_rewording():
    # Why the check is a model question: the real pair shares almost no words.
    assert find_duplicate(REWORDED, [FILMED]) is None


async def test_a_reworded_copy_of_a_filmed_video_is_not_proposed_again(
    editorial_sessionmaker, editor
):
    sm, ws = editorial_sessionmaker, uuid.uuid4()
    await filmed(sm, ws)
    editor["filmed_same"] = {REWORDED["title"]: FILMED["title"]}

    res = await run_proposing(editor, sm, ws, [REWORDED, A_NEW_VIDEO])

    assert res.status == "complete"
    assert [c["title"] for c in res.candidates] == [A_NEW_VIDEO["title"]]
    repeats = [r for r in res.rejected if r["code"] == "duplicate_filmed"]
    assert [r["title"] for r in repeats] == [REWORDED["title"]]
    # the reason names the video he would recognise, never a key or an id
    assert FILMED["title"] in repeats[0]["reason"]


async def test_the_repeat_is_kept_on_record_with_the_video_it_repeats(
    editorial_sessionmaker, editor
):
    sm, ws = editorial_sessionmaker, uuid.uuid4()
    await filmed(sm, ws)
    editor["filmed_same"] = {REWORDED["title"]: FILMED["title"]}

    await run_proposing(editor, sm, ws, [REWORDED, A_NEW_VIDEO])

    rows = [r for r in await rows_for(sm, ws) if r.week_start.date() == WEEK]
    repeat = next(r for r in rows if r.title == REWORDED["title"])
    assert repeat.status == "rejected"
    assert (repeat.gates or {})["_rejection"]["code"] == "duplicate_filmed"
    assert FILMED["title"] in (repeat.editor_notes or "")
    # never offered later as "another idea"
    assert (repeat.gates or {})["_reserve"] is False


async def test_the_check_reads_what_he_filmed_not_the_topic_status(editorial_sessionmaker, editor):
    sm, ws = editorial_sessionmaker, uuid.uuid4()
    await filmed(sm, ws)  # filmed, status still "proposed"
    put_away = await filmed(
        sm,
        ws,
        {"title": "Filmed then put away", "lesson": "A lesson he filmed."},
        status="withdrawn",
    )
    published = await add_topic(
        sm,
        ws,
        {"title": "Marked published", "lesson": "A lesson that went out."},
        status="published",
    )
    resting = await add_topic(
        sm, ws, {"title": "Only a resting take", "lesson": "Uploaded, never cut."}
    )
    await add_take(sm, ws, resting, status="uploaded")
    archived = await add_topic(
        sm, ws, {"title": "Archived take", "lesson": "Taken out of the Library."}
    )
    await add_take(sm, ws, archived, archived=True)
    talk = await add_topic(
        sm,
        ws,
        {"title": "Talk with Jack, 4 Oct", "lesson": ""},
        status="recorded",
        origin="agent_talk",
    )
    await add_take(sm, ws, talk)
    other_ws = uuid.uuid4()
    await filmed(sm, other_ws, {"title": "Another workspace's video", "lesson": "Theirs."})

    await run_proposing(editor, sm, ws, [A_NEW_VIDEO])

    calls = filmed_check_calls(editor)
    assert len(calls) == 1
    prompt = calls[0].messages[0]["content"]
    for title in (FILMED["title"], put_away.title, published.title):
        assert title in prompt
    # not filmed, not his, or a call's name rather than an idea
    for title in (resting.title, archived.title, talk.title, "Another workspace's video"):
        assert title not in prompt
    assert A_NEW_VIDEO["title"] in prompt


async def test_nothing_filmed_means_no_check_and_nothing_held_back(editorial_sessionmaker, editor):
    sm, ws = editorial_sessionmaker, uuid.uuid4()

    res = await run_proposing(editor, sm, ws, [REWORDED, A_NEW_VIDEO])

    assert len(res.candidates) == 2
    assert filmed_check_calls(editor) == []


async def test_a_new_video_on_a_filmed_subject_is_kept(editorial_sessionmaker, editor):
    # Leads again, different advice: the checker says new, so it stays.
    sm, ws = editorial_sessionmaker, uuid.uuid4()
    await filmed(sm, ws)

    res = await run_proposing(editor, sm, ws, [REWORDED, A_NEW_VIDEO])

    assert sorted(c["title"] for c in res.candidates) == sorted(
        [REWORDED["title"], A_NEW_VIDEO["title"]]
    )
    assert res.coverage["filmed"]["status"] == "succeeded"
    assert res.coverage["filmed"]["repeats"] == 0


async def test_a_verdict_naming_no_filmed_video_does_not_lose_the_idea(
    editorial_sessionmaker, editor
):
    # A false repeat silently loses an idea he would have recorded: a key the
    # check was never given is not a verdict.
    sm, ws = editorial_sessionmaker, uuid.uuid4()
    await filmed(sm, ws)
    editor["filmed_same"] = {REWORDED["title"]: "V99"}

    res = await run_proposing(editor, sm, ws, [REWORDED, A_NEW_VIDEO])

    assert len(res.candidates) == 2
    assert res.coverage["filmed"]["unknown_keys"] == ["V99"]


async def test_a_check_still_waiting_saves_nothing_and_a_retry_finishes(
    editorial_sessionmaker, editor
):
    sm, ws = editorial_sessionmaker, uuid.uuid4()
    await filmed(sm, ws)
    editor["filmed_same"] = {REWORDED["title"]: FILMED["title"]}
    editor["filmed_raise"] = LLMUnavailable("waiting_capacity", "worker away")

    waiting = await run_proposing(editor, sm, ws, [REWORDED, A_NEW_VIDEO])

    assert waiting.status == "waiting_capacity"
    assert waiting.coverage["filmed"]["status"] == "waiting_capacity"
    week_rows = [r for r in await rows_for(sm, ws) if r.week_start.date() == WEEK]
    assert week_rows == []

    editor["filmed_raise"] = None
    done = await selector.select_candidates(
        sm, ws, WEEK, max_candidates=4, selection_run_id=waiting.selection_run_id
    )
    assert done.status == "complete"
    assert [c["title"] for c in done.candidates] == [A_NEW_VIDEO["title"]]


async def test_an_unusable_answer_saves_nothing(editorial_sessionmaker, editor):
    sm, ws = editorial_sessionmaker, uuid.uuid4()
    await filmed(sm, ws)
    editor["filmed_answer"] = lambda prompt: {"candidates": []}

    res = await run_proposing(editor, sm, ws, [REWORDED, A_NEW_VIDEO])

    assert res.status == "failed"
    assert "filmed" in (res.detail or "")
    async with editorial_sessionmaker() as s:
        saved = (
            (
                await s.execute(
                    select(TopicCandidate).where(
                        TopicCandidate.workspace_id == ws, TopicCandidate.status == "proposed"
                    )
                )
            )
            .scalars()
            .all()
        )
    assert [r.title for r in saved] == [FILMED["title"]]


async def test_the_check_is_one_subscription_job_per_run(editorial_sessionmaker, editor):
    sm, ws = editorial_sessionmaker, uuid.uuid4()
    await filmed(sm, ws)

    res = await run_proposing(editor, sm, ws, [REWORDED, A_NEW_VIDEO])

    calls = filmed_check_calls(editor)
    assert len(calls) == 1
    req = calls[0]
    assert req.job_type == "editorial_filmed_check"
    assert req.workspace_id == ws and req.run_id == res.selection_run_id
    assert str(res.selection_run_id) in req.idempotency_key
    assert req.messages[0]["content"].startswith(FILMED_CHECK)
