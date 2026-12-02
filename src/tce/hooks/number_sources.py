"""Evidence text attached to this video. Dates, locators and unrelated source material cannot supply a hook figure."""

import uuid
from typing import Any

from sqlalchemy import select

from tce.editorial.common import open_session
from tce.models.editorial import EvidenceMoment, RecordingPacket, TopicCandidate


async def source_lines(sm: Any, ws: uuid.UUID, packet: RecordingPacket) -> list[str]:
    citations = list(getattr(packet, "citations_private", None) or [])
    excerpts = []
    active_ids = set()
    if getattr(packet, "candidate_id", None):
        async with open_session(sm) as db:
            candidate = (await db.execute(select(TopicCandidate).where(
                TopicCandidate.id == packet.candidate_id, TopicCandidate.workspace_id == ws,
            ))).scalar_one_or_none()
            if candidate:
                citations.extend(candidate.citations_private or [])
                ids = []
                for raw in candidate.moment_ids or []:
                    try:
                        ids.append(uuid.UUID(str(raw)))
                    except ValueError:
                        continue
                if ids:
                    rows = (await db.execute(select(EvidenceMoment.id, EvidenceMoment.excerpt_private).where(
                        EvidenceMoment.id.in_(ids), EvidenceMoment.workspace_id == ws,
                        EvidenceMoment.status == "active",
                    ))).all()
                    by_id = dict(rows)
                    active_ids.update(str(moment_id) for moment_id in by_id)
                    excerpts.extend(by_id[i] for i in ids if i in by_id)
    for citation in citations:
        if isinstance(citation, dict):
            if citation.get("moment_id") and str(citation["moment_id"]) not in active_ids:
                continue
            excerpt = citation.get("excerpt_private")
            if not excerpt and citation.get("origin") == "creator reference":
                excerpt = citation.get("observation")
            if isinstance(excerpt, str):
                excerpts.append(excerpt)
    return list(dict.fromkeys(line.strip() for excerpt in excerpts for line in excerpt.splitlines() if line.strip()))
