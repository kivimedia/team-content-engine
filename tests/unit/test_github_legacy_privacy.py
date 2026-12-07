"""Privacy decisions follow the bounded GitHub input, independently of prior jobs."""

from datetime import datetime
from types import SimpleNamespace
import uuid

import pytest

from tce import llm
from tce.api.routers.studio_research import PUBLIC_BUILD_SOLUTIONS, _build_demos
from tce.editorial import selector, voice_agent
from tce.evidence import moments
from tce.models.editorial import EvidenceMoment, EvidenceSource
from tests.unit.test_editorial_coverage_status import real_queue  # noqa: F401 - test fixture


def make_source(ws, *, ref=None, repo="example/repo", text="return simple_value", version=None):
    sha = "a" * 40
    return EvidenceSource(
        id=ref or uuid.uuid4(),
        workspace_id=ws,
        source_kind="github_commit_group",
        external_id=f"{repo}@{uuid.uuid4()}",
        title="Synthetic example",
        occurred_at=datetime(2026, 12, 6),
        version_hash=version or "b" * 64,
        fetch_status="ok",
        meta={"repo": repo},
        payload_private={
            "repo": repo,
            "commits": [
                {
                    "sha": sha,
                    "message": "Reviewed a change.",
                    "files": [{"path": "app.py", "patch_excerpt": text}],
                }
            ],
        },
    )


def test_legacy_and_fresh_share_only_their_actual_bounded_fields():
    ws = uuid.uuid4()
    clean = make_source(ws)
    flagged = make_source(ws, text="api_key = synthetic_test_value")
    assert not selector.source_is_excluded(clean)
    assert moments.skip_reason(clean) is None
    assert selector.source_is_excluded(flagged)
    assert moments.skip_reason(flagged) == "restricted GitHub evidence"
    assert not clean.meta.get("exclude_reason") and not flagged.meta.get("exclude_reason")
    # The same object ID/version cannot admit new bytes, including malformed legacy versions.
    clean.payload_private["commits"][0]["files"][0]["patch_excerpt"] = (
        "api_key = synthetic_test_value"
    )
    assert selector.source_is_excluded(clean)
    clean.version_hash = ""
    assert selector.source_is_excluded(clean)
    clean.payload_private["commits"][0]["files"][0]["patch_excerpt"] = "safe again"
    assert not selector.source_is_excluded(clean)


def test_only_rendered_fields_are_screened():
    clean = make_source(uuid.uuid4())
    commit = clean.payload_private["commits"][0]
    commit["message"] = "Undo the setting.\n\nThis reverts commit " + "e" * 40 + "."
    f = commit["files"][0]
    f["patch_signature"] = {"added": ["api_key = synthetic_test_value"]}
    assert not selector.source_is_excluded(clean)
    f["patch_excerpt"] = "api_key = synthetic_test_value"
    f["patch_excluded"] = "binary content"
    assert not selector.source_is_excluded(clean)
    f.pop("patch_excluded")
    f["patch_excerpt"] = "x" * moments.GROUP_PROMPT_CHARS + "\napi_key = synthetic_test_value"
    assert not selector.source_is_excluded(clean)
    f["path"] = ".env"
    assert selector.source_is_excluded(clean)
    f["path"] = "app.py"
    commit["message"] = "api_key = synthetic_test_value"
    assert selector.source_is_excluded(clean)


@pytest.mark.asyncio
async def test_existing_moments_do_not_reenter_model_reads(editorial_session):
    ws = uuid.uuid4()
    repo = next(iter(PUBLIC_BUILD_SOLUTIONS))
    unsafe = make_source(ws, repo=repo, text="api_key = synthetic_test_value")
    clean = make_source(ws, repo=repo)
    editorial_session.add_all([unsafe, clean])
    rows = []
    for src in (unsafe, clean):
        m = EvidenceMoment(
            id=uuid.uuid4(),
            workspace_id=ws,
            source_id=src.id,
            source_version_hash=src.version_hash,
            lesson_summary="Show a safe demo.",
            excerpt_private="Synthetic excerpt",
            claim_type="demonstrated",
            status="active",
            sensitivity_flags=[],
            code_refs=[{"repo": repo, "sha": "a" * 40, "path": "app.py"}],
        )
        rows.append(m)
    editorial_session.add_all(rows)
    await editorial_session.commit()
    anchors = await selector.load_context(
        editorial_session, ws, [str(m.id) for m in rows], include_standing=False
    )
    assert [pm.moment.id for pm in anchors] == [rows[1].id]
    demos = await _build_demos(editorial_session, ws)
    assert [d["moment_id"] for d in demos] == [str(rows[1].id)]
    candidate = SimpleNamespace(
        title="Previously chosen title",
        lesson="Saved by the owner",
        public_angle="Existing choice",
        moment_ids=[str(m.id) for m in rows],
        citations_private=[
            {
                "moment_id": str(rows[0].id),
                "source_kind": "github_commit_group",
                "span": "Protected fallback",
            }
        ],
    )
    evidence = await voice_agent.gather_evidence(editorial_session, ws, candidate)
    assert [x["moment_id"] for x in evidence] == [str(rows[1].id)]
    assert candidate.title == "Previously chosen title"
    assert all(m.status == "active" for m in rows)

    saved = SimpleNamespace(
        id=uuid.uuid4(),
        candidate_id=uuid.uuid4(),
        state="complete",
        requested_by="owner",
        query="existing",
        web_status="done",
        summary="Previously saved summary",
        detail="Earlier proof",
        evidence=[{"source_kind": "github_commit_group", "moment_id": str(m.id)} for m in rows],
        web=[],
        created_at=None,
        finished_at=None,
    )
    saved.evidence.append({"source_kind": "github_commit_group", "moment_id": str(uuid.uuid4())})
    visible = await voice_agent.research_for_voice(editorial_session, ws, saved)
    assert visible["evidence"] == [saved.evidence[1]]
    assert visible["detail"] is None
    assert saved.summary == "Previously saved summary" and len(saved.evidence) == 3

    plan = await selector.collect_pool(editorial_session, ws, "2026-12-07", [clean.id, unsafe.id])
    assert [pm.moment.id for pm in plan.moments] == [rows[1].id]


