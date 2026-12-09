"""Approved videos go into the client's own Hootsuite (9-Dec, T-28067 phase 5, The Integral
Approach). Synthetic data and a fake Hootsuite: no real post, upload or paid call is made.

What is pinned here:
- a post routes only on a profile confirmed for THAT person and platform AND switched on,
  listed in his Hootsuite, of a type the platform can post to; YouTube and TikTok never;
  everything else stays on Download and Copy exactly as before;
- a routed post needs a time he picked, 20+ minutes ahead;
- the video is uploaded, Hootsuite says READY, then ONE message is booked; its id is kept on
  the row before the row says scheduled, and a row holding an id is never booked again
  (a second tap, a second run, a restart);
- one retry only after a network error or a 5xx, and only once Hootsuite was looked at and
  does not hold it; a 4xx is never sent again;
- a due post is asked of Hootsuite, never guessed;
- the two checkers below (one message per post; nothing sent after a 4xx) prove they can
  fail on a planted-bad version of the code.
"""

from __future__ import annotations

import json
import sys
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from tce.api.routers import production as prod
from tce.db.base import Base
from tce.editorial import library
from tce.models.editorial import RecordingUpload, TopicCandidate, VideoPublication
from tce.models.hootsuite import HootsuiteConnection
from tce.production import hootsuite, publishing
from tce.settings import settings
from tests.unit.test_publishing import KEY, app_client  # noqa: F401 - `app_client` is a fixture

LEOR_WS = uuid.UUID("1451e686-0000-4000-8000-000000000001")
FAYE_WS = uuid.UUID("d32ff9dd-0000-4000-8000-000000000002")
OTHER_WS = uuid.UUID("f3b9618a-0000-4000-8000-000000000003")
FB, IG, YT, LI = "115185509", "115185510", "115185511", "115185512"
ACCESS_1, REFRESH_1 = "access-one-" + uuid.uuid4().hex, "refresh-one-" + uuid.uuid4().hex
ACCESS_2, REFRESH_2 = "access-two-" + uuid.uuid4().hex, "refresh-two-" + uuid.uuid4().hex
VIDEO = b"\x00\x00\x00\x18ftypmp42" + bytes(range(256)) * 40
COPY = {
    "facebook": {"message": "Integral thinking holds the whole picture. #integral"},
    "instagram": {"caption": "The whole picture, in one walk."},
    "youtube": {"title": "The whole picture", "description": "d #shorts", "tags": ["shorts"]},
    "tiktok": {"caption": "Whole picture."},
}


def h(ws) -> dict:
    return {"Authorization": f"Bearer {KEY}", "X-Workspace-Id": str(ws)}


def _now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None, microsecond=0)


# ---------------------------------------------------------------------------- a fake Hootsuite


