"""Private owner campaign routes, exact Reel identity and crash-safe history.

All inputs are synthetic. ASGI transport, local snapshots and in-memory rows only.
"""

import json
import os
import stat
import uuid
from datetime import datetime
from types import SimpleNamespace

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr

from tce.api.routers import growth as api
from tce.models.editorial import RecordingUpload, TopicCandidate, VideoPublication
from tce.settings import settings

OWNER = uuid.uuid4()
CLIENT = uuid.uuid4()
MEDIA = "18800000123456"
CODE = "Example_73-abc"
URL = f"https://www.instagram.com/reel/{CODE}/"
POST = {"media_id": MEDIA, "shortcode": CODE, "published_at": "2026-12-16T10:00:00Z",
        "media_type": "VIDEO", "media_product_type": "REELS", "observations": []}
IDENTITY = {"account_id": "178012340000", "username": "therealzivraviv"}


@pytest.fixture()
def files(monkeypatch, tmp_path):
    monkeypatch.setattr(api.hook_readbacks, "_VIEW_ROOT", tmp_path)
    monkeypatch.setattr(api.library, "store_path", lambda ws: tmp_path / str(ws) / "hooks.json")
    base = tmp_path / "instagram-owner"
    base.mkdir()
    data = {**IDENTITY, "timezone": "Asia/Jerusalem", "day_zero": "2026-12-01",
            "version": 1, "daily": [], "posts": [POST]}
    (base / "owner.json").write_text(json.dumps(IDENTITY), encoding="utf-8")
    (base / "summary.json").write_text(json.dumps(data), encoding="utf-8")
    return base


async def test_authenticate_before_reading_owner_state(monkeypatch, files):
    owner_key, client_key = uuid.uuid4().hex, uuid.uuid4().hex
    monkeypatch.setattr(settings, "private_access_key", SecretStr(owner_key))
    monkeypatch.setattr(settings, "editor_workspace_keys", SecretStr(f"{client_key}:{CLIENT}"))
    monkeypatch.setattr(settings, "editor_default_workspace_id", str(OWNER))
    monkeypatch.setattr(api.hook_readbacks, "owner_workspace_ids", lambda: {OWNER, CLIENT})

    async def topics(sm, ws, pinned):
        assert ws == OWNER
        return []

    monkeypatch.setattr(api, "_topics", topics)
    (files / "summary.json").unlink()
    app = FastAPI()
    app.include_router(api.router)
    app.dependency_overrides[api.get_editorial_sessionmaker] = lambda: None
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.get("/growth")).status_code == 401
        for headers in (
            {"X-TCE-Editor-Key": client_key},
            {"X-TCE-Editor-Key": client_key, "X-Workspace-Id": str(OWNER)},
            {"Authorization": f"Bearer {owner_key}", "X-Workspace-Id": str(CLIENT)},
        ):
            assert (await client.get("/growth", headers=headers)).status_code == 403
            response = await client.post("/growth/review", headers=headers, json={
                "revision": 0, "paused": True, "flags": [],
            })
            assert response.status_code == 403
            response = await client.post("/growth/link", headers=headers, json={
                "revision": 0, "upload_id": str(uuid.uuid4()), "edit_id": "cut-1", "shortcode": CODE,
            })
            assert response.status_code == 403
        response = await client.get("/growth", headers={"X-TCE-Editor-Key": owner_key})
        assert response.status_code == 200
        assert response.json()["report"] is None
        assert "no-store" in response.headers["cache-control"]
        assert "X-Workspace-Id" in response.headers["vary"]
        assert not api._path(OWNER).exists() and not api._path(CLIENT).exists()


@pytest.mark.parametrize(("external", "url"), [
    (None, URL), (None, f"https://instagram.com/p/{CODE}"),
    (MEDIA, None), (MEDIA, URL + "?igsh=discard#fragment"),
])
def test_exact_publication_identity(external, url):
    row = SimpleNamespace(external_id=external, url=url)
    assert api._exact(row, [POST]) == POST


@pytest.mark.parametrize(("external", "url"), [
    (None, None), (None, URL.replace("instagram.com", "instagram.com.invalid")),
    (None, URL.replace(CODE, CODE.lower())), (None, URL + "other/"),
    ("18800000123457", URL), (MEDIA, URL.replace(CODE, "different")),
])
def test_no_guessing_from_partial_or_contradictory_identity(external, url):
    row = SimpleNamespace(external_id=external, url=url)
    assert api._exact(row, [POST]) is None


