"""A documentation-only change can still pin implementation that an editor can cite."""
import base64
import hashlib
from datetime import UTC, datetime, timedelta

import httpx
import pytest

from tce.evidence import portfolio
from tce.evidence.github import GitHubClient
from tce.evidence.moments import render_commit_group, validate_commit_moment

HEAD = "a" * 40
TREE = "b" * 40


def blob_sha(content):
    obj = b"blob " + str(len(content)).encode() + b"\x00" + content
    return hashlib.sha1(obj, usedforsecurity=False).hexdigest()


def mock_repository(files, *, truncated=False, corrupt=False, head_patch=None):
    requests = []
    entries = [{"path": path, "sha": blob_sha(raw), "size": len(raw), "type": "blob",
                "mode": "100644"} for path, raw in files.items()]

    def serve(req):
        path = req.url.path
        requests.append(path)
        if path.endswith("/commits"):
            return httpx.Response(200, json=[{"sha": HEAD}])
        if path.endswith("/commits/" + HEAD):
            return httpx.Response(200, json={"sha": HEAD, "commit": {
                "tree": {"sha": TREE}, "message": "Update the guide",
                "committer": {"date": "2026-12-07T07:00:00Z"}},
                "files": [head_patch or {"filename": "README.md", "patch": "@@\n+New guide"}]})
        if path.endswith("/readme"):
            return httpx.Response(404)
        if path.endswith("/git/trees/" + TREE):
            assert req.url.params["recursive"] == "1"
            return httpx.Response(200, json={"sha": TREE, "truncated": truncated, "tree": entries})
        assert "/git/blobs/" in path
        sha = path.rsplit("/", 1)[1]
        raw = next(raw for raw in files.values() if blob_sha(raw) == sha)
        encoded = base64.b64encode(b"bad data" if corrupt else raw).decode()
        return httpx.Response(200, json={"sha": sha, "size": len(raw), "encoding": "base64", "content": encoded})

    return GitHubClient("test", transport=httpx.MockTransport(serve)), requests


@pytest.mark.asyncio
async def test_doc_only_head_sends_pinned_implementation_to_extractor_and_validates_citation():
    raw = b"def greeting(name):\n    return 'Hello ' + name\n"
    gh, calls = mock_repository({"assets/vendor.js": b"vendor()", "src/service.py": raw})
    async with gh:
        data, _ = await portfolio.snapshot(gh, "owner/repo", "main", "1")
    source = data["payload"]
    prompt = render_commit_group(source)
    assert "def greeting(name):" in prompt
    assert data["meta"]["implementation_state"] == "pinned_file"
    assert "/repos/owner/repo/git/blobs/" + blob_sha(raw) in calls
    reference = {"code_refs": [{"sha": HEAD, "path": "src/service.py"}], "claim_type": "demonstrated",
                 "lesson_summary": "Greets the caller by name", "excerpt_private": "return 'Hello ' + name"}
    moment, error = validate_commit_moment(reference, source)
    assert not error and moment["code_refs"][0]["url_at_sha"].endswith(HEAD + "/src/service.py")
    assert source["commits"][0]["files"][0]["path"] == "README.md"
    assert "present at HEAD" in prompt


@pytest.mark.asyncio
@pytest.mark.parametrize(("files", "remote_partial", "expected"), [
    ({"README.md": b"Only a guide.", "config/vite.config.ts": b"export default {}"}, False, "no_eligible_source"),
    ({"README.md": b"A guide."}, True, "incomplete_tree"),
    ({"src/service.py": b"# Only documentation.\n"}, False, "no_safe_excerpt"),
])
async def test_no_proof_is_never_promoted_to_implementation(files, remote_partial, expected):
    gh, _ = mock_repository(files, truncated=remote_partial)
    async with gh:
        data, _ = await portfolio.snapshot(gh, "owner/repo", "main", "1")
    assert data["meta"]["implementation_state"] == expected
    assert not data["payload"]["portfolio"].get("implementation_files")


@pytest.mark.asyncio
async def test_local_window_can_reach_code_beyond_the_first_metadata_sample(monkeypatch):
    monkeypatch.setattr(portfolio, "TREE_SCAN_LIMIT", 1)
    files = {"README.md": b"Guide", "src/next.py": b"def deliver():\n    return send()\n"}
    gh, _ = mock_repository(files)
    async with gh:
        first, _ = await portfolio.snapshot(gh, "owner/repo", "main", "1")
        assert first["meta"]["implementation_state"] == "incomplete_tree"
        next_offset = first["meta"]["implementation_next_offset"]
        second, _ = await portfolio.snapshot(gh, "owner/repo", "main", "1", previous_head=HEAD,
                                               tree_offset=next_offset)
    assert second["meta"]["implementation_state"] == "pinned_file"


@pytest.mark.asyncio
async def test_unsafe_paths_and_content_never_reach_the_prompt_and_corrupt_blobs_are_rejected():
    secret_path_raw = b"def reveal(): return 1234"
    # This mocked secret is after the eventual extractable window; the entire blob must be screened.
    content = b"print('on')\n" * 1500 + b"\npassword = 'DO_NOT_STORE_THIS'\n"
    files = {"src/private-key.py": secret_path_raw, "src/auth/tokens.ts": secret_path_raw,
             "src/customers.py": secret_path_raw, "src/worker.py": content}
    gh, calls = mock_repository(files)
    async with gh:
        data, _ = await portfolio.snapshot(gh, "owner/repo", "main", "1")
    assert not any(blob_sha(secret_path_raw) in p for p in calls)
    assert "DO_NOT_STORE_THIS" not in str(data) and "private-key" not in str(data)
    assert data["meta"]["implementation_state"] == "no_safe_excerpt"
    gh, _ = mock_repository({"src/other.py": b"def real(): return result()"}, corrupt=True)
    async with gh:
        corrupt, _ = await portfolio.snapshot(gh, "owner/repo", "main", "1")
    assert not corrupt["payload"]["portfolio"].get("implementation_files")