class FakeHootsuite:
    """Hootsuite's media, message and token answers, with its own planner and every call kept."""

    def __init__(self):
        self.calls: list[tuple[str, str, int]] = []  # (method, path, status it answered)
        self.posts: list[dict] = []  # every POST /v1/messages body, with the status it got
        self.planner: dict[str, dict] = {}
        self.uploaded: dict[str, bytes] = {}
        self.book_plan: list[str] = []  # what each POST /v1/messages does, in turn ("ok" when empty)
        self.media_polls = 0
        self.list_fails = False
        self.message_state: dict[str, dict] = {}
        self.issued = iter([(ACCESS_2, REFRESH_2)])

    def _answer(self, request: httpx.Request, status: int, **kw) -> httpx.Response:
        self.calls.append((request.method, request.url.path, status))
        return httpx.Response(status, **kw)

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url).split("?")[0]
        path = request.url.path
        if url == hootsuite.TOKEN_URL:
            access, refresh = next(self.issued)
            return self._answer(request, 200, json={"access_token": access, "refresh_token": refresh, "expires_in": 3600})
        if url.startswith("https://s3.fake.test/"):
            assert "Authorization" not in request.headers, "the upload address is S3: no Hootsuite token goes there"
            self.uploaded[path] = request.content
            assert int(request.headers["Content-Length"]) == len(request.content)
            return self._answer(request, 200)
        token = request.headers.get("Authorization", "")
        assert token.startswith("Bearer access-"), "every Hootsuite call carries a token"
        if url == hootsuite.API + "/media" and request.method == "POST":
            body = json.loads(request.content)
            assert body == {"sizeBytes": len(VIDEO), "mimeType": "video/mp4"}
            n = len(self.uploaded) + len([c for c in self.calls if c[1] == "/v1/media"])
            return self._answer(request, 200, json={"data": {"id": f"media-{n}", "uploadUrl": f"https://s3.fake.test/up/{n}"}})
        if path.startswith("/v1/media/"):
            self.media_polls += 1
            state = "READY" if self.media_polls % 2 == 0 else "QUEUED"
            return self._answer(request, 200, json={"data": {"id": path.rsplit("/", 1)[1], "state": state}})
        if url == hootsuite.API + "/messages" and request.method == "GET":
            if self.list_fails:
                return self._answer(request, 503, json={"errors": [{"code": 9000, "message": "internal"}]})
            q = dict(request.url.params)
            found = [m for m in self.planner.values()
                     if m["socialProfile"]["id"] == q["socialProfileIds"]
                     and q["startTime"] <= m["scheduledSendTime"] <= q["endTime"]]
            return self._answer(request, 200, json={"data": found})
        if url == hootsuite.API + "/messages" and request.method == "POST":
            body = json.loads(request.content)
            step = self.book_plan.pop(0) if self.book_plan else "ok"
            if step == "connect":
                self.posts.append({**body, "_status": "connect-error"})
                raise httpx.ConnectError("refused", request=request)
            if step in ("ok", "landed-timeout"):
                mid = str(4138476000 + len(self.planner))
                self.planner[mid] = {"id": mid, "state": "SCHEDULED", "text": body["text"],
                                     "socialProfile": {"id": body["socialProfileIds"][0]},
                                     "scheduledSendTime": body["scheduledSendTime"]}
                if step == "landed-timeout":
                    self.posts.append({**body, "_status": "read-timeout"})
                    raise httpx.ReadTimeout("no answer", request=request)
                self.posts.append({**body, "_status": 200})
                return self._answer(request, 200, json={"data": [{"id": mid, "state": "SCHEDULED"}]})
            status = int(step)
            self.posts.append({**body, "_status": status})
            return self._answer(request, status, json={"errors": [{"code": 4000, "message": f"Hootsuite said {status}"}]})
        if path.startswith("/v1/messages/"):
            mid = path.rsplit("/", 1)[1]
            if mid in self.message_state:
                return self._answer(request, 200, json={"data": {"id": mid, **self.message_state[mid]}})
            if mid in self.planner:
                return self._answer(request, 200, json={"data": self.planner[mid]})
            return self._answer(request, 400, json={"errors": [{"code": 4001, "message": "Resource not found"}]})
        return self._answer(request, 404, json={"errors": [{"code": 4001, "message": "unknown"}]})


# ---------------------------------------------------------------------------- the two checkers


def one_message_per_post(fake: FakeHootsuite) -> None:
    """Never two messages in his planner for one post (same profile, time and words)."""
    seen: dict[tuple, str] = {}
    for mid, m in fake.planner.items():
        key = (m["socialProfile"]["id"], m["scheduledSendTime"], m["text"])
        assert key not in seen, f"two messages for one post in his Hootsuite: {seen[key]} and {mid}"
        seen[key] = mid


def nothing_sent_after_a_refusal(fake: FakeHootsuite) -> None:
    """A post Hootsuite refused with a 4xx is never sent to it again."""
    refused: set[tuple] = set()
    for body in fake.posts:
        key = (tuple(body["socialProfileIds"]), body["scheduledSendTime"], body["text"])
        assert key not in refused, "a post Hootsuite refused (4xx) was sent to it again"
        if isinstance(body["_status"], int) and 400 <= body["_status"] < 500:
            refused.add(key)


# ---------------------------------------------------------------------------- fixtures


@pytest.fixture
def fake(monkeypatch):
    fake = FakeHootsuite()
    monkeypatch.setattr(hootsuite, "_client", lambda: httpx.AsyncClient(transport=httpx.MockTransport(fake.handler)))
    monkeypatch.setattr(hootsuite, "MEDIA_POLL_SECONDS", 0.0)
    return fake


@pytest.fixture
def told(monkeypatch):
    """What the account's agent was told (the send command itself is never run)."""
    lines: list[tuple[str, str]] = []

    async def record(command, agent, text):
        lines.append((agent, text))

    monkeypatch.setattr(settings, "hootsuite_alert_command", sys.executable)  # a command that exists here
    monkeypatch.setattr(hootsuite, "_send_to_agent", record)
    hootsuite._TOLD.clear()
    return lines