def test_an_exact_media_match_does_not_override_a_pinned_render():
    from types import SimpleNamespace

    receipt = {"platform": "instagram", "external_id": "queue-id"}
    version = {"submitted_posts": {"pub": receipt}}
    row = SimpleNamespace(
        pub_id="pub", external_id="queue-id", url="https://www.instagram.com/reel/Unique1/",
        id="upload", render_ref="a", revisions={"a": version},
    )
    posts = [{"media_id": "112233", "shortcode": "Unique1"}]
    assert api._linked(row, posts, {}) == posts[0]
    row.render_ref = "b"
    assert api._linked(row, posts, {}) is None
    row.revisions["b"] = version
    assert api._linked(row, posts, {}) is None
    row.revisions = {"b": version}
    row.external_id = "new-queue-id"
    assert api._linked(row, posts, {}) is None


def test_duplicate_and_split_media_links_are_ambiguous():
    row = SimpleNamespace(external_id=MEDIA, url=URL)
    assert api._exact(row, [POST, dict(POST)]) is None
    assert api._exact(row, [{**POST, "shortcode": "second"},
                            {**POST, "media_id": "18800000123457"}]) is None


@pytest.mark.parametrize("override", [
    None, "not JSON", json.dumps({**IDENTITY, "account_id": "178012340001"}),
    json.dumps({**IDENTITY, "username": "other"}), "[]",
])
async def test_missing_or_wrong_owner_never_writes(files, override):
    assert api._summary()["posts"] == [POST]
    path = files / "owner.json"
    if override is None:
        path.unlink()
    else:
        path.write_text(override, encoding="utf-8")
    assert api._summary() is None
    with pytest.raises(HTTPException) as error:
        await api.review(api.Review(revision=0, flags=[], paused=True), ws=OWNER)
    assert error.value.status_code == 503
    assert not api._path(OWNER).exists()


def test_campaign_history_is_bound_to_one_account_and_start_day(files):
    data = api._summary()
    state = api._read(OWNER)
    api._check(state, data)
    for changed in ({"day_zero": "2026-12-02"}, {"account_id": "178012340001"}):
        with pytest.raises(HTTPException) as error:
            api._check(state, {**data, **changed})
        assert error.value.status_code == 409


def test_atomic_owner_only_file_and_optimistic_revision(files, monkeypatch):
    path = api._path(OWNER)
    assert api._commit(OWNER, 0, lambda s: s.update(review={"paused": True})) == {"revision": 1}
    original = path.read_bytes()
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert not api._path(CLIENT).exists()
    with pytest.raises(HTTPException) as stale:
        api._commit(OWNER, 0, lambda s: pytest.fail("a stale editor must not run the mutation"))
    assert stale.value.status_code == 409 and path.read_bytes() == original

    def interrupted(tmp, destination):
        assert destination == path and tmp.parent == path.parent
        assert json.loads(tmp.read_text(encoding="utf-8"))["revision"] == 2
        if os.name == "posix":
            assert stat.S_IMODE(tmp.stat().st_mode) == 0o600
        raise OSError("interrupted replace")

    with monkeypatch.context() as patch:
        patch.setattr(api.os, "replace", interrupted)
        with pytest.raises(OSError, match="interrupted replace"):
            api._commit(OWNER, 1, lambda s: s.update(review={"paused": False}))
    assert path.read_bytes() == original
    assert not list(path.parent.glob("*.tmp"))
    assert api._commit(OWNER, 1, lambda s: s.update(review={"paused": False})) == {"revision": 2}
    assert api._read(OWNER)["review"] == {"paused": False}


def test_unreadable_history_cannot_be_reinitialized(files):
    path = api._path(OWNER)
    path.parent.mkdir(parents=True)
    path.write_bytes(b"{")
    with pytest.raises(HTTPException) as error:
        api._commit(OWNER, 0, lambda s: s.clear())
    assert error.value.status_code == 503
    assert path.read_bytes() == b"{"


def _upload(candidate):
    return RecordingUpload(
        id=uuid.uuid4(), workspace_id=OWNER, candidate_id=candidate.id,
        original_filename="private.mp4", storage_path="private", sha256=uuid.uuid4().hex,
        render_ref="cut-1", duration_s=42.0, edit_plan={"kept_text": "The quote had no date."},
    )


