"""T-29310 (Ziv, 15-Dec-2026): a trend video follows its trend, starting with good,
better, best.

He looks at the camera and says good, better, best a few times, once per quality,
with one line of reasoning between each set. An interviewer's voice asks the
questions, added in the edit only: he never reads or hears it while recording, so
the prompter shows only what he says. The edit puts GOOD, BETTER and BEST above his
head every round, BEST in his color."""

import json

import pytest

from tce.hooks import format_edit, format_library, formats, trend_idea

GBB = formats.GOOD_BETTER_BEST

SAY = {
    "open": "No AI agent wins every job, so rank them quality by quality.",
    "good": "Good: a chat assistant you paste code into.",
    "better": "Better: an editor agent that sees your files.",
    "best": "Best: a terminal agent that runs the tests.",
    "why": "The terminal agent wins on code because it checks its own work.",
    "good-2": "Good: one agent for every kind of writing.",
    "better-2": "Better: a writing agent with your style notes.",
    "best-2": "Best: a writing agent that has read your old posts.",
    "why-2": "Your old posts win on writing because they carry your voice.",
    "close": "Pick per job, not per brand.",
}
ASKS = {"good": "What about coding?", "good-2": "And writing?"}
ICONS = {"good": "chat bubble", "better": "code editor", "best": "terminal"}


def _idea_steps(say=SAY):
    return [{"step": k, "line": f"Film {k}", "say": v, "asks": ASKS.get(k, ""), "icon": ICONS.get(k, "")}
            for k, v in say.items()]


def _idea(say=SAY):
    return {"pillar": "AI at work", "topic": "No AI agent wins every job", "existing_topic": True,
            "why": "It ranks options.", "idea": "Rank agents quality by quality.", "steps": _idea_steps(say),
            "confirm": []}


def test_the_trend_idea_keeps_whole_rounds_and_the_questions_beside_the_lines():
    got = trend_idea.clean(GBB, _idea())
    assert [s["step"] for s in got["steps"]] == list(SAY)
    good = got["steps"][1]
    assert good["say"] == SAY["good"] and good["asks"] == "What about coding?" and good["icon"] == "chat bubble"
    assert "asks" not in got["steps"][2] and "icon" not in got["steps"][4]
    # one round only is not the trend: refused, so the writer is asked again
    one = {k: v for k, v in SAY.items() if k in ("open", "good", "better", "best", "close")}
    assert trend_idea.clean(GBB, _idea(one)) is None
    # a half round is dropped whole, never saved as a GOOD with no BEST
    half = {**SAY, "good-3": "Good: a phone call."}
    assert "good-3" not in [s["step"] for s in trend_idea.clean(GBB, _idea(half))["steps"]]
    prompt = trend_idea.build_prompt(GBB, ["AI at work"], [])
    assert '"interviewer_asks_before_it"' in prompt and '"round": 2' in prompt
    assert "never said by him" in trend_idea.SYSTEM


def test_an_older_one_round_script_still_records():
    """Scripts saved before rounds existed (open, good, better, best, close) stay valid."""
    old = {k: v for k, v in SAY.items() if k in ("open", "good", "better", "best", "close")}
    assert list(format_library.clean_lines(GBB, old)) == list(old)
    assert [s.id for s in format_library.spoken_steps(GBB, old)] == list(old)
    assert format_library.inherit(GBB, old, list(old.values())) == old
    # a rewrite of the two-round script keeps its shape step by step
    assert format_library.inherit(GBB, SAY, [v.upper() for v in SAY.values()])["why-2"] == SAY["why-2"].upper()
    assert format_library.inherit(GBB, SAY, ["one line"]) == {}


def _take(lines):
    return [{"pick": n, "text": line} for n, line in enumerate(lines)]


