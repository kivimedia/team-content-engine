"""The trending video studio inside the hook studio (T-25711).

Once a day at most (or when he asks again), TCE looks up this week's most watched
short videos in his field on YouTube and ranks them by views per hour. Each one is
listed with its title, channel, views and a link. "Consider as a hook" puts it on
the hook library's list of new hooks to prove: a hook joins the library only after
its proof clip renders on one of his own takes, as the first ten did.

Only videos in his field are listed (T-26418): each search leaves sport out and every
video must pass in_field(), so a football clip that says "AI" or "coach" never shows
under "in your field". Each one shows YouTube's stills and plays in place on a tap.

What it does not do, said on the page too: TCE reads the title and the numbers, not
the picture, so it does not claim which visual opening a video uses.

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
from tce.services.youtube_demand import YT_BASE, YouTubeDemandService
from tce.settings import settings

logger = structlog.get_logger()

FRESH_FOR = timedelta(hours=20)
SHOW = 12
# T-26418: his field is coaches and owners of event businesses (entertainers, balloon
# artists, party and wedding businesses) growing with AI. The old list was the six
# coaching demand queries; with order=viewCount YouTube's loose match on "AI" and
# "coach" let football win (Mbappe, a Vietnamese coach, Pittsburgh's head coach). Each
# query now leaves sport out, and every video still has to pass in_field() below.
_NOT_SPORT = " -football -soccer -nfl -nba -sports"
QUERIES = (
    "coaching business tips" + _NOT_SPORT,
    "AI for coaches" + _NOT_SPORT,
    "business owner tips" + _NOT_SPORT,
    "event business owner" + _NOT_SPORT,
    "party entertainer business" + _NOT_SPORT,
    "balloon artist business" + _NOT_SPORT,
)  # 100 quota units each: six a day of 10,000
FIELD_VERSION = 3  # a saved list from before the field check is looked up again

# Sports, gaming, music, film: never his field, whatever the title says.
_OFF_CATEGORIES = {"1", "10", "17", "20"}
_SPORT = re.compile(
    r"\b(football|soccer|futbol|nfl|nba|mlb|nhl|fifa|ufc|wwe|world ?cup|premier league|la ?liga|champions league|"
    r"basketball|baseball|hockey|cricket|rugby|tennis|golf|boxing|touchdown|quarterback|head coach|"
    r"offensive coordinator|defensive coordinator|goalkeeper|striker|mbapp[eé]|messi|ronaldo|vini(cius)?|"
    r"bongda|v-?league)\b",
    re.I,
)
_FIELD = re.compile(
    r"\b(coach(es|ing)? (business|clients?|program|offer)|business coach(es|ing)?|life coach(es|ing)?|"
    r"coaching|coaches|entrepreneurs?|solopreneurs?|small business(es)?|business owners?|"
    r"(my|your|our|a|the) business|clients?|customers?|marketing|sales|pricing|lead(s| generation)|"
    r"events? (business|planner|planning|pro)|event decor|entertainers?|magicians?|balloon(s|ist|ists)?|"
    r"party (business|entertainer|rental)|wedding (dj|business|planner)|\bdj business|face paint(er|ing)|"
    r"side hustle|startup|founder)\b",
    re.I,
)


def _foreign(title: str) -> bool:
    """Mostly letters outside English's alphabet (the Vietnamese football title)."""
    letters = [c for c in title if c.isalpha()]
    if not letters:
        return False
    return sum(1 for c in letters if ord(c) > 0x7F) / len(letters) > 0.12


def in_field(video: dict[str, Any]) -> bool:
    """True only for a video that is plainly about his field: never sport, never a
    title mostly in another alphabet, and naming the field in its title, tags or
    description. A list labeled "in your field" shows nothing that fails this."""
    title = str(video.get("title") or "")
    language = str(video.get("language") or "").lower()
    if language and not language.startswith("en"):
        return False
    if str(video.get("category_id") or "") in _OFF_CATEGORIES:
        return False
    tags = " ".join(str(t) for t in video.get("tags") or [])
    text = " ".join([title, tags, str(video.get("description") or "")])
    if _SPORT.search(text.replace("#", " ")):
        return False
    if _foreign(title):
        return False
    return bool(_FIELD.search(text.replace("#", " ")))


