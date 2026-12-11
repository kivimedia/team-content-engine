"""1-Dec (QC call): the Library's four steps.

Ziv: "I need to know how many were published", and "being edited / unedited /
unreviewed" is confusing for a new user. Instead, left to right: Newly recorded ->
Pending editing -> Pending publishing -> Published.

- Everything he records lands in Newly recorded.
- Once he has watched it (the edit played a few seconds: reviewed_at) a fine one is
  Pending publishing; one he asked to change is Pending editing, and Pending publishing
  again once the change is made, never back to Newly recorded.
- Asking for a change takes a video from Pending publishing back to Pending editing.
- Published requires an actual publication, and a video that went out never falls back into an
  earlier step (the owner's standing rule), whatever is asked of it afterwards.

The steps and their counts run on SQLite through library.list_library; the page's
use of the counts and its "watched" beacon run in Node.
"""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from tce.editorial import library
from tce.editorial.common import ORIGIN_TECHNICAL_VALIDATION
from tce.models.editorial import RecordingUpload, TopicCandidate, VideoPublication
from tce.models.editorial_workspace import EditingRequest

ROOT = Path(__file__).resolve().parents[2]
JS = (ROOT / "src/tce/api/workspace.js").read_text(encoding="utf-8")
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(not NODE, reason="node not installed")
WS = uuid.UUID("cafecafe-3333-4333-8333-333333333333")
OTHER = uuid.UUID("cafecafe-4444-4444-8444-444444444444")


def _node(script: str):
    out = subprocess.run([NODE, "-e", script], check=True, capture_output=True, text=True, timeout=60)
    return json.loads(out.stdout.strip().splitlines()[-1])


def _js(pattern: str) -> str:
    m = re.search(pattern, JS, re.M | re.S)
    assert m, pattern
    return m.group(0)


def _fn(name: str, prefix: str = "") -> str:
    m = re.search(r"^  " + prefix + r"function " + name + r"\(.*?^  \}$", JS, re.M | re.S)
    assert m, name
    return m.group(0)


# ------------------------------------------------------------ the rule itself


def _row(status="edited", *, edited=True, watched=False):
    return SimpleNamespace(
        status=status,
        edited_path="/tmp/e.mp4" if edited else None,
        reviewed_at=datetime(2026, 12, 1) if watched else None,
    )


def test_everything_recorded_lands_in_newly_recorded():
    for status in ("uploaded", "transcribing", "rendering", "checking", "edited", "needs_review", "failed"):
        assert library.library_stage(_row(status, edited=status == "edited"), published=False) == "newly_recorded"


def test_watched_and_fine_is_pending_publishing():
    assert library.library_stage(_row(watched=True), published=False) == "pending_publishing"


def test_a_change_he_asked_for_is_pending_editing_then_pending_publishing():
    # Asking means he watched it, even if the player never said so.
    assert library.library_stage(_row(), published=False, working=True, asked=True) == "pending_editing"
    assert library.library_stage(_row("rendering", watched=True), published=False) == "pending_editing"
    # Done: on to Pending publishing, never back to Newly recorded.
    assert library.library_stage(_row(), published=False, asked=True) == "pending_publishing"


def test_published_wins_whatever_else_is_true():
    for row in (_row(), _row("rendering", watched=True), _row("needs_review"), _row("failed", edited=False)):
        assert library.library_stage(row, published=True, working=True, asked=True) == "published"


# ------------------------------------------------------------ the list and its counts


def _candidate(ws, title, **over) -> TopicCandidate:
    data = dict(workspace_id=ws, week_start=datetime(2026, 11, 16), moment_ids=["m"], title=title,
                lesson="l", audience="a", public_angle="p", gates={}, status="recorded")
    data.update(over)
    return TopicCandidate(id=uuid.uuid4(), **data)


def _upload(ws, cand, status, *, edited=False, archived=False, watched=False, age=1) -> RecordingUpload:
    return RecordingUpload(
        id=uuid.uuid4(), workspace_id=ws, candidate_id=cand.id, original_filename="take.mp4",
        storage_path="/tmp/take.mp4", sha256=uuid.uuid4().hex * 2, status=status,
        edited_path="/tmp/take-edit.mp4" if edited else None,
        archived_at=datetime.now(UTC) if archived else None,
        reviewed_at=datetime(2026, 12, 1) if watched else None,
        created_at=datetime.now(UTC) - timedelta(days=age),
    )


