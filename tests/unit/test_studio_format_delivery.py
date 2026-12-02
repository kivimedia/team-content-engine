"""Acceptance checks for the creator's approved cut against actual spoken timing."""

import pytest

from tce.hooks import format_edit, formats


@pytest.mark.parametrize(("slug", "spoken", "expected"), [
    ("book-alphabet", ["A for Atomic Habits.", "B for Brave New World."], ["A: Atomic Habits", "B: Brave New World"]),
    ("day-in-the-life", ["At 8:30 am I set up.", "At 2 pm I start filming."], ["8:30 AM", "2 PM"]),
    ("what-it-costs", ["The stand was $15.", "The paint was $20.", "Total $35."], ["$15", "$20", "TOTAL $35"]),
])
def test_dynamic_format_places_the_values_from_this_take(slug, spoken, expected):
    fmt = formats.BY_ID[slug]
    shots = [{"pick": n, "text": line} for n, line in enumerate(spoken)]
    moments, receipt, landed = format_edit.ensure_beats([], shots, fmt)
    assert [m["text"] for m in moments if m["type"] == "headline"] == expected
    assert landed == expected and receipt and format_edit.directive(fmt)
    assert [m["at"]["pick"] for m in moments] == list(range(len(expected)))
    assert format_edit.ensure_beats([], [{"pick": 0, "text": "Hello there."}], fmt)[1]


def test_repeated_price_and_spoken_cues_land_on_the_intended_occurrence():
    fmt = formats.BY_ID["what-it-costs"]
    shots = [{"pick": 2, "text": "Materials $80. Total $80."}]
    moments, _, labels = format_edit.ensure_beats([], shots, fmt)
    assert labels == ["$80", "TOTAL $80"]
    assert moments[0]["at"] == {"pick": 2, "word": "$80."}
    assert moments[1]["at"] == {"pick": 2, "word": "$80.", "nth": 2}
    assert moments[0]["until"] == moments[1]["at"]
    fmt = formats.BY_ID["good-better-best"]
    shots = [{"pick": 2, "text": "One good option. Good today. Better tomorrow. Best overall."}]
    moments, _, _ = format_edit.ensure_beats([], shots, fmt)
    assert moments[0]["at"] == {"pick": 2, "word": "Good", "nth": 2}


def test_book_alphabet_requires_a_standalone_letter():
    fmt = formats.BY_ID["book-alphabet"]
    spoken = "I recommend his book, The Pumpkin Plan."
    moments, missing = format_edit._dynamic_beats(fmt, [{"pick": 0, "text": spoken}])
    assert moments == []
    assert missing == ["letters and book titles"]
    moments, missing = format_edit._dynamic_beats(fmt, [{"pick": 0, "text": "A is for Atomic Habits."}])
    assert [moment["text"] for moment in moments] == ["A: Atomic Habits"]
    assert missing == []


