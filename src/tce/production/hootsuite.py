"""Connect a client's Hootsuite (8-Dec-2026, T-28067, The Integral Approach).

Ziv on the 7-Dec call: "we will share with you a page to connect ... they will feed
Hootsuite". The owner of the Hootsuite account signs in ONCE on Hootsuite's own page and
taps Allow; TCE keeps the tokens so approved videos can be scheduled into his Hootsuite.

What was proven before this was written (8-Dec, Kivi's free test account, plan
08-Dec-26-hootsuite-connect-handoff.md):
- Hootsuite lets an app register itself (dynamic client registration): a PUBLIC client,
  PKCE S256, no secret, no approval. Its sign-in server (Ory Hydra) wants a state of 8+
  characters.
- The token works on Hootsuite's REST API v1 (/v1/me, /v1/socialProfiles, /v1/messages,
  /v1/media with a real video). Perch, the MCP connector, only saves drafts.
- Access tokens last an hour. A refresh token works ONCE: every refresh hands back a new
  one, and the old one is spent. So a refresh runs under one lock and the new refresh
  token is saved before the access token is used; losing it means he signs in again.

Rules kept here:
- Tokens are encrypted at rest (Fernet, key derived from TCE_PRIVATE_ACCESS_KEY) and
  never logged, printed or returned by any route.
- Only workspaces listed in TCE_HOOTSUITE_WORKSPACES see any of this. One connection
  serves the whole person-switch group (TCE_PERSON_SWITCH_GROUPS), read with an explicit
  filter on the group's workspaces (the tables are global to the workspace filter).

Posting (phase 5, 9-Dec): a post goes into his Hootsuite only on a profile confirmed for
that person and platform AND switched on (routes()), at a time he picked, through the
REST API (upload the video, then schedule one message). Its message id is the only
proof it was booked: never a second message for one post (design review point 6).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import logging
import os
import re
import secrets
import time
import urllib.parse
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from tce.models.hootsuite import HootsuiteApp, HootsuiteConnection
from tce.settings import settings

PLATFORM = "https://platform.hootsuite.com"
AUTHORIZE_URL = PLATFORM + "/oauth2/auth"
TOKEN_URL = PLATFORM + "/oauth2/token"
REGISTER_URL = PLATFORM + "/oauth2/register"
REVOKE_URL = PLATFORM + "/oauth2/revoke"
API = PLATFORM + "/v1"
CLIENT_NAME = "Kivi Media Content App"
CALLBACK_PATH = "/hootsuite/callback"
PENDING_SECONDS = 15 * 60
REFRESH_MARGIN = timedelta(minutes=2)
TIMEOUT = httpx.Timeout(20.0, connect=10.0)

# What each network is called on his screen. Anything else shows Hootsuite's own word.
NETWORK_LABELS = {
    "TWITTER": "X",
    "FACEBOOK": "Facebook",
    "FACEBOOKPAGE": "Facebook page",
    "FACEBOOKGROUP": "Facebook group",
    "INSTAGRAM": "Instagram",
    "INSTAGRAMBUSINESS": "Instagram (business)",
    "LINKEDIN": "LinkedIn",
    "LINKEDINCOMPANY": "LinkedIn page",
    "LINKEDINGROUP": "LinkedIn group",
    "YOUTUBECHANNEL": "YouTube",
    "PINTEREST": "Pinterest",
    "TIKTOKBUSINESS": "TikTok",
    "THREADS": "Threads",
}

_HOST = re.compile(r"^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?(\.[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?)+(:\d{2,5})?$")


class HootsuiteError(Exception):
    """Something Hootsuite refused or could not be reached for; the message is plain words."""


class NeedsReconnect(HootsuiteError):
    """Hootsuite no longer accepts this connection: he has to sign in again."""


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


# ---------------------------------------------------------------------------- who sees it


def _uuids(text: str) -> list[uuid.UUID]:
    out = []
    for part in (text or "").split(","):
        try:
            out.append(uuid.UUID(part.strip()))
        except ValueError:
            continue
    return out


def enabled(ws: uuid.UUID | None) -> bool:
    return ws is not None and ws in _uuids(settings.hootsuite_workspaces)


def group_workspaces(ws: uuid.UUID) -> list[uuid.UUID]:
    """The workspaces of ws's person-switch group (ws first), or just [ws]. A group with a
    bad entry is ignored whole, like the switch itself (dashboard.person_switch_group)."""
    for group in (settings.person_switch_groups or "").split(";"):
        found: list[uuid.UUID] = []
        for part in group.split(","):
            bits = [bit.strip() for bit in part.strip().split(":")]
            if len(bits) != 3:
                found = []
                break
            try:
                found.append(uuid.UUID(bits[2]))
            except ValueError:
                found = []
                break
        if ws in found and len(found) >= 2:
            return [ws] + [other for other in found if other != ws]
    return [ws]


# ---------------------------------------------------------------------------- secrets


def _fernet() -> Fernet:
    key = settings.private_access_key.get_secret_value() if settings.private_access_key else ""
    if not key:
        raise HootsuiteError("TCE has no private key configured, so it cannot keep a Hootsuite sign-in safely")
    digest = hashlib.sha256(b"tce-hootsuite-tokens|" + key.encode()).digest()
    return Fernet(base64.urlsafe_b64encode(digest))


def seal(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def unseal(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken as exc:
        raise NeedsReconnect("The saved Hootsuite sign-in can no longer be read here") from exc


def pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode()
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()
    return verifier, challenge


# ---------------------------------------------------------------------------- HTTP


def _client() -> httpx.AsyncClient:
    """One place to build the HTTP client, so tests can hand in a fake transport."""
    return httpx.AsyncClient(timeout=TIMEOUT)


def _reason(response: httpx.Response) -> str:
    """Hootsuite's own words for a refusal, short, with no token in them."""
    try:
        body = response.json()
    except ValueError:
        return f"Hootsuite answered {response.status_code}"
    if isinstance(body, dict):
        if body.get("error_description") or body.get("error"):
            return str(body.get("error_description") or body.get("error"))[:300]
        errors = body.get("errors")
        if isinstance(errors, list) and errors:
            first = errors[0] if isinstance(errors[0], dict) else {}
            return str(first.get("message") or first)[:300]
    return f"Hootsuite answered {response.status_code}"