def _now() -> datetime:
    return datetime.now(UTC)


KEY_NAMES = ("TCE_YOUTUBE_API_KEY", "YOUTUBE_API_KEY")
QUOTA_REASONS = {
    "quotaExceeded",
    "dailyLimitExceeded",
    "rateLimitExceeded",
    "userRateLimitExceeded",
}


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


async def _search_shorts(
    key: str, query: str, days: int = 7, *, language: str = "en", region: str | None = None
) -> list[str]:
    params = {
        "part": "snippet",
        "type": "video",
        "videoDuration": "short",
        "order": "viewCount",
        "publishedAfter": (_now() - timedelta(days=days)).isoformat(timespec="seconds"),
        "q": query,
        "maxResults": 10,
        "relevanceLanguage": language,
        "key": key,
        **({"regionCode": region} if region else {}),
    }
    async with httpx.AsyncClient(timeout=15) as client:
        resp = await client.get(f"{YT_BASE}/search", params=params)
        resp.raise_for_status()
        data = resp.json()
    return [i["id"]["videoId"] for i in data.get("items", []) if i.get("id", {}).get("videoId")]


def _matches_workspace(video: dict, ctx: dict) -> bool:
    if ctx["profile"] == "owner" and not ctx.get("queries"):
        return in_field(video)
    language = str(video.get("language") or "").lower()
    if language and not language.startswith(ctx["language"]):
        return False
    text = " ".join(str(video.get(k) or "") for k in ("title", "tags", "description")).casefold()
    ignored = {
        "what",
        "about",
        "your",
        "with",
        "that",
        "from",
        "more",
        "real",
        "latest",
        "this",
        "business",
    }
    words = [
        w
        for q in ctx.get("queries") or []
        for w in re.findall(r"[^\W\d_]{3,}", q.casefold())
        if w not in ignored
    ]
    return any(w in text for w in words)


def failure_state(exc: Exception) -> str:
    reason = _reason(exc)
    if (
        reason in QUOTA_REASONS
        or getattr(getattr(exc, "response", None), "status_code", None) == 429
    ):
        return "quota"
    if reason in {"keyInvalid", "accessNotConfigured", "forbidden", "ipRefererBlocked"}:
        return "refused"
    return "unavailable"


async def look(ws: uuid.UUID, *, again: bool = False, context: dict | None = None) -> dict:
    ctx = context or {"profile": "owner", "language": "en", "queries": []}
    language, region = ctx["language"], ctx.get("region")
    queries = ctx.get("queries") or (list(QUERIES) if ctx.get("profile") == "owner" else [])
    field_key = [language, region, queries]
    saved = library.read_store(ws).get("trending") or {}
    if saved.get("field_key") != field_key and not (
        not saved.get("field_key") and ctx.get("profile") == "owner" and not ctx.get("queries")
    ):
        saved = {}

    def page(state, **extra):
        return _page(ws, {**saved, "state": state, **extra}, context=ctx)

    if not queries:
        return page("no_focus")
    if not again and saved.get("field") == FIELD_VERSION and saved.get("at"):
        try:
            if _now() - datetime.fromisoformat(saved["at"]) < FRESH_FOR:
                return page(saved.get("state", "ok"))
        except (ValueError, TypeError):
            pass
    key = youtube_key()
    if not key:
        return page("no_key")
    found: dict[str, str] = {}
    errors = []
    for query in queries[:6]:
        try:
            kwargs = {"language": language, "region": region} if language != "en" or region else {}
            for vid in await _search_shorts(key, query, **kwargs):
                found.setdefault(vid, query)
        except Exception as exc:
            errors.append(failure_state(exc))
            logger.info(
                "hooks.trending_search_failed", error=type(exc).__name__, reason=_reason(exc)
            )
            if errors[-1] == "refused":
                break
    if not found:
        if errors:
            return page(errors[-1])
        stats = []
    else:
        service = YouTubeDemandService(api_key=key, raise_on_error=True)
        try:
            stats = await service.fetch_video_stats(list(found))
        except Exception as exc:
            return page(failure_state(exc))
    kept = sorted(
        (v for v in stats if _matches_workspace(v, ctx)),
        key=lambda v: v.get("views_per_hour", 0),
        reverse=True,
    )
    videos = [
        {
            "video_id": v["video_id"],
            "title": v.get("title", ""),
            "channel": v.get("channel", ""),
            "url": f"https://www.youtube.com/shorts/{v['video_id']}",
            "views": v.get("views", 0),
            "views_per_hour": round(v.get("views_per_hour", 0)),
            "hours_old": v.get("hours_old"),
            "query": found[v["video_id"]],
            "category_id": v.get("category_id", ""),
            "language": v.get("language", ""),
        }
        for v in kept[:SHOW]
    ]
    fresh = {
        "state": "ok" if videos else "none",
        "at": _now().isoformat(timespec="seconds"),
        "field": FIELD_VERSION,
        "field_key": field_key,
        "custom": ctx.get("profile") != "owner" or bool(ctx.get("queries")),
        "region": region,
        "partial": bool(errors),
        "language": language,
        "videos": videos,
    }
    if not videos and errors:
        return page(errors[-1])
    await library.save_trending(ws, fresh)
    return _page(ws, fresh, context=ctx)


