"""Bounded owner-repository proof intake, independent of rolling seven-day change collection."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
from collections import Counter
from datetime import UTC, datetime, timedelta
from typing import Any
import uuid

from sqlalchemy import func, select

from tce.editorial.news_rules import owner_policy
from tce.evidence import github, github_privacy
from tce.evidence.collect import GITHUB_KIND, RunLedger, mark_moments_stale, upsert_source
from tce.evidence.common import EvidenceHTTPError, stable_hash
from tce.evidence.moments import extract_moments
from tce.models.editorial import EvidenceCollectionRun, EvidenceMoment, EvidenceSource

COVERAGE_KIND = "github_portfolio"
FILE_LIMIT = 12
README_LIMIT = 8000
TERMINAL = {"ready", "reviewed_no_moments", "empty", "metadata_only"}


IMPLEMENTATION_VERSION = 1
TREE_SCAN_LIMIT = 2048
BLOB_ATTEMPT_LIMIT = 3
BLOB_BYTE_LIMIT = 160_000
_CODE_SUFFIXES = set(
    "py js jsx mjs cjs ts tsx mts cts php rb rs go kt java c cc cpp h hpp cs swift vue "
    "svelte sh bash ps1 sql css scss html gs lua dart liquid astro ex exs scala clj".split()
)
_SKIP_DIRS = set(
    "node_modules vendor vendors dist build out target assets cache coverage generated "
    "tests test spec specs fixtures snapshots __tests__ __pycache__ docs doc examples "
    "example config configs migrations archive archived archives backup backups third_party third-party external dependencies".split()
)
_SKIP_FILE = re.compile(r"(?:^|[._-])(?:config|lock|test|spec|fixture|generated|min|bundle|rc)(?:[._-]|$)|\.d\.[cm]?ts$", re.I)
# Avoid soliciting complete identity/session or customer-data modules as incidental tree samples.
_PRIVATE_SAMPLE_PATH = re.compile(
    r"(?:^|[/._-])(?:auth|oauth|sessions?|tokens?|creds|contacts?|customers?|private[-_]?data)(?=[/._-]|$)", re.I,
)
_BLOCK_COMMENTS = re.compile(r"/\*.*?(?:\*/|$)|<!--.*?(?:-->|$)|(?P<quote>\"{3}|'{3}).*?(?P=quote)", re.S)
_CODE_LINE = re.compile(
    r"\b(?:def|class|function|func|fn|return|yield|raise|foreach|switch|match|select|insert|update|"
    r"if|for|while|throw|try|new|echo|printf)\b|\w+\s*\(|=>|<[\w-]+[ >]|[\w.#-]+\s*\{", re.I,
)


def implementation_path(path: str) -> bool:
    parts = path.lower().split("/")
    return bool(path and len(path) <= 512 and all(
        part and not part.startswith(".") and part not in _SKIP_DIRS for part in parts
    ) and not any(ord(c) < 32 or c in "\\?#" for c in path)
        and "." in parts[-1] and parts[-1].rsplit(".", 1)[-1] in _CODE_SUFFIXES
        and not _SKIP_FILE.search(parts[-1]) and not _PRIVATE_SAMPLE_PATH.search(path)
        and not github_privacy.sensitive_detail({"files": [{"filename": path}]}))


def implementation_excerpt(text: str) -> str:
    # Preserve line offsets while skipping comments, docstrings and declarations without behavior.
    plain = _BLOCK_COMMENTS.sub(lambda m: re.sub(r"[^\n]", " ", m.group()), text)
    offset = 0
    for line in plain.splitlines(keepends=True):
        stripped = line.strip()
        if (stripped and not stripped.startswith(("#", "//", "/*", "*", "--", "import ", "from "))
                and _CODE_LINE.search(stripped[:2048])):
            return text[offset:offset + README_LIMIT]
        offset += len(line)
    return ""


def has_implementation_patch(commit: dict) -> bool:
    for item in commit["files"]:
        if not implementation_path(item["path"]) or item.get("status") == "removed":
            continue
        lines = (item.get("patch_excerpt") or "").splitlines()
        current = "\n".join(line[1:] for line in lines if line.startswith("+") and not line.startswith("+++"))
        if implementation_excerpt(current):
            return True
    return False


async def sample_implementation(client, name, head, tree_sha, start):
    """Inspect a bounded window of a pinned Git tree. Never store unselected tree paths."""
    if not re.fullmatch(r"[0-9a-f]{40}", tree_sha or ""):
        return "incomplete_tree", None, None
    tree = await client._get(f"/repos/{name}/git/trees/{tree_sha}", {"recursive": "1"})
    if tree.status_code != 200:
        raise EvidenceHTTPError(tree.status_code, "pinned implementation tree unavailable")
    inventory = tree.json()
    if inventory.get("sha") != tree_sha or not isinstance(inventory.get("tree"), list):
        raise ValueError("pinned implementation tree mismatch")
    entries = inventory["tree"]
    if not 0 <= start < len(entries):
        start = 0
    stop = min(len(entries), start + TREE_SCAN_LIMIT)
    attempted = 0
    eligible_path = False
    for index in range(start, stop):
        entry = entries[index]
        path = entry.get("path") or ""
        if (entry.get("type") != "blob" or entry.get("mode") not in ("100644", "100755")
                or not implementation_path(path)):
            continue
        eligible_path = True
        oid, size = entry.get("sha") or "", entry.get("size")
        if not re.fullmatch(r"[0-9a-f]{40}", oid) or type(size) is not int or not 0 < size <= BLOB_BYTE_LIMIT:
            continue
        if attempted == BLOB_ATTEMPT_LIMIT:
            return "incomplete_tree", None, index
        attempted += 1
        result = await client._get(f"/repos/{name}/git/blobs/{oid}")
        if result.status_code != 200:
            raise EvidenceHTTPError(result.status_code, "pinned implementation blob unavailable")
        body = result.json()
        encoded = body.get("content") or ""
        if (body.get("encoding") != "base64" or body.get("sha") != oid or body.get("size") != size
                or not isinstance(encoded, str) or len(encoded) > 2 * BLOB_BYTE_LIMIT + 16):
            continue
        try:
            raw = base64.b64decode("".join(encoded.split()), validate=True)
            text = raw.decode("utf-8")
        except (ValueError, UnicodeError):
            continue
        if len(raw) != size or hashlib.sha1(b"blob " + str(size).encode() + b"\0" + raw,
                                            usedforsecurity=False).hexdigest() != oid:
            continue
        if "\0" in text or github_privacy.sensitive_text(text):
            continue
        excerpt = implementation_excerpt(text)
        if excerpt:
            proof = {"path": path, "blob_sha": oid, "text": excerpt, "truncated": excerpt != text,
                     "blob_url_at_sha": github.blob_url_at_sha(name, head, path)}
            return "pinned_file", proof, None
    if stop < len(entries):
        return "incomplete_tree", None, stop
    if inventory.get("truncated") is not False:
        return "incomplete_tree", None, None
    return ("no_safe_excerpt" if eligible_path or start else "no_eligible_source"), None, None


async def owned_inventory(client, owner: str) -> list[dict]:
    """Require the authenticated owner's private inventory before retiring missing rows."""
    user = await client._get("/user")
    if user.status_code != 200:
        raise EvidenceHTTPError(user.status_code, "owner identity unavailable")
    identity = user.json()
    if identity.get("login", "").casefold() != owner.casefold():
        raise ValueError("The authenticated GitHub account is not the configured owner")
    repos, _, bad = await client._paginate(
        "/user/repos", {"affiliation": "owner", "visibility": "all", "per_page": 100}
    )
    if bad is not None:
        raise EvidenceHTTPError(bad.status_code, "owned repo inventory incomplete")
    owned = {r["id"]: r for r in repos if r["owner"]["login"].casefold() == owner.casefold()}
    private_total = identity.get("owned_private_repos")
    public_total = identity.get("public_repos")
    if private_total is None:
        # Fine-grained owner tokens can list the private repositories while omitting
        # owned_private_repos from GET /user. Verify the owner count separately.
        query = ("{viewer{login repos:repositories(first:1,ownerAffiliations:[OWNER]){totalCount} "
                 "priv:repositories(first:1,ownerAffiliations:[OWNER],privacy:PRIVATE){totalCount}}}")
        response = await client._client.post("/graphql", json={"query": query})
        if response.status_code != 200 or response.json().get("errors"):
            raise EvidenceHTTPError(response.status_code, "owned repository count unavailable")
        viewer = response.json()["data"]["viewer"]
        if viewer["login"].casefold() != owner.casefold() or len(owned) != viewer["repos"]["totalCount"]:
            raise ValueError("Owned repository inventory differs from GitHub's count")
        private_total = viewer["priv"]["totalCount"]
    private_count = sum(r["private"] for r in owned.values())
    if private_count != private_total or len(owned) - private_count != public_total:
        raise ValueError("Visible private/public repositories differ from GitHub's owner totals")
    return list(owned.values())


