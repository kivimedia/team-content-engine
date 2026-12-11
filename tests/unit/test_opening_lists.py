"""His visual openings per video, up to three in his order (T-28289, 9-Dec voice call).

The first is the one on the video; the second and third wait in his order. One
opening may sit on several videos' lists, which a weekly pick cannot do."""

from __future__ import annotations

import asyncio
import uuid

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tce.hooks import library
from tce.settings import settings

from tests.unit.test_mcp_voice_tools import FOUND, CID, SID, run as run_voice, step

WS = uuid.UUID("00000000-0000-4000-8000-000000028289")
WEEK = "2026-12-07"
A, B, F = "a" * 8, "b" * 8, "f" * 8
LINEUP = {
    "primary": [
        {"candidate_id": A, "title": "Old quote requests are not cold leads", "filmed": False},
        {"candidate_id": B, "title": "No AI agent wins every job", "filmed": False},
        {"candidate_id": F, "title": "Delete the rules your AI no longer needs", "filmed": True},
    ],
    "reserve": [],
}


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    return tmp_path


def run(coro):
    return asyncio.run(coro)


def test_names_as_he_says_them_find_the_opening():
    assert library.opening_choice("Split screen before and after")["id"] == "split-screen"
    assert library.opening_choice("Punch-in zoom on the key word")["id"] == "punch-in"
    assert library.opening_choice("Good better best format") == {
        "id": "good-better-best", "name": "Good, better, best", "kind": "format"}
    assert library.opening_choice("Show the payoff then rewind")["id"] == "payoff-rewind"
    assert library.opening_choice("blind-ab")["kind"] == "hook"
    assert library.opening_choice("a dancing cat") is None


def test_three_in_order_and_the_same_opening_on_two_videos(store):
    run(library.set_opening_list(WS, A, ["word-behind", "Punch-in zoom on the key word", "split-screen"]))
    run(library.set_opening_list(WS, B, [
        "Good better best format", "blind-ab", {"id": "split-screen", "note": "before and after"}]))
    a = library.opening_list(WS, A)
    assert [o["id"] for o in a["openings"]] == ["word-behind", "punch-in", "split-screen"]
    assert [o["place"] for o in a["openings"]] == [1, 2, 3]
    b = library.opening_list(WS, B)
    assert [o["kind"] for o in b["openings"]] == ["format", "hook", "hook"]
    assert b["openings"][2]["note"] == "before and after"


def test_the_list_survives_every_other_hook_save(store):
    """read_store drops any key it does not list: the next favorite would erase it."""
    run(library.set_opening_list(WS, A, ["word-behind", "punch-in"]))
    run(library.toggle_favorite(WS, "whip-in", True))
    run(library.pick(WS, WEEK, "whip-in", LINEUP, B))
    assert [o["id"] for o in library.opening_list(WS, A)["openings"]] == ["word-behind", "punch-in"]


@pytest.mark.parametrize("items, code", [
    (["word-behind", "punch-in", "split-screen", "whip-in"], "too_many"),
    (["word-behind", "Word behind you"], "repeated"),
    (["word-behind", "a dancing cat"], "unknown_opening"),
    ("word-behind", "bad_openings"),
    ([{"id": "whip-in", "note": "x" * 201}], "long_note"),
])
def test_a_bad_list_saves_nothing(store, items, code):
    run(library.set_opening_list(WS, A, ["word-behind"]))
    with pytest.raises(library.HookError) as error:
        run(library.set_opening_list(WS, A, items))
    assert error.value.code == code
    assert [o["id"] for o in library.opening_list(WS, A)["openings"]] == ["word-behind"]


def test_a_stale_write_is_refused_and_an_empty_list_clears(store):
    previous = run(library.set_opening_list(WS, A, ["word-behind"], expect=[]))
    assert previous == []
    with pytest.raises(library.HookError) as error:
        run(library.set_opening_list(WS, A, ["whip-in"], expect=[]))
    assert error.value.code == "changed_since"
    previous = run(library.set_opening_list(WS, A, [], expect=["word-behind"]))
    assert previous == [{"id": "word-behind"}]
    assert library.opening_list(WS, A)["openings"] == []