EXPECTED = {
    "Edited, not watched": "newly_recorded",
    "On the server": "newly_recorded",
    "Needs his eyes": "newly_recorded",
    "Being cut the first time": "newly_recorded",
    "A note he took back": "newly_recorded",
    "Jennifer on a note": "pending_editing",
    "A note waiting its turn": "pending_editing",
    "Watched, being cut again": "pending_editing",
    "Edited, watched": "pending_publishing",
    "Watched, a draft post": "pending_publishing",
    "Watched, posting now": "pending_publishing",
    "A note Jennifer finished": "pending_publishing",
    "Out on Instagram": "published",
    # 11-Dec: scheduled is out as far as he is concerned; the card says for when.
    "Scheduled": "published",
    "Receipt by hand": "published",
    "Published, then asked again": "published",
    "Posted, one failed later": "published",
}


async def test_existing_human_approval_remains_reviewed_after_upgrade(editorial_sessionmaker):
    from tce.models.jennifer import RenderCheck

    candidate = _candidate(WS, "Existing reviewed take")
    upload = _upload(WS, candidate, "edited", edited=True)
    async with editorial_sessionmaker() as db:
        db.add_all([candidate, upload])
        await db.flush()
        db.add(RenderCheck(workspace_id=WS, upload_id=upload.id, render_ref="cut1",
                           result={"human_reviews": {"editor": {"outcome": "accepted"}}}))
        await db.commit()
        result = await library.list_library(db, WS, filter_key="all")
    item, = result["items"]
    assert item["watched"] and item["stage"] == "pending_publishing"


async def _seed(sm) -> None:
    rows: list = []
    pubs: list = []
    requests: list = []

    def take(title, status, *, ws=WS, pub=None, note=None, **kw):
        cand = _candidate(ws, title, **{k: kw.pop(k) for k in ("origin",) if k in kw})
        if kw.pop("hand_published", False):
            cand.status = "published"
        up = _upload(ws, cand, status, **kw)
        rows.extend([cand, up])
        for platform, state in (pub or {}).items():
            pubs.append(VideoPublication(workspace_id=ws, upload_id=up.id, candidate_id=cand.id,
                                         platform=platform, status=state, copy={}))
        if note:
            requests.append(EditingRequest(workspace_id=ws, upload_id=up.id, scope="whole",
                                           request="Cut the pause", state=note))

    take("Edited, not watched", "edited", edited=True)
    take("On the server", "uploaded")
    take("Needs his eyes", "needs_review")
    take("Being cut the first time", "rendering")
    take("A note he took back", "edited", edited=True, note="rejected")
    take("Jennifer on a note", "edited", edited=True, note="in_progress")
    take("A note waiting its turn", "edited", edited=True, watched=True, note="open")
    take("Watched, being cut again", "rendering", edited=True, watched=True)
    take("Edited, watched", "edited", edited=True, watched=True)
    take("Watched, a draft post", "edited", edited=True, watched=True, pub={"facebook": "draft"})
    take("Watched, posting now", "edited", edited=True, watched=True, pub={"facebook": "posting"})
    take("A note Jennifer finished", "edited", edited=True, note="done")
    take("Out on Instagram", "edited", edited=True, pub={"instagram": "posted"})
    take("Scheduled", "edited", edited=True, pub={"youtube": "scheduled"})
    take("Receipt by hand", "uploaded", hand_published=True)
    take("Published, then asked again", "rendering", edited=True, watched=True,
         pub={"youtube": "posted"}, note="open")
    take("Posted, one failed later", "edited", edited=True, pub={"instagram": "posted", "facebook": "failed"})
    # Never counted: archived, replaced, the pipeline's own proof, another workspace.
    take("Archived mid-edit", "transcribing", archived=True)
    take("Archived and published", "edited", edited=True, archived=True, pub={"instagram": "posted"})
    take("Replaced take", "superseded")
    take("Pipeline proof", "edited", edited=True, origin=ORIGIN_TECHNICAL_VALIDATION)
    take("Someone else's", "edited", ws=OTHER, edited=True, pub={"instagram": "posted"})
    async with sm() as s:
        s.add_all(rows)
        await s.flush()
        s.add_all(pubs)
        s.add_all(requests)
        await s.commit()