def reconcile(state: dict, inventory: list[dict], now: datetime) -> None:
    state["inventoried_at"] = now.isoformat()
    rows = state.setdefault("repositories", {})
    seen = set()
    privacy_policy = github_privacy.repo_policy()
    for repo in inventory:
        key = str(repo["id"])
        seen.add(key)
        row = rows.setdefault(key, {"status": "new"})
        protection, withheld = github_privacy.protection(repo, privacy_policy)
        approved = (privacy_policy or {}).get(key, {}).get("files", {})
        if (row.get("approved_files") != approved or row.get("metadata_only_policy") != protection
                or row.get("withhold_commits") != withheld
                or row["status"] == "removed"):
            row.update(status="new", attempts=0, implementation_state=None, implementation_version=None,
                       implementation_offset=0, implementation_next_offset=None)
        row.update(metadata_only_policy=protection, withhold_commits=withheld, approved_files=approved, full_name=repo["full_name"], private=repo["private"], archived=repo["archived"],
                   default_branch=repo["default_branch"], pushed_at=repo.get("pushed_at"))
    for key in rows.keys() - seen:
        rows[key]["status"] = "removed"


def due_rows(state: dict, now: datetime, limit: int) -> list[tuple[str, dict]]:
    due = []
    for key, row in state["repositories"].items():
        if row["status"] == "removed":
            continue
        if (row["status"] == "new" or
                (row["status"] in {"ready", "reviewed_no_moments"} and row.get("head_sha")
                 and not row.get("metadata_only_policy") and row["head_sha"] not in row.get("withhold_commits", [])
                 and row.get("implementation_version") != IMPLEMENTATION_VERSION)):
            due.append(("", key, row))
            continue
        last = datetime.fromisoformat(row["last_attempt"])
        if row["status"] in TERMINAL:
            changed = (row.get("sampled_push") != row.get("pushed_at")
                       or row.get("sampled_name") != row["full_name"]
                       or row.get("sampled_branch") != row["default_branch"])
            incomplete = row.get("implementation_next_offset") is not None
            check = last + (timedelta(days=1) if changed or incomplete else timedelta(days=7))
        else:
            check = datetime.fromisoformat(row.get("retry_at", row["last_attempt"]))
        if check <= now:
            due.append((check.isoformat(), key, row))
    return [(key, row) for _, key, row in sorted(due, key=lambda t: (t[0], int(t[1])))[:limit]]