@pytest.fixture
async def leor(app_client, monkeypatch, tmp_path, fake):  # noqa: F811 - pytest fixture by name
    """Leor's client workspace with his Hootsuite connected: Facebook confirmed and on;
    Instagram confirmed but not switched on; YouTube mapped to a YouTube profile."""
    client, sm, ran, _asked = app_client
    engine = sm.kw["bind"]
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: Base.metadata.create_all(
            c, tables=[Base.metadata.tables[t] for t in ("hootsuite_apps", "hootsuite_connections")]))
    monkeypatch.setattr(settings, "person_switch_groups", f"leor:Leor:{LEOR_WS},faye:Faye:{FAYE_WS}")
    monkeypatch.setattr(settings, "hootsuite_workspaces", f"{LEOR_WS},{FAYE_WS}")
    monkeypatch.setattr(settings, "hootsuite_alert_command", "")
    hootsuite._LOCKS.clear()
    persona = SimpleNamespace(name="Leor", language="en")

    async def personas(ws, db=None):
        return persona if ws in (LEOR_WS, FAYE_WS, OTHER_WS) else None

    monkeypatch.setattr(prod, "_persona", personas)
    (tmp_path / "social.mp4").write_bytes(VIDEO)
    async with sm() as s:
        s.add(HootsuiteConnection(
            workspace_id=LEOR_WS, status="connected", client_id="client-1", redirect_uri="https://x.test/cb",
            access_token_enc=hootsuite.seal(ACCESS_1), refresh_token_enc=hootsuite.seal(REFRESH_1),
            access_expires_at=_now() + timedelta(hours=1), connected_at=_now(),
            member_name="Leor Test",
            profiles=[
                {"id": FB, "type": "FACEBOOKPAGE", "network": "Facebook page", "username": "The Integral Approach"},
                {"id": IG, "type": "INSTAGRAMBUSINESS", "network": "Instagram (business)", "username": "integralapproach"},
                {"id": YT, "type": "YOUTUBECHANNEL", "network": "YouTube", "username": "Integral"},
                {"id": LI, "type": "LINKEDIN", "network": "LinkedIn", "username": "Leor Test"},
            ],
            profile_map={str(LEOR_WS): {
                "facebook": {"profile_id": FB, "confirmed": "Leor by email, 10 Dec", "on": True},
                "instagram": {"profile_id": IG, "confirmed": "Leor by email, 10 Dec", "on": False},
                "youtube": {"profile_id": YT, "confirmed": "Leor by email, 10 Dec", "on": True},
            }},
        ))
        await s.commit()
    return client, sm


async def _video(sm, ws=LEOR_WS) -> uuid.UUID:
    async with sm() as s:
        cand = TopicCandidate(workspace_id=ws, week_start=datetime(2026, 12, 7), moment_ids=["m"], title="Whole picture",
                              lesson="l", audience="a", public_angle="p", gates={}, status="recorded")
        s.add(cand)
        await s.flush()
        up = RecordingUpload(workspace_id=ws, candidate_id=cand.id, original_filename="w.mp4", storage_path="/tmp/w.mp4",
                             sha256=uuid.uuid4().hex * 2, status="edited", edited_path="/tmp/w-edited.mp4")
        s.add(up)
        await s.flush()
        for platform in publishing.CLIENT_PLATFORMS:
            s.add(VideoPublication(workspace_id=ws, upload_id=up.id, candidate_id=cand.id, platform=platform,
                                   status="draft", copy=dict(COPY[platform])))
        await s.commit()
        return up.id


async def _rows(sm, uid, ws=LEOR_WS) -> dict[str, VideoPublication]:
    async with sm() as s:
        return await prod._publications(s, ws, uid)


async def _tap(client, monkeypatch, uid, platforms, at, ws=LEOR_WS):
    spawned: list = []
    monkeypatch.setattr(prod, "_spawn", spawned.append)
    body = {"platforms": platforms, "at": at.isoformat() + "Z" if at else None}
    r = await client.post(f"/api/v1/production/uploads/{uid}/publishing/publish", json=body, headers=h(ws))
    return r, (spawned[0] if spawned else None)


# ---------------------------------------------------------------------------- which posts route


def _conn(profile_map, profiles=None, status="connected"):
    return HootsuiteConnection(status=status, profile_map=profile_map, profiles=profiles or [
        {"id": FB, "type": "FACEBOOKPAGE", "network": "Facebook page", "username": "The Integral Approach"},
        {"id": YT, "type": "YOUTUBECHANNEL", "network": "YouTube", "username": "Integral"},
        {"id": LI, "type": "LINKEDIN", "network": "LinkedIn", "username": "Leor Test"},
    ])