async def test_every_video_is_on_one_step_and_the_counts_say_how_many(editorial_sessionmaker):
    await _seed(editorial_sessionmaker)
    async with editorial_sessionmaker() as s:
        responses = {f: await library.list_library(s, WS, filter_key=f) for f in library.LIBRARY_FILTERS}
    every = {i["title"]: i["stage"] for i in responses["all"]["items"]}
    assert every == EXPECTED
    want = {k: list(EXPECTED.values()).count(k) for k in library.STAGES}
    assert want == {"newly_recorded": 5, "pending_editing": 3, "pending_publishing": 4, "published": 5}
    # The same four numbers whichever list is open, so Published always says how many went out.
    for f, body in responses.items():
        assert body["counts"] == want, f
    # Each step is a list of exactly its videos.
    for stage in library.STAGES:
        assert {i["title"] for i in responses[stage]["items"]} == {t for t, st in EXPECTED.items() if st == stage}
    # Still to do is the first three steps; the chips are Still to do, Everything, Archived.
    assert {i["stage"] for i in responses["todo"]["items"]} == {"newly_recorded", "pending_editing", "pending_publishing"}
    assert [f["key"] for f in responses["todo"]["filters"]] == ["todo", "all", "archived"]
    assert {i["title"] for i in responses["archived"]["items"]} == {"Archived mid-edit", "Archived and published"}


# ------------------------------------------------------------ 11-Dec: the dates on a Published card


def _pub(status, *, posted=None, at=None):
    return SimpleNamespace(status=status, posted_at=posted, scheduled_for=at)


NOW = datetime(2026, 12, 11, 12, 0)


def test_a_posted_video_says_the_day_it_went_out():
    got = library.publish_dates({"instagram": _pub("posted", posted=datetime(2026, 12, 9, 8)),
                                 "facebook": _pub("posted", posted=datetime(2026, 12, 10, 8))}, now=NOW)
    assert got == {"publish_state": "published", "published_on": "2026-12-09T08:00:00", "scheduled_for": None}


def test_a_scheduled_video_whose_time_has_not_come_stays_scheduled():
    got = library.publish_dates({"youtube": _pub("scheduled", at=datetime(2026, 12, 14, 10)),
                                 "linkedin": _pub("scheduled", at=datetime(2026, 12, 13, 9))}, now=NOW)
    assert got == {"publish_state": "scheduled", "published_on": None, "scheduled_for": "2026-12-13T09:00:00"}


def test_a_scheduled_time_that_has_passed_stays_scheduled_until_confirmed():
    """Live (T-27266): a post past its time is Published only once the platform says so
    (settle_due_schedules then writes posted_at); until then the card says Scheduled."""
    got = library.publish_dates({"youtube": _pub("scheduled", at=datetime(2026, 12, 10, 18)),
                                 "linkedin": _pub("scheduled", at=datetime(2026, 12, 20, 9))}, now=NOW)
    assert got == {"publish_state": "scheduled", "published_on": None, "scheduled_for": "2026-12-10T18:00:00"}


def test_a_receipt_by_hand_says_its_date_and_a_draft_says_nothing():
    got = library.publish_dates({}, datetime(2026, 12, 1, 7), now=NOW)
    assert got["publish_state"] == "published" and got["published_on"] == "2026-12-01T07:00:00"
    assert library.publish_dates({"facebook": _pub("draft")}, now=NOW)["publish_state"] is None


async def test_scheduled_for_later_sits_under_published_as_scheduled(editorial_sessionmaker):
    cand = _candidate(WS, "Booked for Monday")
    up = _upload(WS, cand, "edited", edited=True, watched=True)
    later = datetime.now(UTC).replace(tzinfo=None) + timedelta(days=3)
    async with editorial_sessionmaker() as s:
        s.add_all([cand, up])
        await s.flush()
        s.add(VideoPublication(workspace_id=WS, upload_id=up.id, candidate_id=cand.id, platform="youtube",
                               status="scheduled", scheduled_for=later, copy={}))
        await s.commit()
        published = await library.list_library(s, WS, filter_key="published")
        todo = await library.list_library(s, WS, filter_key="todo")
    item, = published["items"]
    assert item["stage"] == "published" and item["publish_state"] == "scheduled"
    assert item["scheduled_for"] == later.isoformat() and item["published_on"] is None
    assert todo["items"] == []


