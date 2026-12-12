"""The owner's code-ideas queue is about a software capability, not a repository's provenance."""
from datetime import datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

from tce.api.routers import studio_research
from tce.editorial import idea_lane, inbox, lineup, selector
from tce.models.editorial_workspace import WeeklyLineup, WeeklyLineupItem
from tce.settings import settings
from tests.unit.test_editorial_workspace_router import WEEK, add_candidate, client, headers  # noqa: F401

from tests.unit.test_solution_origin_pipeline import OWNER, proposed, source_moment
from tests.unit.test_topic_source_tags import COMMIT, NEWS, cand


def saved_build(title, lesson="", *, extra=(), gates=None):
    cite = {**COMMIT, "moment_id": str(uuid4()), "claim_type": "demonstrated",
            "code_refs": [{"repo": "owner/private", "sha": "1" * 40, "path": "src/drafts.py"}]}
    candidate = cand([cite, *extra])
    candidate.title, candidate.lesson, candidate.public_angle = title, lesson, ""
    candidate.workspace_id = OWNER
    candidate.gates = gates or {"_primary_source_kind": "github_commit_group"}
    return candidate


def test_unapproved_software_queue_recovers_plain_english_pitch_and_excludes_news(monkeypatch):
    monkeypatch.setattr(selector.news_rules, "owner_policy", lambda ws: ws == OWNER)
    idea = saved_build("An AI post drafter that hands over the finished post first",
                       "Send the caption and photos with one word to approve.")
    assert lineup.is_code_topic(idea)
    keys, labels = inbox.filters_for(OWNER, True)
    assert "software" not in keys and "software" in inbox.OWNER_HIDDEN_FILTERS
    assert "code" not in keys and keys.count("builds") == 1
    assert labels["builds"] == "From my builds"
    assert labels["evergreen"] == "Ideas for any time"
    assert "evergreen" in keys
    assert inbox._matches("builds", idea, None)
    assert inbox._matches("software", idea, None)
    for decision in ("discuss", "away", "later", "this_week", "improve"):
        assert not inbox._matches("software", idea, SimpleNamespace(decision=decision))
    for title in ("Use an email verification code", "The script for your next sales call",
                  "Three reasons to join a free training"):
        assert not inbox._matches("software", saved_build(title), None)
    news = saved_build("How to try the new AI model", extra=[NEWS])
    assert not inbox._matches("software", news, None)
    assert inbox._matches("builds", saved_build("Three reasons to join a free training"), None)
    named = saved_build("A CRM that checks for duplicates", gates={"_solution_central": True})
    named.citations_private[0]["code_refs"][0]["sha"] = "f" * 41
    assert not lineup.is_code_topic(named)


def test_selection_validates_software_subject_against_a_cited_build(monkeypatch):
    monkeypatch.setattr(selector.news_rules, "owner_policy", lambda ws: ws == OWNER)
    pm = source_moment("github_commit_group")
    pm.moment.lesson_summary = "The form sends a confirmed signup to the webinar."
    raw = {**proposed([pm], pm.id), "software_demo": True, "title": "Where did the form send the signup?"}
    accepted, rejected = selector.enforce_candidates([raw], [pm], {pm.id}, software_only=True)
    assert not rejected and accepted[0]["gates"]["_software_demo"] is True
    for invalid in (dict(raw, software_demo=False),
                    dict(raw, title="Join my free training", lesson="Teach readers to rewrite the offer"),
                    dict(raw, title="Check the login screen and type in your email verification code")):
        accepted, rejected = selector.enforce_candidates([invalid], [pm], {pm.id}, software_only=True)
        assert not accepted and rejected[0]["code"] == "not_software_demo"
    pm.moment.lesson_summary = COPY_ADVICE
    accepted, rejected = selector.enforce_candidates([raw], [pm], {pm.id}, software_only=True)
    assert not accepted and rejected[0]["code"] == "not_software_demo"
    pm.moment.lesson_summary = "The form sends a confirmed signup to the webinar."
    pm.moment.code_refs = []
    accepted, rejected = selector.enforce_candidates([raw], [pm], {pm.id}, software_only=True)
    assert not accepted and rejected[0]["code"] == "not_software_demo"


