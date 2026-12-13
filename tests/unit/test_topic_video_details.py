"""What the owner can see before choosing an idea or recording a planned video."""

import uuid

from tce.editorial import inbox, lineup
from tce.hooks import catalog, formats, library
from tce.models.editorial import RecordingPacket
from tce.settings import settings
from tests.unit.test_editorial_lineup import WEEK, add_candidate, gates


def packet(candidate, *, version=1, state="ready", selected=None, options=None):
    return RecordingPacket(
        id=uuid.uuid4(), workspace_id=candidate.workspace_id, candidate_id=candidate.id,
        version=version, status=state, bullets=[], script_phrases=["Keep this private."],
        hook_options=options, selected_hook_id=selected,
    )


async def _cards(db, ws, week):
    page = await inbox.list_topics(db, ws, filter_key="all")
    payload = await lineup.lineup_to_json(db, ws, week)
    return [
        {row["title"]: row for row in page["topics"]},
        {row["title"]: row for row in payload["primary"] + payload["reserve"]},
    ]


async def test_topic_and_week_cards_distinguish_assigned_openings_from_saved_ideas(
    editorial_session, monkeypatch,
):
    db = editorial_session
    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    week = await lineup.ensure_lineup(db, ws, WEEK)
    short = await add_candidate(db, ws, "Saved short", gates={**gates(), "_video_format": "short"})
    medium = await add_candidate(db, ws, "Saved medium", gates={**gates(), "_video_format": "medium"})
    legacy = await add_candidate(db, ws, "Existing script")
    fresh = await add_candidate(db, ws, "How to make a checklist", freshness_role="news")
    for candidate in (short, medium, legacy, fresh):
        item = await lineup.add_topic(db, ws, week, candidate)
    item.slot = "reserve"
    active = packet(short)
    db.add_all([
        active,
        packet(legacy, version=1, options=[{"id": "a", "text": "Old opening"}]),
        packet(legacy, version=2, selected="b", options=[
            {"id": "a", "text": "Alternative"}, {"id": "b", "text": "What changed?", "script": "Private"}
        ]),
        packet(legacy, version=3, state="superseded", options=[{"id": "a", "text": "Discarded"}]),
    ])
    await db.flush()
    reads = []

    def read(scope):
        reads.append(scope)
        return {
            "weeks": {"2026-09-14": [{"candidate_id": str(short.id), "hook_id": "whip-in"}]},
            "video_openings": {str(short.id): "proof-pop"},
            "format_packets": {str(active.id): {
                "candidate_id": str(short.id), "format_id": "never-again", "inputs": "Private"
            }},
            "opening_lists": {str(medium.id): {"openings": [{"id": "whip-in", "note": "Private"}]}},
        }

    monkeypatch.setattr(library, "read_store", read)
    monkeypatch.setattr(library, "recommend", lambda *_: 1 / 0)
    for rows in await _cards(db, ws, week):
        assert rows["Saved short"]["video_length"] == "short"
        assert not rows["Saved short"]["video_length_suggested"]
        assert rows["Saved short"]["assigned_visual_hook_name"] == catalog.BY_ID["proof-pop"].name
        assert rows["Saved short"]["assigned_trend_name"] == formats.BY_ID["never-again"].name
        assert rows["Saved short"]["trend_based"]
        assert rows["Saved medium"]["video_length"] == "medium"
        assert rows["Saved medium"]["assigned_visual_hook_name"] is None
        assert rows["Saved medium"]["hook_idea"] == {
            "kind": "hook", "text": catalog.BY_ID["whip-in"].name, "selected": False,
        }
        assert rows["Existing script"]["video_length"] == "regular"
        assert not rows["Existing script"]["video_length_suggested"]
        assert rows["Existing script"]["hook_idea"] == {
            "kind": "spoken", "text": "What changed?", "selected": True,
        }
        assert rows["Existing script"]["assigned_visual_hook_name"] is None
        unplanned = rows["How to make a checklist"]
        assert unplanned["video_length"] == "medium" and unplanned["video_length_suggested"]
        assert not unplanned["trend_based"] and unplanned["hook_idea"] is None
        assert "Private" not in str(rows) and "Keep this private" not in str(rows)
    assert reads == [ws, ws]