async def test_an_empty_library_counts_nothing(editorial_sessionmaker):
    async with editorial_sessionmaker() as s:
        body = await library.list_library(s, uuid.uuid4(), filter_key="archived")
    assert body["counts"] == dict.fromkeys(library.STAGES, 0)
    assert body["items"] == []


async def test_watching_moves_it_on_once_and_for_good(editorial_sessionmaker):
    cand = _candidate(WS, "Watch me")
    up = _upload(WS, cand, "edited", edited=True)
    raw = _upload(WS, _candidate(WS, "No edit yet"), "uploaded")
    async with editorial_sessionmaker() as s:
        s.add_all([cand, up])
        s.add(raw)
        await s.commit()
    async with editorial_sessionmaker() as s:
        first = (await library.mark_watched(s, WS, up.id)).reviewed_at
        assert first is not None
        again = (await library.mark_watched(s, WS, up.id)).reviewed_at
        assert again == first
        # Nothing of Jennifer's to watch yet: not marked.
        assert (await library.mark_watched(s, WS, raw.id)).reviewed_at is None
        await s.commit()
        body = await library.list_library(s, WS, filter_key="all")
    stages = {i["title"]: (i["stage"], i["watched"]) for i in body["items"]}
    assert stages["Watch me"] == ("pending_publishing", True)
    with pytest.raises(library.LibraryError):
        async with editorial_sessionmaker() as s:
            await library.mark_watched(s, OTHER, up.id)


async def test_asking_for_a_change_takes_it_back_to_pending_editing(editorial_sessionmaker):
    cand = _candidate(WS, "Change me")
    up = _upload(WS, cand, "edited", edited=True)
    async with editorial_sessionmaker() as s:
        s.add_all([cand, up])
        await s.commit()
    async with editorial_sessionmaker() as s:
        req = await library.create_edit_request(s, WS, up.id, request="Bigger captions")
        await s.commit()
        body = await library.list_library(s, WS, filter_key="all")
        assert body["items"][0]["stage"] == "pending_editing"
        assert (await library.get_upload(s, WS, up.id)).reviewed_at is not None
        await library.resolve_edit_request(s, WS, req.id, state="done")
        await s.commit()
        body = await library.list_library(s, WS, filter_key="all")
    # Done: Pending publishing, not back to Newly recorded.
    assert body["items"][0]["stage"] == "pending_publishing"


# ------------------------------------------------------------ the page


@needs_node
def test_the_page_uses_the_counts_and_otherwise_counts_the_cards():
    script = (
        _js(r"^  var COUNT_KINDS = \[.*?\];") + "\n" + _fn("libraryCounts", prefix="async ") + "\n"
        "const calls = [];"
        "async function api(p) { calls.push(p); return {items: []}; }"
        "(async () => {"
        "  const told = await libraryCounts({filter: 'todo', items: [], counts: {newly_recorded: 1,"
        "    pending_editing: 2, pending_publishing: 3, published: 4}});"
        "  const half = await libraryCounts({filter: 'todo', counts: {published: 9}, items: ["
        "    {stage: 'newly_recorded'}, {stage: 'published'}, {stage: 'published', archived: true}]});"
        "  process.stdout.write(JSON.stringify([told, half, calls]));"
        "})();"
    )
    told, half, calls = _node(script)
    assert told == {"newly_recorded": 1, "pending_editing": 2, "pending_publishing": 3, "published": 4}
    assert half == {"newly_recorded": 1, "pending_editing": 0, "pending_publishing": 0, "published": 1}
    assert calls == []