def metadata_source(name, repo_id, head, reason, statistics=None):
    sha = head["sha"]
    date = github.commit_date(head)
    if not date or not re.fullmatch(r"[0-9a-f]{40,64}", sha):
        raise ValueError("Invalid metadata-only commit receipt")
    payload = {"repo": name, "head_sha": sha, "committed_at": date.isoformat(),
               "metadata_only": True, "statistics": statistics or {}}
    return {"external_id": f"portfolio:{repo_id}", "version_hash": stable_hash(payload),
            "title": f"{name}: repository metadata", "occurred_at": date,
            "fetch_status": "excluded", "payload": payload,
            "url_private": f"https://github.com/{name}/commit/{sha}",
            "meta": {"scope": "repository_overview", "repo": name, "repo_id": repo_id,
                     "head_sha": sha, "readme_state": "withheld", "more_changed_files": None,
                     "exclude_reason": "metadata_only", "privacy_receipt": reason}}


async def commit_statistics(client, name: str, sha: str) -> dict:
    """GitHub returns only these numeric fields. Do not fetch file paths or messages."""
    owner, repo = name.split("/", 1)
    query = """query($owner:String!, $repo:String!, $sha:GitObjectID!) {
      repository(owner:$owner,name:$repo){object(oid:$sha){ ... on Commit {
        oid additions deletions changedFilesIfAvailable
      }}}
    }"""
    result = await client._client.post("/graphql", json={
        "query": query, "variables": {"owner": owner, "repo": repo, "sha": sha},
    })
    if result.status_code != 200:
        return {}
    response = result.json()
    if response.get("errors"):
        return {}
    commit = (((response.get("data") or {}).get("repository") or {}).get("object") or {})
    if commit.get("oid") != sha:
        return {}
    return {field: value for field, value in commit.items()
            if field in ("additions", "deletions", "changedFilesIfAvailable")
            and type(value) is int and value >= 0}