async def _post_form(url: str, data: dict[str, str]) -> httpx.Response:
    async with _client() as http:
        return await http.post(url, data=data)


# ---------------------------------------------------------------------------- the app


def redirect_uri_for(host: str | None) -> str:
    """https://<the host he is on>/hootsuite/callback. The proxy sets Host; anything that
    is not a plain host name is refused (never put into a URL)."""
    host = (host or "").strip().lower()
    if not _HOST.match(host):
        raise HootsuiteError("This page was reached on an address TCE cannot use for Hootsuite")
    scheme = "http" if host.startswith(("localhost", "127.0.0.1")) else "https"
    return f"{scheme}://{host}{CALLBACK_PATH}"


async def app_for(s: AsyncSession, redirect_uri: str) -> str:
    """TCE's client id at Hootsuite for this callback address, registering it the first time."""
    row = (await s.execute(select(HootsuiteApp).where(HootsuiteApp.redirect_uri == redirect_uri))).scalar_one_or_none()
    if row is not None:
        return row.client_id
    body = {
        "client_name": CLIENT_NAME,
        "redirect_uris": [redirect_uri],
        "grant_types": ["authorization_code", "refresh_token"],
        "response_types": ["code"],
        "token_endpoint_auth_method": "none",
        "scope": "offline",
    }
    try:
        async with _client() as http:
            response = await http.post(REGISTER_URL, json=body)
    except httpx.HTTPError as exc:
        raise HootsuiteError("Hootsuite could not be reached. Try again in a minute.") from exc
    if response.status_code not in (200, 201) or not response.json().get("client_id"):
        raise HootsuiteError(f"Hootsuite did not register TCE: {_reason(response)}")
    client_id = str(response.json()["client_id"])
    s.add(HootsuiteApp(redirect_uri=redirect_uri, client_id=client_id, client_name=CLIENT_NAME))
    await s.commit()
    return client_id


# ---------------------------------------------------------------------------- connect

# state -> what the callback needs. In memory on purpose: a sign-in lives 15 minutes, and
# a restart in between only means "tap Connect again" (the card says so).
_PENDING: dict[str, dict[str, Any]] = {}


def _prune() -> None:
    now = time.monotonic()
    for state in [k for k, v in _PENDING.items() if v["until"] < now]:
        _PENDING.pop(state, None)


async def start_connect(s: AsyncSession, ws: uuid.UUID, host: str | None) -> str:
    """The Hootsuite sign-in address for this workspace's group."""
    if not enabled(ws):
        raise HootsuiteError("Hootsuite is not switched on for this workspace")
    redirect_uri = redirect_uri_for(host)
    client_id = await app_for(s, redirect_uri)
    verifier, challenge = pkce_pair()
    state = secrets.token_urlsafe(32)
    _prune()
    _PENDING[state] = {
        "ws": ws, "verifier": verifier, "redirect_uri": redirect_uri, "client_id": client_id,
        "until": time.monotonic() + PENDING_SECONDS,
    }
    query = {
        "response_type": "code", "client_id": client_id, "redirect_uri": redirect_uri,
        "scope": "offline", "state": state, "code_challenge": challenge, "code_challenge_method": "S256",
    }
    return AUTHORIZE_URL + "?" + urllib.parse.urlencode(query)