@needs_node
def test_the_page_says_watched_after_five_seconds_of_play_not_a_seek():
    script = (
        "const state = {watchedSent: {}}; const calls = [];"
        "function api(p, o) { calls.push(p); return Promise.resolve({}); }"
        + _js(r"^  var WATCHED_AFTER_S = \d+;") + "\n" + _fn("markWatched") + "\n"
        "function video(duration) { const l = {}; return { currentTime: 0, paused: false, duration,"
        "  addEventListener(t, f) { (l[t] = l[t] || []).push(f); },"
        "  removeEventListener(t, f) { l[t] = (l[t] || []).filter(g => g !== f); },"
        "  fire(t) { (l[t] || []).slice().forEach(f => f()); } }; }"
        "const a = video(60); markWatched(a, 'u1');"
        "a.fire('timeupdate'); a.fire('seeking'); a.currentTime = 40; a.fire('timeupdate');"
        "const afterSeek = calls.length;"
        "for (let i = 1; i <= 20; i++) { a.currentTime = 40 + i * 0.25; a.fire('timeupdate'); }"
        "const afterPlay = calls.length;"
        "a.currentTime = 50; a.fire('timeupdate'); markWatched(video(60), 'u1');"
        "const b = video(3); markWatched(b, 'u2'); b.fire('ended');"
        "process.stdout.write(JSON.stringify([afterSeek, afterPlay, calls]));"
    )
    after_seek, after_play, calls = _node(script)
    assert after_seek == 0
    assert after_play == 1
    assert calls == ["/production/recordings/u1/watched", "/production/recordings/u2/watched"]


# ------------------------------------------------------------ a schedule whose time has passed


async def test_a_scheduled_post_past_its_time_is_published(editorial_sessionmaker):
    """3-Dec: "Swap the networking event..." went out on Instagram on 2-Dec, yet the card
    still said Scheduled and the video sat under Pending publishing. kmboards posts a
    schedule at its time and says nothing back, so once the time is past it went out.
    A future one, one inside the grace, and LinkedIn (asked for real) are left alone."""
    now = datetime.now(UTC).replace(tzinfo=None)
    takes = {
        "Went out yesterday": ("instagram", now - timedelta(days=1)),
        "Goes out tomorrow": ("facebook", now + timedelta(days=1)),
        "Just now": ("youtube", now - timedelta(minutes=5)),
        "LinkedIn queue": ("linkedin", now - timedelta(days=1)),
    }
    async with editorial_sessionmaker() as db:
        for title, (platform, at) in takes.items():
            cand = _candidate(WS, title)
            up = _upload(WS, cand, "edited", edited=True, watched=True)
            db.add_all([cand, up])
            await db.flush()
            db.add(VideoPublication(workspace_id=WS, upload_id=up.id, candidate_id=cand.id,
                                    platform=platform, status="scheduled", scheduled_for=at,
                                    detail="Scheduled for later", copy={}))
        await db.commit()
        result = await library.list_library(db, WS, filter_key="all")

    stage = {i["title"]: i["stage"] for i in result["items"]}
    assert stage == {
        "Went out yesterday": "published",
        # 12-Dec: a scheduled video sits under Published; its card says Scheduled.
        "Goes out tomorrow": "published",
        "Just now": "published",
        "LinkedIn queue": "published",
    }
    assert result["counts"]["published"] == 4
    state = {i["title"]: i["publish_state"] for i in result["items"]}
    assert state == {"Went out yesterday": "published", "Goes out tomorrow": "scheduled",
                     "Just now": "scheduled", "LinkedIn queue": "scheduled"}
    out = next(i for i in result["items"] if i["title"] == "Went out yesterday")
    post, = out["publishing"]
    assert post["status"] == "posted" and post["detail"] is None
    assert post["posted_at"] == post["scheduled_for"]

    async with editorial_sessionmaker() as db:
        published = await library.list_library(db, WS, filter_key="published")
    assert {i["title"] for i in published["items"]} == set(takes)


async def test_a_video_whose_linkedin_still_waits_is_published_once_the_others_are_due(editorial_sessionmaker):
    """3-Dec, the live shape: every stuck video had all four posts scheduled at one time,
    LinkedIn included. Instagram, Facebook and YouTube count as out once the time is past;
    the LinkedIn row is left for kmboards to answer, and the video still reads Published."""
    at = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=2)
    async with editorial_sessionmaker() as db:
        cand = _candidate(WS, "All four at one time")
        up = _upload(WS, cand, "edited", edited=True, watched=True)
        db.add_all([cand, up])
        await db.flush()
        for platform in ("instagram", "facebook", "youtube", "linkedin"):
            db.add(VideoPublication(workspace_id=WS, upload_id=up.id, candidate_id=cand.id,
                                    platform=platform, status="scheduled", scheduled_for=at,
                                    detail="Scheduled for later", copy={}))
        await db.commit()
        result = await library.list_library(db, WS, filter_key="all")

    item, = result["items"]
    assert item["stage"] == "published"
    status = {p["platform"]: p["status"] for p in item["publishing"]}
    assert status == {"instagram": "posted", "facebook": "posted", "youtube": "posted", "linkedin": "scheduled"}


