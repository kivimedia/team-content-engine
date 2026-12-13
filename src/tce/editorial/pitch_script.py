"""Prepare and append a new script version for a revised pitch."""

from __future__ import annotations

import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tce.editorial import (
    changes,
    hook_scripts,
    inbox,
    lineup,
    news_rules,
    packets,
    status,
    voice_agent,
)
from tce.editorial.recording_length import recording_length
from tce.models.editorial import RecordingPacket, TopicCandidate
from tce.models.editorial_workspace import TopicDecision


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip():
        raise ValueError("Every bullet, line, opening and interviewer question needs text.")
    return value.strip()


def _script_values(
    candidate: TopicCandidate, packet: RecordingPacket, result: dict, news_terms: list[str] | None
) -> dict:
    if not isinstance(result, dict):
        raise ValueError("The script is missing.")
    sections = result.get("sections")
    kind = recording_length(candidate, packet)
    if (
        not isinstance(sections, list)
        or not packets.MIN_BULLETS <= len(sections) <= packets.MAX_BULLETS
    ):
        raise ValueError("Use five to seven recording sections.")
    if kind == "regular" and len(sections) != 6:
        raise ValueError("Use six sections for this regular-length revision.")
    lines, bullets, beats = [], [], []
    for index, section in enumerate(sections):
        words = section.get("lines") if isinstance(section, dict) else None
        if not isinstance(words, list) or not words:
            raise ValueError("Every recording section needs at least one spoken line.")
        bullet = _text(section.get("bullet"))
        bullets.append(bullet)
        start = len(lines) + 1
        lines.extend(_text(line) for line in words)
        beats.append(
            {
                "id": f"b{index + 1:02d}",
                "label": bullet,
                "bullet_index": index,
                "start_phrase_id": f"p{start:03d}",
                "end_phrase_id": f"p{len(lines):03d}",
            }
        )

    raw = result.get("openings")
    if not isinstance(raw, list) or len(raw) != packets.HOOK_OPTIONS_WRITTEN:
        raise ValueError("Supply three opening options.")
    openings = [_text(value) for value in raw]
    if openings[0] != lines[0] or len({" ".join(t.casefold().split()) for t in openings}) != len(
        openings
    ):
        raise ValueError(
            "The three openings must be distinct and start with the first spoken line."
        )
    # Swapping openings or changing punctuation isn't a new script.
    def body(phrases):
        return "".join(char for line in phrases[1:] for char in line.casefold() if char.isalnum())

    if body(lines) == body(packet.script_phrases or []):
        raise ValueError("The spoken script is unchanged.")
    prompt = _text(result.get("interviewer_prompt"))
    moments = [str(m) for m in candidate.moment_ids or [] if m]
    if not moments:
        raise ValueError("A revised opening needs evidence from this topic.")

    # Keep the selected opening's identity and any explicitly pinned requirement.
    # The other two are new alternatives. Historical variants stay on the old packet.
    selected = packet.selected_hook_id or "h1"
    previous = next((h for h in packet.hook_options or [] if h.get("id") == selected), {})
    if previous.get("written_by") == "owner" and previous.get("text") != openings[0]:
        raise ValueError("Keep the creator's own opening as the first line.")
    ids = [selected, *[key for key in ("h1", "h2", "h3") if key != selected][:2]]
    options = [
        {
            "id": key,
            "text": opening,
            "question": prompt,
            "rationale": bullets[0],
            "payoff_phrase_id": beats[-1]["end_phrase_id"],
            "moment_ids": moments,
        }
        for key, opening in zip(ids, openings, strict=True)
    ]
    values = {
        **voice_agent._script_values(packet),
        "bullets": bullets,
        "beats": beats,
        "script_phrases": lines,
        "selected_hook_id": selected,
        "interviewer_prompt": prompt,
        "hook_options": options,
    }
    # Each option can be chosen immediately. Validate its entire read, including
    # length and news rules, with that opening in place and no stale script cache.
    for option in options:
        variant = {
            **values,
            "selected_hook_id": option["id"],
            "script_phrases": [option["text"], *lines[1:]],
        }
        clean = packets.validate_packet_output(
            variant,
            news_terms=news_terms,
            forbid_asks=True,
            # A pitch rewrite of a regular script stays close to its own length.
            video_format="" if kind == "regular" else kind,
        )
        option[hook_scripts.SCRIPT_KEY] = {
            **hook_scripts.script_of(clean),
            "payoff_phrase_id": option["payoff_phrase_id"],
        }
    if previous.get("required_number"):
        from tce.hooks.hook_number import uses_number

        if not uses_number(lines[0], previous["required_number"]):
            raise ValueError("The chosen opening needs its original number.")
        options[0]["required_number"] = previous["required_number"]
    if previous.get("text") == openings[0]:
        for key in ("chosen_by", "written_by"):
            if previous.get(key) == "owner":
                options[0][key] = "owner"
    return values