def test_only_a_confirmed_switched_on_listed_profile_of_the_right_kind_routes():
    ok = {"profile_id": FB, "confirmed": "Leor, 10 Dec", "on": True}
    assert hootsuite.routes_from(_conn({str(LEOR_WS): {"facebook": ok}}), LEOR_WS) == {
        "facebook": {"profile_id": FB, "label": "The Integral Approach (Facebook page)"}}
    for bad in (
        {"facebook": {**ok, "on": False}},  # confirmed, not switched on yet (gate b)
        {"facebook": {**ok, "on": "yes"}},  # only a real True switches it on
        {"facebook": {**ok, "confirmed": ""}},  # never confirmed
        {"facebook": FB},  # a bare id is not a confirmed entry
        {"facebook": {**ok, "profile_id": "999"}},  # not in his Hootsuite
        {"facebook": {**ok, "profile_id": LI}},  # a LinkedIn profile is not a Facebook page
        {"youtube": {**ok, "profile_id": YT}},  # Hootsuite's API does not post YouTube
        {"tiktok": {**ok, "profile_id": FB}},
    ):
        assert hootsuite.routes_from(_conn({str(LEOR_WS): bad}), LEOR_WS) == {}, bad
    # Leor's entry is never Faye's.
    assert hootsuite.routes_from(_conn({str(LEOR_WS): {"facebook": ok}}), FAYE_WS) == {}


def test_a_message_id_is_read_only_from_tces_own_marker():
    assert hootsuite.message_id("hootsuite:4138476039") == "4138476039"
    for other in (None, "", "hootsuite:", "4138476039", "row-123", "fb_post_id=1"):
        assert hootsuite.message_id(other) is None, other


# ---------------------------------------------------------------------------- the tap


async def test_a_client_with_no_route_is_refused_exactly_as_before(leor, monkeypatch):
    client, sm = leor
    async with sm() as s:
        conn = (await s.execute(HootsuiteConnection.__table__.select())).first()
        await s.execute(HootsuiteConnection.__table__.update().values(profile_map={}).where(
            HootsuiteConnection.__table__.c.id == conn.id))
        await s.commit()
    uid = await _video(sm)
    r, spawned = await _tap(client, monkeypatch, uid, ["facebook"], _now() + timedelta(hours=2))
    assert r.status_code == 409 and r.json()["detail"] == prod.client_posting_detail(LEOR_WS)
    assert spawned is None


async def test_a_routed_post_needs_a_time_twenty_minutes_ahead_and_only_routed_platforms(leor, monkeypatch, fake):
    client, sm = leor
    uid = await _video(sm)
    for platforms, at, code, words in (
        (["instagram"], _now() + timedelta(hours=2), 409, "Instagram Reel is not set up to go through your Hootsuite"),
        (["facebook", "youtube"], _now() + timedelta(hours=2), 409, "YouTube Short is not set up"),
        (["tiktok"], _now() + timedelta(hours=2), 409, "TikTok is not set up"),
        (["facebook"], None, 409, "at least 20 minutes ahead"),
        (["facebook"], _now() + timedelta(minutes=17), 400, "at least 20 minutes ahead"),
    ):
        r, spawned = await _tap(client, monkeypatch, uid, platforms, at)
        assert r.status_code == code and words in r.json()["detail"], (platforms, r.json())
        assert spawned is None
    assert {p.status for p in (await _rows(sm, uid)).values()} == {"draft"}
    assert fake.calls == [], "nothing reached Hootsuite"


async def test_another_client_without_hootsuite_never_reaches_it(leor, monkeypatch, fake):
    client, sm = leor
    uid = await _video(sm, OTHER_WS)
    r, spawned = await _tap(client, monkeypatch, uid, ["facebook"], _now() + timedelta(hours=2), ws=OTHER_WS)
    assert r.status_code == 409 and r.json()["detail"] == prod.client_posting_detail(OTHER_WS)
    assert fake.calls == []


# ---------------------------------------------------------------------------- the booking