async def reviewed_file_source(client, data, approved):
    """Fetch individual reviewed blobs only. The restricted commit diff is never requested."""
    payload = data["payload"]
    sha, name = payload["head_sha"], payload["repo"]
    proofs = []
    for path, expected in approved.items():
        reply = await client._get(f"/repos/{name}/contents/{path}", {"ref": sha})
        if reply.status_code != 200:
            raise EvidenceHTTPError(reply.status_code, "pinned reviewed file unavailable")
        body = reply.json()
        if body.get("path") != path or body.get("sha") != expected or body.get("encoding") != "base64":
            continue
        raw = base64.b64decode(body["content"])
        blob = b"blob " + str(len(raw)).encode() + b"\x00" + raw
        if hashlib.sha1(blob, usedforsecurity=False).hexdigest() != expected:
            continue
        if b"\x00" in raw or github_privacy.sensitive_text(raw.decode("utf-8", "replace")):
            continue
        proofs.append({"path": path, "blob_sha": expected, "text": raw[:README_LIMIT].decode("utf-8","replace"),
                       "truncated": len(raw) > README_LIMIT, "blob_url_at_sha": github.blob_url_at_sha(name, sha, path)})
    if not proofs:
        return data
    readme = next((proof for proof in proofs if proof["path"] == "README.md"), {})
    others = [proof for proof in proofs if proof["path"] != "README.md"]
    payload.pop("metadata_only")
    payload["commits"] = [{"sha": sha, "committed_at": payload["committed_at"], "message": "", "files": []}]
    payload["portfolio"] = {"head_sha": sha, "readme": readme, "reviewed_files": others, "diff_withheld": True}
    state = "independently_verified" if readme else "withheld"
    data.update(fetch_status="ok", version_hash=stable_hash(payload), title=f"{name}: independently reviewed files")
    approved_code = any(implementation_path(f["path"]) and implementation_excerpt(f["text"]) for f in others)
    data["meta"]["implementation_state"] = "approved_pinned_file" if approved_code else "approved_documentation"
    data["meta"].update(privacy_receipt="restricted diff withheld; independently reviewed files only",
                        exclude_reason=None, readme_state=state, commit_shas=[sha], commit_count=1)
    return data


