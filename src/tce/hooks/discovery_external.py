"""Owner research from public playback. No network requests, media or client information."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta

from tce.hooks import formats
from tce.hooks.discovery_trials import spoken_example

HANDLE = r"[\w.-]{1,80}"
# Accept only the public post itself, never arbitrary paths, redirects or tracking parameters.
POSTS = {
    "instagram": rf"(?:www\.)?instagram\.com/(?:(?P<handle>{HANDLE})/)?reel/(?P<id>[\w-]{{6,32}})/?",
    "tiktok": rf"(?:www\.)?tiktok\.com/@(?P<handle>{HANDLE})/video/(?P<id>[0-9]{{15,22}})/?",
    "youtube": (
        r"(?:(?:www\.)?youtube\.com/(?:shorts/|watch\?v=)|youtu\.be/)"
        r"(?P<id>[a-zA-Z0-9_-]{11})/?"
    ),
}


def _post(url: str, creator: str) -> tuple[str, str]:
    if not isinstance(url, str) or not isinstance(creator, str):
        raise ValueError("Supply a public post link and creator handle.")
    if not re.fullmatch(HANDLE, creator) or not re.search(r"\w", creator):
        raise ValueError("Supply one consistent public handle for the creator.")
    for platform, pattern in POSTS.items():
        found = re.fullmatch("https://" + pattern, url)
        if found:
            handle = found.groupdict().get("handle")
            if handle and handle.casefold() != creator.casefold():
                raise ValueError("Post and creator disagree.")
            return platform, found["id"]
    raise ValueError("Use a canonical public Instagram Reel, TikTok video or YouTube URL.")


def _metrics(item: dict, platform: str, vid: str, observed: date) -> dict:
    fields = {"views", "views_date", "views_source", "median_views", "comparison_count"}
    if not fields.intersection(item):
        return {"views": None}
    views, source = item["views"], item["views_source"]
    if type(views) is not int or not 0 <= views <= 10**12:
        raise ValueError("Use the public count, or omit all reach fields.")
    creator = item["creator"]
    known = {
        f"https://shorti.ai/en/v/{platform}_{vid}",
        "https://gimmethesauce.com/viral-formats",
    }
    if platform == "instagram":
        known.update(
            {
                "https://viralspot.ai/profile_audit/" + creator,
                "https://www.contentcopilot.so/playbook/" + creator,
            }
        )
    if source not in known and _post(source, creator) != (platform, vid):
        raise ValueError("The reach source must identify the reviewed example.")
    stamp = date.fromisoformat(item["views_date"])
    if not timedelta(0) <= observed - stamp < timedelta(days=28):
        raise ValueError("Use a recent dated snapshot.")
    result = {"views": views, "views_date": stamp.isoformat(), "views_source": source}
    if "median_views" in item or "comparison_count" in item:
        median, count = item["median_views"], item["comparison_count"]
        if type(median) is not int or type(count) is not int or median < 1 or count < 3:
            raise ValueError("Use a documented median of at least three posts.")
        result.update(median_views=median, comparison_count=count)
    return result


def prepare(item: dict, at: datetime, candidate) -> dict:
    """Validate structured observations. Store only the allowlisted public fields."""
    if not isinstance(item, dict) or item.get("watched") is not True:
        raise ValueError("Watch the example before importing it.")
    observed = datetime.fromisoformat(item["observed_at"])
    if observed.tzinfo is None or not timedelta(0) <= at - observed < timedelta(days=7):
        raise ValueError("Use a current, timezone-aware observation.")
    observed = observed.astimezone(UTC)
    platform, vid = _post(item["url"], item["creator"])
    fid = item["format_id"]
    if fid not in formats.BY_ID and not candidate(item):
        raise ValueError("Use a known or consistently named candidate format.")
    name = formats.BY_ID[fid].name if fid in formats.BY_ID else item["format_name"].strip()
    notes = {}
    for field in ("opening", "proof", "next_step"):
        text = item.get(field)
        if not isinstance(text, str) or not 8 <= len(text.strip()) <= 280 or "://" in text:
            raise ValueError("Describe opening, proof and next step in original words.")
        notes[field] = text.strip()
    if "trial_lines" in item:
        notes["trial_lines"] = spoken_example(item["trial_lines"])
    return {
        "platform": platform,
        "video_id": vid if platform == "youtube" else f"{platform}-{vid}",
        "channel": item["creator"],
        "channel_id": "creator-" + item["creator"].casefold(),
        "title": name,
        "url": item["url"],
        "observed_at": observed.isoformat(),
        "observed_on": observed.date().isoformat(),
        "comparisons": [],
        "format_id": fid,
        "format_name": name,
        **_metrics(item, platform, vid, observed.date()),
        **notes,
    }


def recent(data, at, keep):
    return {
        vid: entry
        for vid, entry in data.get("external", {}).items()
        if timedelta(0) <= at - datetime.fromisoformat(entry["observed_at"]) < keep
    }


def observations(data, at, keep, week):
    return [
        dict(row, historical=at - datetime.fromisoformat(row["observed_at"]) >= week)
        for row in recent(data, at, keep).values()
    ]
