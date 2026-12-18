"""The studio must actually enforce owner access and preserve verified takes."""

import shutil
import subprocess
import time
import uuid
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from tce.api.routers import hooks
from tce.api.routers.editorial import get_editorial_sessionmaker
from tce.hooks import story_catalog, story_edit, story_sessions, story_writer
from tce.settings import settings

ROOT = "/api/v1/hooks/business/storytelling"
KEY = "test-owner-recording-credential"
SCOPED = "other-test-editor-credential"
WS = uuid.uuid4()
OTHER = uuid.uuid4()


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "editor_default_workspace_id", str(WS))
    monkeypatch.setattr(settings, "owner_workspace_ids", str(WS))
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    monkeypatch.setattr(settings, "private_access_key", SecretStr(KEY))
    monkeypatch.setattr(settings, "editor_workspace_keys", SecretStr(f"{SCOPED}:{OTHER}"))
    monkeypatch.setattr(settings, "studio_pilot_workspaces", str(OTHER))
    app = FastAPI()
    app.include_router(hooks.router, prefix="/api/v1")
    app.dependency_overrides[get_editorial_sessionmaker] = lambda: None
    with TestClient(app, headers={"X-TCE-Editor-Key": KEY}) as http:
        yield http


def test_owner_only_even_with_pilot(client):
    for headers, status in [
        ({"X-TCE-Editor-Key": ""}, 401),
        ({"X-TCE-Editor-Key": SCOPED}, 403),
        ({"X-Workspace-Id": str(OTHER)}, 403),
        ({"Authorization": "Bearer " + KEY, "X-Workspace-Id": str(OTHER)}, 403),
    ]:
        assert client.get(ROOT, headers=headers).status_code == status
        assert (
            client.post(
                ROOT + "/sessions", json={"format_id": "two-role-sale"}, headers=headers
            ).status_code
            == status
        )
    response = client.get(ROOT)
    assert response.status_code == 200 and "no-store" in response.headers["cache-control"]
    rows = response.json()["formats"]
    assert len(rows) == len({v["id"] for v in rows}) == 28
    assert [v["id"] for v in rows if v["featured"]] == [
        "two-role-sale",
        "three-frustrations",
        "good-better-best",
    ]
    assert len({link["url"] for row in rows for link in row["sources"]}) > 30
    for fmt in rows:
        assert fmt["sources"] and all(
            s["url"].startswith("https://") and "?" not in s["url"] for s in fmt["sources"]
        )
        steps = fmt["steps"]
        assert len({s["id"] for s in steps}) == len(steps)
        assert sorted(s["line_index"] for s in steps if s["kind"] == "speech") == list(
            range(len(fmt["lines"]))
        )
        for s in steps:
            assert s["direction"] and s["label"]
            assert s["text"] == (fmt["lines"][s["line_index"]] if s["kind"] == "speech" else "")
    assert [s["id"] for s in rows[0]["steps"]] == [
        "setup",
        "line-1",
        "line-3",
        "reaction",
        "change",
        "line-2",
        "line-4",
    ]
    assert [s["target"] for s in rows[2]["steps"] if s["target"]] == ["Good", "Better", "Best"]


def test_story_test_workspace_records_apart_from_the_owner(client, monkeypatch, tmp_path):
    """18-Dec (T-29878): a listed internal test workspace records in its own store."""
    scoped = {"X-TCE-Editor-Key": SCOPED}
    assert client.get(ROOT, headers=scoped).status_code == 403  # pilot list alone: still closed
    monkeypatch.setattr(settings, "story_test_workspaces", f" {str(OTHER).upper()} ")
    shelf = client.get(ROOT, headers=scoped)
    assert shelf.status_code == 200 and len(shelf.json()["formats"]) == 28
    made = client.post(ROOT + "/sessions", json={"format_id": "two-role-sale"}, headers=scoped)
    assert made.status_code == 200
    sid = made.json()["id"]
    assert client.get(f"{ROOT}/sessions/{sid}", headers=scoped).status_code == 200
    assert client.get(f"{ROOT}/sessions/{sid}").status_code == 404  # not on the owner's shelf
    assert list(tmp_path.glob(f"{OTHER}/storytelling/*")) and not list(tmp_path.glob(f"{WS}/storytelling/*"))
    stranger = {"Authorization": "Bearer " + KEY, "X-Workspace-Id": str(uuid.uuid4())}
    assert client.get(ROOT, headers=stranger).status_code == 403


