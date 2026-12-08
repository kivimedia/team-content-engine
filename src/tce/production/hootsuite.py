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
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import re
import secrets
import time
import urllib.parse
import uuid
from datetime import UTC, datetime, timedelta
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


async def access_token(s: AsyncSession, conn: HootsuiteConnection) -> str:
    """A working access token. A refresh spends the refresh token, so it runs under one
    lock per connection, reads the row fresh, and commits the new tokens before use."""
    if conn.status == "connected" and conn.access_expires_at - REFRESH_MARGIN > _now():
        return unseal(conn.access_token_enc)
    lock = _LOCKS.setdefault(conn.id, asyncio.Lock())
    async with lock:
        await s.refresh(conn)
        if conn.status != "connected":
            raise NeedsReconnect(conn.last_error or "Hootsuite needs to be connected again")
        if conn.access_expires_at - REFRESH_MARGIN > _now():
            return unseal(conn.access_token_enc)
        try:
            response = await _post_form(TOKEN_URL, {
                "grant_type": "refresh_token", "refresh_token": unseal(conn.refresh_token_enc),
                "client_id": conn.client_id,
            })
        except httpx.HTTPError as exc:
            raise HootsuiteError("Hootsuite could not be reached. Try again in a minute.") from exc
        if response.status_code in (400, 401):
            conn.status = "needs_reconnect"
            conn.last_error = f"Hootsuite stopped accepting this connection ({_reason(response)})"
            await s.commit()
            raise NeedsReconnect(conn.last_error)
        if response.status_code != 200:
            raise HootsuiteError(f"Hootsuite could not renew the sign-in: {_reason(response)}")
        tokens = response.json()
        if not tokens.get("access_token") or not tokens.get("refresh_token"):
            raise HootsuiteError("Hootsuite renewed the sign-in without the keys TCE needs")
        conn.access_token_enc = seal(tokens["access_token"])
        conn.refresh_token_enc = seal(tokens["refresh_token"])
        conn.access_expires_at = _now() + timedelta(seconds=int(tokens.get("expires_in") or 3600))
        conn.last_error = None
        await s.commit()
        return tokens["access_token"]


async def read_profiles(s: AsyncSession, conn: HootsuiteConnection) -> list[dict[str, Any]]:
    """His profiles as Hootsuite lists them now; kept on the row for the card."""
    listed = await _get_with(await access_token(s, conn), "/socialProfiles")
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