async def test_the_video_is_uploaded_then_one_message_is_booked_and_kept(leor, monkeypatch, fake, told):
    client, sm = leor
    uid = await _video(sm)
    at = _now().replace(second=0) + timedelta(hours=3)
    r, posting = await _tap(client, monkeypatch, uid, ["facebook"], at)
    assert r.status_code == 202
    await posting
    pub = (await _rows(sm, uid))["facebook"]
    assert pub.status == "scheduled" and pub.scheduled_for == at
    assert pub.detail == "Scheduled in Hootsuite on The Integral Approach (Facebook page)"
    [mid] = fake.planner
    assert pub.external_id == f"hootsuite:{mid}"
    [body] = fake.posts
    assert body["text"] == COPY["facebook"]["message"]
    assert body["socialProfileIds"] == [FB]
    assert body["scheduledSendTime"] == at.isoformat() + "Z"
    assert body["media"] == [{"id": "media-0"}] and body["emailNotification"] is False
    assert list(fake.uploaded.values()) == [VIDEO], "the upload copy itself went to the upload address"
    assert fake.media_polls >= 2, "booked only once Hootsuite said READY"
    order = [(c[0], c[1]) for c in fake.calls]
    assert order.index(("PUT", "/up/0")) < order.index(("POST", "/v1/messages")), "uploaded before it was booked"
    assert [p.status for k, p in (await _rows(sm, uid)).items() if k != "facebook"] == ["draft"] * 3
    one_message_per_post(fake)
    assert told == []


async def test_a_booked_post_is_never_booked_again(leor, monkeypatch, fake):
    client, sm = leor
    uid = await _video(sm)
    at = _now().replace(second=0) + timedelta(hours=3)
    _r, posting = await _tap(client, monkeypatch, uid, ["facebook"], at)
    await posting
    # A second tap is refused; a second run books nothing.
    again, spawned = await _tap(client, monkeypatch, uid, ["facebook"], at)
    assert again.status_code == 409 and spawned is None
    await prod.publish_video(uid, LEOR_WS, ["facebook"], at)
    # A crash after the id was kept but before the row said scheduled: the run, and the
    # restart, call it scheduled without sending anything.
    async with sm() as s:
        pub = (await prod._publications(s, LEOR_WS, uid))["facebook"]
        pub.status, pub.detail = "posting", prod.HOOTSUITE_BOOKING
        await s.commit()
    await prod.publish_video(uid, LEOR_WS, ["facebook"], at)
    assert (await _rows(sm, uid))["facebook"].status == "scheduled"
    async with sm() as s:
        pub = (await prod._publications(s, LEOR_WS, uid))["facebook"]
        pub.status, pub.detail = "posting", prod.HOOTSUITE_BOOKING
        await s.commit()
    spawned: list = []
    monkeypatch.setattr(prod, "_spawn", spawned.append)
    monkeypatch.setattr(settings, "production_auto_edit", True)
    await prod.resume_auto_work()
    for coro in spawned:
        coro.close()
    pub = (await _rows(sm, uid))["facebook"]
    assert pub.status == "scheduled" and pub.external_id.startswith("hootsuite:")
    assert len(fake.posts) == 1 and len(fake.planner) == 1
    one_message_per_post(fake)


async def test_a_restart_in_the_middle_of_booking_points_at_the_planner(leor, monkeypatch, fake):
    client, sm = leor
    uid = await _video(sm)
    async with sm() as s:
        pub = (await prod._publications(s, LEOR_WS, uid))["facebook"]
        pub.status, pub.detail, pub.scheduled_for = "posting", prod.HOOTSUITE_BOOKING, _now() + timedelta(hours=3)
        await s.commit()
    spawned: list = []
    monkeypatch.setattr(prod, "_spawn", spawned.append)
    monkeypatch.setattr(settings, "production_auto_edit", True)
    await prod.resume_auto_work()
    assert not [c for c in spawned if c.__name__ == "publish_video"]
    for coro in spawned:
        coro.close()
    pub = (await _rows(sm, uid))["facebook"]
    assert pub.status == "failed" and "Look in Hootsuite's planner" in pub.detail
    assert fake.posts == []


async def test_a_4xx_is_never_sent_again_and_the_agent_hears_it_once(leor, monkeypatch, fake, told):
    client, sm = leor
    uid = await _video(sm)
    fake.book_plan = ["400"]
    _r, posting = await _tap(client, monkeypatch, uid, ["facebook"], _now() + timedelta(hours=3))
    await posting
    pub = (await _rows(sm, uid))["facebook"]
    assert pub.status == "failed" and pub.external_id is None
    assert pub.detail == "Did not go into Hootsuite: Hootsuite refused the post: Hootsuite said 400"
    assert len(fake.posts) == 1
    nothing_sent_after_a_refusal(fake)
    [(agent, line)] = told
    assert agent == "dev" and line.startswith("From TCE (Hootsuite): Leor's Facebook Page post did not go into Hootsuite")
    for secret in (ACCESS_1, REFRESH_1, ACCESS_2, REFRESH_2):
        assert secret not in line and secret not in pub.detail


