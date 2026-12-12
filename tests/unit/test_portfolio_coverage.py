"""Owner inventory review reaches quiet, private and empty repositories and resumes safely."""
from datetime import UTC, datetime, timedelta
import json
import uuid

import httpx
import pytest
from sqlalchemy import select

from tce.evidence import github_privacy, portfolio
from tce.evidence.github import GitHubClient
from tce.evidence.moments import _jobs_for_source, validate_commit_moment
from tce.models.editorial import EvidenceCollectionRun, EvidenceMoment, EvidenceSource
from tce.settings import settings


@pytest.fixture(autouse=True)
def privacy_file(tmp_path, monkeypatch):
    path = tmp_path / "github-privacy.json"
    path.write_text(json.dumps({"repositories":{"99999999":{"withhold_commits":[]}}}), encoding="utf-8")
    monkeypatch.setattr(github_privacy, "POLICY_FILE", path)
    monkeypatch.setattr(settings, "github_metadata_only_repo_ids", None)
    return path


def inventory(repo_id, name, private=True, archived=False):
    return {"id": repo_id, "full_name": "owner/" + name, "owner": {"login": "Owner"},
            "private": private, "archived": archived, "pushed_at": "2026-02-11T09:30:00Z",
            "default_branch": "main"}


@pytest.mark.asyncio
async def test_baseline_resumes_bounded_work_and_discovers_new_repos(editorial_sessionmaker, monkeypatch):
    from base64 import b64encode
    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    monkeypatch.setattr(settings, "github_metadata_only_repo_ids", "99999999")
    now = datetime(2026, 12, 7, tzinfo=UTC)
    repos = [inventory(1, "quiet", archived=True), inventory(2, "empty"), inventory(3, "retry")]
    requested = []
    sha = "8" * 40

    def serve(req):
        path = req.url.path
        requested.append(path)
        if path == "/user":
            return httpx.Response(200, json={"login": "owner", "public_repos": 0,
                                           "owned_private_repos": len(repos)})
        if path == "/user/repos":
            return httpx.Response(200, json=repos)
        if path.endswith("/commits"):
            if "/empty/" in path:
                return httpx.Response(409, json={"message": "Git Repository is empty."})
            if "/retry/" in path:
                return httpx.Response(404, json={"message": "Not Found"})
            return httpx.Response(200, json=[{"sha": sha}])
        if path.endswith(sha):
            return httpx.Response(200, json={"sha": sha, "commit": {"message": "Changes the flow",
                "committer":{"date":"2026-02-11T09:30:00Z"}}, "files":[
                {"filename":"app.py","status":"modified","patch":"@@\n+show_result()"}]})
        assert path.endswith("/readme") and req.url.params["ref"] == sha
        return httpx.Response(200, json={"path":"README.md","encoding":"base64",
            "content": b64encode(b"Shows the owner a report.").decode()})

    snapshots = []
    def save(state):
        snapshots.append(state["repositories"]["1"]["status"])

    async def fake_extract(sm, workspace, **kwargs):
        assert workspace == ws and len(kwargs["source_ids"]) == 1
        async with sm() as db:
            src = await db.get(EvidenceSource, kwargs["source_ids"][0])
            db.add(EvidenceMoment(workspace_id=ws, source_id=src.id, source_version_hash=src.version_hash,
                   excerpt_private="Shows a report", lesson_summary="Show the report", claim_type="demonstrated",
                   status="active", sensitivity_flags=[]))
            run = EvidenceCollectionRun(workspace_id=ws, source_kind="moment_extraction",
                window_start=now.replace(tzinfo=None), window_end=now.replace(tzinfo=None),
                status="complete", complete=True, counts={"moments_stored":1}, items=[], errors=[])
            db.add(run)
            await db.commit()
            return run.id

    state = {}
    async with GitHubClient("test", transport=httpx.MockTransport(serve)) as gh:
        await portfolio.tick(editorial_sessionmaker, gh, ws, "owner", state, save, limit=1,
                             now=now, extract=fake_extract)
        assert set(state["repositories"]) == {"1","2","3"}
        assert state["repositories"]["1"]["status"] == "ready"
        cold = state["repositories"]["1"]
        assert cold["archived"] and cold["private"] and cold["head_sha"] == sha
        async with editorial_sessionmaker() as db:
            src = (await db.execute(select(EvidenceSource))).scalar_one()
            user_prompt = _jobs_for_source(src)[0][0]
            assert "README.md" in user_prompt and "Shows the owner a report." in user_prompt
            assert "app.py" in user_prompt and "show_result" in user_prompt
            raw = {"code_refs":[{"sha":sha,"path":"README.md"}],"claim_type":"demonstrated",
                   "lesson_summary":"Shows a report", "excerpt_private":"Shows the owner a report"}
            assert validate_commit_moment(raw, src.payload_private)[0]["code_refs"][0]["url_at_sha"].endswith(sha+"/README.md")
        await portfolio.tick(editorial_sessionmaker, gh, ws, "owner", state, save, limit=2,
                             now=now, extract=fake_extract)
        assert state["repositories"]["2"]["status"] == "empty"
        assert state["repositories"]["3"]["status"] == "retry"
        repos.append(inventory(4, "added"))
        await portfolio.tick(editorial_sessionmaker, gh, ws, "owner", state, save, limit=2,
                             now=now+timedelta(minutes=1), extract=fake_extract)
        assert state["repositories"]["4"]["status"] == "ready"
        assert requested.count("/repos/owner/quiet/commits") == 1
        assert requested.count("/repos/owner/retry/commits") == 1
        assert "extracting" in snapshots