async def test_saved_trend_origin_and_week_picks_are_distinct_and_scoped(
    editorial_session, monkeypatch,
):
    db = editorial_session
    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    week = await lineup.ensure_lineup(db, ws, WEEK)
    source = await add_candidate(db, ws, "Based on a trend", gates={
        **gates(), "_studio_draft": {"format_id": "what-it-costs", "ready_id": "test"}
    })
    chosen = await add_candidate(db, ws, "Use a trend this week")
    old = await add_candidate(db, ws, "Removed opening")
    for candidate in (source, chosen, old):
        await lineup.add_topic(db, ws, week, candidate)
    db.add(packet(source))
    await db.flush()
    monkeypatch.setattr(library, "read_store", lambda _: {
        "weeks": {"2026-09-14": [{"candidate_id": str(old.id), "hook_id": "proof-pop"}]},
        "video_openings": {str(old.id): None},
        "no_visual": {str(old.id): {}},
        "opening_lists": {str(old.id): {"openings": [{"id": "proof-pop"}]}},
        "format_weeks": {
            "2026-09-21": [{"candidate_id": str(chosen.id), "format_id": "never-again"}],
        },
    })
    monkeypatch.setattr(lineup, "current_week_start", lambda: WEEK)
    for rows in await _cards(db, ws, week):
        assert rows[source.title]["trend_based"] and rows[source.title]["assigned_trend_name"] is None
        assert not rows[chosen.title]["trend_based"]
        assert rows[chosen.title]["assigned_trend_name"] == formats.BY_ID["never-again"].name
        assert rows[old.title]["assigned_visual_hook_name"] is None and rows[old.title]["no_visual_hook"]
        assert rows[old.title]["hook_idea"] is None

    other = uuid.uuid4()
    other_week = await lineup.ensure_lineup(db, other, WEEK)
    other_candidate = await add_candidate(db, other, "An unrelated workspace")
    await lineup.add_topic(db, other, other_week, other_candidate)
    monkeypatch.setattr(library, "read_store", lambda _: 1 / 0)
    assert "hook_idea" not in (await inbox.list_topics(db, other))["topics"][0]
    assert "hook_idea" not in (await lineup.lineup_to_json(db, other, other_week))["primary"][0]


async def test_turned_down_ideas_use_the_owners_words_for_a_suggested_length(
    editorial_sessionmaker, monkeypatch,
):
    from tce.editorial import add_anyway
    from tests.unit.test_add_anyway import _rejected, _spoken

    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    _, moment = await _spoken(editorial_sessionmaker, ws, "How to draft a booking checklist")
    await _rejected(editorial_sessionmaker, ws, str(moment.id))
    async with editorial_sessionmaker() as db:
        [row] = await add_anyway.turned_down(db, ws)
    assert row["video_length"] == "medium" and row["video_length_suggested"]
    assert not row["trend_based"] and row["hook_idea"] is None


async def test_reviewed_trends_do_not_include_generic_starters_or_unreviewed_references(
    editorial_session, monkeypatch,
):
    db = editorial_session
    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    await add_candidate(db, ws, "Starter", gates={
        **gates(), "_studio_draft": {"format_id": "buyer-question", "source_kind": "starter"}
    })
    await add_candidate(db, ws, "Trial", gates={
        **gates(), "_studio_draft": {"format_id": "candidate-test", "source_kind": "reviewed_trial"}
    })
    for kind in ("trend", "video_reference"):
        candidate = await add_candidate(db, ws, kind)
        candidate.citations_private = [*candidate.citations_private, {"kind": kind, "observation": "Private"}]
    await db.flush()
    rows = (await inbox.list_topics(db, ws, filter_key="all"))["topics"]
    assert {r["title"] for r in rows if r["trend_based"]} == {"Trial", "trend"}
    assert "Private" not in str(rows)
