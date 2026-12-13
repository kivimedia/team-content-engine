"""His style examples (8-Dec-2026, T-28115, Ziv: "make Jennifer learn it").

He sent three reels for Jennifer to edit like. What she took from each is written in the moments
her Creatorz edit can make and goes to the writer of every next video of his; what her edit cannot
make yet is listed beside it. Both show on her rules page with a link to the reel. Only his own
workspace gets them."""

from __future__ import annotations

import re
import uuid
from pathlib import Path

import pytest

from tce.api.routers import production as prod
from tce.production.creatorz import reels, style_examples
from tce.hooks import formats
from tests.unit.test_creatorz_style import (  # noqa: F401  (fixtures are used by name)
    WS,
    at,
    fake_engine,
    seed,
    shots,
    wired,
)
from tests.unit.test_jennifer_rules import auth, client  # noqa: F401

ZIV = uuid.UUID(style_examples.ZIV)
API = Path(__file__).resolve().parents[2] / "src" / "tce" / "api"


def test_his_workspace_has_the_three_reels_he_sent_and_no_other_workspace_does():
    examples = style_examples.for_workspace(ZIV)
    assert [e["url"] for e in examples] == [
        "https://www.facebook.com/share/r/18UJkTNFAJ/",
        "https://www.facebook.com/share/r/1E8Uc45djA/",
        "https://www.facebook.com/share/r/1A2xfQ5FR2/",
    ]
    assert all(e["lessons"] and e["not_yet"] and e["seen"] for e in examples)
    assert style_examples.for_workspace(str(ZIV).upper()) == examples  # however the id is written
    assert style_examples.for_workspace(uuid.uuid4()) == []
    assert style_examples.for_workspace(None) == []


def test_every_line_is_plain_house_style():
    for e in style_examples.for_workspace(ZIV):
        for line in [e["title"], e["seen"], *e["lessons"], *e["not_yet"]]:
            assert "—" not in line and "–" not in line and "--" not in line, line
            assert not re.search(r":\S", line.replace("https://", "")), line
            assert len(line) <= 400, line
        assert all(len(lesson) <= 200 for lesson in e["lessons"])


def test_the_block_names_each_lesson_and_only_his_workspace_gets_one():
    block = style_examples.directive(ZIV)
    assert "HIS STYLE EXAMPLES (3 reels" in block
    for e in style_examples.for_workspace(ZIV):
        for lesson in e["lessons"]:
            assert f"- {lesson}" in block
        for missing in e["not_yet"]:
            assert missing not in block  # what she cannot make is never asked of the writer
    assert "about every 2 seconds" in block and "caps included" in block
    assert style_examples.directive(uuid.uuid4()) == ""


def _ask_into(prompts: list[str]):
    async def ask(prompt, system, schema, attempt):
        prompts.append(prompt)
        return {"moments": [{"type": "tag", "text": "x", "at": at(0, "count")}], "punchline": None}

    return ask


async def test_the_writer_gets_the_style_block_and_a_trend_format_keeps_its_own_recipe():
    block = style_examples.directive(ZIV)
    prompts: list[str] = []
    await reels.get_moments(shots(), "en", _ask_into(prompts), style=block)
    assert prompts[0].endswith(block)
    await reels.get_moments(shots(), "en", _ask_into(prompts))
    assert "STYLE EXAMPLES" not in prompts[-1]
    await reels.get_moments(shots(), "en", _ask_into(prompts), fmt=formats.GOOD_BETTER_BEST, style=block)
    assert "STYLE EXAMPLES" not in prompts[-1]


async def test_a_creatorz_render_in_his_workspace_hands_the_writer_his_examples(wired, tmp_path, monkeypatch):
    fake_engine(monkeypatch, wired)
    given: list[str] = []

    async def moments(shots_, lang, ask, **kw):
        given.append(kw.get("style", ""))
        return {"moments": [{"type": "tag", "text": "x", "at": at(0, "count")}], "punchline": None}

    monkeypatch.setattr(reels, "get_moments", moments)
    monkeypatch.setitem(style_examples._EXAMPLES, str(WS), style_examples._EXAMPLES[style_examples.ZIV])
    src = tmp_path / "walk.mp4"
    src.write_bytes(b"raw")
    uid, attempt = await seed(wired["sm"], src, overrides={"style": "creatorz"})
    await prod._run_render(uid, WS, attempt, "cut")
    assert given == [style_examples.directive(WS)] and "HIS STYLE EXAMPLES" in given[0]


async def test_a_render_in_another_workspace_gets_no_examples(wired, tmp_path, monkeypatch):
    fake_engine(monkeypatch, wired)
    given: list[str] = []

    async def moments(shots_, lang, ask, **kw):
        given.append(kw.get("style", ""))
        return {"moments": [{"type": "tag", "text": "x", "at": at(0, "count")}], "punchline": None}

    monkeypatch.setattr(reels, "get_moments", moments)
    src = tmp_path / "walk.mp4"
    src.write_bytes(b"raw")
    uid, attempt = await seed(wired["sm"], src, overrides={"style": "creatorz"})
    await prod._run_render(uid, WS, attempt, "cut")
    assert given == [""]


async def test_the_rules_page_lists_his_reels_and_another_workspace_sees_none(client):  # noqa: F811
    mine = (await client.get("/api/v1/production/editor-rules", headers=auth(ZIV))).json()
    assert [e["url"] for e in mine["style_examples"]] == [
        e["url"] for e in style_examples.for_workspace(ZIV)
    ]
    assert mine["style_examples"][2]["not_yet"][0].startswith("A split opening")
    assert mine["total"] == 0  # the examples are not rules: nothing to delete, nothing counted
    other = (await client.get("/api/v1/production/editor-rules", headers=auth(uuid.uuid4()))).json()
    assert other["style_examples"] == []


def test_the_rules_page_draws_each_reel_with_what_she_takes_and_what_she_cannot_yet():
    js = (API / "workspace.js").read_text()
    assert "html += styleExamplesHtml(data.style_examples || []);" in js
    assert "What Jennifer takes from it" in js and "Not in her toolbox yet" in js
    assert 'target="_blank" rel="noopener noreferrer">Watch the reel</a>' in js
    css = (API / "workspace.css").read_text()
    assert ".style-card ul" in css


@pytest.mark.parametrize("name", ["style_examples.py"])
def test_no_database_change(name):
    src = (Path(style_examples.__file__).parent / name).read_text()
    assert "sqlalchemy" not in src and "alembic" not in src