async def test_a_due_post_is_asked_and_a_failed_one_never_reads_published(editorial_sessionmaker):
    """3-Dec (T-27266): the 30-minute guess called every due post Posted, so a post the
    network refused would still read Published. Each one the skill can be asked about is
    asked: Posted with its link, Failed with why, or left Scheduled with "not confirmed
    yet". Only a post it cannot answer for (or kept no row id for) is still guessed."""
    at = datetime.now(UTC).replace(tzinfo=None) - timedelta(hours=2)
    answers = {
        "row-ig": {"state": "failed", "post_id": None, "url": None, "reason": "The caption was too long."},
        "row-fb": {"state": "posted", "post_id": "98", "url": "https://www.facebook.com/reel/98", "reason": None},
        "row-yt": {"state": "waiting", "post_id": None, "url": None, "reason": None},
        "row-silent": None,
    }
    asked = []

    async def check(platform, row_id):
        asked.append((platform, row_id))
        return answers[row_id]

    takes = {
        "Refused on Instagram": ("instagram", "row-ig"),
        "Out on Facebook": ("facebook", "row-fb"),
        "YouTube not public yet": ("youtube", "row-yt"),
        "Skill would not answer": ("instagram", "row-silent"),
        "No row id kept": ("youtube", None),
    }
    async with editorial_sessionmaker() as db:
        for title, (platform, row_id) in takes.items():
            cand = _candidate(WS, title)
            up = _upload(WS, cand, "edited", edited=True, watched=True)
            db.add_all([cand, up])
            await db.flush()
            db.add(VideoPublication(workspace_id=WS, upload_id=up.id, candidate_id=cand.id,
                                    platform=platform, status="scheduled", scheduled_for=at,
                                    external_id=row_id, detail="Scheduled for later", copy={}))
        await db.commit()
        changed = await library.settle_due_schedules(db, WS, check=check)
        # Asked again at once: the one still waiting is not asked twice inside ASK_EVERY.
        again = await library.settle_due_schedules(db, WS, check=check)

    assert changed == 4 and again == 0
    assert sorted(asked) == sorted([("instagram", "row-ig"), ("facebook", "row-fb"),
                                    ("youtube", "row-yt"), ("instagram", "row-silent")])
    async with editorial_sessionmaker() as db:
        result = await library.list_library(db, WS, filter_key="all")
    by_title = {i["title"]: i for i in result["items"]}
    post = {t: by_title[t]["publishing"][0] for t in takes}
    assert post["Refused on Instagram"]["status"] == "failed"
    assert post["Refused on Instagram"]["detail"] == "Did not go out on Instagram Reel: The caption was too long."
    assert by_title["Refused on Instagram"]["stage"] != "published"
    assert post["Out on Facebook"]["status"] == "posted"
    assert by_title["Out on Facebook"]["stage"] == "published"
    assert post["YouTube not public yet"]["status"] == "scheduled"
    assert post["YouTube not public yet"]["detail"].startswith(
        "Not confirmed yet: YouTube Short has not shown it as posted, 1")
    # 12-Dec: under Published, but it says Scheduled until YouTube confirms it.
    assert by_title["YouTube not public yet"]["stage"] == "published"
    assert by_title["YouTube not public yet"]["publish_state"] == "scheduled"
    assert by_title["Out on Facebook"]["published_on"] == at.isoformat()
    assert post["Skill would not answer"]["status"] == "posted"
    assert post["No row id kept"]["status"] == "posted"