COPY_ADVICE = (
    "When rewriting how you describe an offer, swap the opening feature list for the problem "
    "your buyer already feels. Then show concrete situations. The commit shows the rewrite."
)
DEMO = "Mark up the live page before taking the screenshot. The visitor never sees the markup."


async def test_workshop_skips_offer_copy_and_uses_previous_demonstration(editorial_sessionmaker):
    now = datetime(2026, 12, 7)
    sm = editorial_sessionmaker
    async with sm() as db:
        for i, (repo, summary) in enumerate((
            ("kivimedia/feature-pointer", DEMO),
            ("kivimedia/feature-pointer", COPY_ADVICE),
            ("kivimedia/browser-history-skill", COPY_ADVICE),
        )):
            pm = source_moment("github_commit_group", repo=repo)
            pm.source.external_id = str(pm.source.id)
            pm.moment.lesson_summary = summary
            pm.moment.code_refs[0]["path"] = "README.md"
            pm.moment.created_at = now + timedelta(days=i)
            db.add_all([pm.source, pm.moment])
        await db.commit()
        rows = await studio_research._build_demos(db, OWNER)
    assert [(r["product"], r["behavior"]) for r in rows] == [("Feature Pointer", DEMO)]


async def test_code_filter_applies_before_limit_and_excludes_assigned_topics(
    client, editorial_sessionmaker, monkeypatch
):
    sm = editorial_sessionmaker
    monkeypatch.setattr(settings, "owner_workspace_ids", str(OWNER))
    citation = saved_build("a").citations_private
    for rank, (title, angle) in enumerate((
        ("Join my free training", COPY_ADVICE),
        ("This webinar connection checks the saved login", "The dashboard shows a reconnect button."),
        ("Now review your hook", "The editing tool refuses an unsupported number and offers alternatives."),
        ("Where to put B-roll", "The editing tool tags the clip as an overlay or a cutaway."),
    )):
        id_ = await add_candidate(sm, OWNER, title, rank=rank + 1, public_angle=angle,
                                  citations_private=citation)
        if rank == 1:
            async with sm() as db:
                week = WeeklyLineup(workspace_id=OWNER, week_start=WEEK)
                db.add(week)
                await db.flush()
                db.add(WeeklyLineupItem(workspace_id=OWNER, lineup_id=week.id, candidate_id=id_))
                await db.commit()
    response = await client.get("/api/v1/editorial/topics?filter=software&limit=1", headers=headers(OWNER))
    assert response.status_code == 200, response.text
    result = response.json()
    assert (result["filter"], result["total"]) == ("software", 2)
    assert "software" not in {f["key"] for f in result["filters"]}
    assert result["filter_label"] == "About software"
    assert [r["title"] for r in result["topics"]] == ["Now review your hook"]
    response = await client.get("/api/v1/editorial/topics?filter=software", headers=headers(uuid4()))
    assert response.status_code == 400


async def test_owner_build_sample_reserves_slots_for_demonstrated_pinned_moments(
    editorial_sessionmaker, monkeypatch
):
    monkeypatch.setattr(settings, "owner_workspace_ids", str(OWNER))
    date = datetime(2026, 12, 4)
    async with editorial_sessionmaker() as db:
        sources = []
        for claim, pinned in (("inferred", True), ("demonstrated", False), ("measured", True)):
            pm = source_moment("github_commit_group")
            pm.source.external_id = str(pm.source.id)
            pm.source.occurred_at = date
            pm.source.meta = {"repo": "example/demo"}
            pm.moment.claim_type = claim
            if not pinned:
                pm.moment.code_refs = []
            db.add_all([pm.source, pm.moment])
            sources.append(pm.source.id)
        await db.commit()
        ids, total, repos = await idea_lane._build_sample(db, OWNER, None, date - timedelta(days=1),
                                                         date + timedelta(days=1))
    assert (ids, total, repos) == ([sources[-1]], 1, 1)
