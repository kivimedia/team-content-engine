"""Fetching: changelogs of the things Ziv already runs, plus the frontier feeds.

The feed list is the first place the old failure could return, so it is narrow on
purpose. Roughly eighty percent of it is vendor changelogs for software running
in production for Ziv or a client right now, which means an item from there
arrives with an anchor already attached. The retired `trend_scout` queried
TechCrunch funding and VentureBeat enterprise AI; none of that is reachable from
here, and `BLOCKED_HOSTS` says so out loud.

No search API. Deterministic documents only: Atom, RSS and JSON changelogs
parsed with the standard library, fetched through the same retry helper the
evidence collector uses. That keeps this path free of metered spend entirely,
which the subscription-only policy requires and which is also why the daily run
can be unattended.

Conditional requests mean a quiet feed costs a 304. And a feed that FAILS is
recorded as failing: three consecutive failures surface in health, because "no
news today" and "four feeds are down" must never look the same.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html.parser import HTMLParser
from typing import Any
from urllib.parse import parse_qs, urljoin, urlsplit
from xml.etree import ElementTree

import httpx
from sqlalchemy import select

from tce.evidence.common import EvidenceHTTPError, request_with_retries
from tce.models.news import NewsFeed, NewsItem

# Hosts that are blocked by name, with the reason kept next to them. These are
# the exact sources trend_scout used; an item can still be DISCOVERED through a
# tier-2 write-up, but the claim must come from the announcement itself.
BLOCKED_HOSTS = frozenset(
    {
        "techcrunch.com",
        "venturebeat.com",
        "theverge.com",
        "news.ycombinator.com",
        "reddit.com",
        "semafor.com",
        "platformer.news",
        "businessinsider.com",
        "cnbc.com",
    }
)

FAILURES_BEFORE_ALARM = 3

CODEX_STABLE_FEED = "https://api.github.com/repos/openai/codex/releases/latest"
VSCODE_STABLE_FEED = "https://code.visualstudio.com/feed.xml"
OWNER_BUILDER_FEEDS = [
    ("Codex CLI stable releases", CODEX_STABLE_FEED, "json", "1b", "openai"),
    ("VS Code stable releases", VSCODE_STABLE_FEED, "atom", "1b", "microsoft"),
]

_NS = {
    "atom": "http://www.w3.org/2005/Atom",
    "content": "http://purl.org/rss/1.0/modules/content/",
}

_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


@dataclass
class ParsedItem:
    """One entry off a feed, before anything decides whether it matters."""

    external_id: str
    title: str
    url: str
    summary: str | None = None
    published_at: datetime | None = None


@dataclass
class FetchOutcome:
    """What one feed did, in the vocabulary the ledger already uses."""

    feed_id: uuid.UUID | None
    name: str
    status: str  # ok | unchanged | failed
    items: list[ParsedItem] = field(default_factory=list)
    error: str | None = None
    http_status: int | None = None

    @property
    def ok(self) -> bool:
        return self.status in ("ok", "unchanged")


def strip_markup(text: str | None) -> str:
    """Feed summaries arrive as HTML. Keep the words, drop the tags."""
    if not text:
        return ""
    return _WS_RE.sub(" ", _TAG_RE.sub(" ", text)).strip()


def sha256_of(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def host_of(url: str) -> str:
    match = re.match(r"https?://([^/]+)", url or "", re.IGNORECASE)
    if not match:
        return ""
    return match.group(1).lower().removeprefix("www.")


def is_blocked_host(url: str) -> bool:
    """True for the popularity feeds, matching subdomains too."""
    host = host_of(url)
    if not host:
        return False
    return any(host == b or host.endswith("." + b) for b in BLOCKED_HOSTS)


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    text = value.strip()
    try:
        # RFC 822, as RSS uses.
        return parsedate_to_datetime(text).astimezone(UTC).replace(tzinfo=None)
    except (TypeError, ValueError, IndexError):
        pass
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=UTC)
        return parsed.astimezone(UTC).replace(tzinfo=None)
    except ValueError:
        for fmt in ("%b %d, %Y", "%B %d, %Y"):
            try:
                return datetime.strptime(text, fmt)
            except ValueError:
                continue
    return None


def unwrap_click_tracker(link: str) -> str:
    """The article behind a news-search feed's click tracker, else the link as it is.

    28-Oct (Brant's record lane): a Bing News RSS item links through
    bing.com/news/apiclick.aspx, a page that answers 200 itself and carries a new
    tracking id on every fetch. The article is its `url` parameter, so that is what
    gets verified, cited and deduplicated.
    """
    parts = urlsplit(link)
    host = (parts.hostname or "").lower()
    if (host == "bing.com" or host.endswith(".bing.com")) and parts.path.lower().endswith(
        "/apiclick.aspx"
    ):
        target = (parse_qs(parts.query).get("url") or [""])[0]
        if target.startswith(("https://", "http://")):
            return target
    return link


def parse_atom_or_rss(body: str) -> list[ParsedItem]:
    """One parser for both, because the difference is only tag names."""
    try:
        root = ElementTree.fromstring(body)
    except ElementTree.ParseError as exc:
        raise ValueError(f"not valid XML: {exc}") from exc

    items: list[ParsedItem] = []

    for entry in root.findall(".//atom:entry", _NS):
        link = ""
        for candidate in entry.findall("atom:link", _NS):
            if candidate.get("rel", "alternate") == "alternate":
                link = candidate.get("href", "")
                break
        title = (entry.findtext("atom:title", default="", namespaces=_NS) or "").strip()
        summary = entry.findtext("atom:summary", default="", namespaces=_NS) or ""
        if not summary:
            summary = entry.findtext("atom:content", default="", namespaces=_NS) or ""
        entry_id = (entry.findtext("atom:id", default="", namespaces=_NS) or link).strip()
        when = _parse_date(
            entry.findtext("atom:published", namespaces=_NS)
            or entry.findtext("atom:updated", namespaces=_NS)
        )
        if title or link:
            items.append(
                ParsedItem(
                    external_id=entry_id or link or title,
                    title=title,
                    url=link,
                    summary=strip_markup(summary) or None,
                    published_at=when,
                )
            )

    for entry in root.findall(".//item"):
        title = (entry.findtext("title") or "").strip()
        link = unwrap_click_tracker((entry.findtext("link") or "").strip())
        guid = (unwrap_click_tracker((entry.findtext("guid") or "").strip()) or link or title).strip()
        summary = entry.findtext("description") or ""
        when = _parse_date(entry.findtext("pubDate"))
        if title or link:
            items.append(
                ParsedItem(
                    external_id=guid,
                    title=title,
                    url=link,
                    summary=strip_markup(summary) or None,
                    published_at=when,
                )
            )

    return items


def parse_json_feed(body: str) -> list[ParsedItem]:
    """JSON Feed, and the loose changelog shapes vendors actually ship."""
    try:
        data = json.loads(body)
    except json.JSONDecodeError as exc:
        raise ValueError(f"not valid JSON: {exc}") from exc

    if isinstance(data, dict):
        entries = data.get("items") or data.get("entries") or data.get("releases") or []
    elif isinstance(data, list):
        entries = data
    else:
        entries = []

    items: list[ParsedItem] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        title = str(entry.get("title") or entry.get("name") or entry.get("tag_name") or "")
        url = str(entry.get("url") or entry.get("html_url") or entry.get("link") or "")
        summary = entry.get("summary") or entry.get("content_text") or entry.get("body") or ""
        external = str(entry.get("id") or entry.get("guid") or url or title)
        when = _parse_date(
            entry.get("date_published")
            or entry.get("published_at")
            or entry.get("created_at")
            or entry.get("date")
        )
        if title or url:
            items.append(
                ParsedItem(
                    external_id=external,
                    title=title.strip(),
                    url=url,
                    summary=strip_markup(str(summary)) or None,
                    published_at=when,
                )
            )
    return items


class _AnthropicNewsParser(HTMLParser):
    """Read the publisher's visible announcement cards, without a browser."""

    def __init__(self, source_url: str):
        super().__init__(convert_charrefs=True)
        self.source_url = source_url
        self.items: dict[str, ParsedItem] = {}
        self.current: dict | None = None
        self.capture: str | None = None
        self.capture_tag: str | None = None

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "a":
            url = urljoin(self.source_url, attrs.get("href", ""))
            parsed = urlsplit(url)
            allowed_path = (
                parsed.path.startswith("/news/") and len(parsed.path) > 6
                or parsed.path.startswith("/claude-")
            )
            if (parsed.hostname or "").lower() in ("anthropic.com", "www.anthropic.com") and allowed_path:
                self.current = {"url": url.split("?", 1)[0].split("#", 1)[0],
                                "title": [], "summary": [], "date": []}
        if self.current is not None:
            if tag == "time":
                self.current["datetime"] = attrs.get("datetime")
                self.capture, self.capture_tag = "date", tag
            elif re.fullmatch(r"h[1-6]", tag) or "title" in attrs.get("class", "").lower():
                self.capture, self.capture_tag = "title", tag
            elif tag == "p":
                self.capture, self.capture_tag = "summary", tag

    def handle_data(self, text):
        if self.current is not None and self.capture:
            self.current[self.capture].append(text)

    def handle_endtag(self, tag):
        if tag == self.capture_tag:
            self.capture = self.capture_tag = None
        if tag == "a" and self.current is not None:
            item = self.current
            title = _WS_RE.sub(" ", " ".join(item["title"])).strip()
            if title:
                previous = self.items.get(item["url"])
                self.items[item["url"]] = ParsedItem(
                    external_id=item["url"], title=title, url=item["url"],
                    summary=(_WS_RE.sub(" ", " ".join(item["summary"])).strip()
                             or (previous.summary if previous else None)),
                    published_at=(_parse_date(item.get("datetime") or " ".join(item["date"]))
                                  or (previous.published_at if previous else None)),
                )
            self.current = None
            self.capture = self.capture_tag = None


def parse_anthropic_html(body: str, source_url: str) -> list[ParsedItem]:
    parser = _AnthropicNewsParser(source_url)
    parser.feed(body)
    if not parser.items:
        raise ValueError("no Anthropic announcement cards found; source markup may have changed")
    return sorted(parser.items.values(), key=lambda item: item.published_at or datetime.min, reverse=True)


def parse_feed(kind: str, body: str, *, source_url: str = "") -> list[ParsedItem]:
    # The latest-release API returns a single object. Its 'url' is a JSON
    # resource. The announcement a viewer can read lives at 'html_url'.
    if source_url == CODEX_STABLE_FEED:
        release = json.loads(body)
        if not isinstance(release, dict) or not release.get("html_url"):
            raise ValueError("invalid Codex release")
        if release.get("prerelease") or release.get("draft"):
            return []
        # The full notes also list unrelated fixes and every merged PR. Keep
        # the reader-facing feature summary for matching and the full primary
        # URL for verification once the story qualifies.
        notes = release.get("body") or ""
        features = re.search(r"^## New Features\s*$\n(.*?)(?=^## |\Z)", notes, re.M | re.S)
        summary = features.group(1) if features else notes
        return [ParsedItem(
            external_id=str(release.get("id") or release["html_url"]),
            title=f"Codex CLI {release.get('name') or release.get('tag_name')}",
            url=release["html_url"],
            summary=strip_markup(summary[:6000]) or None,
            published_at=_parse_date(release.get("published_at")),
        )]
    if source_url == VSCODE_STABLE_FEED:
        releases = [
            item for item in parse_atom_or_rss(body)
            if re.fullmatch(r"Visual Studio Code \d+\.\d+(?:\.\d+)?", item.title)
            and item.published_at
        ]
        return sorted(releases, key=lambda item: item.published_at, reverse=True)[:1]
    if kind == "json":
        return parse_json_feed(body)
    if kind == "html":
        if host_of(source_url) != "anthropic.com":
            raise ValueError("no HTML announcement parser configured for this source")
        return parse_anthropic_html(body, source_url)
    return parse_atom_or_rss(body)


async def ensure_owner_builder_feeds(session: Any, workspace_id: uuid.UUID) -> None:
    """Register the two stable release feeds, preserving every existing row."""
    from sqlalchemy.dialects.postgresql import insert as postgres_insert
    from sqlalchemy.dialects.sqlite import insert as sqlite_insert
    from tce.editorial.news_rules import owner_policy

    if not owner_policy(workspace_id):
        return
    urls = [url for _, url, *_ in OWNER_BUILDER_FEEDS]
    existing = set((await session.scalars(select(NewsFeed.url).where(
        NewsFeed.workspace_id == workspace_id, NewsFeed.url.in_(urls),
    ))).all())
    missing = [
        dict(id=uuid.uuid4(), workspace_id=workspace_id, name=name, url=url,
             kind=kind, tier=tier, vendor=vendor, enabled=True)
        for name, url, kind, tier, vendor in OWNER_BUILDER_FEEDS if url not in existing
    ]
    if missing:
        insert = sqlite_insert if session.get_bind().dialect.name == "sqlite" else postgres_insert
        await session.execute(insert(NewsFeed).values(missing).on_conflict_do_nothing(
            index_elements=[NewsFeed.workspace_id, NewsFeed.url],
        ))


async def fetch_feed(
    client: httpx.AsyncClient,
    feed: NewsFeed,
    *,
    now: datetime | None = None,
) -> FetchOutcome:
    """Fetch one feed conditionally and record what happened to it.

    Never raises for an unreachable feed: the outcome is `failed` with the
    reason, because a run that dies on one dead changelog tells you nothing about
    the other twenty.
    """
    now = now or datetime.now(UTC).replace(tzinfo=None)

    if is_blocked_host(feed.url):
        feed.last_status = "blocked_host"
        feed.last_error = (
            "popularity feed, blocked by name: it is what the retired trend scout read"
        )
        return FetchOutcome(feed.id, feed.name, "failed", error=feed.last_error)

    headers: dict[str, str] = {"accept": "application/atom+xml, application/rss+xml, "
                              "application/json;q=0.9, */*;q=0.5"}
    if feed.last_etag:
        headers["if-none-match"] = feed.last_etag
    if feed.last_modified:
        headers["if-modified-since"] = feed.last_modified

    try:
        response = await request_with_retries(client, "GET", feed.url, headers=headers)
    except EvidenceHTTPError as exc:
        feed.consecutive_failures = (feed.consecutive_failures or 0) + 1
        feed.last_status = "failed"
        feed.last_error = str(exc)
        feed.last_fetched_at = now
        return FetchOutcome(feed.id, feed.name, "failed", error=str(exc))

    feed.last_fetched_at = now

    if response.status_code == 304:
        feed.consecutive_failures = 0
        feed.last_status = "unchanged"
        feed.last_error = None
        return FetchOutcome(feed.id, feed.name, "unchanged", http_status=304)

    if response.status_code >= 400:
        feed.consecutive_failures = (feed.consecutive_failures or 0) + 1
        feed.last_status = "failed"
        feed.last_error = f"HTTP {response.status_code}"
        return FetchOutcome(
            feed.id,
            feed.name,
            "failed",
            error=feed.last_error,
            http_status=response.status_code,
        )

    try:
        items = parse_feed(feed.kind, response.text, source_url=feed.url)
    except ValueError as exc:
        feed.consecutive_failures = (feed.consecutive_failures or 0) + 1
        feed.last_status = "unparseable"
        feed.last_error = str(exc)
        return FetchOutcome(feed.id, feed.name, "failed", error=str(exc))

    feed.consecutive_failures = 0
    feed.last_status = "ok"
    feed.last_error = None
    feed.last_etag = response.headers.get("etag") or feed.last_etag
    feed.last_modified = response.headers.get("last-modified") or feed.last_modified
    feed.items_seen_total = (feed.items_seen_total or 0) + len(items)

    return FetchOutcome(
        feed.id, feed.name, "ok", items=items, http_status=response.status_code
    )


async def record_items(
    session: Any,
    workspace_id: uuid.UUID,
    feed: NewsFeed,
    items: list[ParsedItem],
    *,
    now: datetime | None = None,
) -> tuple[list[NewsItem], int]:
    """Store what is new. Returns (new rows, how many were already known).

    Identity is (workspace, feed, external_id), so re-reading a feed every day
    is free and a vendor rewriting a changelog entry in place does not produce a
    duplicate.
    """
    now = now or datetime.now(UTC).replace(tzinfo=None)
    if not items:
        return [], 0

    external_ids = [i.external_id for i in items if i.external_id]
    known = {
        row.external_id
        for row in (
            await session.execute(
                select(NewsItem).where(
                    NewsItem.workspace_id == workspace_id,
                    NewsItem.feed_id == feed.id,
                    NewsItem.external_id.in_(external_ids),
                )
            )
        )
        .scalars()
        .all()
    }

    created: list[NewsItem] = []
    for item in items:
        if not item.external_id or item.external_id in known:
            continue
        known.add(item.external_id)
        row = NewsItem(
            id=uuid.uuid4(),
            workspace_id=workspace_id,
            feed_id=feed.id,
            external_id=item.external_id[:400],
            url=(item.url or feed.url)[:1000],
            title=(item.title or "(untitled)")[:600],
            summary=item.summary,
            publisher=feed.name,
            published_at=item.published_at,
            fetched_at=now,
            source_tier=feed.tier,
            matched=False,
        )
        session.add(row)
        created.append(row)

    await session.flush()
    return created, len(items) - len(created)


def health_lines(feeds: list[NewsFeed]) -> list[str]:
    """What `tce_health` prints. An empty day and a broken one must differ.

    This is the trap this stack has hit before: a collector that returns nothing
    because everything is quiet looks exactly like one returning nothing because
    it is broken, and the second one goes unnoticed for weeks.
    """
    lines: list[str] = []
    for feed in sorted(feeds, key=lambda f: (-(f.consecutive_failures or 0), f.name)):
        if (feed.consecutive_failures or 0) >= FAILURES_BEFORE_ALARM:
            lines.append(
                f"DOWN  {feed.name}: {feed.consecutive_failures} failures in a row"
                f" ({feed.last_error or 'no reason recorded'})"
            )
        elif feed.consecutive_failures:
            lines.append(f"flaky {feed.name}: {feed.consecutive_failures} failure(s)")
    return lines