def test_the_edit_puts_the_words_above_his_head_every_round():
    approved = formats.Format(**{**GBB.__dict__, "approved_lines": tuple(SAY.items())})
    moments, said, landed = format_edit.ensure_beats([], _take(SAY.values()), approved)
    assert landed == ["GOOD", "BETTER", "BEST", "GOOD", "BETTER", "BEST"]
    words = [m for m in moments if m["type"] == "headline"]
    assert {m["place"] for m in words} == {"top"}
    assert [m["color"] for m in words] == ["white", "white", "accent"] * 2
    assert [m["at"]["pick"] for m in words] == [1, 2, 3, 5, 6, 7]
    assert said.startswith("Cut to Good, better, best:")
    receipt = format_edit.receipt(approved, _take(SAY.values()), moments)
    assert receipt["state"] == "applied" and receipt["labels"] == landed
    # round two's BEST not said: named, counted for that round
    lost = [line for key, line in SAY.items() if key != "best-2"]
    moments, said, landed = format_edit.ensure_beats([], _take(lost), approved)
    assert landed == ["GOOD", "BETTER", "BEST", "GOOD", "BETTER"] and "BEST is not" in said
    receipt = format_edit.receipt(approved, _take(lost), moments)
    assert receipt["state"] == "needs_input" and SAY["best-2"] in receipt["detail"]


def test_with_no_script_a_round_he_did_not_say_whole_is_left_out():
    """A "best" in the close is not a second round."""
    take = _take([SAY["open"], SAY["good"], SAY["better"], SAY["best"], "I always pick the best tool."])
    moments, said, landed = format_edit.ensure_beats([], take, GBB)
    assert landed == ["GOOD", "BETTER", "BEST"] and "not" not in said
    assert format_edit.receipt(GBB, take, moments)["state"] == "applied"
    # and a second round he did say lands too, without a script
    moments, _, landed = format_edit.ensure_beats([], _take(SAY.values()), GBB)
    assert landed == ["GOOD", "BETTER", "BEST"] * 2


def test_the_moments_writer_is_told_the_place_and_the_rounds():
    text = format_edit.directive(GBB)
    assert 'place "top"' in text and "once per round" in text
    assert text.count('"BEST" (accent)') == 1 and '"GOOD" (white)' in text


@pytest.mark.asyncio
async def test_a_two_round_trend_video_records_his_lines_only(tmp_path, monkeypatch, editorial_sessionmaker):
    """End to end: his yes on the trend, its idea with two rounds and the interviewer's
    questions, Make this video, then the record screen and the edit."""
    import uuid

    import httpx
    from fastapi import FastAPI

    from tce.api.private_access import require_private_workspace
    from tce.api.routers import hooks, production
    from tce.api.routers.editorial import get_editorial_sessionmaker
    from tce.db.session import get_db
    from tce.hooks import library
    from tce.settings import settings

    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path / "media"))
    app = FastAPI()
    app.include_router(hooks.router)
    app.include_router(production.router)
    app.dependency_overrides[hooks.require_owner] = lambda: ws
    app.dependency_overrides[require_private_workspace] = lambda: ws
    app.dependency_overrides[get_editorial_sessionmaker] = lambda: editorial_sessionmaker

    async def db():
        async with editorial_sessionmaker() as session:
            yield session
            await session.commit()

    async def writer(_sm, workspace, fmt, generation, *args):
        idea = trend_idea.clean(GBB, _idea())
        await trend_idea.save(workspace, fmt, {"state": "ready", **idea}, generation=generation)

    async def no_model(*args, **kwargs):
        return None

    app.dependency_overrides[get_db] = db
    monkeypatch.setattr(trend_idea, "think", writer)
    monkeypatch.setattr(hooks.script_fit, "fit_script", no_model)
    monkeypatch.setattr(production.media, "probe_duration", no_model)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/hooks/formats/good-better-best/decide", json={"choice": "want"})).status_code == 200
        saved = (await client.get("/hooks/trend-ideas")).json()["trends"][0]["idea"]
        made = await client.post("/hooks/formats/good-better-best/make-video",
                                 json={"idea_at": saved["at"], "confirmed": True})
        assert made.status_code == 200, made.text
        draft = made.json()
        queue = (await client.get("/production/recording-queue", params={"candidate": draft["candidate_id"]})).json()
        item = next(i for i in queue["ideas"] if i["candidate_id"] == draft["candidate_id"])
        # the prompter reads his ten lines, in order, and nothing the interviewer says
        assert item["script_phrases"] == list(SAY.values())
        for question in ASKS.values():
            assert question not in json.dumps(item)
        cards = item["trend_formats"][0]
        assert [s["id"] for s in cards["steps"]] == list(SAY) and cards["steps"][5]["say"] == SAY["good-2"]
        assert "interviewer" in cards["post"]
        # the edit has the questions and icons for each round, beside his approved lines
        snapshot = library.read_store(ws)["format_packets"][draft["packet_id"]]
        assert snapshot["script"]["post"]["good-2"] == {"asks": "And writing?"}
        assert snapshot["script"]["post"]["best"] == {"icon": "terminal"}
        bound = format_edit.format_on(ws, draft["candidate_id"], draft["packet_id"])
        assert dict(bound.approved_lines) == SAY
        _, _, landed = format_edit.ensure_beats([], _take(SAY.values()), bound)
        assert landed == ["GOOD", "BETTER", "BEST"] * 2


