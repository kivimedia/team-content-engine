"""Keeping Leor's Hootsuite sign-in alive (16-Dec, T-29766, The Integral Approach).

Leor connected at about 15:55 UTC and at 17:57 Hootsuite refused the renewal with "The
refresh token was already used". Nothing in TCE said when the sign-in was last renewed or
how long Hootsuite gave it, and a renewal whose caller went away could lose the new key.
Pinned here:
- a renewal whose caller is cancelled mid-flight still saves the new refresh token;
- a refusal reads the row once more and uses a newer key saved meanwhile;
- every renewal leaves one dated log line with its caller and Hootsuite's lifetime,
  and never a token;
- a refusal says when the saved sign-in was due, on the Settings card.
"""

from __future__ import annotations

import asyncio
from datetime import timedelta

import httpx
import pytest
from structlog.testing import capture_logs

from tce.production import hootsuite

from .test_hootsuite_connect import (  # noqa: F401 - fixtures
    ACCESS_1,
    ACCESS_2,
    LEOR_WS,
    REFRESH_1,
    REFRESH_2,
    _connect,
    db,
    fake,
    keys,
)


async def _expire(maker):
    async with maker() as s:
        conn = await hootsuite.connection_for(s, LEOR_WS)
        conn.access_expires_at = hootsuite._now() - timedelta(minutes=1)
        await s.commit()


async def test_a_cancelled_caller_does_not_lose_the_new_refresh_token(keys, fake, db, monkeypatch):
    await _connect(db)
    await _expire(db)
    answered = asyncio.Event()
    release = asyncio.Event()
    plain = fake.handler

    async def slow(request: httpx.Request) -> httpx.Response:
        response = plain(request)
        if str(request.url) == hootsuite.TOKEN_URL:
            answered.set()  # Hootsuite has spent REFRESH_1 and issued REFRESH_2 by now
            await release.wait()
        return response

    monkeypatch.setattr(hootsuite, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(slow)))

    async def caller():
        async with db() as s:
            conn = await hootsuite.connection_for(s, LEOR_WS)
            return await hootsuite.access_token(s, conn, "post check")

    waiting = asyncio.create_task(caller())
    await asyncio.wait_for(answered.wait(), 5)
    waiting.cancel()  # the request went away mid-renewal
    with pytest.raises(asyncio.CancelledError):
        await waiting
    release.set()
    for _ in range(50):
        if not getattr(hootsuite, "_RENEWALS", ()):
            break
        await asyncio.sleep(0.02)
    async with db() as s:
        row = await hootsuite.connection_for(s, LEOR_WS)
    assert hootsuite.unseal(row.refresh_token_enc) == REFRESH_2
    assert row.status == "connected"
    assert row.access_expires_at > hootsuite._now() + timedelta(minutes=50)


async def test_a_refusal_uses_a_newer_key_saved_meanwhile(keys, fake, db, monkeypatch):
    await _connect(db)
    await _expire(db)
    plain = fake.handler

    async def elsewhere(request: httpx.Request) -> httpx.Response:
        if str(request.url) == hootsuite.TOKEN_URL:
            # another renewal finished first and saved its keys; ours is refused
            async with db() as s:
                row = await hootsuite.connection_for(s, LEOR_WS)
                row.access_token_enc = hootsuite.seal(ACCESS_2)
                row.refresh_token_enc = hootsuite.seal(REFRESH_2)
                row.access_expires_at = hootsuite._now() + timedelta(hours=1)
                await s.commit()
            return httpx.Response(400, json={"error": "invalid_grant",
                                             "error_description": "The refresh token was already used"})
        return plain(request)

    monkeypatch.setattr(hootsuite, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(elsewhere)))
    told = []
    monkeypatch.setattr(hootsuite, "tell_agent", lambda text: told.append(text) or True)
    async with db() as s:
        conn = await hootsuite.connection_for(s, LEOR_WS)
        token = await hootsuite.access_token(s, conn, "post check")
    assert token == ACCESS_2
    async with db() as s:
        row = await hootsuite.connection_for(s, LEOR_WS)
    assert row.status == "connected" and told == []


async def test_every_renewal_leaves_one_dated_line_and_no_token(keys, fake, db):
    with capture_logs() as logs:
        await _connect(db)
        await _expire(db)
        async with db() as s:
            conn = await hootsuite.connection_for(s, LEOR_WS)
            await hootsuite.access_token(s, conn, "booking")
    events = {e["event"]: e for e in logs}
    assert events["hootsuite.connected"]["expires_in"] == 3600
    renewed = events["hootsuite.renewed"]
    assert renewed["caller"] == "booking" and renewed["expires_in"] == 3600
    assert renewed["new_refresh_token"] is True and renewed["due"].endswith("Z")
    flat = repr(logs)
    for secret in (ACCESS_1, ACCESS_2, REFRESH_1, REFRESH_2):
        assert secret not in flat


async def test_a_refusal_says_when_the_sign_in_was_due(keys, fake, db, monkeypatch):
    await _connect(db)
    await _expire(db)
    fake.refresh_ok = False
    told = []
    monkeypatch.setattr(hootsuite, "tell_agent", lambda text: told.append(text) or True)
    with capture_logs() as logs:
        async with db() as s:
            conn = await hootsuite.connection_for(s, LEOR_WS)
            with pytest.raises(hootsuite.NeedsReconnect):
                await hootsuite.access_token(s, conn, "post check")
    refused = [e for e in logs if e["event"] == "hootsuite.renewal_refused"]
    assert len(refused) == 1 and refused[0]["caller"] == "post check"
    assert "already used" in refused[0]["reason"]
    async with db() as s:
        said = await hootsuite.status(s, LEOR_WS)
    assert said["status"] == "needs_reconnect"
    assert "already used" in said["problem"] and "due for renewal at" in said["problem"]
    assert len(told) == 1 and "due for renewal at" in told[0]


async def test_a_renewal_that_gets_no_answer_says_so_with_its_time(keys, fake, db, monkeypatch):
    await _connect(db)
    await _expire(db)
    plain = fake.handler

    def dropped(request: httpx.Request) -> httpx.Response:
        if str(request.url) == hootsuite.TOKEN_URL:
            raise httpx.ReadTimeout("no answer", request=request)
        return plain(request)

    monkeypatch.setattr(hootsuite, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(dropped)))
    with capture_logs() as logs:
        async with db() as s:
            conn = await hootsuite.connection_for(s, LEOR_WS)
            with pytest.raises(hootsuite.HootsuiteError):
                await hootsuite.access_token(s, conn, "post check")
    lost = [e for e in logs if e["event"] == "hootsuite.renewal_unanswered"]
    assert len(lost) == 1 and lost[0]["error"] == "ReadTimeout" and lost[0]["caller"] == "post check"