async def test_a_5xx_is_tried_once_more_and_then_reported(leor, monkeypatch, fake, told):
    client, sm = leor
    uid = await _video(sm)
    fake.book_plan = ["502"]
    _r, posting = await _tap(client, monkeypatch, uid, ["facebook"], _now() + timedelta(hours=3))
    await posting
    assert (await _rows(sm, uid))["facebook"].status == "scheduled"
    assert [b["_status"] for b in fake.posts] == [502, 200]
    one_message_per_post(fake)

    uid2 = await _video(sm)
    fake.book_plan = ["503", "503"]
    _r, posting = await _tap(client, monkeypatch, uid2, ["facebook"], _now() + timedelta(hours=4))
    await posting
    pub = (await _rows(sm, uid2))["facebook"]
    assert pub.status == "failed" and "Tried twice" in pub.detail and "planner" in pub.detail
    assert [b["_status"] for b in fake.posts] == [502, 200, 503, 503], "never a third try"


async def test_a_booking_that_landed_without_an_answer_is_found_not_sent_again(leor, monkeypatch, fake):
    client, sm = leor
    uid = await _video(sm)
    fake.book_plan = ["landed-timeout"]
    _r, posting = await _tap(client, monkeypatch, uid, ["facebook"], _now() + timedelta(hours=3))
    await posting
    pub = (await _rows(sm, uid))["facebook"]
    [mid] = fake.planner
    assert pub.status == "scheduled" and pub.external_id == f"hootsuite:{mid}"
    assert len(fake.posts) == 1
    one_message_per_post(fake)


async def test_when_hootsuite_cannot_be_looked_at_nothing_is_sent_again(leor, monkeypatch, fake):
    client, sm = leor
    uid = await _video(sm)
    fake.book_plan = ["landed-timeout"]
    real = hootsuite.find_message
    calls = {"n": 0}

    async def first_look_fine_then_down(*a, **k):
        calls["n"] += 1
        if calls["n"] > 1:
            fake.list_fails = True
        return await real(*a, **k)

    monkeypatch.setattr(hootsuite, "find_message", first_look_fine_then_down)
    _r, posting = await _tap(client, monkeypatch, uid, ["facebook"], _now() + timedelta(hours=3))
    await posting
    pub = (await _rows(sm, uid))["facebook"]
    assert pub.status == "failed" and "could not see whether it reached your planner" in pub.detail
    assert len(fake.posts) == 1, "not sent again blind"


async def test_a_connection_that_never_opened_is_tried_once_more(leor, monkeypatch, fake):
    client, sm = leor
    uid = await _video(sm)
    fake.book_plan = ["connect"]
    _r, posting = await _tap(client, monkeypatch, uid, ["facebook"], _now() + timedelta(hours=3))
    await posting
    assert (await _rows(sm, uid))["facebook"].status == "scheduled"
    assert [b["_status"] for b in fake.posts] == ["connect-error", 200]
    one_message_per_post(fake)


async def test_an_expired_sign_in_is_renewed_before_booking(leor, monkeypatch, fake):
    client, sm = leor
    async with sm() as s:
        await s.execute(HootsuiteConnection.__table__.update().values(access_expires_at=_now() - timedelta(minutes=5)))
        await s.commit()
    uid = await _video(sm)
    _r, posting = await _tap(client, monkeypatch, uid, ["facebook"], _now() + timedelta(hours=3))
    await posting
    assert (await _rows(sm, uid))["facebook"].status == "scheduled"
    async with sm() as s:
        conn = (await s.execute(HootsuiteConnection.__table__.select())).first()
    assert hootsuite.unseal(conn.refresh_token_enc) == REFRESH_2, "the rotated refresh token was kept"


async def test_a_time_that_came_too_close_is_refused_before_anything_is_sent(leor, monkeypatch, fake):
    client, sm = leor
    uid = await _video(sm)
    async with sm() as s:
        pub = (await prod._publications(s, LEOR_WS, uid))["facebook"]
        pub.status, pub.detail = "posting", "Queued"
        await s.commit()
    await prod.publish_video(uid, LEOR_WS, ["facebook"], _now() + timedelta(minutes=14))
    pub = (await _rows(sm, uid))["facebook"]
    assert pub.status == "failed" and "less than 15 minutes away" in pub.detail
    assert fake.posts == [] and fake.uploaded == {}


# ---------------------------------------------------------------------------- the planted-bad cases


