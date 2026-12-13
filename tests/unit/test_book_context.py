"""Book opens ready to discuss, using only text the owner may already read."""

import json
import os

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tce.api.routers import book
from tce.settings import settings


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path / "rec"))
    monkeypatch.setattr(settings, "book_editor_record", str(tmp_path / "chapters.json"))
    monkeypatch.setattr(settings, "book_layout_seed", "")
    monkeypatch.setattr(settings, "book_source_path", "")
    monkeypatch.setattr(settings, "book_written_through", 11)
    monkeypatch.setattr(settings, "book_editor_wake", "")
    rows = [
        {"number": 11, "title": "The examples"},
        {"number": 12, "title": "A held draft", "layout_status": "proposed",
         "layout": {"big_idea": "A proposed idea."}},
        {"number": 14, "title": "The pattern", "layout_status": "approved",
         "layout_text": "Original outline.", "layout_approved_at": "2026-11-09T10:00:00Z",
         "layout_notes": [{"text": "Use the red notebook.", "by": "ziv"}],
         "layout": {"big_idea": "Read the results.", "covers": ["Compare", "Decide"],
                    "question": "What surprised you?"}},
    ]
    (tmp_path / "chapters.json").write_text(json.dumps({"chapters": rows}), encoding="utf-8")
    previous = tmp_path / "ch11-v1.md"
    previous.write_text("The first example.\nThe last example.", encoding="utf-8")
    os.utime(previous, (1700000000, 1700000000))
    (tmp_path / "ch12-v1.md").write_text("Secret manuscript.", encoding="utf-8")
    (tmp_path / "book-summary.md").write_text(
        "<!-- Updated 2025-01-01T10:00:00Z -->\nThe book so far.\n"
        "Chapter 11, The examples: A case in point.\n  More: The last one worked.\n"
        "Chapter 12, A held draft: Secret recap.\n  More: Secret detail.\n"
        "Chapter 14, The pattern: Unwritten recap.\n"
        "Chapter 19, Gone: Removed chapter.\n", encoding="utf-8")
    app = FastAPI()
    app.include_router(book.router)
    app.dependency_overrides[book.require_owner] = lambda: None
    return TestClient(app)


def test_list_is_ready_without_opening_a_call(client):
    result = client.get("/book/chapters").json()
    previous, held, target = result["chapters"]
    assert "A case in point." in previous["recap"]
    assert "The last one worked." in previous["recap"]
    assert held["recap"] == target["recap"] == ""
    assert target["layout"]["covers"] == ["Compare", "Decide"]
    assert target["layout"]["question"] == "What surprised you?"
    assert target["outline"] == "Original outline."
    assert target["layout_approved_at"] == "2026-11-09T10:00:00Z"
    assert target["layout_notes"][0]["text"] == "Use the red notebook."
    assert result["catch_up"]["chapters"] == {"11": previous["recap"]}
    assert result["catch_up"]["overview"] == "The book so far."


def test_deep_link_skips_held_and_missing_chapters(client):
    result = client.get("/book/chapters/14").json()
    assert result["previous"] == 12
    previous = result["previous_context"]
    assert previous["n"] == 11 and previous["title"] == "The examples"
    assert previous["group"] == "written"
    assert previous["recap"] == result["catch_up"]["chapters"]["11"]
    assert client.get("/book/chapters/11").json()["previous_context"] is None


@pytest.mark.parametrize("path", ["catch-up", "chapters", "chapters/12", "chapters/14"])
def test_context_never_leaks_unreadable_or_deleted_text(client, path):
    response = client.get(f"/book/{path}")
    assert response.status_code == 200
    assert "Secret" not in response.text
    assert "Unwritten recap" not in response.text
    assert "Removed chapter" not in response.text


def test_newer_draft_supersedes_a_stale_recap_immediately(client, tmp_path):
    assert "A case in point" in client.get("/book/catch-up").text
    (tmp_path / "ch11-v2.md").write_text("Today we learned a different lesson.", encoding="utf-8")
    for path in ("chapters", "chapters/14", "catch-up"):
        response = client.get("/book/" + path)
        assert "A case in point" not in response.text
        assert "Today we learned a different lesson." in response.text


def test_missing_summary_uses_bounded_excerpt_from_manuscript(client, tmp_path):
    (tmp_path / "book-summary.md").unlink()
    (tmp_path / "ch11-v2.md").write_text("A fresh start. " + "detail " * 350, encoding="utf-8")
    recap = client.get("/book/chapters/14").json()["previous_context"]["recap"]
    assert "A fresh start." in recap
    assert len(recap) <= 500


def test_current_session_question_is_public_only_for_the_readable_chapter(client, tmp_path):
    notes = tmp_path / "ch11-notes.md"
    notes.write_text(
        "Research in progress.\n## First question for the next chapter session, added 2025-02-01T10:00:00Z\n"
        "Ask this first:\n\n- Beat 3, the school: what happened next? (Private research.)\n\n"
        "The rest is private.\n", encoding="utf-8")
    (tmp_path / "ch12-notes.md").write_text(
        "## First question for the next chapter session\n- When is the secret launch?\n", encoding="utf-8")
    response = client.get("/book/chapters")
    previous, held, target = response.json()["chapters"]
    assert previous["next_question"] == "Beat 3, the school: what happened next?"
    assert client.get("/book/chapters/11").json()["next_question"] == previous["next_question"]
    assert held["next_question"] == target["next_question"] == ""
    assert "private" not in response.text.lower() and "secret" not in response.text.lower()
    assert previous["recap"] == "A case in point. The last one worked."
    notes.write_text("## Closed\n- No question.\n", encoding="utf-8")
    assert client.get("/book/chapters/11").json()["next_question"] == ""


def test_opening_is_read_only_and_writing_still_requires_owner_approval(client, tmp_path):
    record = tmp_path / "chapters.json"
    before = record.read_bytes()
    for path in ("chapters", "chapters/12", "chapters/14", "catch-up"):
        assert client.get("/book/" + path).status_code == 200
    assert client.post("/book/chapters/12/write", json={}).status_code == 422
    assert record.read_bytes() == before



def test_writing_saves_only_the_requested_discussion_once(client, tmp_path):
    pytest.importorskip("fcntl")
    record = tmp_path / "chapters.json"

    def saved_chapter():
        return json.loads(record.read_text(encoding="utf-8"))["chapters"][-1]

    answer = client.post("/book/chapters/14/write", json={"discussion": "Use the shop example."})
    assert answer.status_code == 200 and not answer.json()["already"]
    assert saved_chapter()["write_discussion"] == "Use the shop example."
    assert "Use the shop example." not in client.get("/book/chapters").text
    duplicate = client.post("/book/chapters/14/write", json={"discussion": "Ignore the example."})
    assert duplicate.json()["already"] and saved_chapter()["write_discussion"] == "Use the shop example."
    assert client.post("/book/chapters/14/layout", json={"action": "reopen"}).status_code == 200
    assert "write_discussion" not in saved_chapter()
