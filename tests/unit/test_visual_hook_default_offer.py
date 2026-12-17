"""Visual hooks are the default (T-28433, Ziv's call 10-Dec): "I expect TCE to suggest
a hook on every single video that I do, it should offer me a hook and should recommend
a hook unless I already said which hook, or if I asked for no hooks."

A video with no visual hook gets one recommended, with why and two others; none when
a hook or a trend format is already on it, or he said no visual hook on it. Synthetic
values."""

from __future__ import annotations

import asyncio
import json
import re
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from tce.hooks import catalog, library
from tce.settings import settings

API = Path(__file__).resolve().parents[2] / "src" / "tce" / "api"
NODE = shutil.which("node")
WS = uuid.UUID("00000000-0000-4000-8000-000000028433")
WEEK = "2026-12-07"
A, B = "a" * 8, "b" * 8
LINEUP = {
    "primary": [
        {"candidate_id": A, "title": "Old quote requests are not cold leads", "big_idea": "", "reason": "", "filmed": False},
        {"candidate_id": B, "title": "Some clients rebook at 80%", "big_idea": "", "reason": "", "filmed": False},
    ],
    "reserve": [],
}
PLAIN = "Old quote requests are not cold leads. Write back to them this week."


@pytest.fixture()
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path))
    return tmp_path


def test_a_video_with_no_hook_gets_one_recommended(store):
    offer = library.recommend(WS, A, PLAIN)
    assert offer is not None
    hook = catalog.BY_ID[offer["id"]]
    assert offer["name"] == hook.name and offer["what"] == hook.what and offer["why"]
    assert offer["coach"] == (list(hook.coach) or [hook.record])
    # every recommendation is one tap: nothing that needs a picture, a moment or a comment
    assert not catalog.PREREQUISITES.get(offer["id"])
    assert len(offer["others"]) == 2 and offer["id"] not in {o["id"] for o in offer["others"]}
    assert all(not catalog.PREREQUISITES.get(o["id"]) for o in offer["others"])


def test_a_hook_whose_rule_fits_the_script_comes_first(store):
    text = "Most owners get this wrong: they stop writing back after one try."
    fitting = [h for h in catalog.HOOKS if h.fits and not catalog.PREREQUISITES.get(h.id) and catalog.matches(h, text)]
    assert fitting, "a hook's fit rule matches this sentence"
    offer = library.recommend(WS, A, text)
    assert catalog.matches(catalog.BY_ID[offer["id"]], text), offer
    assert offer["why"] != "It fits any opening." and "(“" in offer["why"]


def test_his_own_first_opening_on_the_list_is_the_recommendation(store):
    own = next(h for h in catalog.HOOKS if not catalog.PREREQUISITES.get(h.id) and not h.fits)
    asyncio.run(library.set_opening_list(WS, A, [own.id]))
    offer = library.recommend(WS, A, PLAIN)
    assert offer["id"] == own.id and offer["why"] == "It is first on your own list of openings for this video."


def test_no_offer_when_he_already_chose_or_said_no(store):
    # a trend format opens the video: he already said which
    assert library.recommend(WS, A, PLAIN, has_format=True) is None
    # his own list starts with a whole-video format
    from tce.hooks import formats

    asyncio.run(library.set_opening_list(WS, B, [formats.FORMATS[0].id]))
    assert library.recommend(WS, B, PLAIN) is None
    # a hook already on the video
    asyncio.run(library.pick(WS, WEEK, "whip-in", LINEUP, A))
    assert library.recommend(WS, A, PLAIN) is None
    asyncio.run(library.unpick(WS, WEEK, "whip-in"))
    assert library.recommend(WS, A, PLAIN) is not None
    # he said no visual hook on it
    asyncio.run(library.set_no_visual(WS, A, True))
    assert library.no_visual(WS, A) and library.recommend(WS, A, PLAIN) is None
    asyncio.run(library.set_no_visual(WS, A, False))
    assert not library.no_visual(WS, A) and library.recommend(WS, A, PLAIN) is not None


def test_picking_a_hook_takes_back_no_visual_hook(store):
    asyncio.run(library.set_no_visual(WS, A, True))
    asyncio.run(library.pick(WS, WEEK, "whip-in", LINEUP, A))
    assert not library.no_visual(WS, A)
    # and the mark survives an unrelated save (the store keeps the key)
    asyncio.run(library.set_no_visual(WS, B, True))
    asyncio.run(library.toggle_favorite(WS, "whip-in", True))
    assert library.no_visual(WS, B)


def test_the_week_does_not_open_the_same_way_twice(store):
    first = library.recommend(WS, A, PLAIN)
    asyncio.run(library.pick(WS, WEEK, first["id"], LINEUP, B))
    second = library.recommend(WS, A, PLAIN)
    assert second["id"] != first["id"]