def take_pending(state: str | None, ws: uuid.UUID) -> dict[str, Any]:
    """The sign-in this callback belongs to; used once. It must have started in the same
    person-switch group (the switch may have moved between people meanwhile)."""
    _prune()
    pending = _PENDING.pop(state or "", None)
    if pending is None:
        raise HootsuiteError("expired")
    if pending["ws"] not in group_workspaces(ws):
        raise HootsuiteError("expired")
    return pending


def take_pending_quietly(state: str | None) -> None:
    """He tapped Cancel on Hootsuite's page: that sign-in is over."""
    _PENDING.pop(state or "", None)


async def finish_connect(s: AsyncSession, ws: uuid.UUID, pending: dict[str, Any], code: str) -> HootsuiteConnection:
    """Swap the code for tokens, read who signed in and his profiles, and keep it as the
    group's one connection (an older one is replaced)."""
    try:
        response = await _post_form(TOKEN_URL, {
            "grant_type": "authorization_code", "code": code, "redirect_uri": pending["redirect_uri"],
            "client_id": pending["client_id"], "code_verifier": pending["verifier"],
        })
    except httpx.HTTPError as exc:
        raise HootsuiteError("Hootsuite could not be reached. Try again in a minute.") from exc
    if response.status_code != 200:
        raise HootsuiteError(f"Hootsuite did not finish the sign-in: {_reason(response)}")
    tokens = response.json()
    if not tokens.get("access_token") or not tokens.get("refresh_token"):
        raise HootsuiteError("Hootsuite finished the sign-in without the keys TCE needs")
    now = _now()
    conn = HootsuiteConnection(
        workspace_id=pending["ws"], status="connected",
        client_id=pending["client_id"], redirect_uri=pending["redirect_uri"],
        access_token_enc=seal(tokens["access_token"]), refresh_token_enc=seal(tokens["refresh_token"]),
        access_expires_at=now + timedelta(seconds=int(tokens.get("expires_in") or 3600)),
        connected_at=now, profiles=[], profile_map={},
    )
    me = await _get_with(tokens["access_token"], "/me")
    member = me.get("data") or {}
    conn.member_id = str(member.get("id") or "")[:64] or None
    conn.member_name = (member.get("fullName") or "")[:300] or None
    conn.member_email = (member.get("email") or "")[:320] or None
    conn.member_timezone = (member.get("defaultTimezone") or "")[:64] or None
    listed = await _get_with(tokens["access_token"], "/socialProfiles")
    conn.profiles = [_profile(p) for p in listed.get("data") or [] if isinstance(p, dict)]
    conn.profiles_read_at = now
    await s.execute(delete(HootsuiteConnection).where(HootsuiteConnection.workspace_id.in_(group_workspaces(ws))))
    s.add(conn)
    await s.commit()
    _event("hootsuite.connected", connection=str(conn.id), workspace=str(conn.workspace_id),
           expires_in=tokens.get("expires_in"), due=f"{conn.access_expires_at:%Y-%m-%dT%H:%M:%SZ}")
    return conn


def _profile(raw: dict[str, Any]) -> dict[str, Any]:
    kind = str(raw.get("type") or "")
    return {
        "id": str(raw.get("id") or ""),
        "type": kind,
        "network": NETWORK_LABELS.get(kind, kind.title() or "Profile"),
        "username": str(raw.get("socialNetworkUsername") or "")[:200],
        "avatar": str(raw.get("avatarUrl") or "")[:1000] if str(raw.get("avatarUrl") or "").startswith("https://") else "",
    }


async def _get_with(token: str, path: str) -> dict[str, Any]:
    try:
        async with _client() as http:
            response = await http.get(API + path, headers={"Authorization": f"Bearer {token}"})
    except httpx.HTTPError as exc:
        raise HootsuiteError("Hootsuite could not be reached. Try again in a minute.") from exc
    if response.status_code == 401:
        raise NeedsReconnect("Hootsuite no longer accepts this sign-in")
    if response.status_code != 200:
        raise HootsuiteError(f"Hootsuite refused to read {path.strip('/')}: {_reason(response)}")
    return response.json()


# ---------------------------------------------------------------------------- the connection


async def connection_for(s: AsyncSession, ws: uuid.UUID) -> HootsuiteConnection | None:
    rows = (
        await s.execute(
            select(HootsuiteConnection)
            .where(HootsuiteConnection.workspace_id.in_(group_workspaces(ws)))
            .order_by(HootsuiteConnection.connected_at.desc())
        )
    ).scalars().all()
    return rows[0] if rows else None


_LOCKS: dict[uuid.UUID, asyncio.Lock] = {}
_RENEWALS: set[asyncio.Task] = set()