def _posted(upload, **changes):
    row = dict(workspace_id=OWNER, platform="instagram", upload_id=upload.id, status="posted",
               candidate_id=upload.candidate_id, external_id=MEDIA, url=URL,
               posted_at=datetime(2026, 12, 16, 10))
    return VideoPublication(**{**row, **changes})


async def test_confirmation_needs_a_unique_current_owner_publication(files, editorial_session):
    db = editorial_session
    candidate = TopicCandidate(
        id=uuid.uuid4(), workspace_id=OWNER, week_start=datetime(2026, 12, 14),
        moment_ids=[], title="The missing date", lesson="Add a date to the quote.",
        audience="both", public_angle="Follow-up", gates={},
    )
    video = _upload(candidate)
    db.add_all([candidate, video, _posted(video)])
    # These have the right external identifiers but cannot belong to the experiment.
    for overrides in ({"platform": "facebook"}, {"workspace_id": CLIENT}, {"status": "scheduled"},
                      {"candidate_id": uuid.uuid4()}, {"posted_at": None}):
        extra = _upload(candidate)
        db.add_all([extra, _posted(extra, **overrides)])
    await db.commit()

    assignment = {"candidate_id": str(candidate.id), "assigned_at": "2026-12-12T10:00:00+00:00"}
    api._commit(OWNER, 0, lambda s: s["assignments"].update({"w1-1": assignment}))
    data = api._summary()

    async def current():
        return await api._matches(db, OWNER, api._read(OWNER), data)

    first, = await current()
    assert first["upload_id"] == str(video.id) and not first["exact_match"]
    payload = dict(revision=1, slot_id="w1-1", media_id=MEDIA, upload_id=str(video.id),
                   edit_id="cut-1", arm="story", organic=True)
    for invalid in ({"edit_id": "cut-2"}, {"upload_id": str(uuid.uuid4())},
                    {"slot_id": "w1-2"}, {"media_id": "18800000123457"}):
        with pytest.raises(HTTPException) as mismatch:
            await api.confirm(api.Confirm(**{**payload, **invalid}), ws=OWNER, sm=db)
        assert mismatch.value.status_code == 409
    assert await api.confirm(api.Confirm(**payload), ws=OWNER, sm=db) == {"revision": 2}
    confirmed, = await current()
    assert confirmed["exact_match"] and confirmed["edit_id"] == "cut-1"
    video.render_ref = "cut-2"
    await db.commit()
    revised, = await current()
    assert not revised["exact_match"]

    video.render_ref = "cut-1"
    duplicate = _upload(candidate)
    db.add_all([duplicate, _posted(duplicate)])
    await db.commit()
    assert not any(row["exact_match"] for row in await current())
    with pytest.raises(HTTPException) as conflict:
        await api.confirm(api.Confirm(**{**payload, "revision": 2}), ws=OWNER, sm=db)
    assert conflict.value.status_code == 409 and api._read(OWNER)["revision"] == 2


def test_manual_link_needs_the_same_short_code_media_id_and_edit():
    upload = uuid.uuid4()
    row = SimpleNamespace(id=upload, external_id="queue-item-42", url=None, render_ref="cut-1")
    links = {str(upload): {"edit_id": "cut-1", "media_id": MEDIA, "shortcode": CODE}}
    assert api._linked(row, [POST], {}) is None
    assert api._linked(row, [POST], links) == POST
    assert api._linked(row, [POST, dict(POST)], links) is None
    for change in ({"shortcode": "Different"}, {"media_id": "18800000123457"}):
        assert api._linked(row, [{**POST, **change}], links) is None
    for change in ({"render_ref": "cut-2"}, {"render_ref": None}, {"id": uuid.uuid4()},
                   {"external_id": "18800000123457"}, {"url": URL.replace(CODE, "Different")}):
        other = SimpleNamespace(**{**vars(row), **change})
        assert api._linked(other, [POST], links) is None
    # Once the native receipt resolves, an old manual fallback cannot replace it.
    native = {**POST, "shortcode": "Other_42", "media_id": "18800000123457"}
    row.external_id = native["media_id"]
    assert api._linked(row, [POST, native], links) == native