async def snapshot(client, name: str, branch: str, repo_id: str, *, metadata_only=False, withheld=(), approved_files=None, previous_head=None, tree_offset=0) -> tuple[dict | None, str]:
    """Sample a fixed HEAD, its README and, when needed and permitted, pinned implementation."""
    listed = await client._get(f"/repos/{name}/commits", {"sha": branch, "per_page": 1})
    if listed.status_code == 409 and "empty" in str(listed.json().get("message", "")).lower():
        return None, "GitHub 409: repository is empty"
    if listed.status_code != 200:
        raise EvidenceHTTPError(listed.status_code, "default branch commit list unavailable")
    if not listed.json():
        return None, "GitHub 200: default branch commit listing empty"
    head = listed.json()[0]
    sha = head["sha"]
    if metadata_only or sha in withheld:
        stats = await commit_statistics(client, name, sha)
        data = metadata_source(name, repo_id, head, "private source policy", stats)
        approved = (approved_files or {}).get(sha)
        if approved and not metadata_only:
            data = await reviewed_file_source(client, data, approved)
        return data, ""
    detail = await client._get(f"/repos/{name}/commits/{sha}", {"per_page": FILE_LIMIT})
    if detail.status_code != 200 or detail.json().get("sha") != sha:
        raise EvidenceHTTPError(detail.status_code, "HEAD commit proof unavailable")
    body = detail.json()
    if github_privacy.sensitive_detail(body):
        stats = {k: v for k, v in (body.get("stats") or {}).items()
                 if k in ("additions", "deletions", "total") and type(v) is int}
        return metadata_source(name, repo_id, body, "sensitive content withheld", stats), ""
    files = body.get("files") or []
    more_files = len(files) > FILE_LIMIT or bool(github.link_next(detail.headers.get("Link")))
    body["files"] = files[:FILE_LIMIT]
    commit = github.build_commit_record(name, body)
    commit["message"] = commit["message"][:4096]
    for changed in commit["files"]:
        changed.pop("patch_signature", None)  # only needed when comparing pairs for reversals
    if not commit["committed_at"]:
        raise ValueError("HEAD commit date unavailable")

    readme = await client._get(f"/repos/{name}/readme", {"ref": sha})
    proof: dict[str, Any] = {}
    readme_state = "missing"
    if readme.status_code == 200:
        meta = readme.json()
        if meta.get("encoding") == "base64" and meta.get("path"):
            raw = base64.b64decode(meta["content"])
            path = meta["path"]
            if (github_privacy.sensitive_text(raw.decode("utf-8", "replace"))
                    or github_privacy.sensitive_detail({"files": [{"filename": path}]})):
                return metadata_source(name, repo_id, body, "sensitive README withheld"), ""
            proof = {"path": path, "text": raw[:README_LIMIT].decode("utf-8", "replace"),
                     "truncated": len(raw) > README_LIMIT,
                     "blob_url_at_sha": github.blob_url_at_sha(name, sha, path)}
            readme_state = "available"
        else:
            readme_state = "unsupported_encoding"
    elif readme.status_code != 404:
        raise EvidenceHTTPError(readme.status_code, "pinned README unavailable")

    # The stable portfolio identity keeps moving HEAD snapshots out of the rolling
    # collector's repo@group regrouping and lets upsert_source stale old versions.
    data = github.build_group_source(name, [commit], {sha: commit})
    payload = data["payload"]
    payload["portfolio"] = {"head_sha": sha, "readme": proof, "readme_state": readme_state,
                            "more_changed_files": more_files}
    start = tree_offset if sha == previous_head else 0
    implementation, sampled_file, next_offset = "head_patch", None, None
    if not has_implementation_patch(commit):
        tree_sha = (body.get("commit", {}).get("tree") or {}).get("sha")
        implementation, sampled_file, next_offset = await sample_implementation(client, name, sha, tree_sha, start)
    if sampled_file:
        payload["portfolio"]["implementation_files"] = [sampled_file]
    data["meta"].update(implementation_state=implementation, implementation_offset=start,
                        implementation_next_offset=next_offset)
    data.update(external_id=f"portfolio:{repo_id}", version_hash=stable_hash(payload),
                title=f"{name}: repository overview and HEAD change", fetch_status="ok")
    data["meta"].update(scope="repository_overview", repo_id=repo_id, head_sha=sha,
                        readme_state=readme_state, more_changed_files=more_files)
    # A dependency-only HEAD can still pin an independently useful product README.
    if proof.get("text") or sampled_file:
        data["meta"].update(low_signal=False, low_signal_reason=None, exclude_reason=None)
    return data, ""