def _event(name: str, **fields: Any) -> None:
    """One dated line in TCE's log for every renewal (16-Dec, T-29766): Leor's link dropped
    at 17:57 and nothing said when it was last renewed or how long Hootsuite gave it. Never a
    token, only times, the caller and Hootsuite's own words."""
    try:
        import structlog

        structlog.get_logger().info(name, **fields)
    except Exception:  # noqa: BLE001 - a log line never stops a renewal
        pass


async def access_token(s: AsyncSession, conn: HootsuiteConnection, caller: str = "") -> str:
    """A working access token. A refresh spends the refresh token, so it runs under one
    lock per connection, reads the row fresh, and commits the new tokens before use.

    16-Dec (T-29766): the renewal runs as a task of its own, in a session of its own, and
    the caller only waits on it (shielded). A caller that is cancelled or times out
    mid-renewal no longer drops the new refresh token Hootsuite already handed back: the
    task still saves it, and the lock stays held until it has."""
    if conn.status == "connected" and conn.access_expires_at - REFRESH_MARGIN > _now():
        return unseal(conn.access_token_enc)
    task = asyncio.ensure_future(_renew(s.bind, conn.id, caller))
    _RENEWALS.add(task)
    task.add_done_callback(_RENEWALS.discard)
    token = await asyncio.shield(task)
    await s.refresh(conn)
    return token


async def _renew(bind: Any, conn_id: uuid.UUID, caller: str) -> str:
    from sqlalchemy.ext.asyncio import async_sessionmaker

    lock = _LOCKS.setdefault(conn_id, asyncio.Lock())
    async with lock, async_sessionmaker(bind, class_=AsyncSession, expire_on_commit=False)() as s:
        conn = await s.get(HootsuiteConnection, conn_id)
        if conn is None:
            raise NeedsReconnect("Hootsuite needs to be connected again")
        if conn.status != "connected":
            raise NeedsReconnect(conn.last_error or "Hootsuite needs to be connected again")
        if conn.access_expires_at - REFRESH_MARGIN > _now():
            return unseal(conn.access_token_enc)
        spent = conn.refresh_token_enc
        was_due = conn.access_expires_at
        asked = _now()
        try:
            response = await _post_form(TOKEN_URL, {
                "grant_type": "refresh_token", "refresh_token": unseal(spent),
                "client_id": conn.client_id,
            })
        except httpx.HTTPError as exc:
            # Hootsuite may have spent the old refresh token and handed back a new one that
            # never reached us. Say so with the time, so a later "already used" is explained.
            _event("hootsuite.renewal_unanswered", connection=str(conn_id), workspace=str(conn.workspace_id),
                   caller=caller, was_due=f"{was_due:%Y-%m-%dT%H:%M:%SZ}", error=type(exc).__name__,
                   seconds=round((_now() - asked).total_seconds(), 1))
            raise HootsuiteError("Hootsuite could not be reached. Try again in a minute.") from exc
        if response.status_code in (400, 401):
            # Read the row once more before calling it dead: a newer key saved meanwhile
            # (another TCE process, an earlier renewal finishing) is used, not thrown away.
            await s.refresh(conn)
            if (
                conn.status == "connected" and conn.refresh_token_enc != spent
                and conn.access_expires_at - REFRESH_MARGIN > _now()
            ):
                _event("hootsuite.renewal_superseded", connection=str(conn_id), caller=caller)
                return unseal(conn.access_token_enc)
            reason = _reason(response)
            _event("hootsuite.renewal_refused", connection=str(conn_id), workspace=str(conn.workspace_id),
                   caller=caller, was_due=f"{was_due:%Y-%m-%dT%H:%M:%SZ}", answer=response.status_code,
                   reason=reason)
            conn.status = "needs_reconnect"
            conn.last_error = (
                f"Hootsuite stopped accepting this connection ({reason}); "
                f"the saved sign-in was due for renewal at {was_due:%d %b %H:%M} UTC"
            )
            await s.commit()
            tell_agent(
                f"Hootsuite for {person_name(conn.workspace_id)} needs to be connected again: {conn.last_error}. "
                "Nothing more goes into it until the owner of the Hootsuite account taps Reconnect on TCE's Settings."
            )
            raise NeedsReconnect(conn.last_error)
        if response.status_code != 200:
            _event("hootsuite.renewal_failed", connection=str(conn_id), caller=caller, answer=response.status_code)
            raise HootsuiteError(f"Hootsuite could not renew the sign-in: {_reason(response)}")
        tokens = response.json()
        if not tokens.get("access_token") or not tokens.get("refresh_token"):
            raise HootsuiteError("Hootsuite renewed the sign-in without the keys TCE needs")
        lasts = int(tokens.get("expires_in") or 3600)
        conn.access_token_enc = seal(tokens["access_token"])
        conn.refresh_token_enc = seal(tokens["refresh_token"])
        conn.access_expires_at = _now() + timedelta(seconds=lasts)
        conn.last_error = None
        await s.commit()
        _event("hootsuite.renewed", connection=str(conn_id), workspace=str(conn.workspace_id), caller=caller,
               was_due=f"{was_due:%Y-%m-%dT%H:%M:%SZ}", expires_in=tokens.get("expires_in"),
               due=f"{conn.access_expires_at:%Y-%m-%dT%H:%M:%SZ}",
               new_refresh_token=tokens["refresh_token"] != unseal(spent))
        return tokens["access_token"]