def _client(monkeypatch, scoped=False):
    from tce.api.private_access import require_private_workspace
    from tce.api.routers import hooks as hooks_router
    from tce.api.routers.editorial import get_editorial_sessionmaker

    async def lineup(sm, ws):
        return LINEUP

    monkeypatch.setattr(hooks_router, "_lineup", lineup)
    monkeypatch.setattr(hooks_router, "scoped_editor_workspace", lambda key: WS if scoped else None)
    app = FastAPI()
    app.include_router(hooks_router.router, prefix="/api/v1")
    app.dependency_overrides[require_private_workspace] = lambda: WS
    app.dependency_overrides[get_editorial_sessionmaker] = lambda: None
    return TestClient(app)


def test_api_no_visual_hook_on_a_video(monkeypatch, store):
    client = _client(monkeypatch)
    got = client.post(f"/api/v1/hooks/no-visual/{A}", json={"off": True})
    assert got.status_code == 200 and got.json() == {"candidate_id": A, "no_visual_hook": True}
    assert library.no_visual(WS, A)
    got = client.post(f"/api/v1/hooks/no-visual/{A}", json={"off": False})
    assert got.status_code == 200 and got.json()["no_visual_hook"] is False
    assert client.post("/api/v1/hooks/no-visual/" + "z" * 8, json={"off": True}).status_code == 400
    assert _client(monkeypatch, scoped=True).post(f"/api/v1/hooks/no-visual/{A}", json={"off": True}).status_code == 403


def _offer_model(idea):
    source = (API / "recording.js").read_text(encoding="utf-8")
    fn = re.search(r"^function visualHookOfferModel\(.*?^\}\r?$", source, re.M | re.S).group(0)
    script = fn + f"\nprocess.stdout.write(JSON.stringify(visualHookOfferModel({json.dumps(idea)}, '/tce/api/v1')));"
    return json.loads(subprocess.run([NODE, "-e", script], check=True, capture_output=True, text=True, timeout=30).stdout)


@pytest.mark.skipif(not NODE, reason="node not installed")
def test_recording_page_offer_model():
    offer = {"id": "whip-in", "name": "Whip into the first line", "what": "A fast pan.", "why": "It fits any opening.",
             "others": [{"id": "x", "name": "X"}, {"id": "y", "name": "Y"}, {"id": "z", "name": "Z"}]}
    model = _offer_model({"visual_hooks": [], "visual_hook_offer": offer})
    assert model["show"] and model["name"] == offer["name"] and model["why"] == offer["why"]
    assert model["clip"] == "/tce/api/v1/hooks/whip-in/preview"
    assert [o["id"] for o in model["others"]] == ["x", "y"]
    # a hook already on the video: nothing offered
    assert _offer_model({"visual_hooks": [{"id": "big-number"}], "visual_hook_offer": offer})["show"] is False
    # he said no visual hook: the line says so and offers to take it back
    off = _offer_model({"visual_hooks": [], "no_visual_hook": True, "visual_hook_offer": None})
    assert off["show"] is False and off["off"] and off["lineButton"] == "Offer me one"
    assert _offer_model({})["show"] is False


def test_recording_page_wires_the_offer():
    html = (API / "recording.html").read_text(encoding="utf-8")
    js = (API / "recording.js").read_text(encoding="utf-8")
    for el in ("hookOfferSheet", "hookOfferTitle", "hookOfferClip", "hookOfferWhy", "hookOfferUse", "hookOfferNone",
               "hookOfferLater", "hookViewVisual", "hookViewVisualLabel", "hookViewVisualUse",
               "hookViewVisualMore", "hookViewVisualNone"):
        assert f'id="{el}"' in html, el
    # offered on the opening step, before the written openings, and before the studio
    assert html.index('id="hookViewVisual"') < html.index('id="hookViewOptions"')
    assert html.index('id="hookOfferSheet"') < html.index('id="studioView"')
    assert "paintHookViewOffer(idea);" in js and "paintHookOffer(idea);" in js
    # nothing new in the studio heading: its height belongs to the script
    heading = html.split('class="script-heading"', 1)[1].split('id="hookChooser"', 1)[0]
    assert "hookOffer" not in heading and "hookViewVisual" not in heading
    for lang in ("i18n-he.js", "i18n-fr.js"):
        text = (API / lang).read_text(encoding="utf-8")
        for words in ("Recommended visual hook", "No visual hook on this video", "Decide later",
                      "Visual hook, recommended", "See it and others", "No visual hook", "Offer me one", "Visual hook"):
            assert f'"{words}":' in text, (lang, words)
