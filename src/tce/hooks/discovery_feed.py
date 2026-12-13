"""Public YouTube research only. No creator drafts, calls or customer data leave TCE."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
import json
import os
import re
import uuid

import httpx

from tce.db.workspace_filter import owner_workspace_ids, workspace_language
from tce.hooks import formats, trending
from tce.services.youtube_demand import YT_BASE
from tce.settings import settings

# Reference clips in the studio, not names guessed from a keyword search.
_BUSINESS_CHANNELS = {
    "@R2RMarketingChesapeake",
    "@DreaLinasworld",
    "@MountainValleyPainting",
    "@DecorbyJess",
    "@MagicalKatrina",
    "@TurquoiseSkyEvents",
    "@bashifyeventco",
    "@jeredwilliams",
    "@sarahohappy",
    "@matt_goes",
}
SEEDS = tuple(
    ref.video_id for fmt in formats.FORMATS for ref in fmt.real if ref.channel in _BUSINESS_CHANNELS
)
OWNER_QUERIES = (
    "event planner booking tips",
    "how to book coaching clients",
    "balloon business pricing",
    "AI for small business workflow",
)
# Half the owner's search slots keep following buyers, half seek repeatable
# ways of telling stories across industries. Nothing here names a client.
STORY_QUERIES = (
    "small business skit two characters",
    "tier list ranking products",
    "guess the price challenge",
    "one product three tests",
    "viral video formats breakdown",
    "same hook different niches",
    "behind the scenes transformation",
    "if I started from scratch",
)
MAX_WORKSPACES = 4
MAX_SEARCHES = 2
MAX_CHANNELS = 16
MAX_CALLS = 32  # includes searches, all reads and any failed HTTP request
VIDEO_ID = re.compile(r"[A-Za-z0-9_-]{11}")
CHANNEL_ID = re.compile(r"UC[A-Za-z0-9_-]{22}")
DURATION = re.compile(r"PT(?:(\d+)M)?(?:(\d+)S)?")
# A vague mention of a business owner, an endorsement or a celebrity is insufficient.
BUYER = re.compile(
    r"\bprice|pricing|cost|bookings?\b|client|customer|lead|sales|quote|inquir|charg|"
    r"rebook|referral|retention|proposal|profit|package|conversion|deposit|consultation|"
    r"setup|behind the scenes|walkthrough|demos?\b|tutorial|mistakes?|how to|before and after|"
    r"automation|follow[- ]?up|marketing|workflow|sell|negotiat|strategy|closing",
    re.I,
)
NOISE = re.compile(r"\bspons(?:or|ored|orship)|celebrity|heartwarming|giveaway|prank", re.I)


@dataclass(frozen=True)
class Focus:
    workspace: uuid.UUID
    queries: tuple[str, ...]
    seeds: tuple[str, ...]
    owner: bool = True

    def matches(self, v: dict, tracked: bool, structure_search: bool = False) -> bool:
        text = v["title"] + " " + " ".join(v.get("tags", []))
        if NOISE.search(text) or trending._SPORT.search(text):
            return False
        if self.owner:
            # A search hit is only an invitation to watch. Its title never
            # establishes a match or supplies a script.
            if structure_search:
                return not trending._foreign(v["title"])
            return (
                trending.in_field(v) or (tracked and not trending._foreign(v["title"]))
            ) and bool(BUYER.search(text))
        return trending._matches_workspace(
            v,
            {
                "profile": "pilot",
                "language": workspace_language(self.workspace),
                "queries": self.queries,
            },
        )


def workspaces() -> list[Focus]:
    """Only a configured owner or a separately opted-in studio pilot with public terms."""
    owners = owner_workspace_ids()
    if not settings.owner_workspace_ids and settings.editor_default_workspace_id:
        owners = {uuid.UUID(str(settings.editor_default_workspace_id))} & owners
    scopes = [Focus(ws, OWNER_QUERIES, SEEDS) for ws in sorted(owners)]
    # Deliberately never substitute workspace notes, titles, private content or prompts here.
    pilots = {p.strip().lower() for p in settings.studio_pilot_workspaces.split(",")}
    raw = json.loads(os.environ.get("TCE_TREND_PILOTS", settings.trend_pilots or "{}"))
    if not isinstance(raw, dict):
        raise ValueError("TCE_TREND_PILOTS must map pilot workspace IDs to public search terms.")
    for key, cfg in raw.items():
        ws = uuid.UUID(key)
        if str(ws) not in pilots or ws in owners or not isinstance(cfg, dict):
            raise ValueError("Only distinct, enabled studio pilots may opt in.")
        queries = cfg.get("queries")
        seeds = cfg.get("examples", [])
        if (
            not isinstance(queries, list)
            or not 1 <= len(queries) <= 6
            or any(
                not isinstance(q, str) or not re.fullmatch(r"[\w '.,&-]{3,90}", q) or not q.strip()
                for q in queries
            )
            or not isinstance(seeds, list)
            or len(seeds) > 10
            or any(not isinstance(v, str) or not VIDEO_ID.fullmatch(v) for v in seeds)
        ):
            raise ValueError("Use public search phrases and optional YouTube example IDs.")
        scopes.append(Focus(ws, tuple(queries), tuple(seeds), False))
    if len(scopes) > MAX_WORKSPACES or len({s.workspace for s in scopes}) != len(scopes):
        raise ValueError("Choose at most four distinct workspaces per discovery installation.")
    return scopes


def _sample(item: dict, at: datetime) -> dict | None:
    snippet = item.get("snippet") or {}
    details = item.get("contentDetails") or {}
    dur = DURATION.fullmatch(str(details.get("duration", "")))
    if (
        not dur
        or not VIDEO_ID.fullmatch(str(item.get("id", "")))
        or not CHANNEL_ID.fullmatch(str(snippet.get("channelId", "")))
        or snippet.get("liveBroadcastContent", "none") != "none"
        or item.get("status", {}).get("privacyStatus") != "public"
    ):
        return None
    seconds = int(dur[1] or 0) * 60 + int(dur[2] or 0)
    if not 1 <= seconds <= 180:
        return None
    try:
        uploaded = datetime.fromisoformat(snippet["publishedAt"])
        age = at - uploaded
        views = int(item["statistics"]["viewCount"])
    except (KeyError, ValueError, TypeError):
        return None
    if not timedelta(0) < age <= timedelta(days=21) or views < 0:
        return None
    return {
        "video_id": item["id"],
        "channel_id": snippet["channelId"],
        "title": str(snippet.get("title") or "")[:180],
        "channel": str(snippet.get("channelTitle") or "")[:120],
        "views": views,
        "seconds": seconds,
        "published_at": uploaded.isoformat(),
        "observed_at": at.isoformat(timespec="seconds"),
        "language": snippet.get("defaultAudioLanguage") or snippet.get("defaultLanguage") or "",
        "category_id": snippet.get("categoryId", ""),
        "tags": snippet.get("tags", [])[:20],
        "description": str(snippet.get("description", ""))[:400],
    }


class YouTube:
    """A single bounded run. No automatic retries and no API key in a log URL."""

    def __init__(self, http: httpx.Client, key: str):
        self.http = http
        self.key = key
        self.calls = self.searches = 0
        self.tracked_playlists = set()

    def get(self, endpoint: str, **params) -> list[dict]:
        if self.calls >= MAX_CALLS or endpoint == "search" and self.searches >= MAX_SEARCHES:
            raise RuntimeError("request budget")
        self.calls += 1
        self.searches += int(endpoint == "search")
        response = self.http.get(
            f"{YT_BASE}/{endpoint}", params=params, headers={"X-Goog-Api-Key": self.key}
        )
        response.raise_for_status()
        items = response.json().get("items")
        if not isinstance(items, list):
            raise ValueError("Invalid response")
        return items

    def videos(self, ids: list[str]) -> list[dict]:
        rows = []
        for start in range(0, len(ids), 50):
            rows.extend(
                self.get(
                    "videos",
                    part="snippet,statistics,contentDetails,status",
                    id=",".join(ids[start : start + 50]),
                )
            )
        return rows

    def collect(self, focus: Focus, at: datetime) -> tuple[list[dict], int]:
        """Resolve real channel IDs anew and follow only the official uploads playlists."""
        offset = ((at.date().toordinal() // 7) * MAX_SEARCHES) % len(focus.queries)
        terms = (focus.queries[offset:] + focus.queries[:offset])[:MAX_SEARCHES]
        ids = dict.fromkeys(focus.seeds)
        structure_hits = set()
        for term in terms:
            items = self.get(
                "search",
                part="snippet",
                type="video",
                videoDuration="short",
                publishedAfter=(at - timedelta(days=7)).isoformat(timespec="seconds"),
                q=term,
                order="viewCount",
                relevanceLanguage=workspace_language(focus.workspace),
                maxResults=50,
            )
            for s in items[:50]:
                vid = (s.get("id") or {}).get("videoId", "")
                if isinstance(vid, str) and VIDEO_ID.fullmatch(vid):
                    ids[vid] = None
                    if focus.owner and term in STORY_QUERIES:
                        structure_hits.add(vid)

        first = self.videos(list(ids))
        tracked = {
            row["snippet"]["channelId"]
            for row in first
            if row.get("id") in focus.seeds
            and CHANNEL_ID.fullmatch(str(row.get("snippet", {}).get("channelId", "")))
        }
        samples: dict[str, dict] = {}

        def include(items: list[dict]) -> None:
            for item in items:
                v = _sample(item, at)
                if not v:
                    continue
                v["fits"] = focus.matches(
                    v, v["channel_id"] in tracked, v["video_id"] in structure_hits
                )
                for key in ("description", "tags", "category_id", "language"):
                    v.pop(key)
                samples[v["video_id"]] = v

        include(first)
        channels = sorted(tracked)
        channels += list(
            dict.fromkeys(
                s["channel_id"]
                for s in samples.values()
                if s["fits"] and s["channel_id"] not in tracked
            )
        )
        channels = channels[:MAX_CHANNELS]
        if not channels:
            return [], 0
        playlists = self.get("channels", part="contentDetails", id=",".join(channels))
        uploads = {}
        for ch in playlists[:MAX_CHANNELS]:
            pl = ch.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
            if ch.get("id") in channels and pl:
                uploads[ch["id"]] = pl
        wanted = {}
        for pl in uploads.values():
            for rec in self.get(
                "playlistItems", part="contentDetails", playlistId=pl, maxResults=25
            )[:25]:
                vid = rec.get("contentDetails", {}).get("videoId", "")
                if isinstance(vid, str) and VIDEO_ID.fullmatch(vid) and vid not in ids:
                    wanted[vid] = None
        include(self.videos(list(wanted)))
        self.tracked_playlists.update(uploads)
        return list(samples.values()), len(uploads)


def batches(focus: Focus, at: datetime) -> list[Focus]:
    """Cover four public topics a week, first following seeds, then finding new channels."""
    terms = focus.queries
    if focus.owner and terms == OWNER_QUERIES:
        week = at.date().toordinal() // 7
        business = (week * 2) % len(OWNER_QUERIES)
        story = (week * 2) % len(STORY_QUERIES)
        terms = OWNER_QUERIES[business : business + 2] + STORY_QUERIES[story : story + 2]
    elif len(terms) > 4:
        offset = ((at.date().toordinal() // 7) * 4) % len(terms)
        terms = (terms[offset:] + terms[:offset])[:4]
    return [
        Focus(focus.workspace, terms[i : i + 2], focus.seeds if i == 0 else (), focus.owner)
        for i in range(0, len(terms), 2)
    ]


def collect_week(http, key, focus: Focus, at: datetime) -> tuple:
    samples, channels = {}, set()
    calls = searches = 0
    partial = False
    for part in batches(focus, at):
        client = YouTube(http, key)
        try:
            rows, _ = client.collect(part, at)
        except (httpx.HTTPError, ValueError, KeyError, TypeError, RuntimeError):
            if not samples:
                raise
            partial = True
            break
        finally:
            calls += client.calls
            searches += client.searches
        channels.update(client.tracked_playlists)
        for row in rows:
            prior = samples.get(row["video_id"])
            if prior is None or (row["fits"] and not prior["fits"]):
                samples[row["video_id"]] = row
    return list(samples.values()), len(channels), calls, searches, partial
