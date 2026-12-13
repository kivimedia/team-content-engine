"""An owner's last real exchange travels between devices, separately from the book."""

import json
import os

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr

from tce.api.routers import book
from tce.settings import settings
from tests.unit.test_book_context import client  # noqa: F401

BASE = "/book/chapters"
SAVE = f"{BASE}/11/resume"
TURN = {"version": 1, "answer": "The notebook was red.", "question": "Who found it?", "at": 1700000000000}


def test_resume_survives_reading_and_another_device_without_touching_the_editor(client, tmp_path):
    files = {path: path.read_bytes() for path in tmp_path.iterdir() if path.is_file()}
    assert client.get(f"{BASE}/11").json()["resume"] is None
    response = client.post(SAVE, json=TURN)
    assert response.status_code == 200
    expected = {key: TURN[key] for key in ("question", "answer", "at")}
    assert response.json()["resume"] == expected
    if os.name == "posix":
        assert (tmp_path / "rec/book/resume.json").stat().st_mode & 0o077 == 0
    other = TestClient(client.app)
    for path in (BASE, f"{BASE}/11"):
        assert "no-store" in other.get(path).headers["cache-control"]
    for path in ("/book/catch-up", f"{BASE}/12", f"{BASE}/14"):
        assert TURN["answer"] not in other.get(path).text
    assert other.get(f"{BASE}/11").json()["resume"] == expected
    assert [c["resume"] for c in other.get(BASE).json()["chapters"]] == [expected, None, None]
    assert all(path.read_bytes() == contents for path, contents in files.items())


def test_interrupted_outline_answer_can_resume_without_an_editor_reply(client):
    path = f"{BASE}/14"
    response = client.post(path + "/resume", json={**TURN, "version": 0, "question": ""})
    assert response.status_code == 200
    saved = client.get(path).json()["resume"]
    assert saved["question"] == ""
    assert saved["answer"] == TURN["answer"]
    assert client.get(BASE).json()["chapters"][-1]["resume"] == saved


def test_older_or_conflicting_save_cannot_replace_the_latest_turn(client):
    assert client.post(SAVE, json=TURN).status_code == 200
    assert client.post(SAVE, json=TURN).status_code == 200
    for offset in (-1, 0):
        old = {**TURN, "answer": "Stale answer", "at": TURN["at"] + offset}
        assert client.post(SAVE, json=old).status_code == 409
    assert client.get(f"{BASE}/11").json()["resume"]["answer"] == TURN["answer"]
    latest = {**TURN, "question": "And then?", "at": TURN["at"] + 1}
    assert client.post(SAVE, json=latest).status_code == 200
    assert client.get(f"{BASE}/11").json()["resume"]["question"] == latest["question"]


def test_moving_to_a_new_draft_drops_old_context_and_rejects_late_writes(client, tmp_path):
    assert client.post(SAVE, json=TURN).status_code == 200
    (tmp_path / "ch11-v2.md").write_text("A new draft.", encoding="utf-8")
    assert client.get(f"{BASE}/11").json()["resume"] is None
    assert client.get(BASE).json()["chapters"][0]["resume"] is None
    assert client.post(SAVE, json=TURN).status_code == 409
    assert client.post(SAVE, json={**TURN, "version": 2}).status_code == 200


@pytest.mark.parametrize("invalid", [
    {"answer": "[Where I am in the Book] Episode 11. Ask the first question."},
    {"answer": "  "}, {"answer": ""}, {"answer": "a" * 4001}, {"question": "?" * 1001},
    {"version": -1}, {"at": -1}, {"at": True}, {"at": 1.2},
])
def test_invalid_or_empty_turn_never_clears_the_checkpoint(client, invalid):
    assert client.post(SAVE, json=TURN).status_code == 200
    assert client.post(SAVE, json={**TURN, **invalid}).status_code == 422
    assert client.get(f"{BASE}/11").json()["resume"]["answer"] == TURN["answer"]


def test_missing_chapters_and_non_owners_cannot_save_or_retrieve_a_turn(client, monkeypatch):
    assert client.post(f"{BASE}/100/resume", json=TURN).status_code == 404
    assert client.post(SAVE, json=TURN).status_code == 200
    client.app.dependency_overrides.pop(book.require_owner)
    monkeypatch.setattr(settings, "private_access_key", SecretStr("test-owner"))
    editor = "test-scoped-editor"
    workspace = "00000000-0000-0000-0000-000000000001"
    monkeypatch.setattr(settings, "editor_workspace_keys", SecretStr(f"{editor}:{workspace}"))
    assert client.post(SAVE, json=TURN).status_code == 401
    client.headers["X-TCE-Editor-Key"] = editor
    for result in (client.get(BASE), client.get(f"{BASE}/11"), client.post(SAVE, json=TURN)):
        assert result.status_code == 403
        assert TURN["answer"] not in result.text


def test_readable_draft_exchange_does_not_leak_when_the_draft_becomes_held(client, tmp_path):
    record = tmp_path / "chapters.json"
    data = json.loads(record.read_text(encoding="utf-8"))
    chapter = data["chapters"][1]
    chapter["layout_status"] = "approved"
    record.write_text(json.dumps(data), encoding="utf-8")
    path = f"{BASE}/12"
    assert client.get(path).json()["readable"]
    assert client.post(path + "/resume", json=TURN).status_code == 200
    assert client.get(path).json()["resume"]["question"] == TURN["question"]
    chapter["layout_status"] = "proposed"
    record.write_text(json.dumps(data), encoding="utf-8")
    assert not client.get(path).json()["readable"]
    for result in (client.get(path), client.get(BASE)):
        assert TURN["answer"] not in result.text
        assert TURN["question"] not in result.text


def test_changed_import_without_a_version_cannot_inherit_an_old_exchange(client, monkeypatch):
    monkeypatch.setattr(settings, "book_editor_record", "")
    first = {"text": "Chapter 11 - Title\nThe first example."}
    other = {"text": "Chapter 11 - Title\nAn unrelated book."}
    assert client.post("/book/import", json=first).status_code == 200
    assert client.post(SAVE, json={**TURN, "version": 0}).status_code == 200
    assert client.post("/book/import", json=first).status_code == 200
    assert client.get(f"{BASE}/11").json()["resume"]["question"] == TURN["question"]
    assert client.post("/book/import", json=other).status_code == 200
    assert client.get(f"{BASE}/11").json()["resume"] is None