@pytest.mark.parametrize("posts", [
    [], [POST, dict(POST)], [{**POST, "shortcode": CODE.lower()}],
    [{**POST, "media_type": "IMAGE"}], [{**POST, "media_product_type": "STORY"}],
])
async def test_only_a_single_reel_in_the_owner_snapshot_can_be_linked(files, posts):
    data = api._summary()
    (files / "summary.json").write_text(json.dumps({**data, "posts": posts}), encoding="utf-8")
    body = api.Binding(revision=0, upload_id=str(uuid.uuid4()), edit_id="cut-1", shortcode=CODE)
    with pytest.raises(HTTPException) as error:
        await api.bind(body, ws=OWNER, sm=None)
    assert error.value.status_code == 422
    assert not api._path(OWNER).exists()


async def test_owner_link_fills_only_a_gap_then_needs_confirmation(files, editorial_session, monkeypatch):
    db = editorial_session
    candidate = TopicCandidate(
        id=uuid.uuid4(), workspace_id=OWNER, week_start=datetime(2026, 12, 14),
        moment_ids=[], title="The missing date", lesson="Add a date to the quote.",
        audience="both", public_angle="Follow-up", gates={},
    )
    first, second = _upload(candidate), _upload(candidate)
    db.add_all([candidate, first, second,
                _posted(first, url=None, external_id="queue-a"),
                _posted(second, url=None, external_id="queue-b")])
    await db.commit()
    data = api._summary()
    payload = dict(upload_id=str(first.id), edit_id="cut-1", shortcode=CODE)

    async def rejected(revision, **changes):
        before = api._read(OWNER)
        body = api.Binding(revision=revision, **{**payload, **changes})
        with pytest.raises(HTTPException) as error:
            await api.bind(body, ws=OWNER, sm=db)
        assert error.value.status_code == 409 and api._read(OWNER) == before

    await rejected(0)  # Unassigned original.
    assignment = {"candidate_id": str(candidate.id), "assigned_at": POST["published_at"]}
    api._commit(OWNER, 0, lambda s: s["assignments"].update({"w1-1": assignment}))
    await rejected(1)  # Publication must be strictly after assignment.
    assignment["assigned_at"] = "2026-12-12T10:00:00+00:00"
    api._commit(OWNER, 1, lambda s: s["assignments"].update({"w1-1": assignment}))
    await rejected(1)  # Stale tab.
    await rejected(2, edit_id="cut-2")
    assert not await api._matches(db, OWNER, api._read(OWNER), data)
    assert await api.bind(api.Binding(revision=2, **payload), ws=OWNER, sm=db) == {"revision": 3}
    state = api._read(OWNER)
    assert state["links"][str(first.id)] == {
        "edit_id": "cut-1", "media_id": MEDIA, "shortcode": CODE,
    }
    await rejected(3, upload_id=str(second.id))  # Same Reel cannot belong to two cuts.
    proposed, = await api._matches(db, OWNER, state, data)
    assert proposed["upload_id"] == str(first.id) and not proposed["exact_match"]
    body = api.Confirm(revision=3, slot_id="w1-1", media_id=MEDIA, upload_id=str(first.id),
                       edit_id="cut-1", arm="story", organic=True)
    assert await api.confirm(body, ws=OWNER, sm=db) == {"revision": 4}
    confirmed, = await api._matches(db, OWNER, api._read(OWNER), data)
    assert confirmed["exact_match"] and confirmed["media_id"] == MEDIA

    # A new render breaks the manual link and must pause the report without
    # deleting the previously confirmed cut or silently assigning that result.
    first.render_ref = "cut-2"
    await db.commit()

    # Exercise the report after the fixture's publication even on an earlier test day.
    class AfterPublication(datetime):
        @classmethod
        def now(cls, tz=None):
            return cls(2026, 12, 16, 11, tzinfo=tz)

    monkeypatch.setattr(api, "datetime", AfterPublication)
    evaluate = api.growth_experiment.evaluate_experiment

    def report(day_zero, matches, daily, *, as_of, paused, flags):
        assert paused and matches == [] and flags == ["outside_post"]
        return evaluate(day_zero, matches, daily, as_of=as_of, paused=paused, flags=flags)

    monkeypatch.setattr(api.growth_experiment, "evaluate_experiment", report)
    page = await api.overview(ws=OWNER, sm=db)
    assert page["matches"] == [] and "w1-1" in page["report"]["reasons"][0]
    assert api._read(OWNER)["confirmed"]["w1-1"]["edit_id"] == "cut-1"