def _page(ws: uuid.UUID, trending: dict[str, Any], context: dict | None = None) -> dict[str, Any]:
    proposals = library.read_store(ws).get("proposals") or []
    considered = {p.get("video_id") for p in proposals}
    # A list saved before the field check (or shown while YouTube refuses) is held to
    # the same rule: never a football clip under "in your field".
    shown = [
        v for v in trending.get("videos") or [] if trending.get("custom") or _shown_in_field(v)
    ]
    trending = {**trending, "videos": shown}
    state = trending.get("state") or ("ok" if shown else "none")
    if state == "ok" and not shown:
        state = "none"
    said = {
        "no_focus": "Add an audience source or configure research queries for this workspace to search its field.",
        "unavailable": "YouTube could not be reached. Try again. Saved observations keep their original date.",
        "ok": f"{len(trending.get('videos') or [])} short videos in your field, ranked by average views per hour since publication.",
        "no_key": "TCE has no YouTube key yet, so it cannot look up trending videos.",
        "quota": "YouTube refused today's lookups (the free daily allowance is used up). It looks again tomorrow.",
        "refused": "YouTube did not accept the key TCE uses, so nothing was looked up.",
        "none": "YouTube found no short videos in your field this week.",
    }[state]
    return {
        "state": state,
        "said": said,
        "region": trending.get("region"),
        "cached": state != "ok" and bool(shown),
        "partial": trending.get("partial", False),
        "at": trending.get("at"),
        "videos": [
            {
                **v,
                "considered": v.get("video_id") in considered,
                # T-26418, Ziv: "Show vidoes of those trending". The card plays YouTube's
                # stills and opens the video in place, as the Trends page does.
                "frames": [
                    f"https://i.ytimg.com/vi/{v.get('video_id')}/hq{n}.jpg" for n in (1, 2, 3)
                ],
                "embed": f"https://www.youtube-nocookie.com/embed/{v.get('video_id')}?autoplay=1&playsinline=1&rel=0",
            }
            for v in shown
        ],
        "proposals": proposals,
        "note": "TCE reads each video's title and numbers, not its picture, so it does not say which visual opening it uses. "
        "Consider as a hook puts it on the list to prove on one of your takes.",
    }


def _shown_in_field(video: dict[str, Any]) -> bool:
    """A saved video passes when it is not plainly off the field. Old saves carry only
    the title and channel, so the sport and alphabet checks apply, not the field words."""
    title = str(video.get("title") or "")
    if str(video.get("category_id") or "") in _OFF_CATEGORIES:
        return False
    language = str(video.get("language") or "").lower()
    if language and not language.startswith("en"):
        return False
    return not _SPORT.search(title.replace("#", " ")) and not _foreign(title)


async def consider(ws: uuid.UUID, video_id: str) -> dict[str, Any]:
    saved = library.read_store(ws).get("trending") or {}
    video = next((v for v in saved.get("videos") or [] if v.get("video_id") == video_id), None)
    if video is None:
        raise library.HookError(
            "not_trending", "That video is not on this week's trending list.", status=404
        )
    await library.add_proposal(
        ws,
        {
            "video_id": video_id,
            "title": video.get("title", ""),
            "url": video.get("url", ""),
            "state": "waiting for a proof clip on one of your takes",
        },
    )
    return _page(ws, saved)