def test_first_is_on_reads_the_opening_on_the_video(store):
    run(library.pick(WS, WEEK, "word-behind", LINEUP, A))
    run(library.set_opening_list(WS, A, ["word-behind", "punch-in"]))
    got = library.opening_list(WS, A)
    assert got["first_is_on"] is True and got["on_video"][0]["id"] == "word-behind"
    run(library.set_opening_list(WS, A, ["punch-in", "word-behind"]))
    assert library.opening_list(WS, A)["first_is_on"] is False


def _client(monkeypatch):
    from tce.api.private_access import require_private_workspace
    from tce.api.routers import hooks as hooks_router
    from tce.api.routers.editorial import get_editorial_sessionmaker

    async def fake_lineup(_sm, _ws):
        return LINEUP

    monkeypatch.setattr(hooks_router, "_lineup", fake_lineup)
    monkeypatch.setattr(hooks_router, "_week_key", lambda: WEEK)
    app = FastAPI()
    app.include_router(hooks_router.router, prefix="/api/v1")
    app.dependency_overrides[require_private_workspace] = lambda: WS
    app.dependency_overrides[get_editorial_sessionmaker] = lambda: None
    return TestClient(app)


def test_api_reads_and_sets_a_list_and_a_filmed_video_keeps_one(monkeypatch, store):
    client = _client(monkeypatch)
    got = client.get(f"/api/v1/hooks/openings/{A}")
    assert got.status_code == 200 and got.json()["openings"] == []
    assert {c["id"] for c in got.json()["choices"]} >= {"word-behind", "good-better-best"}
    put = client.put(f"/api/v1/hooks/openings/{A}", json={
        "openings": ["word-behind", {"id": "punch-in", "note": "on the key word"}], "by": "voice", "expect": []})
    assert put.status_code == 200, put.text
    body = put.json()
    assert [o["name"] for o in body["openings"]] == ["Word behind you", "Punch-in zoom on the key word"]
    assert body["previous"] == [] and body["filmed"] is False
    stale = client.put(f"/api/v1/hooks/openings/{A}", json={"openings": ["whip-in"], "expect": []})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "changed_since"
    filmed = client.put(f"/api/v1/hooks/openings/{F}", json={"openings": ["whip-in"]})
    assert filmed.status_code == 200 and filmed.json()["filmed"] is True
    gone = client.get("/api/v1/hooks/openings/" + "9" * 8)
    assert gone.status_code == 404 and gone.json()["detail"]["code"] == "not_this_week"
    bad = client.put(f"/api/v1/hooks/openings/{A}", json={"openings": ["a", "b", "c", "d"]})
    assert bad.status_code == 422


# ------------------------------------------------------------------ voice


def _view(ids, on, filmed=False, previous=None):
    names = {o["id"]: o for o in library.all_opening_choices()}
    data = {
        "candidate_id": CID, "title": "Nobody opens the report", "filmed": filmed,
        "openings": [{"place": i + 1, **names[x], "note": ""} for i, x in enumerate(ids)],
        "on_video": [names[x] for x in on],
        "first_is_on": not ids or ids[0] in on,
    }
    if previous is not None:
        data["previous"] = previous
    return {"ok": True, "status": 200, "data": data}


def test_voice_reads_the_list_back():
    out = run_voice({
        "steps": [step("tce_openings", topic=SID)],
        "responses": {
            "GET /editorial/voice/topic": FOUND,
            f"GET /hooks/openings/{CID}": _view(["word-behind", "punch-in", "split-screen"], ["word-behind"]),
        },
    })
    said = out["texts"][0]
    assert "1 Word behind you, 2 Punch-in zoom on the key word, 3 Split screen: before and after" in said
    assert "On the video now: Word behind you." in said
    assert not any(s["key"].startswith(("PUT", "POST")) for s in out["sent"])