def test_approved_hebrew_lines_anchor_in_order_without_guessing(monkeypatch):
    from tce.hooks import format_library

    lines = {"open": "איך מקפלים פינה?", "demo": "ננסה קיפול אחד.", "result": "הנה הריבוע הסופי."}
    fmt = formats.BY_ID["search-demo"]
    lines = dict(zip((s.id for s in fmt.steps), lines.values()))
    monkeypatch.setattr(format_library, "format_on", lambda *args: (fmt, {
        "packet_id": "p1", "script": {"state": "approved", "lines": lines},
    }))
    bound = format_edit.format_on("ws", "topic", "p1")
    shots = [{"pick": 0, "text": "קודם איך הגענו לכאן? אֵיךְ מקפלים"}, {"pick": 1, "text": "פינה ננסה קיפול אחד"},
             {"pick": 2, "text": "הנה הריבוע הסופי"}]
    moments, _, labels = format_edit.ensure_beats([], shots, bound)
    assert labels == ["QUESTION", "TRY", "RESULT"]
    assert [(m["at"]["pick"], m["at"]["word"]) for m in moments] == [(0, "אֵיךְ"), (1, "ננסה"), (2, "הנה")]
    assert format_edit.receipt(bound, shots, moments)["state"] == "applied"
    shots[1]["text"] += " ננסה קיפול אחד"
    moments, _, labels = format_edit.ensure_beats([], shots, bound)
    receipt = format_edit.receipt(bound, shots, moments)
    assert labels == ["QUESTION", "RESULT"] and receipt["state"] == "needs_input"
    assert "ננסה קיפול אחד" in receipt["detail"]
    revised = format_edit.format_on("ws", "topic", "p2", ["New opening", "New middle", "New ending"])
    assert not format_edit.ensure_beats([], shots, revised)[2]
    english = [{"pick": 0, "text": "Question: different words. Try this. Result here."}]
    assert format_edit.ensure_beats([], english, fmt)[2] == ["QUESTION", "TRY", "RESULT"]
    approved_english = format_edit.format_on("ws", "topic", "p2", ["Question here", "Try this", "Result here"])
    repeated = [{"pick": 0, "text": "Question here. Try this. Try this. Result here."}]
    assert format_edit.ensure_beats([], repeated, approved_english)[2] == ["QUESTION", "RESULT"]
    invented = [{"type": "headline", "text": "QUESTION", "at": {"pick": 0, "word": "Elsewhere"}}]
    unrelated = [{"pick": 0, "text": "Elsewhere in this recording."}]
    assert format_edit.ensure_beats(invented, unrelated, bound)[0] == []
    assert format_edit.receipt(bound, unrelated, invented)["state"] == "needs_input"


def test_all_six_new_formats_supply_a_shootable_edit():
    for key in ("search-demo", "comment-test", "progress-series", "sourced-reaction", "beat-montage", "blind-comparison"):
        fmt = formats.BY_ID[key]
        assert len(fmt.steps) >= 3 and format_edit.directive(fmt)