async def retire_snapshot(sm, ws, source_id, reason):
    if source_id:
        async with sm() as db:
            source = await db.get(EvidenceSource, uuid.UUID(source_id))
            if (source and source.workspace_id == ws and source.source_kind == GITHUB_KIND
                    and (source.meta or {}).get("scope") == "repository_overview"):
                source.fetch_status = "excluded"
                source.fetch_error = reason
                await mark_moments_stale(db, ws, source.id)
                await db.commit()


async def review_one(sm, client, ws, key, row, now, save, extract):
    row["last_attempt"] = now.isoformat()
    row.pop("http_status", None)
    if row["status"] != "extracting":
        data, empty_receipt = await snapshot(client, row["full_name"], row["default_branch"], key,
                                             metadata_only=row["metadata_only_policy"], withheld=row["withhold_commits"],
                                             approved_files=row["approved_files"], previous_head=row.get("head_sha"),
                                             tree_offset=row.get("implementation_next_offset")
                                             or row.get("implementation_offset", 0))
        if data is None:
            await retire_snapshot(sm, ws, row.get("source_id"), empty_receipt)
            row.update(status="empty", reason=empty_receipt, head_sha=None, source_id=None,
                       moments=0, attempts=0, readme=None, version_hash=None,
                       collection_run_id=None, extraction_run_id=None, job_ids=[],
                       implementation_version=IMPLEMENTATION_VERSION, implementation_state=None,
                       implementation_offset=0, implementation_next_offset=None)
            return
        run_id = await RunLedger.create_run(sm, ws, COVERAGE_KIND, now, now + timedelta(seconds=1))
        ledger = RunLedger(sm, run_id)
        async with sm() as db:
            _, source = await upsert_source(db, ws, GITHUB_KIND, data, run_id)
            source_id = source.id
            await db.commit()
        receipt = data["meta"].get("privacy_receipt") or "bounded HEAD and README proof"
        ledger.add_item(key, "processed", receipt, repo=row["full_name"],
                        sha=data["meta"]["head_sha"], source_id=str(source_id))
        await ledger.finish(pagination_finished=True)
        unchanged = (row.get("version_hash") == data["version_hash"] and row["status"] in TERMINAL)
        row.update(head_sha=data["meta"]["head_sha"], collection_run_id=str(run_id),
                   source_id=str(source_id), version_hash=data["version_hash"],
                   readme=data["meta"]["readme_state"], more_changed_files=data["meta"]["more_changed_files"])
        row.update(implementation_version=IMPLEMENTATION_VERSION,
                   implementation_state=data["meta"].get("implementation_state"),
                   implementation_offset=data["meta"].get("implementation_offset", 0),
                   implementation_next_offset=data["meta"].get("implementation_next_offset"))
        if data["meta"].get("exclude_reason") == "metadata_only":
            row.update(status="metadata_only", reason=data["meta"]["privacy_receipt"],
                       moments=0, attempts=0, extraction_run_id=None, job_ids=[])
            return
        if unchanged:
            return
        if data["meta"].get("exclude_reason"):
            row.update(status="reviewed_no_moments", reason=data["meta"]["exclude_reason"],
                       moments=0, attempts=0)
            return
        row.update(status="extracting", reason="waiting for the subscription extractor")
        save()
    source_id = uuid.UUID(row["source_id"])
    run_id = await extract(sm, ws, source_ids=[source_id], source_kinds=[GITHUB_KIND],
                           concurrency=1, wait_timeout_s=35)
    async with sm() as db:
        run = await db.get(EvidenceCollectionRun, run_id)
        count = (await db.execute(select(func.count(EvidenceMoment.id)).where(
            EvidenceMoment.workspace_id == ws, EvidenceMoment.source_id == source_id,
            EvidenceMoment.source_version_hash == row["version_hash"], EvidenceMoment.status == "active",
        ))).scalar_one()
        row["extraction_run_id"] = str(run_id)
        row["job_ids"] = [job for item in run.items for job in item.get("job_ids", [])]
        row["moments_dropped"] = (run.counts or {}).get("moments_dropped", 0)
        if run.status != "complete":
            row["reason"] = (run.items[0].get("reason") if run.items else run.status) or run.status
            row["job_ids"] = [i.get("llm_job_id") for i in run.items if i.get("llm_job_id")]
            raise RuntimeError("subscription extraction pending")
    row.update(status="ready" if count else "reviewed_no_moments", moments=count,
               reason="current extracted evidence" if count else "extractor returned no citable moments",
               attempts=0)