@pytest.mark.asyncio
async def test_accepting_the_trend_script_on_a_week_video_makes_it_that_videos_script(
    tmp_path, monkeypatch, editorial_sessionmaker,
):
    """The ranking video's failure: the trend's script sat beside the video and the
    prompter read the old one. Accepting it now writes a new version of the video's
    own script, so Record shows the trend's lines and only his lines."""
    import types
    import uuid

    import httpx
    from fastapi import FastAPI

    from tce.api.private_access import require_private_workspace
    from tce.api.routers import hooks, production
    from tce.api.routers.editorial import get_editorial_sessionmaker
    from tce.db.session import get_db
    from tce.hooks import format_script
    from tce.settings import settings

    ws = uuid.uuid4()
    monkeypatch.setattr(settings, "evidence_upload_dir", str(tmp_path / "media"))
    app = FastAPI()
    app.include_router(hooks.router)
    app.include_router(production.router)
    app.dependency_overrides[hooks.require_owner] = lambda: ws
    app.dependency_overrides[require_private_workspace] = lambda: ws
    app.dependency_overrides[get_editorial_sessionmaker] = lambda: editorial_sessionmaker

    async def db():
        async with editorial_sessionmaker() as session:
            yield session
            await session.commit()

    answer = {"steps": [{"step": k, "line": v, "name": "", "asks": ASKS.get(k, ""), "icon": ICONS.get(k, "")}
                        for k, v in SAY.items()]}

    async def complete(request):
        return types.SimpleNamespace(structured=answer, text=json.dumps(answer))

    async def no_model(*args, **kwargs):
        return None

    app.dependency_overrides[get_db] = db
    monkeypatch.setattr(format_script._llm, "complete", complete)
    monkeypatch.setattr(hooks.script_fit, "fit_script", no_model)
    monkeypatch.setattr(production.media, "probe_duration", no_model)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        video = (await client.post("/hooks/drafts", json={"topic": "No AI agent wins every job"})).json()
        cid = video["candidate_id"]
        before = (await client.get("/production/recording-queue", params={"candidate": cid})).json()
        old = next(i for i in before["ideas"] if i["candidate_id"] == cid)
        assert "Good:" not in " ".join(old["script_phrases"])
        picked = await client.post("/hooks/formats/good-better-best/pick", json={"candidate_id": cid})
        assert picked.status_code == 200, picked.text
        page = (await client.get("/hooks")).json()
        lines = {row["step"]: row["text"] for row in page["formats"][0]["pick"]["script"]["lines"]}
        assert lines == SAY
        accepted = await client.post("/hooks/formats/good-better-best/script", json={"action": "accept", "lines": lines})
        assert accepted.status_code == 200, accepted.text
        script = accepted.json()["formats"][0]["pick"]["script"]
        assert "only these" in script["detail"]
        after = (await client.get("/production/recording-queue", params={"candidate": cid})).json()
        item = next(i for i in after["ideas"] if i["candidate_id"] == cid)
        assert item["packet_id"] != old["packet_id"] and item["packet_version"] == old["packet_version"] + 1
        assert item["script_phrases"] == list(SAY.values())
        for question in ASKS.values():
            assert question not in json.dumps(item)
        assert [s["id"] for s in item["trend_formats"][0]["steps"]] == list(SAY)
        bound = format_edit.format_on(ws, cid, item["packet_id"])
        assert dict(bound.approved_lines) == SAY and bound.word_place == "top"
        # accepting again changes nothing
        again = await client.post("/hooks/formats/good-better-best/script", json={"action": "accept", "lines": lines})
        assert again.status_code == 200
        latest = (await client.get("/production/recording-queue", params={"candidate": cid})).json()
        assert next(i for i in latest["ideas"] if i["candidate_id"] == cid)["packet_id"] == item["packet_id"]