@pytest.mark.asyncio
async def test_fine_grained_token_verifies_both_counts_before_retiring_any_repo():
    repos = [inventory(91, "first"), inventory(92, "other")]
    allow = True
    def serve(req):
        if req.url.path == "/user":
            return httpx.Response(200, json={"login":"owner","public_repos":0})
        if req.url.path == "/user/repos":
            return httpx.Response(200, json=repos)
        assert req.url.path == "/graphql" and req.method == "POST"
        return httpx.Response(200, json={"data":{"viewer":{"login":"owner",
            "repos":{"totalCount":2 if allow else 4},"priv":{"totalCount":2}}}})

    async with GitHubClient("test", transport=httpx.MockTransport(serve)) as gh:
        assert len(await portfolio.owned_inventory(gh, "owner")) == 2
        allow = False
        with pytest.raises(ValueError, match="differs"):
            await portfolio.owned_inventory(gh, "owner")


def test_changed_head_is_due_after_one_day_and_pending_extraction_retries_earlier():
    now = datetime(2026, 12, 7, tzinfo=UTC)
    last = now - timedelta(days=1)
    state = {"repositories":{
        "1": {"status":"ready","last_attempt":last.isoformat(),"sampled_push":"one","pushed_at":"two",
              "full_name":"owner/p","default_branch":"main","sampled_name":"owner/p","sampled_branch":"main"},
        "2": {"status":"extracting","last_attempt":now.isoformat(),
              "retry_at":(now+timedelta(minutes=5)).isoformat()},
    }}
    assert [key for key, _ in portfolio.due_rows(state,now,3)] == ["1"]
    assert [key for key, _ in portfolio.due_rows(state,now+timedelta(minutes=6),3)] == ["1","2"]


@pytest.mark.asyncio
@pytest.mark.parametrize("policy", [None, "", "mistyped-policy", "71123", "one-sha"])
async def test_protected_repo_persists_only_metadata_and_never_queues_a_job(
        editorial_sessionmaker, monkeypatch, policy, privacy_file):
    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "owner_workspace_ids", str(ws))
    if policy in (None, ""):
        privacy_file.unlink()
    elif policy == "one-sha":
        privacy_file.write_text(json.dumps({"repositories":{"71123":{"withhold_commits":["e" * 40]}}}), encoding="utf-8")
    elif policy == "mistyped-policy":
        privacy_file.write_text("{}", encoding="utf-8")
    else:
        monkeypatch.setattr(settings, "github_metadata_only_repo_ids", policy)
    repo = inventory(71123, "protected")
    sha = "e" * 40
    timestamp = "2026-01-01T00:00:00Z"
    paths = []

    def serve(req):
        path = req.url.path
        paths.append(path)
        if path == "/user":
            return httpx.Response(200, json={"login": "owner", "public_repos": 0, "owned_private_repos": 1})
        if path == "/user/repos":
            return httpx.Response(200, json=[repo])
        if path.endswith("/commits"):
            return httpx.Response(200, json=[{"sha": sha, "commit": {
                "message": "withheld private message", "committer": {"date": timestamp},
            }}])
        assert path == "/graphql" and req.method == "POST"
        assert b"changedFilesIfAvailable" in req.content and b"files{" not in req.content
        return httpx.Response(200, json={"data": {"repository": {"object": {
            "oid": sha, "additions": 12, "deletions": 1, "changedFilesIfAvailable": 3,
            "unexpected": "withheld private message",
        }}}})

    state = {}
    async def no_extraction(*args, **kwargs):
        pytest.fail("metadata-only must not create an LLM job")
    async with GitHubClient("test", transport=httpx.MockTransport(serve)) as gh:
        await portfolio.tick(editorial_sessionmaker, gh, ws, "owner", state, lambda state: None,
                             extract=no_extraction)
    assert set(paths) == {"/user", "/user/repos", "/repos/owner/protected/commits", "/graphql"}
    row = state["repositories"]["71123"]
    assert row["status"] == "metadata_only" and row["job_ids"] == []
    async with editorial_sessionmaker() as db:
        source = await db.get(EvidenceSource, uuid.UUID(row["source_id"]))
        assert source.fetch_status == "excluded"
        assert set(source.payload_private) == {"repo", "head_sha", "committed_at", "metadata_only", "statistics"}
        assert source.payload_private["statistics"] == {"additions":12, "deletions":1, "changedFilesIfAvailable":3}
        assert "withheld private message" not in str(source.payload_private)