def test_invalid_and_edited_scripts(client):
    post = ROOT + "/sessions"
    assert client.post(post, json={"format_id": "unknown"}).status_code == 404
    assert client.post(post, json={"format_id": "doorway", "lines": ["test"]}).status_code == 422
    assert (
        client.post(post, json={"format_id": "numbered-list", "lines": ["test"] * 6}).status_code
        == 422
    )
    lines = story_catalog.story("two-role-sale")["lines"]
    lines[1] = "Who will fade the volume?"
    result = client.post(post, json={"format_id": "two-role-sale", "lines": lines}).json()
    assert result["steps"][5]["text"] == lines[1]
    assert client.get(ROOT).json()["sessions"] == []
    assert client.post(post, json={"format_id": "two-role-sale"}).json()["lines"][1] != lines[1]


def test_full_owner_session(client, monkeypatch, tmp_path):
    if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
        pytest.skip("requires FFmpeg")
    media = tmp_path / "fixture.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "testsrc2=s=180x320:r=30",
            "-f",
            "lavfi",
            "-i",
            "sine=f=440",
            "-t",
            "0.65",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-c:a",
            "aac",
            str(media),
        ],
        check=True,
    )
    monkeypatch.setattr(story_edit, "SIZE", (180, 320))
    run = client.post(ROOT + "/sessions", json={"format_id": "two-role-sale"}).json()
    url = ROOT + "/sessions/" + run["id"]
    assert client.post(url + "/finish").status_code == 409
    assert client.put(url + "/takes/setup", content=b"bad").status_code == 404
    assert client.put(url + "/takes/line-1", content=b"bad").status_code == 422
    assert client.get(url).json()["recorded"] == []
    for step in run["steps"]:
        if step["kind"] == "action":
            continue
        result = client.put(url + "/takes/" + step["id"], content=media.read_bytes())
        assert result.status_code == 200, result.text
    assert client.get(url).json()["recorded"] == [
        "line-1",
        "line-3",
        "reaction",
        "line-2",
        "line-4",
    ]
    assert client.post(url + "/finish").json()["status"] == "queued"
    assert client.post(url + "/finish").json()["status"] in ("queued", "editing", "ready")
    deadline = time.monotonic() + 150
    while time.monotonic() < deadline:
        response = client.get(url).json()
        if response["status"] in ("ready", "failed"):
            break
        time.sleep(0.25)
    assert response["status"] == "ready", response.get("message")
    assert response["progress"] == 100
    client.post(ROOT + "/sessions", json={"format_id": "two-role-sale"})
    assert client.get(ROOT).json()["history"][0]["id"] == run["id"]
    assert client.get(ROOT).json()["sessions"][0]["id"] == run["id"]
    for target in ("", "/output"):
        assert client.get(url + target, headers={"X-TCE-Editor-Key": SCOPED}).status_code == 403
    assert client.get(url + "/output").content[4:8] == b"ftyp"
    assert "attachment" in client.get(url + "/output?download=true").headers["content-disposition"]
    assert client.put(url + "/takes/line-1", content=b"broken retake").status_code == 422
    assert client.get(url + "/output").status_code == 200
    assert (
        client.put(url + "/takes/line-1", content=media.read_bytes()).json()["status"]
        == "recording"
    )
    assert client.get(url + "/output").status_code == 409
    assert not list(tmp_path.rglob("*.upload"))


def test_adaptation_only_with_subscription(client, monkeypatch):
    body = {"format_id": "three-frustrations", "topic": "Community events"}
    calls = []

    async def rewrite(job):
        calls.append(job)
        return SimpleNamespace(
            structured={
                "lines": [
                    "Want a good turnout?",
                    "The time, date and venue are hard to find.",
                    "Put the details on the invitation.",
                    "Pin the map beside them.",
                ]
            }
        )

    monkeypatch.setattr(story_writer.ready_scripts.llm, "complete", rewrite)
    monkeypatch.setattr(settings, "llm_provider", "api")
    assert client.post(ROOT + "/adapt", json=body).status_code == 503
    assert not calls
    monkeypatch.setattr(settings, "llm_provider", "subscription")
    resp = client.post(ROOT + "/adapt", json=body)
    assert resp.status_code == 200, resp.text
    assert len(calls) == 1 and calls[0].workspace_id == WS
    assert resp.json()["lines"][0] == "Want a good turnout?"
    with pytest.raises(ValueError):
        story_writer.validate(story_catalog.story("three-frustrations"), ["[look here]"] * 4)


def test_interrupted_job_recoverable(client):
    run = client.post(ROOT + "/sessions", json={"format_id": "doorway"}).json()
    folder = story_sessions.root(WS) / run["id"]
    state = story_sessions._load(folder)
    state.update(status="editing", process="old-process")
    story_sessions._save(folder, state)
    assert client.get(ROOT + "/sessions/" + run["id"]).json()["status"] == "failed"
