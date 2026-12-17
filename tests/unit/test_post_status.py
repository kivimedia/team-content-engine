"""3-Dec (T-27266): a scheduled Instagram, Facebook or YouTube post is asked whether it
really went out, so a post that failed never reads Published. Synthetic data; the skill
folder is a stub built here, and the networks are faked inside it."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from tce.production import post_status, publishing
from tce.settings import settings

ROW_ID = "1cc9efaf-92aa-4f5e-84f4-b208a389a4f4"


# ------------------------------------------------------------------- pure parts


def test_the_youtube_skill_keeps_its_row_id():
    out = (f"Queued: id={ROW_ID} at=2026-12-04T02:00:00.000Z\nUploading x.mp4 to YouTube...\n"
           "Scheduled: video id=0EYAWDHtMSo\nURL: https://youtube.com/watch?v=0EYAWDHtMSo (will go public at x)")
    got = publishing.read_result("youtube", out)
    assert got["row_id"] == ROW_ID
    assert got["post_id"] == "0EYAWDHtMSo"


@pytest.mark.parametrize(
    ("platform", "probe", "public", "want"),
    [
        ("instagram", {"row": {"status": "published", "ig_post_id": "178"}}, None, ("posted", None)),
        ("instagram", {"row": {"status": "pending"}}, None, ("waiting", None)),
        ("instagram", {"row": {"status": "failed", "last_error": "The caption was too long."}}, None,
         ("failed", "The caption was too long.")),
        ("instagram", {"row": {"status": "canceled"}}, None, ("failed", "it was canceled in kmboards")),
        ("instagram", {"row": None}, None, ("failed", "kmboards has no record of this Instagram Reel post any more")),
        ("facebook", {"row": {"status": "scheduled_on_fb", "fb_post_id": "98"},
                      "fb": {"http": 200, "published": True, "permalink_url": "/reel/98"}}, None, ("posted", None)),
        ("facebook", {"row": {"status": "scheduled_on_fb", "fb_post_id": "98"},
                      "fb": {"http": 200, "published": False}}, None, ("waiting", None)),
        ("facebook", {"row": {"status": "scheduled_on_fb", "fb_post_id": "98"},
                      "fb": {"http": 200, "published": False, "video_status": "error"}}, None,
         ("failed", "Facebook could not process the video")),
        ("facebook", {"row": {"status": "scheduled_on_fb", "fb_post_id": "98"},
                      "fb": {"http": 400, "error": "Session has expired"}}, None,
         ("waiting", "Facebook did not answer: Session has expired")),
        ("youtube", {"row": {"status": "scheduled", "youtube_video_id": "AbC"}}, True, ("posted", None)),
        ("youtube", {"row": {"status": "scheduled", "youtube_video_id": "AbC"}}, False, ("waiting", None)),
        ("youtube", {"row": {"status": "scheduled", "youtube_video_id": "AbC"}}, None, ("waiting", None)),
        ("youtube", {"row": {"status": "failed", "last_error": "quota"}}, None, ("failed", "quota")),
    ],
)
def test_what_the_skill_record_means(platform, probe, public, want):
    got = post_status.scheduled_state(platform, probe, public)
    assert (got["state"], got["reason"]) == want


def test_a_facebook_post_that_went_out_links_to_it():
    got = post_status.scheduled_state(
        "facebook", {"row": {"status": "scheduled_on_fb", "fb_post_id": "98"},
                     "fb": {"http": 200, "published": True, "permalink_url": "/reel/98"}})
    assert got["url"] == "https://www.facebook.com/reel/98"
    yt = post_status.scheduled_state("youtube", {"row": {"status": "scheduled", "youtube_video_id": "AbC"}}, True)
    assert yt["url"] == "https://youtube.com/shorts/AbC"


def test_only_the_last_json_line_counts():
    assert post_status.read_probe('[dotenv] loaded\n{"row": {"status": "pending"}}\n') == {"row": {"status": "pending"}}
    assert post_status.read_probe("Error: boom") is None
    assert post_status.read_probe('{"not": "a probe"}') is None


# ------------------------------------------- the real status script, in a stub skill


def _stub_skill(root: Path, folder: str, row: dict | None, graph: dict | None = None) -> Path:
    """A skill folder whose built code answers from `row`, and whose Graph is `graph`."""
    skill = root / folder
    (skill / "dist" / "lib").mkdir(parents=True)
    (skill / "node_modules" / "dotenv").mkdir(parents=True)
    (skill / "node_modules" / "dotenv" / "package.json").write_text('{"name": "dotenv", "version": "0.0.0"}')
    (skill / "node_modules" / "dotenv" / "config.js").write_text("process.env.STUB_DOTENV = '1';\n")
    (skill / "dist" / "lib" / "supabase.js").write_text(
        "const row = " + json.dumps(row) + ";\n"
        "exports.getSupabase = () => ({ from(table) { const q = { table, where: {},"
        "  select() { return q; }, eq(k, v) { q.where[k] = v; return q; },"
        "  async maybeSingle() { require('fs').writeFileSync('asked.json', JSON.stringify({ table: q.table, eq: q.where,"
        "    dotenv: process.env.STUB_DOTENV })); return { data: row, error: null }; } }; return q; } });\n"
    )
    (skill / "dist" / "lib" / "cred-resolver.js").write_text(
        "exports.resolveFbCredentials = async () => {\n"
        "  globalThis.fetch = async (url) => { require('fs').writeFileSync('graph.txt', url);"
        "    return { status: 200, json: async () => (" + json.dumps(graph or {}) + ") }; };\n"
        "  return { accessToken: 'stub-token', pageId: 'p' };\n};\n"
    )
    return skill


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on this box")
async def test_the_status_script_reads_the_row_and_asks_facebook(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "production_skills_dir", str(tmp_path))
    skill = _stub_skill(
        tmp_path, "schedule-fb-page-post-skill",
        {"status": "scheduled_on_fb", "fb_post_id": "98_1", "media_kind": "video", "last_error": None},
        {"published": True, "permalink_url": "/reel/98", "status": {"video_status": "ready"}},
    )
    got = await post_status.check_scheduled_post("facebook", ROW_ID)
    assert got == {"state": "posted", "post_id": "98_1", "url": "https://www.facebook.com/reel/98", "reason": None}
    asked = json.loads((skill / "asked.json").read_text())
    assert asked == {"table": "schedule_fb_page_posts", "eq": {"id": ROW_ID}, "dotenv": "1"}
    url = (skill / "graph.txt").read_text()
    assert "/98_1?fields=published,permalink_url,status&access_token=stub-token" in url


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on this box")
async def test_the_status_script_reads_a_failed_instagram_row(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "production_skills_dir", str(tmp_path))
    _stub_skill(tmp_path, "schedule-insta-post-skill", {"status": "failed", "last_error": "The caption was too long."})
    got = await post_status.check_scheduled_post("instagram", ROW_ID)
    assert got["state"] == "failed" and got["reason"] == "The caption was too long."


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on this box")
async def test_a_youtube_short_is_posted_once_youtube_shows_it_public(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "production_skills_dir", str(tmp_path))
    skill = _stub_skill(tmp_path, "schedule-youtube-short-skill", {"status": "scheduled", "youtube_video_id": "AbC"})
    # The real YouTube skill exports no getSupabase, only getShort(id).
    (skill / "dist" / "lib" / "supabase.js").write_text(
        "exports.getShort = async (id) => { require('fs').writeFileSync('asked.txt', id);"
        " return { status: 'scheduled', youtube_video_id: 'AbC' }; };\n"
    )
    seen = []

    async def public(video_id):
        seen.append(video_id)
        return True

    monkeypatch.setattr(post_status, "youtube_is_public", public)
    got = await post_status.check_scheduled_post("youtube", ROW_ID)
    assert (skill / "asked.txt").read_text() == ROW_ID
    assert seen == ["AbC"]
    assert got["state"] == "posted" and got["url"] == "https://youtube.com/shorts/AbC"


async def test_a_skill_that_cannot_be_asked_says_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "production_skills_dir", str(tmp_path))
    assert await post_status.check_scheduled_post("instagram", ROW_ID) is None
    assert await post_status.check_scheduled_post("linkedin", ROW_ID) is None
    assert await post_status.check_scheduled_post("instagram", "") is None


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on this box")
async def test_a_script_that_breaks_says_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "production_skills_dir", str(tmp_path))
    skill = _stub_skill(tmp_path, "schedule-insta-post-skill", {"status": "pending"})
    (skill / "dist" / "lib" / "supabase.js").write_text("exports.getSupabase = () => { throw new Error('no env'); };\n")
    assert await post_status.check_scheduled_post("instagram", ROW_ID) is None


# ------------------------------------- 14-Dec (T-29161): a Facebook video held unpublished

# Angel's 14 Dec video, as Graph answers for it: taken, processed, never made public.
HELD = {"published": False, "permalink_url": None,
        "status": {"video_status": "ready", "processing_phase": {"status": "complete"},
                   "publishing_phase": {"status": "not_started", "publish_status": "scheduled"}}}


def test_a_held_facebook_video_is_waiting_and_says_facebook_holds_it():
    got = post_status.scheduled_state(
        "facebook", {"row": {"status": "scheduled_on_fb", "fb_post_id": "98"},
                     "fb": {"http": 200, "published": False, "video_status": "ready",
                            "publishing_phase": "not_started", "phase_error": None}})
    assert got["state"] == "waiting" and got["held"] is True
    # Facebook not answering is not Facebook holding it: no deadline can fail that one.
    silent = post_status.scheduled_state(
        "facebook", {"row": {"status": "scheduled_on_fb", "fb_post_id": "98"},
                     "fb": {"http": 400, "error": "Session has expired"}})
    assert silent["state"] == "waiting" and not silent.get("held")


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on this box")
async def test_the_status_script_reads_why_facebook_did_not_publish(tmp_path, monkeypatch):
    """Facebook can miss a scheduled video's time with video_status still ready: the
    failure shows only in status.publishing_phase. The probe reads it, and the post
    reads Failed with Facebook's own reason."""
    monkeypatch.setattr(settings, "production_skills_dir", str(tmp_path))
    graph = {**HELD, "status": {**HELD["status"], "publishing_phase": {
        "status": "error", "errors": [{"code": 1363030, "message": "The scheduled publish time has passed."}]}}}
    _stub_skill(tmp_path, "schedule-fb-page-post-skill",
                {"status": "scheduled_on_fb", "fb_post_id": "2054853148515049", "media_kind": "video"}, graph)
    got = await post_status.check_scheduled_post("facebook", ROW_ID)
    assert got["state"] == "failed"
    assert got["reason"] == "Facebook did not publish it: The scheduled publish time has passed."


@pytest.mark.skipif(shutil.which("node") is None, reason="node is not on this box")
async def test_the_status_script_marks_a_held_video(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "production_skills_dir", str(tmp_path))
    _stub_skill(tmp_path, "schedule-fb-page-post-skill",
                {"status": "scheduled_on_fb", "fb_post_id": "2054853148515049", "media_kind": "video"}, HELD)
    got = await post_status.check_scheduled_post("facebook", ROW_ID)
    assert got["state"] == "waiting" and got["held"] is True
