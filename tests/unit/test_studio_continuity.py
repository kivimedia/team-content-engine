"""Regression checks for the private Hooks and Trends review."""
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from tce.api.routers import hooks, production
from tce.hooks import library


def test_recording_intent():
    assert hooks._opening_inputs("punch-in", {"keyword":"two","keyword_occurrence":2})["keyword_occurrence"] == 2
    assert hooks._opening_inputs("payoff-rewind", {"setup_s":0.3})["setup_s"] == 0.3
    assert hooks._opening_inputs("beat-the-clock", {"target":"Cut the cake"})["target"] == "Cut the cake"
    for value in (-1, True, 1.25, "2", 0, 101):
        with pytest.raises(HTTPException):
            hooks._opening_inputs("punch-in", {"keyword":"two", "keyword_occurrence":value})


def test_wrong_cut_and_missing_effect_are_drafts():
    row = SimpleNamespace(id="u",storage_path="",edited_path="a.mp4",sha256="1",render_ref="r",edit_plan={
        "studio_opening":{"hook_id":"punch-in","opening_version":"v1"},
        "studio_revisions":{"r":{"state":"applied","hook_id":"punch-in","opening_version":"v1"}}
    })
    assert production.studio_verdict(row)[0]
    expected = production.edit_revision(row)
    receipt = row.edit_plan["studio_revisions"]["r"]
    receipt["trend_format"]={"state":"needs_input","detail":"Source missing"}
    assert production.studio_verdict(row)==(False, "Source missing")
    receipt.pop("trend_format")
    row.edit_plan["studio_opening"]["opening_version"]="v2"
    assert not production.studio_verdict(row)[0]
    with pytest.raises(HTTPException) as exc:
        production.guard_revision(row,expected)
    assert exc.value.status_code==409


@pytest.mark.asyncio
async def test_pick_intent_is_specific_and_idempotent(tmp_path,monkeypatch):
    monkeypatch.setattr(library, "store_path",lambda ws:tmp_path/"hooks.json")
    monkeypatch.setattr(library,"week_videos",lambda _: [{"candidate_id":"v"}])
    ws=uuid.uuid4()
    async def pick(comment,request):
        return await library.pick(ws,"w","comment-answer",{},"v",{"comment":comment},start_script=True,request_id=request)
    assert (await pick("one","a"))["start_writer"]
    assert not (await pick("one","a"))["start_writer"]
    with pytest.raises(library.HookError):
        await pick("two","a")
    assert (await pick("two","b"))["start_writer"]
    with pytest.raises(library.HookError):
        await pick("one","a")
    assert library.read_store(ws)["weeks"]["w"][0]["inputs"]["comment"]=="two"


@pytest.mark.asyncio
async def test_compare_and_save(tmp_path,monkeypatch):
    monkeypatch.setattr(library, "store_path",lambda ws:tmp_path/str(ws)/"hooks.json")
    ws=uuid.uuid4()
    saved=await hooks.rehearsal_save(ws,"pilot-c",0,{"lines":["Keep it"]})
    assert saved["revision"]==1
    with pytest.raises(HTTPException) as exc:
        await hooks.rehearsal_save(ws,"pilot-c",0,{"lines":["late"]})
    assert exc.value.status_code==409
    assert hooks.rehearsal_read(ws,"pilot-c")==saved
    assert hooks.rehearsal_read(uuid.uuid4(),"pilot-c")["revision"]==0


def test_no_speech_cut_preserves_actions_only():
    plan={"keep":[[0,1],[6,7]],"dropped":[{"reason":"pause","text":""}]}
    assert production.studio_ranges(plan,"beat-the-clock",10)["keep"]==[[0,10]]
    for other in [{"removed":["dialogue"]},{"overrides":{"cut":[[1,2]]}},{"dropped":[{"reason":"retake","text":"omit"}]}]:
        assert production.studio_ranges({**plan,**other},"beat-the-clock",10)["keep"]==plan["keep"]


@pytest.mark.asyncio
async def test_recover_only_the_lost_writer(tmp_path,monkeypatch):
    from datetime import datetime, UTC, timedelta
    from tce.hooks import studio_resume
    monkeypatch.setattr(library,"store_path",lambda ws:tmp_path/"hooks.json")
    monkeypatch.setattr(library,"week_videos",lambda _: [{"candidate_id":"v"}])
    ws=uuid.uuid4()
    await library.pick(ws,"w","punch-in",{},"v",{},start_script=True,request_id="fresh")
    assert library.for_video(ws,"w","v")[0]["request_id"]=="fresh"
    calls=[]
    async def fit(sm,ws,week,cid,key):
        calls.append(cid)
        await library.set_script(ws,week,key,cid,"fitted","ready")
    monkeypatch.setattr(studio_resume.script_fit,"fit_script",fit)
    for age in (-60,10,12):
        await studio_resume.resume(None,ws,"w",datetime.now(UTC)+timedelta(seconds=age),{})
    assert calls==["v"]