async def tick(sm, client, ws, owner, state, save, *, limit=3, now=None, extract=extract_moments):
    """Persist inventory before work and checkpoint every repository. Caller holds the state lock."""
    if not owner_policy(ws):
        raise ValueError("Portfolio intake is restricted to the configured owner workspace")
    if not 1 <= limit <= 12:
        raise ValueError("limit must be 1 through 12")
    now = now or datetime.now(UTC)
    if state and (state.get("owner") != owner or state.get("workspace_id") != str(ws)):
        raise ValueError("The coverage state belongs to a different account or workspace")
    state.update(owner=owner, workspace_id=str(ws), inventory_attempted_at=now.isoformat())
    try:
        repos = await asyncio.wait_for(owned_inventory(client, owner), timeout=90)
    except Exception as error:
        state["inventory_error"] = str(error)[:250]
        save(state)
        raise
    state.pop("inventory_error", None)
    previous = {key for key, row in state.get("repositories", {}).items() if row["status"] != "removed"}
    previously_open = {key for key in previous if not state["repositories"][key].get("metadata_only_policy")}
    reconcile(state, repos, now)
    for key in previously_open:
        row = state["repositories"][key]
        protected_source = row["metadata_only_policy"] or row.get("head_sha") in row["withhold_commits"]
        if protected_source and row.get("source_id") and row["status"] == "new":
            await retire_snapshot(sm, ws, row["source_id"], "Private repository policy changed")
    for key in previous - {str(r["id"]) for r in repos}:
        await retire_snapshot(sm, ws, state["repositories"][key].get("source_id"),
                              "No longer in the authenticated owned inventory")

    save(state)
    for key, row in due_rows(state, now, limit):
        try:
            if row["status"] != "extracting":
                row.update(sampled_push=row["pushed_at"], sampled_name=row["full_name"],
                           sampled_branch=row["default_branch"])
            await asyncio.wait_for(
                review_one(sm, client, ws, key, row, now, lambda: save(state), extract), timeout=120
            )
            row.pop("retry_at", None)
        except Exception as error:
            pending = row["status"] == "extracting"
            row["status"] = "extracting" if pending else "retry"
            row["last_attempt"] = now.isoformat()
            row["attempts"] = row.get("attempts", 0) + 1
            minutes = min(360, 5 * 2 ** min(7, row["attempts"] - 1))
            row["retry_at"] = (now + timedelta(minutes=minutes)).isoformat()
            if not pending:
                row["reason"] = (error.reason if isinstance(error, EvidenceHTTPError)
                                 else type(error).__name__)
                if isinstance(error, EvidenceHTTPError):
                    row["http_status"] = error.status
        save(state)
    return summary(state)


def summary(state):
    rows = list(state.get("repositories", {}).values())
    counts = Counter(r["status"] for r in rows)
    samples = Counter(r["implementation_state"] for r in rows
                      if r["status"] != "removed" and r.get("implementation_state"))
    pending_refresh = sum(
        row.get("pushed_at") != row.get("sampled_push") for row in rows if row["status"] in TERMINAL
    )
    return {"inventory_attempted_at": state.get("inventory_attempted_at"),
            "inventoried_at": state.get("inventoried_at"), "inventory_error": state.get("inventory_error"),
            "owned": len(rows) - counts["removed"], "changed_since_sample": pending_refresh,
            "private": sum(bool(r["private"]) for r in rows if r["status"] != "removed"),
            "states": dict(counts), "implementation_samples": dict(samples),
            "coverage": "default-branch HEAD, README and a bounded implementation sample when eligible",
            "change_history": "daily GitHub intake separately reviews non-merge changes over seven days"}
