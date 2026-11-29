"""The trending video studio inside the hook studio (T-25711).

Once a day at most (or when he asks again), TCE looks up this week's most watched
short videos in his field on YouTube and ranks them by views per hour. Each one is
listed with its title, channel, views and a link. "Consider as a hook" puts it on
the hook library's list of new hooks to prove: a hook joins the library only after
its proof clip renders on one of his own takes, as the first ten did.

What it does not do, said on the page too: TCE reads the title and the numbers, not
the picture, so it does not claim which visual opening a video uses.

T-26419 (Ziv, 29-Nov-2026, "Show vidoes of those trending"): each video carries
YouTube's three stills and a privacy embed, so the page plays it in place. And the
list keeps to his field. Asked with order=viewCount, YouTube dropped relevance and
returned the most watched shorts matching any one word: "AI for coaches" brought 9
sports clips out of 12 ("coach" is a sports coach too, "ai" is Italian and
Vietnamese). Now the search asks for relevance, with sports words excluded, and
the views-per-hour ranking runs only over the videos that pass in_field().

Without a YouTube key (TCE's settings, or one of the key files its settings name)
it says so and looks up nothing. A key YouTube turns down is said as that, not as the
day's allowance.
"""

from __future__ import annotations

import re
import uuid
from pathlib import Path
from datetime import UTC, datetime, timedelta
from typing import Any

import httpx
import structlog

from tce.hooks import library
from tce.services.youtube_demand import DEFAULT_QUERIES, YT_BASE, YouTubeDemandService
from tce.settings import settings

logger = structlog.get_logger()

FRESH_FOR = timedelta(hours=20)
SHOW = 12
QUERIES = tuple(DEFAULT_QUERIES["coaching"])  # 100 quota units each: six a day of 10,000
# A saved list from before the field check (T-26419) is looked up again, not shown.
LIST_VERSION = 2
# YouTube's search NOT operator: the sports clips the word "coach" pulls in.
NOT_SPORTS = " -football -soccer -nfl -nba -sports"
PER_QUERY = 25  # same 100 units as 10; the field check needs room to drop some

# A sports clip, whatever it was found by. Word matches, case-insensitive.
_SPORTS = re.compile(
    r"(?<![\w-])(?:sports?|football|soccer|f[uú]tbol|calcio|b[oó]ng\s*[dđ][aá]|bongda\w*|nfl|nba|mlb|nhl|ncaa|ufc|mma|"
    r"fifa|uefa|basketball|baseball|hockey|rugby|cricket|tennis|golf\w*|boxing|wrestling|athletes?|olympics?|"
    r"quarterback|touchdowns?|playoffs?|super\s*bowl|world\s*cup|worldcup|premier\s+league|champions\s+league|"
    r"la\s+liga|serie\s+a|bundesliga|head\s+coach|locker\s+room|striker|midfielder|goalkeeper|workouts?|gym|squats?|"
    r"steelers|packers|chiefs|cowboys|patriots|49ers|ravens|bengals|broncos|raiders|chargers|vikings|seahawks|"
    r"buccaneers|texans|colts|jaguars|commanders|celtics|lakers|knicks|mavericks|nuggets|sixers|76ers|raptors|"
    r"clippers|timberwolves|liverpool|arsenal|chelsea|barcelona|bar[cç]a|real\s+madrid|juventus|bayern|psg|"
    r"lazio|man\s+utd|manchester\s+(?:united|city)|tottenham|mbapp[eé]|messi|ronaldo|haaland|lebron|aaron\s+rodgers)"
    r"(?![\w-])",
    re.IGNORECASE,
)
# His field: AI for coaches and business owners. A video counts when it says so.
_FIELD = re.compile(
    r"(?<![\w-])(?:business(?:es)?|entrepreneurs?|solopreneurs?|founders?|startups?|mvp|saas|clients?|customers?|"
    r"sales|marketing|marketers?|courses?|course\s+creators?|agency|agencies|automat(?:e|es|ed|ion|ions|ing)|"
    r"workflows?|chatgpt|gpt|openai|claude|gemini|copilot|n8n|zapier|prompts?|ai\s+agents?|income|revenue|"
    r"funnels?|offers?|leads?|creators?|for\s+coaches|coaching\s+(?:business|app|clients|program|practice|assistant)|"
    r"ai[-\s]+(?:coach(?:es|ing)?|powered|tools?|assistants?)|websites?|linkedin|instagram|social\s+media|get\s+paid)"
    r"(?![\w-])",
    re.IGNORECASE,
)


def in_field(video: dict[str, Any]) -> bool:
    """True when a found video is about his field and not a sports clip or another language."""
    if str(video.get("category_id") or "") == "17":  # YouTube's own Sports category
        return False
    language = str(video.get("language") or "").lower()
    if language and not language.startswith("en"):
        return False
    text = " ".join([str(video.get("title") or ""), str(video.get("description") or ""),
                     " ".join(str(t) for t in video.get("tags") or [])])
    if _SPORTS.search(text):
        return False
    return bool(_FIELD.search(text))