async def test_planted_bad_a_second_message_for_one_post_is_caught(leor, monkeypatch, fake):
    """The checker must fail when the code forgets a row's message id and books again."""
    client, sm = leor
    uid = await _video(sm)
    at = _now().replace(second=0) + timedelta(hours=3)
    _r, posting = await _tap(client, monkeypatch, uid, ["facebook"], at)
    await posting
    monkeypatch.setattr(hootsuite, "message_id", lambda external_id: None)  # planted: the id is not read

    async def never_found(*a, **k):
        return None

    monkeypatch.setattr(hootsuite, "find_message", never_found)  # planted: the planner is not looked at
    async with sm() as s:
        pub = (await prod._publications(s, LEOR_WS, uid))["facebook"]
        pub.status = "posting"
        await s.commit()
    await prod.publish_video(uid, LEOR_WS, ["facebook"], at)
    with pytest.raises(AssertionError, match="two messages for one post"):
        one_message_per_post(fake)


async def test_planted_bad_a_4xx_sent_again_is_caught(leor, monkeypatch, fake):
    """The checker must fail when the code treats Hootsuite's refusal like a network blip."""
    client, sm = leor
    uid = await _video(sm)
    real_book = hootsuite._book

    async def retries_a_refusal(token, body):  # planted: a 4xx is tried again
        try:
            return await real_book(token, body)
        except hootsuite.NeedsReconnect:
            raise
        except hootsuite.HootsuiteError as exc:
            return None, False, str(exc)

    monkeypatch.setattr(hootsuite, "_book", retries_a_refusal)
    fake.book_plan = ["400", "400"]
    _r, posting = await _tap(client, monkeypatch, uid, ["facebook"], _now() + timedelta(hours=3))
    await posting
    with pytest.raises(AssertionError, match="was sent to it again"):
        nothing_sent_after_a_refusal(fake)


# ---------------------------------------------------------------------------- after its time


async def _due(sm, state: dict | None, fake: FakeHootsuite):
    uid = await _video(sm)
    at = _now() - timedelta(hours=1)
    mid = "4138476999"
    if state is not None:
        fake.message_state[mid] = state
    async with sm() as s:
        pub = (await prod._publications(s, LEOR_WS, uid))["facebook"]
        pub.status, pub.scheduled_for, pub.external_id = "scheduled", at, f"hootsuite:{mid}"
        await s.commit()
    return uid


async def _settle(sm, monkeypatch):
    async def hs_check(ws, external_id):
        async with sm() as s:
            return await hootsuite.message_outcome(s, ws, external_id)

    async def skill_never(platform, row_id):
        raise AssertionError("a Hootsuite post is never asked of the schedule-* skills")

    monkeypatch.setattr(library, "_hootsuite_check", hs_check)
    library._last_asked.clear()
    library._rechecked.clear()
    async with sm() as s:
        await library.settle_due_schedules(s, LEOR_WS, check=skill_never)


@pytest.mark.parametrize("state, status, words", [
    ({"state": "SENT", "postId": "177_9", "postUrl": "https://www.facebook.com/177/posts/9"}, "posted", None),
    ({"state": "SEND_FAILED_PERMANENTLY"}, "failed", "Hootsuite could not post it"),
    ({"state": "REJECTED"}, "failed", "rejected in Hootsuite"),
    ({"state": "SCHEDULED"}, "scheduled", "still shows it as scheduled"),
    ({"state": "PENDING_APPROVAL"}, "scheduled", "waiting for approval"),
    (None, "failed", "no longer in Hootsuite's planner"),
])
async def test_a_due_post_is_asked_of_hootsuite(leor, monkeypatch, fake, state, status, words):
    client, sm = leor
    uid = await _due(sm, state, fake)
    await _settle(sm, monkeypatch)
    pub = (await _rows(sm, uid))["facebook"]
    assert pub.status == status, pub.detail
    if status == "posted":
        assert pub.url == "https://www.facebook.com/177/posts/9"
    else:
        assert words in pub.detail


async def test_a_due_post_hootsuite_cannot_be_asked_about_is_never_guessed(leor, monkeypatch, fake):
    client, sm = leor
    uid = await _due(sm, {"state": "SENT"}, fake)

    async def down(ws, external_id):
        raise httpx.ConnectError("down")

    monkeypatch.setattr(library, "_hootsuite_check", down)
    library._last_asked.clear()
    async with sm() as s:
        await library.settle_due_schedules(s, LEOR_WS, check=None)
    pub = (await _rows(sm, uid))["facebook"]
    assert pub.status == "scheduled" and "Not confirmed yet" in pub.detail


# ---------------------------------------------------------------------------- what the card reads


# ---------------------------------------------------------------------------- a login with no profile yet
# 9-Dec, found on live after the release: Leor's and Faye's workspaces have their own
# logins but no persona, no idea lanes and English, so TCE took them for owner
# workspaces: their Library offered "Post the ticked ones now" through the owner's own
# accounts, and the Hootsuite route was never reached. The fixture above gives Leor a
# persona; these run the way live is.


