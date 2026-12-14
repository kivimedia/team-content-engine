"""Did a scheduled Instagram, Facebook or YouTube post really go out? Ask, do not guess.

3-Dec (T-27266): a post scheduled through the schedule-* skills is handed to kmboards
(Instagram) or to the network itself (Facebook and YouTube hold the post and publish it
at its time). Until today TCE called it Posted 30 minutes after its time, so a post that
failed would still read Published. This asks the skill's own record, with the skill's
own built code and .env, from the skill's own folder (the same way the router runs it):

- Instagram: kmboards writes published or failed on the row, so the row is the answer.
- Facebook: a post scheduled on Facebook itself sits at scheduled_on_fb forever (nothing
  writes it back: eight such rows on 3-Dec, the oldest from 1-Nov), so Facebook is
  asked whether that post is published, with the page token the skill already uses.
- YouTube: the row sits at scheduled forever too, so YouTube's public oEmbed is asked:
  it answers 200 only once the video is public (the 3-Dec and 2-Dec shorts did).

None means the skill could not be asked at all (no build, node missing, a timeout); the
caller then keeps the old 30-minute guess, so nothing gets stuck because of this check.
"""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Any

from tce.production.publishing import LABELS, SKILLS

TABLES = {
    "instagram": "schedule_insta_posts",
    "facebook": "schedule_fb_page_posts",
    "youtube": "schedule_youtube_shorts",
}

# Runs with `node -e` inside the skill's folder: argv is [node, table, row id]. Prints one
# JSON line {row, fb}. Reads only: a select on the skill's row (through getSupabase, or the
# YouTube skill's own getShort) and, for a post Facebook itself holds, one Graph GET of it.
STATUS_JS = r"""
require('dotenv/config');
(async () => {
  const [table, id] = process.argv.slice(1);
  const lib = require('./dist/lib/supabase');
  let row;
  if (lib.getSupabase) {
    const { data, error } = await lib.getSupabase().from(table).select('*').eq('id', id).maybeSingle();
    if (error) throw new Error(error.message);
    row = data;
  } else if (lib.getShort) {
    row = await lib.getShort(id);  // the YouTube skill keeps its client private
  } else {
    throw new Error('no way to read the row');
  }
  const out = { row: row ? {
    status: row.status, last_error: row.last_error || null,
    ig_post_id: row.ig_post_id || null, fb_post_id: row.fb_post_id || null,
    youtube_video_id: row.youtube_video_id || null, media_kind: row.media_kind || null,
  } : null };
  if (row && table === 'schedule_fb_page_posts' && row.status === 'scheduled_on_fb' && row.fb_post_id) {
    const creds = await require('./dist/lib/cred-resolver').resolveFbCredentials(row.client_id || null);
    const video = row.media_kind === 'video';
    const fields = video ? 'published,permalink_url,status' : 'is_published,permalink_url';
    const v = process.env.META_GRAPH_API_VERSION || 'v24.0';
    const url = `https://graph.facebook.com/${v}/${encodeURIComponent(row.fb_post_id)}`
      + `?fields=${fields}&access_token=${encodeURIComponent(creds.accessToken)}`;
    const r = await fetch(url);
    const j = await r.json().catch(() => ({}));
    out.fb = {
      http: r.status,
      published: video ? (j.published ?? null) : (j.is_published ?? null),
      permalink_url: j.permalink_url || null,
      video_status: (j.status && j.status.video_status) || null,
      error: j.error ? String(j.error.message || 'error').slice(0, 300) : null,
    };
    // 14-Dec (T-29161): Facebook can miss a scheduled video's time with video_status still
    // ready; the failure shows only in the publishing (or processing) phase.
    const st = j.status || {};
    const phase = (k) => (st[k] && typeof st[k] === 'object') ? st[k] : {};
    const errs = [].concat(phase('publishing_phase').errors || [], phase('processing_phase').errors || [],
                           phase('uploading_phase').errors || []);
    out.fb.publishing_phase = phase('publishing_phase').status || null;
    out.fb.processing_phase = phase('processing_phase').status || null;
    out.fb.phase_error = errs.length ? String(errs[0].message || errs[0].code || 'error').slice(0, 300) : null;
  }
  console.log(JSON.stringify(out));
})().catch((e) => { console.error(String((e && e.message) || e).slice(0, 300)); process.exit(1); });
"""