def watchable(video_id: str) -> dict[str, Any]:
    """YouTube's stills from the start, middle and end, and the privacy embed that plays it in place."""
    return {
        "frames": [f"https://i.ytimg.com/vi/{video_id}/hq{n}.jpg" for n in (1, 2, 3)],
        "embed": f"https://www.youtube-nocookie.com/embed/{video_id}?autoplay=1&playsinline=1&rel=0",
    }


def _now() -> datetime:
    return datetime.now(UTC)


KEY_NAMES = ("TCE_YOUTUBE_API_KEY", "YOUTUBE_API_KEY")
QUOTA_REASONS = {"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded", "userRateLimitExceeded"}


def youtube_key() -> str:
    """TCE's own key first, then the first key file that holds one. Never logged."""
    if settings.youtube_api_key:
        return settings.youtube_api_key
    for name in (settings.youtube_key_files or "").split(","):
        name = name.strip()
        if not name:
            continue
        try:
            lines = Path(name).read_text(encoding="utf-8").splitlines()
        except OSError:
            continue
        found = {}
        for line in lines:
            line = line.strip()
            if line.startswith("export "):
                line = line[7:].lstrip()
            k, sep, v = line.partition("=")
            if sep and k.strip() in KEY_NAMES:
                v = v.strip().strip('"').strip("'")
                if v:
                    found.setdefault(k.strip(), v)
        for k in KEY_NAMES:
            if found.get(k):
                return found[k]
    return ""


def _reason(exc: Exception) -> str:
    """YouTube's own reason word for a refusal (quotaExceeded, keyInvalid, ...)."""
    resp = getattr(exc, "response", None)
    try:
        return str(resp.json()["error"]["errors"][0]["reason"])
    except Exception:  # noqa: BLE001 - no body, not JSON, other shape
        return ""


async def _search_shorts(key: str, query: str, days: int = 7, *, order: str = "viewCount",
                         limit: int = 10) -> list[str]:
    params = {
        "part": "snippet", "type": "video", "videoDuration": "short", "order": order,
        "publishedAfter": (_now() - timedelta(days=days)).isoformat(timespec="seconds"),
        "q": query, "maxResults": limit, "relevanceLanguage": "en", "key": key,
    }
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.get(f"{YT_BASE}/search", params=params)
        resp.raise_for_status()
        data = resp.json()
    return [i["id"]["videoId"] for i in data.get("items", []) if i.get("id", {}).get("videoId")]


async def look(ws: uuid.UUID, *, again: bool = False) -> dict[str, Any]:
    """This week's trending short videos, from the saved list when it is fresh."""
    saved = library.read_store(ws).get("trending") or {}
    if saved.get("at") and not again and saved.get("v") == LIST_VERSION:
        try:
            if _now() - datetime.fromisoformat(saved["at"]) < FRESH_FOR:
                return _page(ws, saved)
        except ValueError:
            pass
    key = youtube_key()
    if not key:
        return _page(ws, {"state": "no_key", "videos": saved.get("videos") or [], "at": saved.get("at")})
    found: dict[str, str] = {}
    failed = 0
    refused = 0
    for query in QUERIES:
        try:
            for vid in await _search_shorts(key, query + NOT_SPORTS, order="relevance", limit=PER_QUERY):
                found.setdefault(vid, query)
        except Exception as exc:  # the rest of the queries still count
            failed += 1
            reason = _reason(exc)
            if reason and reason not in QUOTA_REASONS:
                refused += 1
            logger.info("hooks.trending_search_failed", query=query, error=type(exc).__name__, reason=reason)
            if refused:
                break  # a key YouTube turns down is turned down for every query
    if not found:
        state = "refused" if refused else ("quota" if failed else "none")
        return _page(ws, {"state": state, "videos": saved.get("videos") or [], "at": saved.get("at")})
    stats = await YouTubeDemandService(api_key=key).fetch_video_stats(list(found))
    stats = [v for v in stats if in_field(v)]
    stats.sort(key=lambda v: v.get("views_per_hour", 0), reverse=True)
    videos = [
        {
            "video_id": v["video_id"], "title": v.get("title", ""), "channel": v.get("channel", ""),
            "url": f"https://www.youtube.com/shorts/{v['video_id']}", "views": v.get("views", 0),
            "views_per_hour": round(v.get("views_per_hour", 0)), "hours_old": v.get("hours_old"),
            "query": found.get(v["video_id"], ""),
        }
        for v in stats[:SHOW]
    ]
    fresh = {"state": "ok" if videos else "none", "videos": videos, "at": _now().isoformat(timespec="seconds"),
             "v": LIST_VERSION}
    await library.save_trending(ws, fresh)
    return _page(ws, fresh)


