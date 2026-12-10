"""Connect Hootsuite (8-Dec, T-28067, The Integral Approach). Synthetic keys, a fake Hootsuite.

What is pinned here:
- only workspaces in TCE_HOOTSUITE_WORKSPACES reach any of it; one connection serves the
  person-switch group (Leor's sign-in is Faye's too), never another client;
- the sign-in is PKCE S256 with a long, single-use state bound to the group;
- tokens are encrypted at rest and never come back from any route;
- a refresh spends the refresh token, so the new one is saved before use, and a refusal
  turns the connection to "needs reconnect" instead of failing quietly.
"""

from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import urllib.parse
import uuid
from datetime import timedelta
from pathlib import Path

import httpx
import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import tce.models  # noqa: F401 - registers every table on Base.metadata
from tce.api.private_access import ScopedEditorGuard, scoped_path_allowed
from tce.api.routers import hootsuite as hs_router
from tce.db.base import Base
from tce.db.session import get_db
from tce.models.hootsuite import HootsuiteApp, HootsuiteConnection
from tce.production import hootsuite
from tce.settings import settings

OWNER_KEY = "owner-key-" + uuid.uuid4().hex
LEOR_KEY = "leor-key-" + uuid.uuid4().hex
FAYE_KEY = "faye-key-" + uuid.uuid4().hex
OTHER_KEY = "other-key-" + uuid.uuid4().hex
OWNER_WS = uuid.UUID("3e8c3f9c-0213-57cd-ab30-173d5700090f")
LEOR_WS = uuid.UUID("1451e686-0000-4000-8000-000000000001")
FAYE_WS = uuid.UUID("d32ff9dd-0000-4000-8000-000000000002")
OTHER_WS = uuid.UUID("f3b9618a-0000-4000-8000-000000000003")
HOST = "leor-tce.example.test"
ACCESS_1, REFRESH_1 = "access-one-" + uuid.uuid4().hex, "refresh-one-" + uuid.uuid4().hex
ACCESS_2, REFRESH_2 = "access-two-" + uuid.uuid4().hex, "refresh-two-" + uuid.uuid4().hex
TABLES = ("hootsuite_apps", "hootsuite_connections")


@pytest.fixture
def keys(monkeypatch):
    monkeypatch.setattr(settings, "private_access_key", SecretStr(OWNER_KEY))
    monkeypatch.setattr(settings, "editor_default_workspace_id", str(OWNER_WS))
    monkeypatch.setattr(
        settings, "editor_workspace_keys",
        SecretStr(f"{LEOR_KEY}:{LEOR_WS},{FAYE_KEY}:{FAYE_WS},{OTHER_KEY}:{OTHER_WS}"),
    )
    monkeypatch.setattr(settings, "person_switch_groups", f"leor:Leor:{LEOR_WS},faye:Faye:{FAYE_WS}")
    monkeypatch.setattr(settings, "hootsuite_workspaces", f"{LEOR_WS},{FAYE_WS}")
    hootsuite._PENDING.clear()
    hootsuite._LOCKS.clear()