# T-25834: real videos in a trend format, as its examples. A format lives longer than a
# week's news, so the look goes back FORMAT_DAYS; one query (100 units), on tap, 20 h cache.
FORMAT_DAYS = 45
FORMAT_SHOW = 6


async def format_examples(
    ws: uuid.UUID, format_id: str, *, again: bool = False, context: dict | None = None
) -> dict[str, Any]:
    """The most watched recent short videos in this format, from the saved list when fresh."""
    from tce.hooks import format_library
    from tce.hooks.formats import BY_ID

    fmt = BY_ID.get(format_id)
    if fmt is None:
        raise library.HookError("unknown_format", "That format is not in the studio.", status=404)
    saved = (library.read_store(ws).get("format_examples") or {}).get(format_id) or {}
    ctx = context or {"language": "en", "profile": "owner", "queries": []}
    query = fmt.example_query
    if ctx.get("profile") != "owner" and ctx.get("queries"):
        query = f"{fmt.name} {ctx['queries'][0]}"[:160]
    market = [ctx.get("language") or "en", ctx.get("region"), query]
    if saved.get("market", market) != market:
        saved = {}

    if saved.get("at") and not again:
        try:
            if _now() - datetime.fromisoformat(saved["at"]) < FRESH_FOR:
                return _examples_page(fmt, saved)
        except ValueError:
            pass
    key = youtube_key()
    if not key:
        return _examples_page(
            fmt, {"state": "no_key", "videos": saved.get("videos") or [], "at": saved.get("at")}
        )
    try:
        ids = await _search_shorts(
            key,
            query,
            days=FORMAT_DAYS,
            **({"language": market[0], "region": market[1]} if market[:2] != ["en", None] else {}),
        )
    except Exception as exc:  # said plainly; the saved list stays
        reason = _reason(exc)
        logger.info(
            "hooks.format_examples_failed",
            format=format_id,
            error=type(exc).__name__,
            reason=reason,
        )
        state = failure_state(exc)
        return _examples_page(
            fmt, {"state": state, "videos": saved.get("videos") or [], "at": saved.get("at")}
        )
    if not ids:
        return _examples_page(
            fmt, {"state": "none", "videos": saved.get("videos") or [], "at": saved.get("at")}
        )
    try:
        stats = await YouTubeDemandService(api_key=key, raise_on_error=True).fetch_video_stats(ids)
    except Exception as exc:
        return _examples_page(fmt, {**saved, "state": failure_state(exc)})
    stats.sort(key=lambda v: v.get("views", 0), reverse=True)
    videos = [
        {
            "video_id": v["video_id"],
            "title": v.get("title", ""),
            "channel": v.get("channel", ""),
            "url": f"https://www.youtube.com/shorts/{v['video_id']}",
            "views": v.get("views", 0),
            "hours_old": v.get("hours_old"),
        }
        for v in stats[:FORMAT_SHOW]
    ]
    fresh = {
        "state": "ok" if videos else "none",
        "videos": videos,
        "at": _now().isoformat(timespec="seconds"),
        "market": market,
    }
    await format_library.save_examples(ws, format_id, fresh)
    return _examples_page(fmt, fresh)


def _examples_page(fmt: Any, found: dict[str, Any]) -> dict[str, Any]:
    state = found.get("state") or ("ok" if found.get("videos") else "none")
    count = len(found.get("videos") or [])
    said = {
        "unavailable": "YouTube could not be reached. Try again; saved examples keep their original date.",
        "ok": f"{count} short videos in this format, the most watched of the last {FORMAT_DAYS} days.",
        "no_key": "TCE has no YouTube key yet, so it cannot look up examples.",
        "quota": "YouTube refused the lookup (the free daily allowance is used up). Try again tomorrow.",
        "refused": "YouTube did not accept the key TCE uses, so nothing was looked up.",
        "none": f"YouTube found no short videos in this format in the last {FORMAT_DAYS} days.",
    }[state]
    return {
        "format_id": fmt.id,
        "state": state,
        "said": said,
        "at": found.get("at"),
        "videos": found.get("videos") or [],
        "note": "Found by searching YouTube for the format's words. TCE reads titles and numbers, not the picture.",
    }