def _page(ws: uuid.UUID, trending: dict[str, Any]) -> dict[str, Any]:
    proposals = library.read_store(ws).get("proposals") or []
    considered = {p.get("video_id") for p in proposals}
    # A list saved before the field check is checked by its titles when it is all there is.
    shown = [v for v in trending.get("videos") or [] if trending.get("v") == LIST_VERSION or in_field(v)]
    trending = {**trending, "videos": shown}
    state = trending.get("state") or ("ok" if shown else "none")
    if state == "ok" and not shown:
        state = "none"
    said = {
        "ok": f"{len(trending.get('videos') or [])} short videos in your field, most watched per hour this week.",
        "no_key": "TCE has no YouTube key yet, so it cannot look up trending videos.",
        "quota": "YouTube refused today's lookups (the free daily allowance is used up). It looks again tomorrow.",
        "refused": "YouTube did not accept the key TCE uses, so nothing was looked up.",
        "none": "YouTube found no short videos in your field this week.",
    }[state]
    return {
        "state": state,
        "said": said,
        "at": trending.get("at"),
        "videos": [{**v, **watchable(str(v.get("video_id") or "")), "considered": v.get("video_id") in considered}
                   for v in trending.get("videos") or []],
        "proposals": proposals,
        "note": "Sports clips and videos in other languages are left out. "
                "TCE reads each video's title and numbers, not its picture, so it does not say which visual opening it uses. "
                "Consider as a hook puts it on the list to prove on one of your takes.",
    }


async def consider(ws: uuid.UUID, video_id: str) -> dict[str, Any]:
    saved = library.read_store(ws).get("trending") or {}
    video = next((v for v in saved.get("videos") or [] if v.get("video_id") == video_id), None)
    if video is None:
        raise library.HookError("not_trending", "That video is not on this week's trending list.", status=404)
    await library.add_proposal(ws, {
        "video_id": video_id, "title": video.get("title", ""), "url": video.get("url", ""),
        "state": "waiting for a proof clip on one of your takes",
    })
    return _page(ws, saved)


# T-25834: real videos in a trend format, as its examples. A format lives longer than a
# week's news, so the look goes back FORMAT_DAYS; one query (100 units), on tap, 20 h cache.
FORMAT_DAYS = 45
FORMAT_SHOW = 6


async def format_examples(ws: uuid.UUID, format_id: str, *, again: bool = False) -> dict[str, Any]:
    """The most watched recent short videos in this format, from the saved list when fresh."""
    from tce.hooks import format_library
    from tce.hooks.formats import BY_ID

    fmt = BY_ID.get(format_id)
    if fmt is None:
        raise library.HookError("unknown_format", "That format is not in the studio.", status=404)
    saved = (library.read_store(ws).get("format_examples") or {}).get(format_id) or {}
    if saved.get("at") and not again:
        try:
            if _now() - datetime.fromisoformat(saved["at"]) < FRESH_FOR:
                return _examples_page(fmt, saved)
        except ValueError:
            pass
    key = youtube_key()
    if not key:
        return _examples_page(fmt, {"state": "no_key", "videos": saved.get("videos") or [], "at": saved.get("at")})
    try:
        ids = await _search_shorts(key, fmt.example_query, days=FORMAT_DAYS)
    except Exception as exc:  # said plainly; the saved list stays
        reason = _reason(exc)
        logger.info("hooks.format_examples_failed", format=format_id, error=type(exc).__name__, reason=reason)
        state = "refused" if reason and reason not in QUOTA_REASONS else "quota"
        return _examples_page(fmt, {"state": state, "videos": saved.get("videos") or [], "at": saved.get("at")})
    if not ids:
        return _examples_page(fmt, {"state": "none", "videos": saved.get("videos") or [], "at": saved.get("at")})
    stats = await YouTubeDemandService(api_key=key).fetch_video_stats(ids)
    stats.sort(key=lambda v: v.get("views", 0), reverse=True)
    videos = [
        {
            "video_id": v["video_id"], "title": v.get("title", ""), "channel": v.get("channel", ""),
            "url": f"https://www.youtube.com/shorts/{v['video_id']}", "views": v.get("views", 0),
            "hours_old": v.get("hours_old"),
        }
        for v in stats[:FORMAT_SHOW]
    ]
    fresh = {"state": "ok", "videos": videos, "at": _now().isoformat(timespec="seconds")}
    await format_library.save_examples(ws, format_id, fresh)
    return _examples_page(fmt, fresh)


def _examples_page(fmt: Any, found: dict[str, Any]) -> dict[str, Any]:
    state = found.get("state") or ("ok" if found.get("videos") else "none")
    count = len(found.get("videos") or [])
    said = {
        "ok": f"{count} short videos in this format, the most watched of the last {FORMAT_DAYS} days.",
        "no_key": "TCE has no YouTube key yet, so it cannot look up examples.",
        "quota": "YouTube refused the lookup (the free daily allowance is used up). Try again tomorrow.",
        "refused": "YouTube did not accept the key TCE uses, so nothing was looked up.",
        "none": f"YouTube found no short videos in this format in the last {FORMAT_DAYS} days.",
    }[state]
    return {
        "format_id": fmt.id, "state": state, "said": said, "at": found.get("at"),
        "videos": found.get("videos") or [],
        "note": "Found by searching YouTube for the format's words. TCE reads titles and numbers, not the picture.",
    }
