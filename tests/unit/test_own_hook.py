"""His own opening line for a video (T-27344). Synthetic data.

3-Dec call: on every Record press, show the recommended opening and let him
change it OR define it. Picking a suggested opening shipped on T-27290; writing
his own line did not exist: the studio could only pick. Now his line joins the
list, its whole script is written to follow from it, and it is the opening in use.
"""

from __future__ import annotations

from sqlalchemy import select

from tce.models.editorial import RecordingPacket
from tests.unit.test_hook_whole_script import fake_writer, give_scripts, option
from tests.unit.test_recording_hook_choice import AUTH, client, script_for, seed_v2  # noqa: F401

MINE = "Most coaches plan the lessons first, and that is why nobody finishes the course."


async def versions(sessionmaker, cand_id):
    async with sessionmaker() as s:
        return list(
            (
                await s.execute(
                    select(RecordingPacket)
                    .where(RecordingPacket.candidate_id == cand_id)
                    .order_by(RecordingPacket.version)
                )
            )
            .scalars()
            .all()
        )


async def test_his_own_opening_becomes_the_opening_with_a_script_that_follows_it(
    client, editorial_sessionmaker, monkeypatch  # noqa: F811
):
    cand, original = await seed_v2(editorial_sessionmaker, scripts=False)
    await give_scripts(editorial_sessionmaker, original.id)
    calls = fake_writer(monkeypatch)

    r = await client.post(
        f"/api/v1/editorial/packets/{original.id}/own-hook",
        json={"text": "  " + MINE + "\n"},
        headers=AUTH,
    )
    assert r.status_code == 202, r.text
    body = r.json()
    assert body["status"] == "writing" and body["hook_id"]
    # His line is saved at once, on the list, before any script is written.
    assert option(body["packet"], body["hook_id"])["text"] == MINE
    status = (await client.get(body["status_url"], headers=AUTH)).json()
    assert status["state"] == "done", status
    new = status["result"]["packet"]
    mine = option(new, body["hook_id"])
    assert new["selected_hook_id"] == mine["id"]
    assert new["script_phrases"][0] == MINE
    word = mine["id"].replace("-", " ")
    assert new["script_phrases"] == script_for(MINE, word)["script_phrases"]
    # Marked as his: written by him, and the one recommended on the next Record press.
    assert mine["written_by"] == "owner" and mine["chosen_by"] == "owner"
    # Only his opening needed a script; the suggested ones already had theirs.
    asked = calls[-1]["request"].messages[0]["content"]
    assert MINE in asked and "hook-2" not in asked.split("THE OPENINGS TO WRITE A WHOLE SCRIPT FOR:")[1]
    # The suggested openings are all still there to go back to.
    assert {"hook-1", "hook-2", "hook-3"} <= {h["id"] for h in new["hook_options"]}
    rows = await versions(editorial_sessionmaker, cand.id)
    assert [row.status == "superseded" for row in rows] == [True, True, False]


async def test_a_line_already_on_the_list_is_that_opening_not_a_copy(
    client, editorial_sessionmaker, monkeypatch  # noqa: F811
):
    cand, original = await seed_v2(editorial_sessionmaker, scripts=False)
    await give_scripts(editorial_sessionmaker, original.id)
    fake_writer(monkeypatch)
    two = option({"hook_options": original.hook_options}, "hook-2")["text"]
    r = await client.post(
        f"/api/v1/editorial/packets/{original.id}/own-hook",
        json={"text": two.upper()},
        headers=AUTH,
    )
    assert r.status_code == 200, r.text
    assert r.json()["selected_hook_id"] == "hook-2"
    assert len(r.json()["hook_options"]) == len(original.hook_options)


async def test_an_empty_or_long_line_changes_nothing(client, editorial_sessionmaker):  # noqa: F811
    cand, original = await seed_v2(editorial_sessionmaker)
    for text, words in ((" \n ", "write the opening line first"), ("word " * 80, "keep it under")):
        r = await client.post(
            f"/api/v1/editorial/packets/{original.id}/own-hook",
            json={"text": text},
            headers=AUTH,
        )
        assert r.status_code == 409, r.text
        assert words in r.json()["detail"]
    assert len(await versions(editorial_sessionmaker, cand.id)) == 1


async def test_when_the_writer_cannot_run_his_line_stays_and_the_opening_does_not_move(
    client, editorial_sessionmaker, monkeypatch  # noqa: F811
):
    from datetime import datetime, timedelta

    from tce.llm import LLMUnavailable

    cand, original = await seed_v2(editorial_sessionmaker, scripts=False)
    await give_scripts(editorial_sessionmaker, original.id)
    fake_writer(
        monkeypatch,
        unavailable=LLMUnavailable("waiting_capacity", "limit", retry_at=datetime.now() + timedelta(hours=3)),
    )
    r = await client.post(
        f"/api/v1/editorial/packets/{original.id}/own-hook",
        json={"text": MINE},
        headers=AUTH,
    )
    assert r.status_code == 409, r.text
    detail = r.json()["detail"]
    assert "Your opening is on the list" in detail["message"] and "Claude limit" in detail["message"]
    kept = detail["packet"]
    assert kept["selected_hook_id"] == original.selected_hook_id
    assert MINE in [h["text"] for h in kept["hook_options"]]
    assert kept["script_phrases"] == list(original.script_phrases)


async def test_a_full_list_makes_room_by_dropping_the_last_unused_suggestion(
    client, editorial_sessionmaker, monkeypatch  # noqa: F811
):
    from tce.editorial import packets

    cand, original = await seed_v2(editorial_sessionmaker, scripts=False)
    async with editorial_sessionmaker() as s:
        row = await s.get(RecordingPacket, original.id)
        extra = []
        for n in range(4, packets.MAX_HOOK_OPTIONS + 1):
            item = dict(row.hook_options[1])
            item.update({"id": f"hook-{n}", "text": f"Suggested opening number {n} is here."})
            extra.append(item)
        row.hook_options = list(row.hook_options) + extra
        await s.commit()
    await give_scripts(editorial_sessionmaker, original.id)
    fake_writer(monkeypatch)
    r = await client.post(
        f"/api/v1/editorial/packets/{original.id}/own-hook", json={"text": MINE}, headers=AUTH
    )
    assert r.status_code == 202, r.text
    ids = [h["id"] for h in r.json()["packet"]["hook_options"]]
    assert len(ids) == packets.MAX_HOOK_OPTIONS
    assert f"hook-{packets.MAX_HOOK_OPTIONS}" not in ids and "hook-1" in ids