async def read_profiles(s: AsyncSession, conn: HootsuiteConnection) -> list[dict[str, Any]]:
    """His profiles as Hootsuite lists them now; kept on the row for the card."""
    listed = await _get_with(await access_token(s, conn, "settings card"), "/socialProfiles")
    conn.profiles = [_profile(p) for p in listed.get("data") or [] if isinstance(p, dict)]
    conn.profiles_read_at = _now()
    await s.commit()
    return conn.profiles


async def disconnect(s: AsyncSession, ws: uuid.UUID) -> bool:
    """Forget the group's connection, and tell Hootsuite to drop its refresh token
    (best effort: forgetting it here is what matters)."""
    conn = await connection_for(s, ws)
    if conn is None:
        return False
    try:
        await _post_form(REVOKE_URL, {"token": unseal(conn.refresh_token_enc), "client_id": conn.client_id})
    except (httpx.HTTPError, HootsuiteError):
        pass
    await s.execute(delete(HootsuiteConnection).where(HootsuiteConnection.workspace_id.in_(group_workspaces(ws))))
    await s.commit()
    return True


async def status(s: AsyncSession, ws: uuid.UUID) -> dict[str, Any]:
    """What the Settings card shows. Never a token."""
    if not enabled(ws):
        return {"enabled": False}
    conn = await connection_for(s, ws)
    if conn is None:
        return {"enabled": True, "connected": False}
    note = None
    if conn.status == "connected":
        try:
            await read_profiles(s, conn)
        except NeedsReconnect:
            pass  # the row now says needs_reconnect
        except HootsuiteError as exc:
            when = f" as of {conn.profiles_read_at:%d %b %H:%M} UTC" if conn.profiles_read_at else ""
            note = f"Showing the profiles{when}. {exc}"
    return {
        "enabled": True,
        "connected": conn.status == "connected",
        "status": conn.status,
        "member": {"name": conn.member_name, "email": conn.member_email},
        "connected_at": conn.connected_at.isoformat() + "Z",
        "profiles": [
            {k: p.get(k, "") for k in ("id", "network", "username", "avatar")} for p in conn.profiles or []
        ],
        "note": note,
        "problem": conn.last_error if conn.status != "connected" else None,
    }


# ---------------------------------------------------------------------------- posting (phase 5)
# 9-Dec (T-28067). Shapes are Hootsuite's own (REST API 1.0 swagger, apidocs.hootsuite.com):
# POST /v1/media {sizeBytes, mimeType} -> {data: {id, uploadUrl}}; PUT the bytes to uploadUrl;
# GET /v1/media/{id} -> {data: {state: QUEUED | READY}}; POST /v1/messages {text,
# socialProfileIds, scheduledSendTime (UTC, ends in Z), media: [{id}]} -> {data: [{id, state}]};
# GET /v1/messages/{id} -> {data: {state, postId, postUrl}}; GET /v1/messages needs a
# startTime/endTime window (4 weeks at most).

_log = logging.getLogger(__name__)

# Which Hootsuite profile types each TCE post may go to. YouTube and TikTok are not offered by
# Hootsuite's publishing API (developer FAQ, read 8 Dec), so they never route: those stay on
# Download and Copy. Instagram goes through only if Hootsuite takes it (seen at the first post).
ROUTE_TYPES: dict[str, frozenset[str]] = {
    "facebook": frozenset({"FACEBOOKPAGE"}),
    "instagram": frozenset({"INSTAGRAMBUSINESS", "INSTAGRAM"}),
    "linkedin": frozenset({"LINKEDIN", "LINKEDINCOMPANY"}),
}
MESSAGE_PREFIX = "hootsuite:"
VIDEO_LEAD = timedelta(minutes=15)  # Hootsuite's own minimum for a video
TAP_LEAD = timedelta(minutes=20)  # what the card asks for: Hootsuite's 15, and time to upload
MEDIA_READY_SECONDS = 300.0
MEDIA_POLL_SECONDS = 3.0
UPLOAD_CHUNK = 1 << 20
BOOKED_STATES = frozenset({"SCHEDULED", "SUBMITTED", "PENDING_APPROVAL", "SENT"})


def person_name(ws: uuid.UUID | None) -> str:
    """The person's own name from TCE_PERSON_SWITCH_GROUPS (slug:Name:uuid), for a line a
    person reads; "this workspace" when it is not in a group."""
    for group in (settings.person_switch_groups or "").split(";"):
        for part in group.split(","):
            bits = [bit.strip() for bit in part.strip().split(":")]
            if len(bits) == 3 and bits[2].lower() == str(ws).lower() and bits[1]:
                return bits[1]
    return "this workspace"