@pytest.mark.asyncio
@pytest.mark.parametrize("sensitive_element", ["previous_path", "patch", "readme"])
async def test_generic_sensitive_material_is_withheld_before_storage(sensitive_element):
    from base64 import b64encode
    sha = "d" * 40
    marker = "synthetic_noncredential_marker"
    def serve(req):
        path = req.url.path
        if path.endswith("/commits"):
            return httpx.Response(200, json=[{"sha":sha}])
        if path.endswith(sha):
            return httpx.Response(200, json={"sha":sha, "stats":{"total":2},
                "commit":{"message":"Change feature","committer":{"date":"2026-02-11T09:30:00Z"}},
                "files":[{"filename":"app.py","status":"modified",
                    "previous_filename":"app-creds.md" if sensitive_element == "previous_path" else "",
                    "patch":"password = " + marker if sensitive_element == "patch" else "+run()"}]})
        assert path.endswith("/readme") and sensitive_element == "readme"
        return httpx.Response(200, json={"path":"README.md","encoding":"base64",
            "content":b64encode(("password = " + marker).encode()).decode()})

    async with GitHubClient("test", transport=httpx.MockTransport(serve)) as gh:
        data, _ = await portfolio.snapshot(gh, "owner/repo", "main", "93")
    assert data["fetch_status"] == "excluded" and data["payload"]["metadata_only"]
    assert marker not in str(data) and "app-creds.md" not in str(data)


@pytest.mark.asyncio
async def test_daily_collector_uses_same_privacy_policy(editorial_sessionmaker, monkeypatch):
    from unittest.mock import AsyncMock
    from tce.evidence.collect import collect_github
    from tce.evidence.github import RepoCommits

    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "github_metadata_only_repo_ids", "44")
    clock = datetime(2026, 1, 1, tzinfo=UTC)
    sha = "2" * 40
    stub = AsyncMock()
    stub.inventory.return_value = ([inventory(44, "protected"), inventory(45, "mixed")], [])
    commit = {"sha":sha, "commit":{"committer":{"date":clock.isoformat()}, "message":"Updated workflow"}}
    stub.list_commits.return_value = RepoCommits("ok", [commit])
    stub.get_commit.return_value = {**commit, "files":[{"filename":"synthetic-creds.md"}]}
    run_id = await collect_github(editorial_sessionmaker, ws, clock, clock+timedelta(days=1), client=stub)
    stub.list_commits.assert_awaited_once_with("owner/mixed", clock, clock+timedelta(days=1))
    stub.get_commit.assert_awaited_once_with("owner/mixed", sha)
    async with editorial_sessionmaker() as db:
        run = await db.get(EvidenceCollectionRun, run_id)
        assert run.counts["commits_in_window"] == 1 and run.counts["sensitive_commits_withheld"] == 1
        assert "synthetic-creds.md" not in str(run.items)
        assert not (await db.execute(select(EvidenceSource))).scalars().all()

def test_exact_unsafe_sha_allows_clean_future_changes_and_preserves_env_guard(privacy_file, monkeypatch):
    sha = "a" * 40
    privacy_file.write_text(json.dumps({"repositories":{"91":{"withhold_commits":[sha]}}}), encoding="utf-8")
    monkeypatch.setattr(settings, "github_metadata_only_repo_ids", "91,92")
    policy = github_privacy.repo_policy()
    assert github_privacy.protection(inventory(91,"guarded"), policy) == (False, [sha])
    assert github_privacy.protection(inventory(92,"fully-withheld"), policy) == (True, [])
    assert github_privacy.protection(inventory(93,"normal"), policy) == (False, [])