def test_voice_sets_three_and_leaves_the_first_where_it_already_is():
    out = run_voice({
        "steps": [step("tce_set_openings", topic=SID, openings=["word-behind", "punch-in", "split-screen"])],
        "responses": {
            "GET /editorial/voice/topic": FOUND,
            f"GET /hooks/openings/{CID}": _view([], ["word-behind"]),
            f"PUT /hooks/openings/{CID}": _view(["word-behind", "punch-in", "split-screen"], ["word-behind"], previous=[]),
        },
    })
    put = next(s for s in out["sent"] if s["key"].startswith("PUT"))
    assert put["body"]["by"] == "voice" and put["body"]["expect"] == []
    assert [o["id"] for o in put["body"]["openings"]] == ["word-behind", "punch-in", "split-screen"]
    assert not any(s["key"].startswith("POST") for s in out["sent"])
    assert out["texts"][0].startswith("Done. Openings for")


def test_voice_puts_a_new_first_on_the_video_and_undo_puts_both_back():
    out = run_voice({
        "steps": [
            step("tce_set_openings", topic=SID, openings=["punch-in", "word-behind"],
                 notes=["on the key word", ""]),
            step("tce_undo"),
        ],
        "responses": {
            "GET /editorial/voice/topic": FOUND,
            f"GET /hooks/openings/{CID}": [
                _view(["word-behind"], ["word-behind"]),
                _view(["punch-in", "word-behind"], ["punch-in"]),
                _view(["word-behind"], ["word-behind"]),
            ],
            f"PUT /hooks/openings/{CID}": [
                _view(["punch-in", "word-behind"], ["word-behind"], previous=[{"id": "word-behind"}]),
                _view(["word-behind"], ["punch-in"], previous=[{"id": "punch-in"}, {"id": "word-behind"}]),
            ],
            "POST /hooks/punch-in/pick": {"ok": True, "status": 200, "data": {}},
            "POST /hooks/word-behind/pick": {"ok": True, "status": 200, "data": {}},
        },
    })
    keys = [s["key"] for s in out["sent"]]
    assert "POST /hooks/punch-in/pick" in keys
    put = [s for s in out["sent"] if s["key"].startswith("PUT")]
    assert put[0]["body"]["openings"][0] == {"id": "punch-in", "note": "on the key word"}
    assert put[1]["body"]["openings"] == [{"id": "word-behind"}]
    assert put[1]["body"]["expect"] == ["punch-in", "word-behind"]
    assert keys.index("POST /hooks/word-behind/pick") > keys.index("POST /hooks/punch-in/pick")
    assert "On the video now: Punch-in zoom on the key word." in out["texts"][0]
    assert out["texts"][1].startswith("Undone.") and "On the video now: Word behind you." in out["texts"][1]


def test_voice_never_moves_the_opening_of_a_filmed_video():
    out = run_voice({
        "steps": [step("tce_set_openings", topic=SID, openings=["whip-in"])],
        "responses": {
            "GET /editorial/voice/topic": FOUND,
            f"GET /hooks/openings/{CID}": _view([], [], filmed=True),
            f"PUT /hooks/openings/{CID}": _view(["whip-in"], [], filmed=True, previous=[]),
        },
    })
    assert not any(s["key"].startswith("POST") for s in out["sent"])
    assert "it goes on in the edit" in out["texts"][0]


def test_a_format_first_goes_on_through_the_format_pick():
    out = run_voice({
        "steps": [step("tce_set_openings", topic=SID, openings=["good-better-best", "blind-ab"])],
        "responses": {
            "GET /editorial/voice/topic": FOUND,
            f"GET /hooks/openings/{CID}": [_view([], []), _view(["good-better-best", "blind-ab"], ["good-better-best"])],
            f"PUT /hooks/openings/{CID}": _view(["good-better-best", "blind-ab"], [], previous=[]),
            "POST /hooks/formats/good-better-best/pick": {"ok": True, "status": 200, "data": {}},
        },
    })
    assert "POST /hooks/formats/good-better-best/pick" in [s["key"] for s in out["sent"]]