def routes_from(conn: HootsuiteConnection, ws: uuid.UUID) -> dict[str, dict[str, str]]:
    """{tce platform: {profile_id, label}} for ws's own posts, read from the connection.

    An entry routes only when ALL hold: it is ws's own (profile_map[str(ws)][platform]), it
    is a dict with a profile_id, it was confirmed (who and when, in words) and switched on,
    the profile is one Hootsuite last listed for him, and its type is one that platform can
    post to. Anything else, the post stays on Download and Copy."""
    mine = (conn.profile_map or {}).get(str(ws))
    if not isinstance(mine, dict):
        return {}
    listed = {str(p.get("id")): p for p in conn.profiles or [] if isinstance(p, dict) and p.get("id")}
    out: dict[str, dict[str, str]] = {}
    for platform, entry in mine.items():
        if platform not in ROUTE_TYPES or not isinstance(entry, dict):
            continue
        if entry.get("on") is not True or not str(entry.get("confirmed") or "").strip():
            continue
        profile = listed.get(str(entry.get("profile_id") or ""))
        if profile is None or profile.get("type") not in ROUTE_TYPES[platform]:
            continue
        name = profile.get("username") or profile["id"]
        out[platform] = {"profile_id": str(profile["id"]), "label": f"{name} ({profile.get('network') or 'Hootsuite'})"}
    return out


async def routes(s: AsyncSession, ws: uuid.UUID) -> dict[str, dict[str, str]]:
    """What ws's posts go to through Hootsuite now; {} (Download and Copy, as before)
    unless Hootsuite is on for ws and the group's connection is connected."""
    if not enabled(ws):
        return {}
    conn = await connection_for(s, ws)
    if conn is None or conn.status != "connected":
        return {}
    return routes_from(conn, ws)


def message_id(external_id: str | None) -> str | None:
    """The Hootsuite message id a publication row holds, or None."""
    text = str(external_id or "")
    if not text.startswith(MESSAGE_PREFIX):
        return None
    return text[len(MESSAGE_PREFIX):] or None


def message_text(platform: str, copy: dict[str, Any]) -> str:
    """The words of one post as Hootsuite takes them (one text field)."""
    if platform == "instagram":
        return str(copy.get("caption") or "").strip()
    if platform == "linkedin":
        tags = " ".join("#" + str(t).lstrip("#") for t in copy.get("hashtags") or [] if str(t).strip())
        return "\n\n".join(x for x in (str(copy.get("message") or "").strip(), tags) if x)
    return str(copy.get("message") or "").strip()


def iso_z(at: datetime) -> str:
    """Naive UTC (as TCE stores it) to Hootsuite's form: seconds, ending in Z."""
    if at.tzinfo is not None:
        at = at.astimezone(UTC).replace(tzinfo=None)
    return at.replace(microsecond=0).isoformat() + "Z"