@pytest.mark.asyncio
async def test_daily_collector_quarantines_only_the_named_commit(editorial_sessionmaker, privacy_file):
    from unittest.mock import AsyncMock
    from tce.evidence.collect import collect_github
    from tce.evidence.github import RepoCommits

    ws = uuid.uuid4()
    earlier, later = "3" * 40, "9" * 40
    privacy_file.write_text(json.dumps({"repositories":{"81":{"withhold_commits":[earlier]}}}), encoding="utf-8")
    clock = datetime(2026, 1, 1, tzinfo=UTC)
    def entry(sha):
        return {"sha":sha, "commit":{"committer":{"date":clock.isoformat()}, "message":"Added an export"}}

    stub = AsyncMock()
    stub.inventory.return_value = ([inventory(81, "mixed")], [])
    stub.list_commits.return_value = RepoCommits("ok", [entry(earlier), entry(later)])
    stub.get_commit.return_value = {**entry(later), "files":[{"filename":"ui.py", "patch":"+export_report()"}]}
    run_id = await collect_github(editorial_sessionmaker, ws, clock, clock+timedelta(days=1), client=stub)
    stub.get_commit.assert_awaited_once_with("owner/mixed", later)
    async with editorial_sessionmaker() as db:
        run = await db.get(EvidenceCollectionRun, run_id)
        assert run.counts["sensitive_commits_withheld"] == 1
        source = (await db.execute(select(EvidenceSource))).scalar_one()
        assert source.meta["commit_shas"] == [later]


@pytest.mark.asyncio
@pytest.mark.parametrize("valid_blob", [True, False])
async def test_exact_sha_allows_only_independently_pinned_files(privacy_file, valid_blob):
    import base64
    import hashlib
    from tce.evidence.moments import render_commit_group

    sha = "a" * 40
    bodies = {"README.md":b"Documents a private tool", "src/App.jsx":b"function App() { return view(); }"}
    def blob_id(raw):
        return hashlib.sha1(b"blob " + str(len(raw)).encode() + bytes(1) + raw, usedforsecurity=False).hexdigest()
    pins = {path:blob_id(data) for path, data in bodies.items()}
    config = {"withhold_commits":[sha], "reviewed_readmes":{sha:pins["README.md"]},
              "reviewed_files":{sha:{"src/App.jsx":pins["src/App.jsx"]}}}
    privacy_file.write_text(json.dumps({"repositories":{"31":config}}), encoding="utf-8")
    policy = github_privacy.repo_policy()
    assert policy and len(policy["31"]["files"][sha]) == 2
    seen = []
    def serve(req):
        path = req.url.path
        seen.append(path)
        if path.endswith("/commits"):
            return httpx.Response(200, json=[{"sha":sha, "commit":{"message":"private raw message",
                "committer":{"date":"2026-01-01T00:00:00Z"}}}])
        if path == "/graphql":
            return httpx.Response(200, json={"data":{"repository":{"object":{"oid":sha, "additions":1}}}})
        assert "/contents/" in path and req.url.params["ref"] == sha
        path = path.split("/contents/")[1]
        raw = bodies[path] if valid_blob else b"Different file"
        return httpx.Response(200, json={"encoding":"base64", "path":path, "sha":pins[path],
            "content":base64.b64encode(raw).decode()})

    async with GitHubClient("test", transport=httpx.MockTransport(serve)) as gh:
        data, _ = await portfolio.snapshot(gh, "owner/protected", "main", "31",
            withheld=[sha], approved_files=policy["31"]["files"])
    assert len(seen) == 4 and "private raw message" not in str(data)
    if valid_blob:
        assert data["fetch_status"] == "ok"
        payload = data["payload"]
        assert payload["portfolio"]["diff_withheld"]
        assert "function App" in render_commit_group(payload)
        assert "Documents a private tool" in render_commit_group(payload)
        assert not payload["commits"][0]["files"]
        raw = {"claim_type":"demonstrated", "lesson_summary":"Routes to a view", "excerpt_private":"return view",
               "code_refs":[{"sha":sha,"path":"src/App.jsx"}]}
        assert validate_commit_moment(raw, payload)[0]["code_refs"][0]["path"] == "src/App.jsx"
    else:
        assert data["fetch_status"] == "excluded" and data["payload"]["metadata_only"]