def _logins(monkeypatch):
    from pydantic import SecretStr

    monkeypatch.setattr(settings, "editor_workspace_keys",
                        SecretStr(f"{'l' * 24}:{LEOR_WS},{'f' * 24}:{FAYE_WS}"))


async def _no_profile_yet(ws, db=None):
    return None


def test_a_workspace_with_its_own_login_is_a_client_before_its_profile_exists(monkeypatch):
    _logins(monkeypatch)
    assert publishing.is_client_workspace(LEOR_WS, None)
    assert publishing.is_client_workspace(FAYE_WS, None)
    assert publishing.is_client_workspace(str(LEOR_WS), None), "a workspace id given as text"
    assert not publishing.is_client_workspace(uuid.uuid4(), None), "no login, no profile: as before"


async def test_a_login_with_no_profile_never_posts_through_the_owners_accounts(leor, monkeypatch, fake):
    client, sm = leor
    _logins(monkeypatch)
    monkeypatch.setattr(prod, "_persona", _no_profile_yet)
    async with sm() as s:
        conn = (await s.execute(HootsuiteConnection.__table__.select())).first()
        await s.execute(HootsuiteConnection.__table__.update().values(profile_map={}).where(
            HootsuiteConnection.__table__.c.id == conn.id))
        await s.commit()
    uid = await _video(sm)
    r, spawned = await _tap(client, monkeypatch, uid, ["facebook"], _now() + timedelta(hours=2))
    if spawned is not None:
        spawned.close()  # the owner's posting path: never run it, only show that it was taken
    assert r.status_code == 409 and r.json()["detail"] == prod.client_posting_detail(LEOR_WS), r.json()
    assert spawned is None
    assert fake.calls == []


async def test_a_login_with_no_profile_reaches_its_switched_on_hootsuite(leor, monkeypatch, fake, told):
    client, sm = leor
    _logins(monkeypatch)
    monkeypatch.setattr(prod, "_persona", _no_profile_yet)
    owner_path: list = []

    async def owners_accounts(*args, **kwargs):
        owner_path.append(args[:2])  # never posts: only shows the owner's path was taken

    monkeypatch.setattr(prod, "_publish_side_by_side", owners_accounts)
    uid = await _video(sm)
    at = _now().replace(second=0) + timedelta(hours=3)
    r, posting = await _tap(client, monkeypatch, uid, ["facebook"], at)
    assert r.status_code == 202, r.json()
    await posting
    assert owner_path == [], "his post took the owner's path to the owner's accounts"
    pub = (await _rows(sm, uid))["facebook"]
    assert pub.status == "scheduled", (pub.status, pub.detail)
    assert len(fake.posts) == 1 and fake.posts[0]["socialProfileIds"] == [FB]
    one_message_per_post(fake)


async def test_the_library_of_a_login_with_no_profile_is_a_clients(leor, monkeypatch):
    client, sm = leor
    _logins(monkeypatch)
    from tce.editorial import persona as persona_service

    async def none(db, ws):
        return None

    monkeypatch.setattr(persona_service, "load_persona", none)
    async with sm() as s:
        his = await library._post_by_hand(s, LEOR_WS)
        faye = await library._post_by_hand(s, FAYE_WS)
    assert his["hootsuite"] == {"facebook": "The Integral Approach (Facebook page)"}
    assert his["post_by_hand"].startswith("Facebook goes into your Hootsuite at the time you pick")
    assert faye == {"post_by_hand": publishing.client_posting_detail("en")}


async def test_the_library_names_his_hootsuite_posts_and_keeps_the_rest_on_copy(leor, monkeypatch):
    client, sm = leor
    from tce.editorial import persona as persona_service

    async def personas(db, ws):
        return SimpleNamespace(name="Leor", language="en")

    monkeypatch.setattr(persona_service, "load_persona", personas)
    async with sm() as s:
        his = await library._post_by_hand(s, LEOR_WS)
        faye = await library._post_by_hand(s, FAYE_WS)
        other = await library._post_by_hand(s, OTHER_WS)
    assert his["hootsuite"] == {"facebook": "The Integral Approach (Facebook page)"}
    assert his["post_by_hand"].startswith("Facebook goes into your Hootsuite at the time you pick")
    assert "hootsuite" not in faye, "Faye's posts need her own confirmed entries"
    assert faye["post_by_hand"] == other["post_by_hand"] == publishing.client_posting_detail("en")
