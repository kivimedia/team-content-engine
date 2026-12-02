"""The number hook's number comes from the script, and he can change it (1-Dec QC call).

Ziv: "If 80 is the number, what if the number is 7 million? What does it have to do
with my hands?" No finger instructions on the number hook; a recommended number read
from the script; his typed number wins; with no number that fits, the studio says so
and offers a rewrite or another hook. Synthetic values."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tce.hooks import catalog, edit_open, hook_number, library
from tce.settings import settings

API = Path(__file__).resolve().parents[2] / "src" / "tce" / "api"
NODE = shutil.which("node")
WS = uuid.UUID("00000000-0000-4000-8000-000000001201")
WEEK = "2026-11-30"
CID = "c" * 8
LINEUP = {"primary": [{"candidate_id": CID, "title": "Rebooking", "big_idea": "", "reason": "", "filmed": False}],
          "reserve": []}


def test_number_hook_never_asks_for_fingers():
    hook = catalog.BY_ID["big-number"]
    text = " ".join([hook.record, *hook.coach]).lower()
    assert "finger" not in text and "hands low" not in text


@pytest.mark.parametrize(
    ("line", "value"),
    [
        ("Some clients rebook at 80% after one call.", "80%"),
        ("Eighty percent of my clients rebook.", "80%"),
        ("We sold 7 million tickets last year.", "7 million"),
        ("Seven million people saw it.", "7,000,000"),
        ("It cost me $1,200 to learn this.", "$1,200"),
        ("In 2026 I booked 45 shows.", "45"),
    ],
)
def test_find_number_reads_the_script(line, value):
    assert hook_number.find_number([line])["value"] == value


def test_find_number_skips_years_and_one():
    assert hook_number.find_number(["One thing I learned in 2025."]) is None
    assert hook_number.find_number(["No numbers here at all."]) is None


def test_number_for_recommends_from_the_opening():
    got = hook_number.number_for("big-number", {}, "Some clients rebook at 80%.", ["Here is why."])
    assert got["value"] == got["recommended"] == "80%" and got["source"] == "script"
    assert got["in_opening"] and not got["needs_attention"]
    assert got["say"].startswith("We recommend 80%. It is in your script")


def test_number_for_his_number_wins():
    got = hook_number.number_for("big-number", {"number": "7 million"}, "Some clients rebook at 80%.", [])
    assert got["value"] == "7 million" and got["source"] == "owner" and got["recommended"] == "80%"
    assert "say 7 million out loud" in got["say"]


def test_number_for_says_when_no_number_fits():
    got = hook_number.number_for("big-number", {}, "Most people get this wrong.", ["Here is how."])
    assert got["value"] == "" and got["source"] == "none" and got["needs_attention"]
    assert got["say"].startswith("Your script has no number that fits this hook")
    later = hook_number.number_for("big-number", {}, "Most people get this wrong.", ["A", "B", "Then 40 came back."])
    assert later["recommended"] == "40" and not later["in_opening"] and later["needs_attention"]
    assert hook_number.number_for("whip-in", {}, "80%", []) is None


def test_clean_number():
    assert hook_number.clean_number(" 7  million ") == "7 million"
    assert hook_number.clean_number("") is None and hook_number.clean_number(None) is None
    for bad in ("lots", "80 people and more", "9" * 30):
        with pytest.raises(ValueError):
            hook_number.clean_number(bad)


def test_menu_offers_other_one_tap_hooks():
    items = catalog.menu("Most people make this mistake before they book", current="big-number")
    ids = [i["id"] for i in items]
    assert 1 <= len(ids) <= 3 and "big-number" not in ids
    assert "mistake" in items[0]["why"]  # the hook that fits the words comes first, saying why
    assert all(not catalog.PREREQUISITES.get(i) for i in ids)
    assert all(i["why"] for i in items)


def test_attach_adds_number_and_menu():
    packet = SimpleNamespace(hook_options=[{"id": "h1", "text": "Some clients rebook at 80%."}],
                             selected_hook_id="h1", script_phrases=["Some clients rebook at 80%.", "Here is why."])
    hooks = hook_number.attach([{"id": "big-number", "inputs": {}}, {"id": "whip-in", "inputs": {}}], packet)
    assert hooks[0]["number"]["value"] == "80%" and "number" not in hooks[1]
    assert hooks[0]["menu"] and all(i["id"] != "big-number" for i in hooks[0]["menu"])


def _shot(text, start=0.2):
    words = text.split()
    return {"pick": 1, "text": text, "out_in": 0.0, "out_out": 6.0,
            "owords": [{"text": w, "s": start + i * 0.3, "e": start + i * 0.3 + 0.25} for i, w in enumerate(words)]}


def test_edit_shows_his_number_not_a_guess():
    hook = catalog.BY_ID["big-number"]
    spoken = edit_open.recipe(hook, [_shot("Some clients rebook at 80 percent today")])
    assert spoken["state"] == "ready" and spoken["number"] == "80%"
    typed = edit_open.recipe(hook, [_shot("Some clients rebook at 80 percent today")], inputs={"number": "7 million"})
    assert typed["number"] == "7 million" and typed["cue_s"] == spoken["cue_s"]
    unsaid = edit_open.recipe(hook, [_shot("Most people get rebooking wrong")], inputs={"number": "7 million"})
    assert unsaid["state"] == "ready" and unsaid["number"] == "7 million"
    assert edit_open.recipe(hook, [_shot("Most people get rebooking wrong")])["state"] == "needs_input"
    numbers = _shot("From 80 to seven million viewers")
    corrected = edit_open.recipe(hook, [numbers], inputs={"number": "7 million"})
    assert corrected["cue_s"] == numbers["owords"][3]["s"]


@pytest.mark.parametrize(("line", "value", "word"), [
    ("We reached 7 million viewers.", "7 million", "7"),
    ("In 2026 we booked 45 shows.", "45", "45"),
    ("One call generated 80 percent of sales.", "80%", "80"),
])
def test_recommendation_preview_and_export_agree_on_the_same_spoken_number(line, value, word):
    shot = _shot(line)
    hook = catalog.BY_ID["big-number"]
    assert hook_number.find_number([line])["value"] == value
    recipe = edit_open.recipe(hook, [shot])
    assert recipe["number"] == value
    assert recipe["cue_s"] == next(w["s"] for w in shot["owords"] if w["text"] == word)
    moments, _ = edit_open.ensure_opening([], [shot], hook)
    assert moments[0]["text"] == value and moments[0]["at"]["word"] == word


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    return tmp_path


def _client(monkeypatch):
    from tce.api.private_access import require_private_workspace
    from tce.api.routers import hooks as hooks_router
    from tce.api.routers.editorial import get_editorial_sessionmaker

    monkeypatch.setattr(hooks_router, "_week_key", lambda: WEEK)
    monkeypatch.setattr(hooks_router, "scoped_editor_workspace", lambda key: None)

    async def packet(sm, ws, cid):
        return SimpleNamespace(hook_options=[{"id": "h1", "text": "Some clients rebook at 80%."}],
                               selected_hook_id="h1", script_phrases=["Here is why."])

    monkeypatch.setattr(hooks_router.script_fit, "_current_packet", packet)
    fits = []

    async def fit(sm, ws, week, cid, hook_id):
        fits.append((week, cid, hook_id))

    monkeypatch.setattr(hooks_router.script_fit, "fit_script", fit)
    app = FastAPI()
    app.include_router(hooks_router.router, prefix="/api/v1")
    app.dependency_overrides[require_private_workspace] = lambda: WS
    app.dependency_overrides[get_editorial_sessionmaker] = lambda: None
    return TestClient(app), fits


def test_api_sets_resets_and_rewrites_the_number(monkeypatch, store):
    asyncio.run(library.pick(WS, WEEK, "big-number", LINEUP, CID))
    client, fits = _client(monkeypatch)
    url = "/api/v1/hooks/big-number/number"
    got = client.post(url, json={"candidate_id": CID, "number": "7 million"})
    assert got.status_code == 200 and got.json()["number"]["value"] == "7 million"
    assert library.for_video(WS, WEEK, CID)[0]["inputs"] == {"number": "7 million"}
    assert client.post(url, json={"candidate_id": CID, "action": "rewrite"}).json()["number"]["value"] == "7 million"
    assert client.post(url, json={"candidate_id": CID, "number": "lots"}).status_code == 422
    back = client.post(url, json={"candidate_id": CID, "number": None}).json()
    assert back["number"]["value"] == "80%" and back["number"]["source"] == "script"
    redo = client.post(url, json={"candidate_id": CID, "action": "rewrite"}).json()
    assert redo["rewriting"] and fits == [(WEEK, CID, "big-number")] * 2
    assert client.post("/api/v1/hooks/whip-in/number", json={"candidate_id": CID}).status_code == 404
    assert client.post(url, json={"candidate_id": "z" * 8, "number": "5"}).status_code == 409


def _js(name, arg):
    source = (API / "recording.js").read_text(encoding="utf-8")
    fn = re.search(rf"^function {name}\(.*?^\}}\r?$", source, re.M | re.S).group(0)
    script = fn + f"\nprocess.stdout.write(JSON.stringify({name}({json.dumps(arg)})));"
    return json.loads(subprocess.run([NODE, "-e", script], check=True, capture_output=True, text=True, timeout=30).stdout)


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_studio_number_model():
    assert _js("visualHookNumberModel", None) is None
    found = _js("visualHookNumberModel", hook_number.number_for("big-number", {}, "Rebook at 80%.", []))
    assert found["badge"] == "Number: 80%" and not found["offerRewrite"] and not found["missing"]
    none = _js("visualHookNumberModel", hook_number.number_for("big-number", {}, "Get it right.", []))
    assert none["missing"] and none["offerRewrite"] and none["attention"] and none["badge"] == "No number yet"
    mine = _js("visualHookNumberModel", hook_number.number_for("big-number", {"number": "9"}, "Rebook at 80%.", []))
    assert mine["offerReset"] and mine["offerRewrite"]


def test_studio_page_wires_number_and_swap():
    html = (API / "recording.html").read_text(encoding="utf-8")
    js = (API / "recording.js").read_text(encoding="utf-8")
    for el in ("visualHookNumber", "visualHookNumberInput", "visualHookNumberForm", "visualHookRewrite",
               "visualHookNumberReset", "visualHookSwap", "visualHookSwapList", "visualHookSwapOpen", "visualHookBadge"):
        assert f'id="{el}"' in html, el
        assert f'"{el}"' in js, el
    assert "/number`" in js and "/pick`" in js
    he = (API / "i18n-he.js").read_text(encoding="utf-8")
    for text in ("Your number", "Use this number", "Swap hook", "Use this hook",
                 "Are you sure you want the number hook on this one? Maybe one of these"):
        assert f'"{text}"' in he, text