def _auth(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def _same_words(a: str, b: str) -> bool:
    def norm(x: str) -> str:
        return " ".join(str(x or "").split())[:80]

    return norm(a) == norm(b)


async def _soft(call: Callable[[], Awaitable[httpx.Response]], what: str) -> httpx.Response:
    """A call that is safe to make twice (a read, or an upload Hootsuite keeps only once):
    one more try after a network error or a 5xx, never after a 4xx."""
    for attempt in (1, 2):
        try:
            response = await call()
        except httpx.TransportError as exc:
            if attempt == 2:
                raise HootsuiteError(f"Hootsuite could not be reached to {what}. Try again in a minute.") from exc
            continue
        if response.status_code < 500 or attempt == 2:
            return response
    raise AssertionError("unreachable")


async def upload_video(token: str, video: Path) -> str:
    """The video into Hootsuite: an upload address, the bytes, then wait until Hootsuite
    says READY. Returns its media id."""
    size = video.stat().st_size
    async with _client() as http:
        made = await _soft(
            lambda: http.post(API + "/media", json={"sizeBytes": size, "mimeType": "video/mp4"}, headers=_auth(token)),
            "take the video",
        )
        if made.status_code == 401:
            raise NeedsReconnect("Hootsuite no longer accepts this sign-in")
        data: dict[str, Any] = {}
        if made.status_code == 200:
            try:
                data = (made.json() or {}).get("data") or {}
            except ValueError:
                data = {}
        if not data.get("id") or not data.get("uploadUrl"):
            raise HootsuiteError(f"Hootsuite did not give an address for the video: {_reason(made)}")
        media_id, upload_url = str(data["id"]), str(data["uploadUrl"])

        async def chunks():
            with video.open("rb") as f:
                while block := f.read(UPLOAD_CHUNK):
                    yield block

        put = await _soft(
            lambda: http.put(upload_url, content=chunks(),
                             headers={"Content-Type": "video/mp4", "Content-Length": str(size)}),
            "upload the video",
        )
        if put.status_code not in (200, 201, 204):
            raise HootsuiteError(f"The video upload to Hootsuite was refused ({put.status_code})")
        waited = 0.0
        while True:
            seen = await _soft(lambda: http.get(f"{API}/media/{urllib.parse.quote(media_id, safe='')}",
                                                headers=_auth(token)), "check the video")
            if seen.status_code == 200 and ((seen.json() or {}).get("data") or {}).get("state") == "READY":
                return media_id
            if seen.status_code != 200:
                raise HootsuiteError(f"Hootsuite could not say whether it has the video: {_reason(seen)}")
            if waited >= MEDIA_READY_SECONDS:
                raise HootsuiteError(f"Hootsuite was still taking in the video after {int(MEDIA_READY_SECONDS // 60)} minutes")
            await asyncio.sleep(MEDIA_POLL_SECONDS)
            waited += MEDIA_POLL_SECONDS


async def find_message(token: str, profile_id: str, at: datetime, text: str) -> str | None:
    """A message Hootsuite already holds for this profile at this very time with these
    words (a booking that landed though its answer never reached TCE), or None. Raises
    when Hootsuite cannot be read: then nobody can say, and nothing is booked again."""
    params = {"startTime": iso_z(at - timedelta(minutes=1)), "endTime": iso_z(at + timedelta(minutes=1)),
              "socialProfileIds": profile_id, "limit": "100"}
    async with _client() as http:
        response = await _soft(lambda: http.get(API + "/messages", params=params, headers=_auth(token)),
                               "read its planner")
    if response.status_code != 200:
        raise HootsuiteError(f"Hootsuite would not show its planner: {_reason(response)}")
    for m in (response.json() or {}).get("data") or []:
        if not isinstance(m, dict) or str(m.get("state") or "") not in BOOKED_STATES:
            continue
        if str((m.get("socialProfile") or {}).get("id") or "") != str(profile_id):
            continue
        if str(m.get("scheduledSendTime") or "")[:16] != iso_z(at)[:16]:
            continue
        if _same_words(str(m.get("text") or ""), text) and m.get("id"):
            return str(m["id"])
    return None


async def _book(token: str, body: dict[str, Any]) -> tuple[str | None, bool, str]:
    """One POST /v1/messages. (message id, maybe_landed, why) - maybe_landed is True when
    the request may have reached Hootsuite though no id came back (a read timeout, a 5xx,
    an answer with no id): then it is looked for before anything is sent again."""
    try:
        async with _client() as http:
            response = await http.post(API + "/messages", json=body, headers=_auth(token))
    except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
        return None, False, f"Hootsuite could not be reached ({type(exc).__name__})"
    except httpx.TransportError as exc:
        return None, True, f"Hootsuite did not answer ({type(exc).__name__})"
    if response.status_code == 401:
        raise NeedsReconnect("Hootsuite no longer accepts this sign-in")
    if 400 <= response.status_code < 500:
        raise HootsuiteError(f"Hootsuite refused the post: {_reason(response)}")  # never sent again
    if response.status_code != 200:
        return None, True, f"Hootsuite had a problem on its side ({response.status_code})"
    try:
        rows = (response.json() or {}).get("data") or []
    except ValueError:
        rows = []
    first = rows[0] if rows and isinstance(rows[0], dict) else {}
    if first.get("id"):
        return str(first["id"]), False, ""
    return None, True, "Hootsuite answered without saying which post it booked"


async def schedule_video(
    s: AsyncSession, ws: uuid.UUID, *, video: Path, text: str, profile_id: str, at: datetime,
    before_booking: Callable[[], Awaitable[None]] | None = None,
) -> str:
    """Book one video post in the group's Hootsuite for `at` (naive UTC) on one profile.
    Returns Hootsuite's message id. The caller stores it before calling the post scheduled.

    Never two messages for one post: a booking that already landed is found and kept; the
    one retry happens only when the first certainly did not land, or after Hootsuite was
    looked at and does not hold it; a 4xx is never sent again."""
    conn = await connection_for(s, ws)
    if conn is None or conn.status != "connected":
        raise HootsuiteError("Hootsuite is not connected now")
    if not text:
        raise HootsuiteError("This post has no words to send")

    def too_close() -> bool:
        return at - _now() < VIDEO_LEAD

    if too_close():
        raise HootsuiteError("The time you picked is less than 15 minutes away, and Hootsuite needs 15 minutes "
                             "for a video. Pick a later time")
    token = await access_token(s, conn, "booking")
    try:
        held = await find_message(token, profile_id, at, text)
    except HootsuiteError:
        held = None  # nothing was ever sent for this post yet; the booking itself will tell
    if held:
        return held
    media_id = await upload_video(token, video)
    if too_close():
        raise HootsuiteError("The video took so long to upload that the time you picked is now less than "
                             "15 minutes away. Pick a later time")
    token = await access_token(s, conn, "booking")  # the upload may have taken a while
    body = {"text": text, "socialProfileIds": [str(profile_id)], "scheduledSendTime": iso_z(at),
            "media": [{"id": media_id}], "emailNotification": False}
    if before_booking is not None:
        await before_booking()
    booked, maybe_landed, why = await _book(token, body)
    if booked:
        return booked
    if maybe_landed:
        try:
            held = await find_message(token, profile_id, at, text)
        except HootsuiteError as exc:
            raise HootsuiteError(f"{why}, and TCE could not see whether it reached your planner. Look in "
                                 "Hootsuite's planner before scheduling it again") from exc
        if held:
            return held
    booked, _maybe, why_again = await _book(token, body)
    if booked:
        return booked
    raise HootsuiteError(f"{why_again or why}. Tried twice. Look in Hootsuite's planner before scheduling it again")


async def message_outcome(s: AsyncSession, ws: uuid.UUID, external_id: str) -> dict[str, Any]:
    """What happened to a booked post, in the shape library.settle_due_schedules reads:
    posted (with its link when Hootsuite gives one), failed (with why), or waiting. Never
    None: a Hootsuite post is asked, never guessed."""
    waiting = {"state": "waiting", "post_id": None, "url": None, "reason": None}
    mid = message_id(external_id)
    if not mid:
        return {**waiting, "reason": "TCE holds no Hootsuite message for it"}
    conn = await connection_for(s, ws)
    if conn is None or conn.status != "connected":
        return {**waiting, "reason": "Hootsuite is not connected now, so it cannot be asked"}
    try:
        token = await access_token(s, conn, "post check")
        async with _client() as http:
            response = await http.get(f"{API}/messages/{urllib.parse.quote(mid, safe='')}", headers=_auth(token))
    except (HootsuiteError, httpx.HTTPError):
        return {**waiting, "reason": "Hootsuite could not be asked just now"}
    if response.status_code in (400, 404) and "not found" in _reason(response).lower():
        return {"state": "failed", "post_id": None, "url": None,
                "reason": "it is no longer in Hootsuite's planner (deleted there?)"}
    if response.status_code != 200:
        return {**waiting, "reason": f"Hootsuite would not say ({_reason(response)})"}
    data = (response.json() or {}).get("data") or {}
    state = str(data.get("state") or "")
    if state == "SENT":
        url = str(data.get("postUrl") or "")
        return {"state": "posted", "post_id": data.get("postId"), "url": url if url.startswith("https://") else None,
                "reason": None}
    if state == "SEND_FAILED_PERMANENTLY":
        return {"state": "failed", "post_id": None, "url": None, "reason": "Hootsuite could not post it"}
    if state == "REJECTED":
        return {"state": "failed", "post_id": None, "url": None, "reason": "it was rejected in Hootsuite"}
    if state == "PENDING_APPROVAL":
        return {**waiting, "reason": "it is waiting for approval in Hootsuite"}
    return {**waiting, "reason": "Hootsuite still shows it as scheduled"}


# ---------------------------------------------------------------------------- the agent hears it

_TOLD: set[asyncio.Task] = set()
ALERT_SENDER = "api:tce-hootsuite"


def tell_agent(text: str) -> bool:
    """One line to the account's KM BOT agent, sent off without waiting. False when no
    send command is set or it is not on this machine (a laptop, a test). Never raises."""
    command = (settings.hootsuite_alert_command or "").strip()
    if not command or not os.path.exists(command):
        return False
    try:
        loop = asyncio.get_running_loop()
    except RuntimeError:
        return False
    task = loop.create_task(_send_to_agent(command, settings.hootsuite_alert_agent, "From TCE (Hootsuite): " + text))
    _TOLD.add(task)
    task.add_done_callback(_TOLD.discard)
    return True


async def _send_to_agent(command: str, agent: str, text: str) -> None:
    try:
        proc = await asyncio.create_subprocess_exec(
            command, agent, text,
            stdin=asyncio.subprocess.DEVNULL, stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
            env={**os.environ, "KMBOT_SENDER": ALERT_SENDER},
        )
        try:
            _out, err = await asyncio.wait_for(proc.communicate(), timeout=30)
        except TimeoutError:
            proc.kill()
            _log.warning("hootsuite.alert_timed_out agent=%s", agent)
            return
        if proc.returncode != 0:
            _log.warning("hootsuite.alert_refused agent=%s code=%s", agent, proc.returncode)
    except Exception:  # noqa: BLE001 - the card shows the failure either way
        _log.warning("hootsuite.alert_failed agent=%s", agent, exc_info=True)
