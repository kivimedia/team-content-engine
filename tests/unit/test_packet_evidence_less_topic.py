"""T-29312: a topic with no evidence moment ids could never get a script.

15-Dec-2026: "Build the course around problems solved, then decide what to teach."
(a calibration topic from 16-Sep) failed twice with "The script came back incomplete
and was not saved". Its moment_ids were [] and its one citation carried a Fathom
source and span but no moment_id, so the prompt offered the writer one evidence
entry with an empty moment_id. The writer copied "" verbatim as told, the validator
drops empty ids, and every hook failed "needs ... evidence". Every retry did the same.
"""

from __future__ import annotations

import json
import re
import uuid
from datetime import datetime

import tce.llm
from tce.editorial import packets
from tce.editorial.common import evidence_moment_ids
from tce.llm import LLMResult
from tce.models.editorial import TopicCandidate
from tests.unit.test_editorial_packets import good_output

# The live topic's citation, word for word (no moment_id, no excerpt).
REAL_CITATION = {
    "note": "Accepted. Hebrew source; English adaptation.",
    "span": "46:32-48:17",
    "source_ref": "815688962",
    "source_kind": "fathom_meeting",
}


def evidence_less_candidate(ws=None, **over) -> TopicCandidate:
    data = dict(
        workspace_id=ws or uuid.uuid4(),
        week_start=datetime(2026, 9, 14),
        moment_ids=[],
        title="Build the course around problems solved, then decide what to teach.",
        lesson="Order problems first.",
        audience="coaches",
        public_angle="angle",
        gates={},
        status="selected",
        origin="calibration",
        citations_private=[dict(REAL_CITATION)],
    )
    data.update(over)
    return TopicCandidate(**data)


def _evidence_ids_in(prompt: str) -> list[str]:
    block = prompt.split("PRIVATE EVIDENCE", 1)[1]
    block = block[block.index("[") :]
    return [item["moment_id"] for item in json.loads(block)]


def test_the_prompt_gives_an_evidence_less_topic_a_real_id_to_cite():
    prompt = packets.build_packet_prompt("strategy", evidence_less_candidate())
    ids = _evidence_ids_in(prompt)
    assert ids and all(ids), ids
    assert ids == evidence_moment_ids(evidence_less_candidate())


def test_a_topic_with_moment_ids_keeps_them():
    cand = evidence_less_candidate(moment_ids=["11111111-1111-1111-1111-111111111111"])
    assert evidence_moment_ids(cand) == ["11111111-1111-1111-1111-111111111111"]


def test_the_citation_id_is_stable_and_names_its_source():
    first = evidence_moment_ids(evidence_less_candidate())
    again = evidence_moment_ids(evidence_less_candidate())
    assert first == again == ["fathom_meeting:815688962@46:32-48:17"]


async def test_an_evidence_less_topic_now_gets_its_script_saved(
    editorial_sessionmaker, monkeypatch
):
    """The writer does what the prompt says: copies the evidence id it was shown."""

    async def obedient_writer(req, *, wait_timeout_s=None):
        shown = _evidence_ids_in(req.messages[0]["content"])
        out = good_output()
        for hook in out["hook_options"]:
            hook["moment_ids"] = [shown[0]]
        return LLMResult(job_id=uuid.uuid4(), text="", structured=out, model="claude-opus-5")

    monkeypatch.setattr(tce.llm, "complete", obedient_writer)
    ws = uuid.uuid4()
    async with editorial_sessionmaker() as s:
        cand = evidence_less_candidate(ws)
        s.add(cand)
        await s.commit()
        cand_id = cand.id
    out = await packets.build_packet(editorial_sessionmaker, ws, cand_id)
    assert out.status in {"ready", "draft"}, (out.status, out.detail, out.errors)
    assert out.packet["hook_options"][0]["moment_ids"] == [
        "fathom_meeting:815688962@46:32-48:17"
    ]


async def test_an_invented_id_is_still_refused_on_an_evidence_less_topic(
    editorial_sessionmaker, monkeypatch
):
    async def inventing_writer(req, *, wait_timeout_s=None):
        out = good_output()
        for hook in out["hook_options"]:
            hook["moment_ids"] = ["ev1"]
        return LLMResult(job_id=uuid.uuid4(), text="", structured=out, model="claude-opus-5")

    monkeypatch.setattr(tce.llm, "complete", inventing_writer)
    ws = uuid.uuid4()
    async with editorial_sessionmaker() as s:
        cand = evidence_less_candidate(ws)
        s.add(cand)
        await s.commit()
        cand_id = cand.id
    out = await packets.build_packet(editorial_sessionmaker, ws, cand_id)
    assert out.status == "failed"


def test_more_openings_offer_the_same_id_for_an_evidence_less_topic():
    from types import SimpleNamespace

    packet = SimpleNamespace(
        hook_options=[],
        script_phrases=["Opening one.", "Second line.", "Third.", "Payoff line."],
    )
    cand = SimpleNamespace(title="t", lesson="l", moment_ids=[], citations_private=[REAL_CITATION])
    prompt = packets.build_more_hooks_prompt(packet, cand, 3)
    assert "fathom_meeting:815688962@46:32-48:17" in prompt
    assert not re.search(r'"moment_id": ""', prompt)
