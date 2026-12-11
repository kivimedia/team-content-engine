"""Fit the confirmed words of a Studio creator without entering an owner's editorial lane."""

from __future__ import annotations

import json
import uuid

from sqlalchemy import select

from tce import llm
from tce.editorial import packets
from tce.editorial.common import open_session
from tce.hooks import catalog, edit_open, hook_number, studio_research
from tce.llm import LLMRequest
from tce.models.editorial import RecordingPacket, TopicCandidate
from tce.models.recording_session import RecordingSession


async def fit(sm, ws, packet, hook, binding, *, number=None):
    if hook.id == "big-number" and number is None:
        return {"state": "kept", "detail": hook_number.NO_SOURCE}
    async with open_session(sm) as db:
        candidate = (
            await db.execute(
                select(TopicCandidate).where(
                    TopicCandidate.id == packet.candidate_id, TopicCandidate.workspace_id == ws
                )
            )
        ).scalar_one_or_none()
        draft = (candidate.gates or {}).get("_studio_draft") if candidate else None
        if not isinstance(draft, dict):
            return {"state": "kept", "detail": "The creator's confirmed draft is unavailable."}
        approved = list(packet.script_phrases or [])
        evidence = [str(value) for value in candidate.moment_ids or []]
        if not approved or not evidence:
            return {
                "state": "kept",
                "detail": "Confirm the source wording before fitting this opening.",
            }
        topic = candidate.title
        context = await studio_research.creator_context(sm, ws, topic, approved)
    count = len(approved)
    schema = {
        "type": "object",
        "additionalProperties": False,
        "required": ["lines"],
        "properties": {
            "lines": {
                "type": "array",
                "minItems": count,
                "maxItems": count,
                "items": {"type": "string", "minLength": 1, "maxLength": 420},
            }
        },
    }
    prompt = {
        "idea": topic,
        "approved_lines": approved,
        "recording_context": context.get("voice") or "",
        "pillars": context.get("pillars") or [],
        "visual_opening": hook.name,
        "opening_direction": hook.script_need,
        "spoken_words_only": catalog.SPOKEN_ONLY,
        "steps": list((draft.get("lines") or {}).keys()),
    }
    inputs = binding.get("inputs") or {}
    if hook.id == "big-number" and inputs.get("number"):
        prompt["creator_confirmed_number"] = inputs["number"]
    if number and number.source == "evidence":
        prompt["opening_source"] = number.source_line
    result = await llm.complete(
        LLMRequest(
            job_type="format_script",
            agent_name="format_writer",
            workspace_id=ws,
            run_id=packet.candidate_id,
            prompt_version="studio-spoken.v1",
            max_tokens=2200,
            output_schema=schema,
            idempotency_key=f"studio-spoken:{ws}:{packet.id}:{binding['opening_version']}",
            system=(
                "Adapt the creator's approved spoken draft for the chosen opening, in its original language. "
                "Use only facts in approved_lines and any opening_source, preserving its attribution. "
                "A creator_confirmed_number is an explicit correction for the opening claim. "
                "Recording context and the example in the opening direction "
                "guide wording only. Never import their numbers, names, claims or stories. Write one spoken "
                "line per original line and keep each trend step's purpose. Make the following lines flow "
                "from the opening. If a result or fact is missing, keep the original facts and never invent it."
            ),
            messages=[{"role": "user", "content": json.dumps(prompt, ensure_ascii=False)}],
        )
    )
    data = result.structured if isinstance(result.structured, dict) else json.loads(result.text)
    lines = data.get("lines")
    if (
        not isinstance(lines, list)
        or len(lines) != count
        or any(not isinstance(s, str) or not s.strip() or len(s) > 420 for s in lines)
    ):
        return {
            "state": "kept",
            "detail": "The draft did not match the confirmed recording steps. Try fitting it again.",
        }
    lines = [line.strip() for line in lines]
    if number and (problem := number.problem(lines[0], lines[1:])):
        return {"state": "kept", "detail": problem}
    if problem := catalog.words_problem(hook, lines[0]):  # T-28622
        return {"state": "kept", "detail": problem}
    async with open_session(sm) as db:
        # Serialize competing fits, then verify the creator has not started a take or accepted another draft.
        await db.execute(
            select(TopicCandidate.id)
            .where(TopicCandidate.id == packet.candidate_id, TopicCandidate.workspace_id == ws)
            .with_for_update()
        )
        current = (
            await db.execute(
                select(RecordingPacket)
                .where(
                    RecordingPacket.candidate_id == packet.candidate_id,
                    RecordingPacket.workspace_id == ws,
                    RecordingPacket.status != "superseded",
                )
                .order_by(RecordingPacket.version.desc())
                .limit(1)
            )
        ).scalar_one_or_none()
        taking = (
            await db.execute(
                select(RecordingSession.id)
                .where(
                    RecordingSession.candidate_id == packet.candidate_id,
                    RecordingSession.workspace_id == ws,
                    RecordingSession.status.in_(packets.RECORDING_IN_PROGRESS_STATUSES),
                )
                .limit(1)
            )
        ).scalar_one_or_none()
        if taking:
            return {
                "state": "kept",
                "detail": "The current take set already has clips. Finish it before fitting new words.",
            }
        if (
            current is None
            or current.id != packet.id
            or edit_open.binding(ws, packet.candidate_id, packet.id)["opening_version"]
            != binding["opening_version"]
        ):
            return {
                "state": "replaced",
                "detail": "The creator changed the script or selected a newer opening.",
            }
        fields = {"script_phrases": lines, "bullets": lines}
        safety = await packets.scan_packet_safety(db, ws, fields, candidate_id=packet.candidate_id)
        status = packets.status_for_safety(safety)
        if status != "ready":
            return {
                "state": "kept",
                "detail": "The fitted wording needs a safety review. The confirmed draft is still selected.",
            }
        new_packet = RecordingPacket(
            id=uuid.uuid4(),
            workspace_id=ws,
            candidate_id=current.candidate_id,
            version=current.version + 1,
            **fields,
            citations_private=list(current.citations_private or []),
            public_safety=safety,
            status=status,
            prompt_version=current.prompt_version,
            format=current.format,
            facebook_post=current.facebook_post,
            linkedin_post=current.linkedin_post,
            interviewer_prompt=current.interviewer_prompt,
            job_id=result.job_id,
        )
        current.status = "superseded"
        db.add(new_packet)
        await db.commit()
        return {
            "state": "fitted",
            "detail": f"The script now opens with “{lines[0]}” and the following lines fit the opening.",
            "opening": lines[0],
            "packet_id": str(new_packet.id),
        }