async def save_revision(
    db: AsyncSession,
    ws: uuid.UUID,
    candidate: TopicCandidate,
    *,
    packet_id: uuid.UUID,
    version: int,
    result: dict,
    job_id: uuid.UUID | None = None,
) -> RecordingPacket:
    """Append a reviewed version. The caller commits on success or rolls back on refusal."""
    if candidate.workspace_id != ws or not news_rules.owner_policy(ws):
        raise ValueError("This revision is only available in the owner's workspace.")
    await db.flush()
    cid = candidate.id
    topic = await db.scalar(
        select(TopicCandidate)
        .where(
            TopicCandidate.workspace_id == ws,
            TopicCandidate.id == cid,
            TopicCandidate.status.in_(("proposed", "selected")),
            TopicCandidate.origin.notin_(inbox.HIDDEN_ORIGINS),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if topic is None:
        raise ValueError("The topic is no longer available for revision.")
    decision = await db.scalar(
        select(TopicDecision.decision)
        .where(
            TopicDecision.workspace_id == ws,
            TopicDecision.candidate_id == cid,
        )
        .with_for_update()
    )
    if decision not in (None, "improve"):
        raise ValueError("The topic decision has changed.")
    current = await db.scalar(
        select(RecordingPacket)
        .where(
            RecordingPacket.workspace_id == ws,
            RecordingPacket.candidate_id == cid,
        )
        .order_by(RecordingPacket.version.desc())
        .limit(1)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        not current
        or current.id != packet_id
        or current.version != version
        or current.status == "superseded"
    ):
        raise ValueError("The script version changed.")
    if (
        await voice_agent.take_in_progress(db, ws, cid) is not None
        or await lineup.taken_candidate_ids(db, ws, [cid])
        or await lineup.on_the_way_candidate_ids(db, ws, [cid])
        or await lineup.filmed_candidate_ids(db, ws, [cid])
    ):
        raise ValueError("Recording has started. This script stays with its take.")
    if status.is_running(ws, "packet", str(cid)) or (
        await status.packet_requests(db, ws, [cid])
    ).get(cid, {}).get("pending"):
        raise ValueError("Another script is already being prepared for this topic.")

    values = _script_values(topic, current, result, await packets.news_terms_for(db, ws, cid))
    fields = packets.safety_fields(values)
    fields["openings"] = [option["text"] for option in values["hook_options"]]
    verdict = await packets.scan_packet_safety(
        db,
        ws,
        fields,
        candidate_id=cid,
        citations=current.citations_private,
    )
    if not verdict.get("checked") or verdict.get("status") != "clean":
        raise ValueError("The revised script or an opening failed the public safety check.")

    # Use the same full-script operation and undo history as the recording workshop.
    try:
        change = await changes.propose(
            db,
            ws,
            target_type="packet",
            target_id=current.id,
            base_version=version,
            operations=[
                changes.OperationInput(
                    op="restore_version",
                    after=values,
                    rationale="Keep the script in sync with the revised pitch.",
                )
            ],
            summary="Rewrote the recording script for the revised pitch.",
            origin="quick_action",
            job_id=job_id,
        )
        await voice_agent._record_script_before(db, ws, change.id, current)
        await changes.apply(db, ws, change.id, decided_by="tce")
        fresh = await db.get(RecordingPacket, change.target_id)
        if not fresh or fresh.status != "ready" or fresh.version != version + 1:
            raise ValueError("The new packet did not pass the recording checks.")
        # Only the old version owns its existing export. News evidence and
        # story format belong to both versions. Visual choices use candidate ID.
        fresh.news_block = current.news_block
        fresh.format = current.format
        fresh.job_id = job_id
        await db.flush()
        return fresh
    except changes.ChangeError as exc:
        raise ValueError(exc.message) from exc
    except IntegrityError as exc:
        raise ValueError("A newer script was saved before this revision.") from exc