def test_upgrade_schedules_ordinary_terminal_rows_once_and_preserves_private_exceptions():
    now = datetime(2026, 12, 7, tzinfo=UTC)
    row = {"status": "ready", "last_attempt": now.isoformat(), "full_name": "owner/repo",
           "default_branch": "main", "sampled_branch": "main", "sampled_name": "owner/repo",
           "pushed_at": "today", "sampled_push": "today", "head_sha": HEAD}
    state = {"repositories": {"1": dict(row), "2": dict(row, status="metadata_only"),
                              "3": dict(row, withhold_commits=[HEAD]), "4": dict(row, status="empty")}}
    assert [k for k, _ in portfolio.due_rows(state, now, 3)] == ["1"]
    state["repositories"]["1"]["implementation_version"] = portfolio.IMPLEMENTATION_VERSION
    assert portfolio.due_rows(state, now + timedelta(hours=2), 3) == []

@pytest.mark.asyncio
async def test_scheduler_upgrades_legacy_snapshot_once_and_uses_the_real_extractor_prompt(
    editorial_sessionmaker, monkeypatch,
):
    import uuid

    from tce.evidence.collect import GITHUB_KIND
    from tce.evidence.moments import _jobs_for_source
    from tce.models.editorial import EvidenceCollectionRun, EvidenceSource
    from tce.settings import settings

    owner = uuid.uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(owner))
    repo = {"id": 1, "full_name": "owner/repo", "private": False, "archived": False,
            "default_branch": "main", "pushed_at": "today"}

    async def inventory(client, login):
        return [repo]
    monkeypatch.setattr(portfolio, "owned_inventory", inventory)
    now = datetime(2026, 12, 7, tzinfo=UTC)
    row = {**repo, "status": "reviewed_no_moments", "last_attempt": now.isoformat(),
           "head_sha": HEAD, "sampled_name": repo["full_name"], "sampled_branch": "main",
           "sampled_push": "today", "approved_files": {}, "metadata_only_policy": False,
           "withhold_commits": [], "version_hash": "old"}
    state = {"workspace_id": str(owner), "owner": "owner", "repositories": {"1": row}}
    jobs = []

    async def capture(sm, workspace, **kwargs):
        async with sm() as db:
            source = await db.get(EvidenceSource, kwargs["source_ids"][0])
            assert source.source_kind == GITHUB_KIND
            jobs.append(_jobs_for_source(source)[0][0])
            run = EvidenceCollectionRun(workspace_id=workspace, source_kind="moment_extraction",
                window_start=now.replace(tzinfo=None), window_end=now.replace(tzinfo=None),
                status="complete", complete=True, counts={}, items=[], errors=[])
            db.add(run)
            await db.commit()
            return run.id

    client, requests = mock_repository({"src/handler.py": b"def handle(): return deliver()"})
    async with client:
        for when in [now, now + timedelta(hours=1), now + timedelta(days=7)]:
            await portfolio.tick(editorial_sessionmaker, client, owner, "owner", state, lambda s: None,
                                 limit=1, now=when, extract=capture)
    assert row["implementation_version"] == portfolio.IMPLEMENTATION_VERSION
    assert row["implementation_state"] == "pinned_file"
    assert requests.count("/repos/owner/repo/commits") == 2
    assert len(jobs) == 1 and "def handle(): return deliver()" in jobs[0]


@pytest.mark.asyncio
async def test_comment_only_change_does_not_claim_unchanged_context_as_new_implementation():
    patch = {"filename": "src/greet.py", "patch": "@@\n def greet():\n+    # updated comment"}
    gh, _ = mock_repository({"src/greet.py": b"def greet(): return 'Hi'"}, head_patch=patch)
    async with gh:
        data, _ = await portfolio.snapshot(gh, "owner/repo", "main", "1")
    assert data["meta"]["implementation_state"] == "pinned_file"
    assert "present at HEAD" in render_commit_group(data["payload"])


def test_new_privacy_hold_immediately_retires_a_visible_implementation_receipt(monkeypatch):
    repo = {"id": 91, "full_name": "owner/test", "private": True, "archived": False,
            "default_branch": "main", "pushed_at": "today"}
    row = {**repo, "status": "ready", "metadata_only_policy": False, "withhold_commits": [],
           "approved_files": {}, "head_sha": HEAD, "implementation_state": "pinned_file",
           "implementation_version": portfolio.IMPLEMENTATION_VERSION, "implementation_next_offset": 5}
    state = {"repositories": {"91": row}}
    monkeypatch.setattr(portfolio.github_privacy, "repo_policy",
                        lambda: {"91": {"withhold": [], "files": {}}})
    portfolio.reconcile(state, [repo], datetime.now(UTC))
    assert row["status"] == "new" and row["head_sha"] == HEAD
    assert portfolio.summary(state)["implementation_samples"] == {}
    assert row.get("implementation_next_offset") is None