@pytest.mark.asyncio
async def test_extraction_submits_only_supported_current_evidence(
    editorial_sessionmaker, monkeypatch
):
    ws = uuid.uuid4()
    clean = make_source(ws)
    blocked = make_source(ws, text="api_key = synthetic_test_value")
    received = []

    async def complete(request, *, wait_timeout_s=None):
        received.append(request)
        return llm.LLMResult(job_id=uuid.uuid4(), text="", structured={"moments": []}, model="test")

    monkeypatch.setattr(llm, "complete", complete)
    async with editorial_sessionmaker() as db:
        db.add_all([clean, blocked])
        await db.commit()
    assert moments._jobs_for_source(blocked) == []
    await moments.extract_moments(editorial_sessionmaker, ws, source_ids=[clean.id, blocked.id])
    assert len(received) == 1
    assert "return simple_value" in received[0].messages[0]["content"]


@pytest.mark.asyncio
@pytest.mark.usefixtures("real_queue")
async def test_replay_rechecks_the_current_source_before_resuming(editorial_sessionmaker):
    ws = uuid.uuid4()
    source = make_source(ws)
    moment = EvidenceMoment(
        id=uuid.uuid4(),
        workspace_id=ws,
        source_id=source.id,
        source_version_hash=source.version_hash,
        lesson_summary="Demonstrate the current change",
        excerpt_private="Sample",
        code_refs=[{"repo": "example/repo", "sha": "a" * 40, "path": "app.py"}],
        claim_type="demonstrated",
        status="active",
        sensitivity_flags=[],
    )
    async with editorial_sessionmaker() as db:
        db.add_all([source, moment])
        await db.commit()
    first = await selector.select_candidates(
        editorial_sessionmaker,
        ws,
        "2026-12-07",
        max_candidates=2,
        source_ids=[source.id],
    )
    async with editorial_sessionmaker() as db:
        specs, _, problem = await selector._stored_shard_specs(db, ws, first.selection_run_id)
        assert len(specs) == 1 and problem is None
        current = await db.get(EvidenceSource, source.id)
        current.payload_private = make_source(
            ws, text="api_key = synthetic_test_value"
        ).payload_private
        await db.commit()
        specs, _, problem = await selector._stored_shard_specs(db, ws, first.selection_run_id)
        assert specs == [] and "restricted" in problem


@pytest.mark.asyncio
@pytest.mark.parametrize("retirement", ["fetch_excluded", "marked_excluded", "moment_stale"])
async def test_retired_github_snapshot_cannot_reenter_talk_or_replay(editorial_session, retirement):
    ws = uuid.uuid4()
    source = make_source(ws)
    moment = EvidenceMoment(
        id=uuid.uuid4(),
        workspace_id=ws,
        source_id=source.id,
        source_version_hash=source.version_hash,
        lesson_summary="Previous lesson",
        excerpt_private="Old saved excerpt",
        claim_type="demonstrated",
        code_refs=[],
        status="active",
        sensitivity_flags=[],
    )
    if retirement == "fetch_excluded":
        source.fetch_status = "excluded"
    elif retirement == "marked_excluded":
        source.meta = {"exclude_reason": "owner review"}
    else:
        moment.status = "stale"
    editorial_session.add_all([source, moment])
    await editorial_session.commit()
    permissions = await moments.moment_read_permissions(editorial_session, ws, {str(moment.id)})
    assert not permissions.get(str(moment.id), False)
    choice = SimpleNamespace(
        title="Owner's saved choice",
        lesson="Earlier research",
        public_angle="",
        moment_ids=[str(moment.id)],
        citations_private=[],
    )
    assert await voice_agent.gather_evidence(editorial_session, ws, choice) == []
    assert choice.title == "Owner's saved choice"