class FakeHootsuite:
    """Hootsuite's register, token, revoke and REST answers, with every call recorded."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict]] = []
        self.refresh_ok = True
        self.issued = iter([(ACCESS_1, REFRESH_1), (ACCESS_2, REFRESH_2)])

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        body = {}
        if request.content:
            raw = request.content.decode()
            body = json.loads(raw) if raw.startswith("{") else dict(urllib.parse.parse_qsl(raw))
        self.calls.append((request.method, url.split("?")[0], body))
        if url == hootsuite.REGISTER_URL:
            return httpx.Response(201, json={"client_id": "client-" + uuid.uuid4().hex[:8], **body})
        if url == hootsuite.TOKEN_URL:
            if body.get("grant_type") == "refresh_token" and not self.refresh_ok:
                return httpx.Response(400, json={"error": "invalid_grant", "error_description": "The refresh token was already used"})
            access, refresh = next(self.issued)
            return httpx.Response(200, json={"access_token": access, "refresh_token": refresh, "expires_in": 3600, "scope": "offline", "token_type": "bearer"})
        if url == hootsuite.REVOKE_URL:
            return httpx.Response(200)
        if url == hootsuite.API + "/me":
            return httpx.Response(200, json={"data": {"id": "27987105", "fullName": "Leor Test", "email": "leor@example.test", "defaultTimezone": "America/New_York"}})
        if url == hootsuite.API + "/socialProfiles":
            assert request.headers["Authorization"].startswith("Bearer access-")
            return httpx.Response(200, json={"data": [
                {"id": "115185509", "type": "FACEBOOKPAGE", "socialNetworkUsername": "The Integral Approach", "avatarUrl": "https://x.test/a.jpg"},
                {"id": "115185510", "type": "LINKEDIN", "socialNetworkUsername": "Leor Test"},
            ]})
        return httpx.Response(404, json={"errors": [{"message": "unknown"}]})


@pytest.fixture
def fake(monkeypatch):
    fake = FakeHootsuite()
    monkeypatch.setattr(hootsuite, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)))
    return fake


@pytest.fixture
async def db():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(c, tables=[Base.metadata.tables[t] for t in TABLES]))
    maker = async_sessionmaker(engine, expire_on_commit=False)
    yield maker
    await engine.dispose()


async def _connect(maker, ws=LEOR_WS, host=HOST):
    async with maker() as s:
        url = await hootsuite.start_connect(s, ws, host)
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))["state"]
    async with maker() as s:
        pending = hootsuite.take_pending(state, ws)
        return await hootsuite.finish_connect(s, ws, pending, "code-123")


# --- who sees it ---------------------------------------------------------------------

def test_only_listed_workspaces_have_it(keys):
    assert hootsuite.enabled(LEOR_WS) and hootsuite.enabled(FAYE_WS)
    assert not hootsuite.enabled(OTHER_WS) and not hootsuite.enabled(OWNER_WS) and not hootsuite.enabled(None)


def test_the_group_is_leor_and_faye_and_nobody_else(keys):
    assert hootsuite.group_workspaces(FAYE_WS) == [FAYE_WS, LEOR_WS]
    assert hootsuite.group_workspaces(OTHER_WS) == [OTHER_WS]


def test_the_fence_opens_the_hootsuite_paths_only_for_listed_workspaces(keys):
    for path in ("/hootsuite", "/hootsuite/callback", "/api/v1/hootsuite/status", "/api/v1/hootsuite/connect"):
        assert scoped_path_allowed(path, LEOR_WS), path
        assert not scoped_path_allowed(path, OTHER_WS), path
        assert not scoped_path_allowed(path), path


# --- the sign-in -----------------------------------------------------------------------

def test_pkce_challenge_is_s256_of_the_verifier():
    verifier, challenge = hootsuite.pkce_pair()
    assert len(verifier) >= 43
    assert challenge == base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=").decode()


@pytest.mark.parametrize("host", ["", "evil.test/x?", "a b.test", "leor-tce.test@evil.test", "localhost\r\nX: 1"])
def test_a_strange_host_never_becomes_a_callback(host):
    with pytest.raises(hootsuite.HootsuiteError):
        hootsuite.redirect_uri_for(host)


async def test_connect_registers_tce_once_and_asks_for_pkce_s256(keys, fake, db):
    async with db() as s:
        first = await hootsuite.start_connect(s, LEOR_WS, HOST)
        second = await hootsuite.start_connect(s, FAYE_WS, HOST)
    assert [c for c in fake.calls if c[1] == hootsuite.REGISTER_URL].__len__() == 1
    registered = fake.calls[0][2]
    assert registered["token_endpoint_auth_method"] == "none"
    assert registered["redirect_uris"] == [f"https://{HOST}/hootsuite/callback"]
    q = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(first).query))
    assert first.startswith(hootsuite.AUTHORIZE_URL + "?")
    assert q["code_challenge_method"] == "S256" and q["scope"] == "offline"
    assert q["redirect_uri"] == f"https://{HOST}/hootsuite/callback"
    assert len(q["state"]) >= 32  # Hootsuite's sign-in server refuses under 8
    assert q["state"] != dict(urllib.parse.parse_qsl(urllib.parse.urlparse(second).query))["state"]


async def test_a_workspace_without_hootsuite_cannot_start(keys, fake, db):
    async with db() as s:
        with pytest.raises(hootsuite.HootsuiteError):
            await hootsuite.start_connect(s, OTHER_WS, HOST)
    assert fake.calls == []


async def test_connecting_keeps_tokens_encrypted_and_reads_him_and_his_profiles(keys, fake, db):
    conn = await _connect(db)
    exchange = [c for c in fake.calls if c[1] == hootsuite.TOKEN_URL][0][2]
    assert exchange["grant_type"] == "authorization_code" and exchange["code_verifier"]
    assert "client_secret" not in exchange
    async with db() as s:
        row = (await s.execute(select(HootsuiteConnection))).scalar_one()
    for secret in (ACCESS_1, REFRESH_1):
        assert secret not in row.access_token_enc and secret not in row.refresh_token_enc
    assert hootsuite.unseal(row.refresh_token_enc) == REFRESH_1
    assert (row.member_name, row.member_timezone) == ("Leor Test", "America/New_York")
    assert [p["network"] for p in row.profiles] == ["Facebook page", "LinkedIn"]
    assert conn.workspace_id == LEOR_WS


async def test_the_state_is_used_once_and_only_inside_the_group(keys, fake, db):
    async with db() as s:
        url = await hootsuite.start_connect(s, LEOR_WS, HOST)
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))["state"]
    with pytest.raises(hootsuite.HootsuiteError):
        hootsuite.take_pending(state, OTHER_WS)  # another client's login: refused, and spent
    with pytest.raises(hootsuite.HootsuiteError):
        hootsuite.take_pending(state, LEOR_WS)
    async with db() as s:
        url = await hootsuite.start_connect(s, LEOR_WS, HOST)
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))["state"]
    assert hootsuite.take_pending(state, FAYE_WS)["ws"] == LEOR_WS  # the switch moved meanwhile: fine
    with pytest.raises(hootsuite.HootsuiteError):
        hootsuite.take_pending(state, LEOR_WS)


async def test_faye_sees_leors_connection_and_another_client_does_not(keys, fake, db):
    await _connect(db)
    async with db() as s:
        faye = await hootsuite.status(s, FAYE_WS)
        other = await hootsuite.status(s, OTHER_WS)
        assert await hootsuite.connection_for(s, OTHER_WS) is None
    assert faye["connected"] and faye["member"]["name"] == "Leor Test"
    assert other == {"enabled": False}


async def test_status_never_carries_a_token(keys, fake, db):
    await _connect(db)
    async with db() as s:
        said = json.dumps(await hootsuite.status(s, LEOR_WS))
    for secret in (ACCESS_1, REFRESH_1, ACCESS_2, REFRESH_2, "token_enc"):
        assert secret not in said


async def test_connecting_again_replaces_the_groups_connection(keys, fake, db):
    fake.issued = iter([(ACCESS_1, REFRESH_1), (ACCESS_2, REFRESH_2)])
    await _connect(db, LEOR_WS)
    await _connect(db, FAYE_WS)
    async with db() as s:
        rows = (await s.execute(select(HootsuiteConnection))).scalars().all()
    assert len(rows) == 1 and rows[0].workspace_id == FAYE_WS


# --- keeping it alive ------------------------------------------------------------------

async def test_a_refresh_saves_the_new_refresh_token_before_using_the_access_token(keys, fake, db):
    await _connect(db)
    async with db() as s:
        conn = await hootsuite.connection_for(s, LEOR_WS)
        conn.access_expires_at = hootsuite._now() - timedelta(minutes=1)
        await s.commit()
        token = await hootsuite.access_token(s, conn)
    assert token == ACCESS_2
    sent = [c for c in fake.calls if c[2].get("grant_type") == "refresh_token"][0][2]
    assert sent["refresh_token"] == REFRESH_1 and "client_secret" not in sent
    async with db() as s:
        row = await hootsuite.connection_for(s, LEOR_WS)
    assert hootsuite.unseal(row.refresh_token_enc) == REFRESH_2  # the spent one is gone
    assert row.access_expires_at > hootsuite._now() + timedelta(minutes=50)


async def test_a_refused_refresh_asks_for_a_new_sign_in(keys, fake, db):
    await _connect(db)
    fake.refresh_ok = False
    async with db() as s:
        conn = await hootsuite.connection_for(s, LEOR_WS)
        conn.access_expires_at = hootsuite._now() - timedelta(minutes=1)
        await s.commit()
        with pytest.raises(hootsuite.NeedsReconnect):
            await hootsuite.access_token(s, conn)
    async with db() as s:
        said = await hootsuite.status(s, LEOR_WS)
    assert said["status"] == "needs_reconnect" and not said["connected"]
    assert "already used" in said["problem"]


async def test_disconnect_forgets_it_and_revokes_at_hootsuite(keys, fake, db):
    await _connect(db)
    async with db() as s:
        assert await hootsuite.disconnect(s, FAYE_WS)
        assert await hootsuite.connection_for(s, LEOR_WS) is None
    revoked = [c for c in fake.calls if c[1] == hootsuite.REVOKE_URL][0][2]
    assert revoked["token"] == REFRESH_1


# --- the routes, behind the real fence ---------------------------------------------------

def _app(maker) -> httpx.AsyncClient:
    app = FastAPI()
    app.include_router(hs_router.router, prefix="/api/v1")
    app.include_router(hs_router.pages)

    async def session():
        async with maker() as s:
            yield s

    app.dependency_overrides[get_db] = session
    app.add_middleware(ScopedEditorGuard)
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=f"https://{HOST}")


def _as(key):
    return {"X-TCE-Editor-Key": key}


async def test_routes_connect_and_callback_end_on_the_card(keys, fake, db):
    async with _app(db) as client:
        assert (await client.get("/api/v1/hootsuite/status", headers=_as(LEOR_KEY))).json() == {"enabled": True, "connected": False}
        url = (await client.post("/api/v1/hootsuite/connect", headers=_as(LEOR_KEY))).json()["url"]
        assert dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))["redirect_uri"] == f"https://{HOST}/hootsuite/callback"
        state = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(url).query))["state"]
        back = await client.get(f"/hootsuite/callback?code=abc&state={state}&scope=offline", headers=_as(LEOR_KEY))
        assert back.status_code == 303 and back.headers["location"] == "/hootsuite?hs=connected"
        said = (await client.get("/api/v1/hootsuite/status", headers=_as(FAYE_KEY))).json()
        assert said["connected"] and [p["username"] for p in said["profiles"]] == ["The Integral Approach", "Leor Test"]
        again = await client.get(f"/hootsuite/callback?code=abc&state={state}", headers=_as(LEOR_KEY))
        assert again.headers["location"] == "/hootsuite?hs=expired"
        gone = (await client.post("/api/v1/hootsuite/disconnect", headers=_as(LEOR_KEY))).json()
        assert gone["disconnected"] and not gone["connected"]


async def test_cancel_on_hootsuites_page_says_so(keys, fake, db):
    async with _app(db) as client:
        back = await client.get("/hootsuite/callback?error=access_denied&state=x", headers=_as(LEOR_KEY))
    assert back.headers["location"] == "/hootsuite?hs=cancelled"


async def test_another_client_and_the_owner_never_reach_it(keys, fake, db):
    async with _app(db) as client:
        assert (await client.get("/api/v1/hootsuite/status", headers=_as(OTHER_KEY))).status_code == 403
        assert (await client.post("/api/v1/hootsuite/connect", headers=_as(OTHER_KEY))).status_code == 403
        assert (await client.get("/hootsuite/callback?code=a&state=b", headers=_as(OTHER_KEY))).status_code == 403
        assert (await client.get("/api/v1/hootsuite/status", headers=_as(OWNER_KEY))).json() == {"enabled": False}
        assert (await client.post("/api/v1/hootsuite/connect", headers=_as(OWNER_KEY))).status_code == 404
        assert (await client.get("/api/v1/hootsuite/status")).status_code == 401
    assert fake.calls == []


# --- the migration -------------------------------------------------------------------

VERSIONS = Path(__file__).resolve().parents[2] / "alembic" / "versions"


def _migration():
    spec = importlib.util.spec_from_file_location("migration_062", VERSIONS / "062_hootsuite_connection.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_062_follows_061_and_is_the_only_child():
    module = _migration()
    assert module.revision == "062" and module.down_revision == "061"
    children = [p.name for p in VERSIONS.glob("*.py") if 'down_revision = "061"' in p.read_text(encoding="utf-8")]
    assert children == ["062_hootsuite_connection.py"]


async def test_062_up_and_down_matches_the_models():
    engine = create_async_engine("sqlite+aiosqlite:///:memory:")

    def run(sync_conn, step):
        with Operations.context(MigrationContext.configure(sync_conn)):
            getattr(_migration(), step)()

    def shape(sync_conn):
        inspector = sa.inspect(sync_conn)
        return {t: {c["name"] for c in inspector.get_columns(t)} for t in inspector.get_table_names()}

    try:
        async with engine.begin() as conn:
            await conn.run_sync(lambda c: run(c, "upgrade"))
            after = await conn.run_sync(shape)
            for table in TABLES:
                assert after[table] == set(Base.metadata.tables[table].c.keys()), table
            await conn.run_sync(lambda c: run(c, "downgrade"))
            assert not set(TABLES) & set(await conn.run_sync(shape))
    finally:
        await engine.dispose()


def test_both_tables_are_global_to_the_workspace_filter():
    from tce.db.workspace_filter import GLOBAL_TABLES

    assert set(TABLES) <= GLOBAL_TABLES
    assert HootsuiteApp.__tablename__ in TABLES