async def test_a_post_the_old_guess_called_published_is_asked_once(editorial_sessionmaker, monkeypatch):
    """3-Dec (T-27266, second pass): before the asking went live the 30-minute guess had
    already called 12 Facebook and 12 YouTube posts Published with nothing behind it. A
    Posted row only the guess made (no link, posted at exactly its time, a row id kept,
    from the last two weeks) is asked once: refused shows Failed with why, not out yet goes
    back to Scheduled with "not confirmed yet", out keeps Posted and gains its link. A post
    with a link, one posted straight away, and one older than the window are not asked."""
    monkeypatch.setattr(library, "_rechecked", set(), raising=False)
    monkeypatch.setattr(library, "_last_asked", {})
    now = datetime.now(UTC).replace(tzinfo=None)
    at = now - timedelta(hours=10)
    answers = {
        "row-fb": {"state": "failed", "post_id": None, "url": None, "reason": "Facebook could not process the video"},
        "row-yt": {"state": "waiting", "post_id": None, "url": None, "reason": None},
        "row-ig": {"state": "posted", "post_id": "17", "url": "https://www.instagram.com/reel/17", "reason": None},
        "row-silent": None,
    }
    asked = []

    async def check(platform, row_id):
        asked.append((platform, row_id))
        return answers[row_id]

    # title: (platform, row id, scheduled_for, posted_at, url)
    takes = {
        "Guessed, refused on Facebook": ("facebook", "row-fb", at, at, None),
        "Guessed, YouTube not public": ("youtube", "row-yt", at, at, None),
        "Guessed, out on Instagram": ("instagram", "row-ig", at, at, None),
        "Guessed, skill silent": ("facebook", "row-silent", at, at, None),
        "Confirmed with a link": ("facebook", "row-linked", at, at, "https://www.facebook.com/5"),
        "Posted straight away": ("facebook", "row-direct", None, at, None),
        "Guessed weeks ago": ("youtube", "row-old", now - timedelta(days=20), now - timedelta(days=20), None),
    }
    async with editorial_sessionmaker() as db:
        for title, (platform, row_id, sched, posted, url) in takes.items():
            cand = _candidate(WS, title)
            up = _upload(WS, cand, "edited", edited=True, watched=True)
            db.add_all([cand, up])
            await db.flush()
            db.add(VideoPublication(workspace_id=WS, upload_id=up.id, candidate_id=cand.id,
                                    platform=platform, status="posted", scheduled_for=sched,
                                    posted_at=posted, url=url, external_id=row_id, copy={}))
        await db.commit()
        changed = await library.settle_due_schedules(db, WS, check=check)
        again = await library.settle_due_schedules(db, WS, check=check)

    assert sorted(asked) == sorted([("facebook", "row-fb"), ("youtube", "row-yt"),
                                    ("instagram", "row-ig"), ("facebook", "row-silent")])
    assert changed == 2 and again == 0
    async with editorial_sessionmaker() as db:
        rows = {p.external_id: p for p in (await db.execute(select(VideoPublication))).scalars()}
    assert rows["row-fb"].status == "failed"
    assert rows["row-fb"].detail == "Did not go out on Facebook Page: Facebook could not process the video"
    assert rows["row-yt"].status == "scheduled" and rows["row-yt"].posted_at is None
    assert rows["row-yt"].detail.startswith("Not confirmed yet: YouTube Short has not shown it as posted, 6")
    assert rows["row-ig"].status == "posted" and rows["row-ig"].url == "https://www.instagram.com/reel/17"
    assert rows["row-silent"].status == "posted"
    for kept in ("row-linked", "row-direct", "row-old"):
        assert rows[kept].status == "posted"
@needs_node
def test_the_published_card_date_is_israel_time_only_for_ziv():
    """11-Dec: Ziv's library names Asia/Jerusalem; his dates and times read in Israel
    whatever computer opens it. Any other workspace keeps the browser's clock."""
    script = (
        "var esc = String; var state = {library: {}};\n" + _js(r"^  function pubZone\(\)[^\n]*$") + "\n"
        + _fn("publishDateHtml") + "\n"
        "var later = {publish_state: 'scheduled', scheduled_for: '2026-12-14T08:00:00'};\n"
        "var late = {publish_state: 'published', published_on: '2026-12-09T23:30:00'};\n"
        "var other = publishDateHtml(later);\n"
        "state.library.schedule_timezone = 'Asia/Jerusalem';\n"
        "console.log(JSON.stringify({other: other, ziv: publishDateHtml(later), out: publishDateHtml(late),\n"
        "  none: publishDateHtml({publish_state: null})}));"
    )
    got = _node(script)
    assert "Israel time" not in got["other"]
    assert "10:00" in got["ziv"] and got["ziv"].endswith("Israel time</span></p>")
    assert "Published Dec 10, 2026" in got["out"]
    assert got["none"] == ""