def read_probe(stdout: str) -> dict[str, Any] | None:
    """The last JSON line the status script printed, or None."""
    for line in reversed((stdout or "").strip().splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                out = json.loads(line)
            except ValueError:
                return None
            return out if isinstance(out, dict) and "row" in out else None
    return None


def _facebook_url(link: str | None) -> str | None:
    if not link:
        return None
    return link if link.startswith("http") else f"https://www.facebook.com{link}"


def scheduled_state(platform: str, probe: dict[str, Any], youtube_public: bool | None = None) -> dict[str, Any]:
    """What the skill's record says: {state: posted|failed|waiting, post_id, url, reason}."""
    label = LABELS[platform]
    row = probe.get("row")
    if not row:
        return {"state": "failed", "post_id": None, "url": None,
                "reason": f"kmboards has no record of this {label} post any more"}
    status = str(row.get("status") or "").lower()
    if status == "failed":
        return {"state": "failed", "post_id": None, "url": None,
                "reason": (row.get("last_error") or "it did not say why")[:300]}
    if status == "canceled":
        return {"state": "failed", "post_id": None, "url": None, "reason": "it was canceled in kmboards"}
    waiting = {"state": "waiting", "post_id": None, "url": None, "reason": None}

    if platform == "instagram":
        if status == "published":
            return {"state": "posted", "post_id": row.get("ig_post_id"), "url": None, "reason": None}
        return waiting

    if platform == "facebook":
        post_id = row.get("fb_post_id")
        if status == "published":
            return {"state": "posted", "post_id": post_id,
                    "url": f"https://www.facebook.com/{post_id}" if post_id else None, "reason": None}
        fb = probe.get("fb") or {}
        if fb.get("video_status") == "error":
            return {"state": "failed", "post_id": None, "url": None,
                    "reason": "Facebook could not process the video"}
        if "error" in (fb.get("publishing_phase"), fb.get("processing_phase")):
            why = fb.get("phase_error") or "it did not say why"
            return {"state": "failed", "post_id": None, "url": None,
                    "reason": f"Facebook did not publish it: {why}"}
        if fb.get("http") == 200 and fb.get("published") is True:
            return {"state": "posted", "post_id": post_id,
                    "url": _facebook_url(fb.get("permalink_url")) or (f"https://www.facebook.com/{post_id}" if post_id else None),
                    "reason": None}
        if fb.get("error"):
            return {**waiting, "reason": f"Facebook did not answer: {fb['error']}"}
        if fb.get("http") == 200 and fb.get("published") is False:
            # Facebook answered and holds it unpublished: the caller fails it once it is
            # FACEBOOK_HELD_LIMIT past its time (14-Dec, T-29161).
            return {**waiting, "held": True}
        return waiting

    if platform == "youtube":
        video_id = row.get("youtube_video_id")
        if status == "published" or (video_id and youtube_public):
            return {"state": "posted", "post_id": video_id,
                    "url": f"https://youtube.com/shorts/{video_id}" if video_id else None, "reason": None}
        return waiting

    raise ValueError(f"no status check for {platform}")


async def youtube_is_public(video_id: str) -> bool | None:
    """YouTube's public oEmbed answers 200 only for a public video. None when it could not be asked."""
    import httpx

    try:
        async with httpx.AsyncClient(timeout=15) as client:
            r = await client.get(
                "https://www.youtube.com/oembed",
                params={"url": f"https://www.youtube.com/watch?v={video_id}", "format": "json"},
            )
    except Exception:  # noqa: BLE001 - not asked is not an answer
        return None
    return r.status_code == 200


async def check_scheduled_post(platform: str, row_id: str, *, timeout: float = 25) -> dict[str, Any] | None:
    """Ask the skill about one scheduled post. None when it could not be asked."""
    from tce.settings import settings

    if platform not in TABLES or not row_id:
        return None
    cwd = Path(settings.production_skills_dir) / SKILLS[platform]
    if not (cwd / "dist" / "lib" / "supabase.js").is_file():
        return None
    try:
        proc = await asyncio.create_subprocess_exec(
            "node", "-e", STATUS_JS, TABLES[platform], row_id, cwd=str(cwd),
            stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError:
        return None
    try:
        out, _ = await asyncio.wait_for(proc.communicate(), timeout)
    except TimeoutError:
        proc.kill()
        return None
    if proc.returncode != 0:
        return None
    probe = read_probe(out.decode(errors="replace"))
    if probe is None:
        return None
    public = None
    row = probe.get("row") or {}
    if platform == "youtube" and row.get("youtube_video_id") and row.get("status") not in ("failed", "canceled", "published"):
        public = await youtube_is_public(row["youtube_video_id"])
    return scheduled_state(platform, probe, public)
