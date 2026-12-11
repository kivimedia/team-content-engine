"""Build research should spend its sample on distinct, usable project evidence."""

import uuid
from types import SimpleNamespace

from tce.editorial import idea_lane, selector
from tce.editorial import status as job_status
from tce.models.editorial import EvidenceMoment
from tests.unit.test_idea_lane import _build_run, _commit_at


async def test_build_hunt_reserves_space_for_quieter_repositories(
    editorial_sessionmaker, monkeypatch
):
    ws = uuid.uuid4()
    monkeypatch.setattr(idea_lane, "MAX_SOURCES_READ", 3)
    async with editorial_sessionmaker() as db:
        projects = {}
        for i in range(12):
            group = await _commit_at(db, ws, f"group{i}", i + 1)
            repo = {2: "studio", 6: "tickets"}.get(i, "busy")
            group.meta = {"repo": f"test/{repo}"}
            projects[group.id] = repo
        await db.commit()

    seen, run = await _build_run(editorial_sessionmaker, ws, monkeypatch, 21)
    chosen = [projects[ident] for ident in seen["source_ids"]]
    assert set(chosen) == {"busy", "studio", "tickets"}
    assert len(chosen) == 3
    assert run["result"]["repositories_sampled"] == 3


async def test_build_hunt_uses_current_extracts_and_can_find_their_lesson(
    editorial_sessionmaker, monkeypatch
):
    ws = uuid.uuid4()
    topic = "compare access checks"
    async with editorial_sessionmaker() as db:
        good = await _commit_at(db, ws, "ordinary subject", 4)
        good.meta = {"repo": "test/school"}
        db.add(EvidenceMoment(
            workspace_id=ws, source_id=good.id, source_version_hash=good.version_hash,
            excerpt_private="Synthetic comparison fixture.", lesson_summary=topic,
            claim_type="paraphrased", sensitivity_flags=[], status="active",
        ))
        for i, state in enumerate(["superseded", "low-signal", "unextracted", "stale"]):
            group = await _commit_at(db, ws, topic + str(i), i + 1, extracted=False)
            group.meta = {"repo": "test/other", "low_signal": state == "low-signal"}
            group.fetch_status = "excluded" if state == "superseded" else "ok"
            if state != "unextracted":
                db.add(EvidenceMoment(
                    workspace_id=ws, source_id=group.id, source_version_hash=(
                        "a" * 64 if state == "stale" else group.version_hash
                    ), excerpt_private="Synthetic fixture.", lesson_summary=topic,
                    claim_type="paraphrased", sensitivity_flags=[], status="active",
                ))
        await db.commit()

    seen = []

    async def capture(sm, project, week, **kwargs):
        seen.extend(kwargs["source_ids"])
        return SimpleNamespace(status="complete", detail="", rejected=[], candidates=[])

    monkeypatch.setattr(selector, "select_candidates", capture)
    run_id = uuid.uuid4()
    job_status.start(ws, idea_lane.KIND_RESEARCH, str(run_id), "Starting")
    await idea_lane.run_idea_research(
        editorial_sessionmaker, ws, run_id, topic=topic, count=2, kind="build"
    )
    assert seen == [good.id]
    rehearsal = await idea_lane.rehearse_idea_research(
        editorial_sessionmaker, ws, uuid.uuid4(), topic=topic, count=2, kind="build"
    )
    assert rehearsal["sources"] == 1