@pytest.mark.asyncio
async def test_yes_to_real_video_and_upload_in_an_empty_week(tmp_path, monkeypatch, editorial_sessionmaker):
    import uuid

    import httpx
    from fastapi import FastAPI
    from sqlalchemy import func, select

    from tce.api.private_access import require_private_workspace
    from tce.api.routers import hooks, production
    from tce.api.routers.editorial import get_editorial_sessionmaker
    from tce.db.session import get_db
    from tce.hooks import trend_idea
    from tce.models.editorial import RecordingPacket, TopicCandidate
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
        lines = ["Question: how do I fold the corners?", "Try folding them together.", "Result: a neat square."]
        steps = [{"step": s.id, "line": s.does, "say": spoken} for s, spoken in zip(formats.BY_ID[fmt].steps, lines)]
        await trend_idea.save(workspace, fmt, {"state": "ready", "topic": "Fold the corners", "idea": "Fold the corners.",
                                              "steps": steps, "confirm": ["You tried this fold."]}, generation=generation)

    async def no_model(*args, **kwargs):
        return None

    app.dependency_overrides[get_db] = db
    monkeypatch.setattr(trend_idea, "think", writer)
    monkeypatch.setattr(hooks.script_fit, "fit_script", no_model)
    monkeypatch.setattr(production.media, "probe_duration", no_model)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        assert (await client.post("/hooks/formats/search-demo/decide", json={"choice": "want"})).status_code == 200
        saved = (await client.get("/hooks/trend-ideas")).json()["trends"][0]["idea"]
        make = "/hooks/formats/search-demo/make-video"
        assert (await client.post(make, json={"idea_at": saved["at"]})).status_code == 422
        assert (await client.post(make, json={"idea_at": "old", "confirmed": True})).status_code == 409
        body = {"idea_at": saved["at"], "confirmed": True}
        made = await client.post(make, json=body)
        assert made.status_code == 200, made.text
        draft = made.json()
        assert draft["record_url"] and draft["status"] == "ready"
        bound = format_edit.format_on(ws, draft["candidate_id"], draft["packet_id"])
        assert dict(bound.approved_lines) == {s["step"]: s["say"] for s in saved["steps"]}
        assert (await client.post(make, json=body)).json() == draft
        chosen = await client.post("/hooks/punch-in/pick", json={"candidate_id": draft["candidate_id"]})
        assert chosen.status_code == 200, chosen.text
        queue = (await client.get("/production/recording-queue", params={"candidate": draft["candidate_id"]})).json()
        item = next(i for i in queue["ideas"] if i["candidate_id"] == draft["candidate_id"])
        assert item["packet_id"] == draft["packet_id"] and item["trend_formats"][0]["id"] == "search-demo"
        assert item["script_phrases"][0].startswith("Question:") and item["visual_hooks"][0]["id"] == "punch-in"
        path = f"/production/candidates/{draft['candidate_id']}/recording"
        uploaded = await client.post(path, files={"file": ("fold.mp4", b"synthetic uploaded media", "video/mp4")})
        assert uploaded.status_code == 201, uploaded.text
        upload_id = uploaded.json()["id"]
        resumed = (await client.post("/hooks/drafts", json={"upload_id": upload_id})).json()
        assert resumed["packet_id"] == draft["packet_id"] and resumed["edit_url"].endswith(upload_id + "/talk")
        other = await client.post("/hooks/drafts", json={"upload_id": str(uuid.uuid4())})
        assert other.status_code == 404
        own = (await client.post("/hooks/drafts", json={"topic": "My next demo"})).json()
        assert own["record_url"] and own["candidate_id"] != draft["candidate_id"]
        assert (await client.post("/hooks/punch-in/pick", json={"candidate_id": own["candidate_id"]})).is_success
        await client.post("/hooks/formats/progress-series/decide", json={"choice": "want"})
        ideas = (await client.get("/hooks/trend-ideas")).json()["trends"]
        series = next(i["idea"] for i in ideas if i["trend_id"] == "progress-series")
        make_episode = "/hooks/formats/progress-series/make-video"
        episode_request = {"idea_at": series["at"], "idea_version": series["generation"], "confirmed": True}
        assert (await client.post(make_episode, json={**episode_request, "idea_version": "old"})).status_code == 409
        assert (await client.post(make_episode, json={**episode_request, "episode": 2})).status_code == 422
        first = (await client.post(make_episode, json=episode_request)).json()
        assert first["episode"] == 1 and first["next_episode"] == 2
        new_lines = {"open": "Day two of my fold.", "update": "Progress: both corners match.", "close": "Next, a smaller sheet."}
        episode_two = {**episode_request, "episode": 2, "lines": new_lines}
        assert (await client.post(make_episode, json={**episode_request, "episode": 2})).status_code == 422
        assert (await client.post(make_episode, json={**episode_two, "confirmed": False})).status_code == 422
        second = (await client.post(make_episode, json=episode_two)).json()
        assert second["next_episode"] == 3 and second["candidate_id"] != first["candidate_id"]
        assert (await client.post(make_episode, json=episode_two)).json() == second
        assert (await client.post(make_episode, json=episode_request)).json()["candidate_id"] == first["candidate_id"]
        ideas = (await client.get("/hooks/trend-ideas")).json()["trends"]
        assert next(i for i in ideas if i["trend_id"] == "progress-series")["production"] == second
        second_queue = (await client.get("/production/recording-queue", params={"candidate": second["candidate_id"]})).json()
        assert next(i for i in second_queue["ideas"] if i["candidate_id"] == second["candidate_id"])["script_phrases"] == list(new_lines.values())
    async with editorial_sessionmaker() as s:
        assert (await s.scalar(select(func.count()).select_from(TopicCandidate))) == 4
        assert (await s.scalar(select(func.count()).select_from(RecordingPacket))) == 4
