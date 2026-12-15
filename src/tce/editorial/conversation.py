"""Contextual editorial conversation.

The assistant may discuss anything. It may change nothing. The only path from
something it said to something stored is a change set a human accepted, which is
the contract `changes.py` already enforces and which the topic room has been
exercising by hand since day one.

Three modes, and the difference between them is the whole design:

    discuss   conversation only. No proposal is produced, whatever he says.
    propose   the reply may carry a change set. It is still inert.
    review    not a model call at all - the client showing an existing proposal.

Nothing is applied from exploratory speech. "I wonder if the point is really
about X" must never rewrite the point, because if it can, every sentence becomes
risky to say and he stops thinking out loud in front of it.

Latency is a design constraint, not an accident. Every model call is a row in
`llm_jobs` leased by the desktop worker at roughly one Opus job a minute, so a
turn cannot be awaited inside a request. The editor's message is stored
immediately, the assistant's is stored as `queued` with its job id, and the page
polls. That queued row is also what lets a refresh restore a pending turn instead
of losing it.

Privacy: the model receives the object's public-safe editorial representation and
bounded excerpts that already passed the safety pass. It does not receive
`payload_private`, `url_private`, or anything else that would be a credential if
it came back out in a proposal.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from tce.editorial import briefs
from tce.editorial import changes as change_service
from tce.editorial import inbox as inbox_service
from tce.editorial import lineup as lineup_service
from tce.llm import LLMRequest, LLMUnavailable
from tce.llm import provider as _llm
from tce.models.editorial import RecordingPacket, TopicCandidate
from tce.models.editorial_workspace import (
    BRIEF_FIELDS,
    EditorialMessage,
    EditorialThread,
)

JOB_TYPE = "editorial_conversation"
AGENT_NAME = "editorial_conversation"
PROMPT_VERSION = "editorial_conversation.v1"

# What the page says while the worker has not picked it up yet. Named, not a
# spinner: he is entitled to know it is queued behind his own desktop.
QUEUED_SENTENCE = (
    "Thinking about this. It usually takes a minute."
)

SYSTEM = """You are Ziv's editorial assistant inside TCE.

Ziv is a business coach who records short talking-head videos for coaches and
service-business owners. You help him think about a topic before he spends a
recording slot on it.

How you talk:
- Like a sharp editor who has read his week, not like a chatbot. No preamble, no
  "great question", no summarising back what he just said.
- Short. Two or three sentences unless he asked for more.
- Take a position. "I would cut the second half" beats "you could consider".
- Never use the word "delve", never use em dashes.

What you may and may not do:
- You can discuss, disagree, ask one clarifying question, or say the idea is weak.
- You NEVER change anything. If a change is wanted you propose it, and a human
  accepts or rejects it. In discuss mode you propose nothing at all, even if he
  seems to be asking for an edit; say what you would change and let him switch to
  Propose changes.
- Only propose changes to fields listed in the context you were given. Never
  invent a field.
- Never put a client's name, a customer's words, an email, a phone number, money
  figures, or a link into a proposal.

Return JSON only."""

# A client workspace (5-Oct): the same assistant, about him instead of Ziv. Owner
# workspaces have no persona and get SYSTEM exactly as it is.
PERSONA_PROMPT_VERSION = "editorial_conversation.v1.persona"

_OWNER_INTRO = (
    "You are Ziv's editorial assistant inside TCE.\n\n"
    "Ziv is a business coach who records short talking-head videos for coaches and\n"
    "service-business owners. You help him think about a topic before he spends a\n"
    "recording slot on it."
)


def system_for(persona: Any = None) -> str:
    """SYSTEM for an owner workspace; for a client workspace the same rules about him,
    with his own profile (who he is, how he sounds, his taboos)."""
    if persona is None:
        return SYSTEM
    from tce.editorial.persona import swap

    name = persona.name
    intro = (
        f"You are {name}'s editorial assistant inside TCE.\n\n"
        f"{name} records short walk-and-talk videos, phone in hand, one sentence at a time.\n"
        "You help him think about a topic before he spends a recording slot on it.\n\n"
        f"{persona.voice_block()}\n\n"
        "Whatever you suggest stays inside his taboos above. Never explain or hint at how "
        "an effect is done. Never tell him a story happened to him: only he knows what "
        "happened, so a story is a question you ask him, never a memory you write."
    )
    if persona.language == "he":
        intro += f"\nAnswer {name} in Hebrew, the way an Israeli talks to a friend."
    elif persona.language == "fr":
        intro += f"\nAnswer {name} in French, the way a French speaker talks to a friend."
    return swap(SYSTEM, ((_OWNER_INTRO, intro),))


def schema_for(persona: Any = None) -> dict[str, Any]:
    """SCHEMA, with his name where it names Ziv (a client workspace)."""
    if persona is None:
        return SCHEMA
    import copy

    schema = copy.deepcopy(SCHEMA)
    schema["properties"]["reply"]["description"] = (
        f"What you say to {persona.name}. Plain text, no markdown headings."
    )
    return schema


SCHEMA: dict[str, Any] = {
    "type": "object",
    "additionalProperties": False,
    "required": ["reply"],
    "properties": {
        "reply": {
            "type": "string",
            "description": "What you say to Ziv. Plain text, no markdown headings.",
        },
        "proposal": {
            "type": ["object", "null"],
            "additionalProperties": False,
            "required": ["summary", "operations"],
            "properties": {
                "summary": {
                    "type": "string",
                    "description": "One plain sentence for the review sheet header.",
                },
                "rationale": {"type": ["string", "null"]},
                "operations": {
                    "type": "array",
                    "minItems": 1,
                    "maxItems": 8,
                    "items": {
                        "type": "object",
                        "additionalProperties": False,
                        "required": ["field", "after"],
                        "properties": {
                            "field": {"type": "string"},
                            "after": {"type": "string"},
                            "rationale": {"type": ["string", "null"]},
                        },
                    },
                },
            },
        },
    },
}


class ConversationError(Exception):
    def __init__(self, code: str, message: str, *, status: int = 409) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status


# ---------------------------------------------------------------------------
# Threads
# ---------------------------------------------------------------------------


async def ensure_thread(
    db: AsyncSession,
    ws: uuid.UUID,
    *,
    context_type: str,
    context_id: uuid.UUID,
    label: str | None = None,
) -> EditorialThread:
    """One thread per object. The room's context_id is the workspace itself."""
    result = await db.execute(
        select(EditorialThread).where(
            EditorialThread.workspace_id == ws,
            EditorialThread.context_type == context_type,
            EditorialThread.context_id == context_id,
        )
    )
    found = result.scalar_one_or_none()
    if found is not None:
        if label and found.context_label != label:
            found.context_label = label
            await db.flush()
        return found

    row = EditorialThread(
        workspace_id=ws,
        context_type=context_type,
        context_id=context_id,
        context_label=label,
        status="open",
        last_mode="discuss",
        message_count=0,
    )
    db.add(row)
    try:
        await db.flush()
    except IntegrityError:
        await db.rollback()
        again = await db.execute(
            select(EditorialThread).where(
                EditorialThread.workspace_id == ws,
                EditorialThread.context_type == context_type,
                EditorialThread.context_id == context_id,
            )
        )
        existing = again.scalar_one_or_none()
        if existing is None:  # pragma: no cover
            raise
        return existing
    return row


async def get_thread(
    db: AsyncSession, ws: uuid.UUID, thread_id: uuid.UUID
) -> EditorialThread:
    result = await db.execute(
        select(EditorialThread).where(
            EditorialThread.workspace_id == ws, EditorialThread.id == thread_id
        )
    )
    row = result.scalar_one_or_none()
    if row is None:
        raise ConversationError("not_found", "that conversation is not here", status=404)
    return row


async def list_messages(
    db: AsyncSession, ws: uuid.UUID, thread_id: uuid.UUID, *, after: int = 0
) -> list[EditorialMessage]:
    result = await db.execute(
        select(EditorialMessage)
        .where(
            EditorialMessage.workspace_id == ws,
            EditorialMessage.thread_id == thread_id,
            EditorialMessage.seq > after,
        )
        .order_by(EditorialMessage.seq.asc())
    )
    return list(result.scalars().all())


async def _next_seq(db: AsyncSession, ws: uuid.UUID, thread_id: uuid.UUID) -> int:
    result = await db.execute(
        select(func.max(EditorialMessage.seq)).where(
            EditorialMessage.workspace_id == ws, EditorialMessage.thread_id == thread_id
        )
    )
    return int(result.scalar_one() or 0) + 1


# ---------------------------------------------------------------------------
# Context the model is allowed to see
# ---------------------------------------------------------------------------


_LENGTH_GUIDE = (
    "Short or super short is one move and payoff in 10-20 seconds. "
    "Medium or one minute is a worked example and check in 30-60 seconds. "
    "Regular is a complete story with context in 2-3 minutes. "
    "These are video lengths, independent of the source, trend or opening. "
    "Short or medium excludes regular. A suggestion is not a saved choice. "
    "The owner can filter or save a length on Topics and This week, or resize an existing "
    "script with Rewrite script for this length. Never claim a change from a discussion."
)


def _length_note(item):
    if not item.get("video_length"):
        return ""
    status = "suggested" if item.get("video_length_suggested") else (
        "chosen" if item.get("video_format") else "default"
    )
    return f", {item['video_length']} ({status})"


async def build_context(
    db: AsyncSession, ws: uuid.UUID, thread: EditorialThread
) -> tuple[str, str | None, uuid.UUID | None, int | None]:
    """Return (prompt block, target_type, target_id, base_version).

    The target is what a proposal from this thread would be written against. A
    room thread has none, which is why the room can talk about the week but can
    only ever hand him back a suggestion in prose.
    """
    from tce.editorial import news_rules

    if thread.context_type == "topic":
        content, target, key, version = await _topic_context(db, ws, thread.context_id)
    elif thread.context_type == "packet":
        content, target, key, version = await _packet_context(db, ws, thread.context_id)
    else:
        builder = _week_context if thread.context_type == "week" else _room_context
        content, target, key, version = await builder(db, ws), None, None, None
    if news_rules.owner_policy(ws):
        content += "\n\n" + _LENGTH_GUIDE
    return content, target, key, version


async def _topic_context(
    db: AsyncSession, ws: uuid.UUID, candidate_id: uuid.UUID
) -> tuple[str, str, uuid.UUID, int]:
    result = await db.execute(
        select(TopicCandidate).where(
            TopicCandidate.workspace_id == ws, TopicCandidate.id == candidate_id
        )
    )
    candidate = result.scalar_one_or_none()
    if candidate is None:
        raise ConversationError("not_found", "that topic is not here", status=404)
    brief = await briefs.ensure_brief(db, ws, candidate)

    lines = [
        "You are looking at ONE TOPIC he has not recorded yet.",
        f"Title: {candidate.title}",
        "",
        "Its brief, block by block. These are the only fields you may propose "
        "changes to, by their exact key:",
    ]
    from tce.editorial import news_rules

    if news_rules.owner_policy(ws):
        from tce.editorial.topic_video_details import length_details
        from tce.editorial.voice_agent import current_packet

        details = length_details(candidate, await current_packet(db, ws, candidate.id))
        lines.insert(2, "Video length " + _length_note(details).removeprefix(", "))
    stored = brief.brief or {}
    for field in BRIEF_FIELDS:
        value = (stored.get(field) or "").strip()
        lines.append(f"- {field}: {value if value else '(nothing written yet)'}")
    return "\n".join(lines), "candidate_brief", candidate.id, brief.version


async def _packet_context(
    db: AsyncSession, ws: uuid.UUID, packet_id: uuid.UUID
) -> tuple[str, str, uuid.UUID, int]:
    result = await db.execute(
        select(RecordingPacket).where(
            RecordingPacket.workspace_id == ws, RecordingPacket.id == packet_id
        )
    )
    packet = result.scalar_one_or_none()
    if packet is None:
        raise ConversationError("not_found", "that script is not here", status=404)

    lines = [
        "You are looking at ONE SCRIPT, the one he will read to camera.",
        "",
        "Talking points (field key `bullets`, one line each; to change line 3 use "
        "the key `bullets.2`, counting from zero):",
    ]
    from tce.editorial import news_rules, packets

    if news_rules.owner_policy(ws):
        candidate = await db.get(TopicCandidate, packet.candidate_id)
        if candidate and candidate.workspace_id == ws:
            timing = packets.format_script_check(candidate, packet)
            lines.insert(1, f"Estimated read time {timing['seconds']} seconds.")
            if kind := packets._script_length(candidate):
                lines.insert(2, packets._format_prompt(kind))
    for index, bullet in enumerate(packet.bullets or []):
        lines.append(f"  [{index}] {bullet}")
    lines.append("")
    lines.append(
        "The spoken script (field key `script_phrases`, same indexing rule, "
        "`script_phrases.0` is the first line):"
    )
    for index, phrase in enumerate(packet.script_phrases or []):
        lines.append(f"  [{index}] {phrase}")
    lines.append("")
    lines.append("You may also propose changes to `facebook_post` and `linkedin_post`.")
    lines.append(
        "He reads these out loud while walking, so short spoken sentences beat "
        "written ones."
    )
    return "\n".join(lines), "packet", packet.id, packet.version


async def _week_context(db: AsyncSession, ws: uuid.UUID) -> str:
    # Through `current_lineup` (28-Sep): on the Monday a week turns over, the
    # conversation must see the topics carried from last week, not an empty list.
    row = await lineup_service.current_lineup(db, ws)
    payload = await lineup_service.lineup_to_json(db, ws, row)
    if not payload["primary"] and not payload["reserve"]:
        return "He has not chosen anything for this week yet."
    # A filmed topic stays on the list, so it is marked (28-Sep review): unmarked,
    # the model read it as still to record and could tell him to record #1 again
    # while Today and the week showed it as Filmed.
    def done(item: dict[str, Any]) -> str:
        return " - filmed already" if item.get("filmed") else ""

    lines = ["This is his recording list for the week.", ""]
    if "format_targets" in payload:
        lines.append(f"Weekly targets: {payload['format_targets']}.")
    for item in payload["primary"]:
        length = _length_note(item)
        lines.append(f"{item['rank']}. {item['title']} ({item['lane_label']}{length}){done(item)}")
    if payload["reserve"]:
        lines.append("")
        lines.append("In reserve:")
        for item in payload["reserve"]:
            lines.append(f"- {item['title']} ({item['lane_label']}{_length_note(item)}){done(item)}")
    lines.append("")
    if any(item.get("filmed") for item in payload["primary"] + payload["reserve"]):
        lines.append(
            'Topics marked "filmed already" are done: he has filmed them, so never '
            "suggest recording one of those again."
        )
    lines.append(
        "You cannot reorder this yourself. If the order is wrong, say which one "
        "you would record first and why."
    )
    return "\n".join(lines)


async def _room_context(db: AsyncSession, ws: uuid.UUID) -> str:
    """The editorial room: the week plus what is still waiting, in outline."""
    week = await _week_context(db, ws)
    # The Topics page's Best matches, the list Today counts (28-Sep). Read by
    # status "proposed" it named topics already chosen for this week, and a topic
    # he had a take of once it came back from Put away, as still waiting.
    waiting = await inbox_service.list_topics(db, ws, filter_key="best", limit=15)
    titles = [t["title"] + _length_note(t) for t in waiting["topics"]]
    lines = [week, "", "Ideas still waiting for a decision:"]
    lines += [f"- {t}" for t in titles] or ["- (none)"]
    lines.append("")
    lines.append(
        "This is a planning conversation across topics. You cannot change "
        "anything from here; give him your view."
    )
    # 15-Dec: it told a client to "add a new idea in TCE yourself" and never said where.
    lines.append(
        "You cannot add a new idea for him either. When he wants one added, tell him "
        'to open Topics, tap "Add my own idea" at the top, and give him the one line to '
        "put in it. Never send him to any other button or screen to add an idea."
    )
    return "\n".join(lines)


def build_prompt(
    context_block: str,
    history: list[EditorialMessage],
    instruction: str,
    mode: str,
    *,
    speaker: str = "Ziv",
) -> str:
    """`speaker` is who he is in the transcript: Ziv, or a client workspace's name."""
    lines = [context_block, ""]
    recent = [m for m in history if m.status == "complete"][-10:]
    if recent:
        lines.append("The conversation so far:")
        for message in recent:
            who = speaker if message.role == "editor" else "You"
            lines.append(f"{who}: {message.text.strip()}")
        lines.append("")
    if mode == "propose":
        lines.append(
            "MODE: Propose changes. If a concrete edit follows from what he said, "
            "return it in `proposal` using the exact field keys above. If nothing "
            "concrete follows, return `proposal: null` and say why."
        )
    else:
        lines.append(
            "MODE: Discuss. Return `proposal: null` no matter what he asks. If he "
            "wants an edit made, tell him to switch to Propose changes."
        )
    lines.append("")
    lines.append(f"{speaker} says: {instruction.strip()}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Turns
# ---------------------------------------------------------------------------


async def post_message(
    db: AsyncSession,
    ws: uuid.UUID,
    thread: EditorialThread,
    *,
    text: str,
    mode: str,
) -> tuple[EditorialMessage, EditorialMessage]:
    """Store his message and a queued placeholder for the reply.

    Both rows exist before any model call is made, so a crash between here and
    the worker leaves a visible "still thinking" rather than a lost turn.
    """
    if not text.strip():
        raise ConversationError("empty", "say something first", status=400)
    if mode not in ("discuss", "propose"):
        raise ConversationError("bad_mode", f"unknown mode {mode}", status=400)

    seq = await _next_seq(db, ws, thread.id)
    editor = EditorialMessage(
        workspace_id=ws,
        thread_id=thread.id,
        seq=seq,
        role="editor",
        mode=mode,
        text=text.strip(),
        status="complete",
    )
    assistant = EditorialMessage(
        workspace_id=ws,
        thread_id=thread.id,
        seq=seq + 1,
        role="assistant",
        mode=mode,
        text="",
        status="queued",
        status_detail=QUEUED_SENTENCE,
    )
    db.add(editor)
    db.add(assistant)
    thread.last_mode = mode
    thread.message_count = seq + 1
    thread.last_message_at = datetime.now(UTC).replace(tzinfo=None)
    await db.flush()
    return editor, assistant



def _no_client_persona(ws: uuid.UUID, persona: Any) -> str | None:
    """Why a configured client's chat cannot run now, or None (5-Oct integrated review).

    A workspace with idea lanes or its own language is a client: with no persona of its
    own, system_for(None) is Ziv's assistant ("Ziv is a business coach"), so it never
    runs. Owner workspaces and unconfigured ones return None and behave as before.
    A placeholder persona (no profile yet, 14-Dec T-29120) does not lift this: a client
    with lanes or its own language still waits for its own profile."""
    if persona is not None and not getattr(persona, "placeholder", False):
        return None
    from tce.db.workspace_filter import owner_workspace_ids, workspace_language
    from tce.editorial.lane_profile import profile_for

    if ws in owner_workspace_ids():
        return None
    if profile_for(ws) is None and workspace_language(ws) == "en":
        return None
    if workspace_language(ws) == "he":
        return "הפרופיל שלך עוד לא נקרא. נסו שוב בעוד רגע."
    return "This workspace's own profile could not be read; try again in a moment"


async def run_turn(
    sessionmaker: Any, ws: uuid.UUID, thread_id: uuid.UUID, message_id: uuid.UUID
) -> None:
    """Fill in a queued assistant message. Runs as a background task.

    Every failure lands in the message row rather than a log: an assistant turn
    that silently never arrives is indistinguishable from one still thinking.
    """
    from tce.editorial.common import open_session

    async with open_session(sessionmaker) as db:
        thread = await get_thread(db, ws, thread_id)
        result = await db.execute(
            select(EditorialMessage).where(
                EditorialMessage.workspace_id == ws, EditorialMessage.id == message_id
            )
        )
        assistant = result.scalar_one_or_none()
        if assistant is None or assistant.status != "queued":
            return
        history = await list_messages(db, ws, thread_id)
        instruction = next(
            (m.text for m in reversed(history) if m.role == "editor"), ""
        )
        try:
            context_block, target_type, target_id, base_version = await build_context(
                db, ws, thread
            )
        except ConversationError as error:
            assistant.status = "failed"
            assistant.status_detail = error.message
            await db.commit()
            return
        # 5-Oct: a client workspace talks to its own assistant, about him, in his
        # language (localize_request adds the Hebrew line); owners get None.
        from tce.editorial.persona import load_persona

        try:
            persona = await load_persona(db, ws)
        except Exception:  # noqa: BLE001 - decided below: a client never gets Ziv's text
            persona = None
        refused = _no_client_persona(ws, persona)
        if refused:
            # Integrated review 5-Oct: as production._persona, a configured client
            # (idea lanes or its own language) whose own profile cannot be read never
            # talks to "Ziv's editorial assistant"; the turn fails on the card.
            assistant.status = "failed"
            assistant.status_detail = refused
            await db.commit()
            return
        prompt = build_prompt(
            context_block,
            history,
            instruction,
            assistant.mode,
            **({"speaker": persona.name} if persona is not None else {}),
        )
        await db.commit()

    version = PROMPT_VERSION if persona is None else PERSONA_PROMPT_VERSION
    request = LLMRequest(
        job_type=JOB_TYPE,
        agent_name=AGENT_NAME,
        messages=[{"role": "user", "content": prompt}],
        system=system_for(persona),
        output_schema=schema_for(persona),
        max_tokens=1200,
        prompt_version=version,
        workspace_id=ws,
        run_id=thread_id,
        idempotency_key=f"conversation:{ws}:{message_id}",
    )
    try:
        llm = await _llm.complete(request, sessionmaker=sessionmaker)
    except LLMUnavailable as exc:
        async with open_session(sessionmaker) as db:
            result = await db.execute(
                select(EditorialMessage).where(
                    EditorialMessage.workspace_id == ws, EditorialMessage.id == message_id
                )
            )
            row = result.scalar_one_or_none()
            if row is not None:
                # waiting_capacity is not a failure: the worker will get to it.
                row.status = "queued" if exc.status == "waiting_capacity" else "failed"
                row.status_detail = _unavailable_sentence(exc)
                row.job_id = exc.job_id
            await db.commit()
        return
    except Exception as error:  # pragma: no cover - defensive
        async with open_session(sessionmaker) as db:
            result = await db.execute(
                select(EditorialMessage).where(
                    EditorialMessage.workspace_id == ws, EditorialMessage.id == message_id
                )
            )
            row = result.scalar_one_or_none()
            if row is not None:
                row.status = "failed"
                row.status_detail = f"Could not finish that turn: {error}"
            await db.commit()
        return

    payload = llm.structured if isinstance(llm.structured, dict) else {}
    reply = str(payload.get("reply") or llm.text or "").strip()
    proposal = payload.get("proposal")

    async with open_session(sessionmaker) as db:
        result = await db.execute(
            select(EditorialMessage).where(
                EditorialMessage.workspace_id == ws, EditorialMessage.id == message_id
            )
        )
        row = result.scalar_one_or_none()
        if row is None:  # pragma: no cover
            return
        row.text = reply or "I do not have anything useful to add there."
        row.status = "complete"
        row.status_detail = None
        row.job_id = llm.job_id
        row.model_receipt = {"model": llm.model, "prompt_version": version}

        # Discuss mode never produces a proposal, whatever the model returned.
        if row.mode == "propose" and isinstance(proposal, dict) and target_type:
            change_set = await _proposal_to_change_set(
                db,
                ws,
                thread_id=thread_id,
                target_type=target_type,
                target_id=target_id,
                base_version=base_version,
                proposal=proposal,
                message_id=message_id,
            )
            if change_set is not None:
                row.change_set_id = change_set.id
        await db.commit()


def _unavailable_sentence(exc: LLMUnavailable) -> str:
    if exc.status == "waiting_capacity":
        return "Waiting for capacity on your subscription. It will finish on its own."
    if exc.status == "no_worker":
        return "This cannot start right now. It starts by itself; nothing to do."
    return "This could not start right now. Try again in a few minutes."


async def _proposal_to_change_set(
    db: AsyncSession,
    ws: uuid.UUID,
    *,
    thread_id: uuid.UUID,
    target_type: str,
    target_id: uuid.UUID | None,
    base_version: int | None,
    proposal: dict[str, Any],
    message_id: uuid.UUID,
) -> Any:
    """Turn the model's suggestion into a proposal the normal review path owns.

    It goes through `changes.propose`, so an invented field, an unchanged value
    or an unsafe line is caught by the same validation a hand-typed edit gets.
    The model does not get a private door.
    """
    raw_ops = proposal.get("operations")
    if not isinstance(raw_ops, list) or not raw_ops or target_id is None:
        return None
    operations = [
        change_service.OperationInput(
            op="set_field",
            field=str(op.get("field") or ""),
            after=op.get("after"),
            rationale=(op.get("rationale") or None),
        )
        for op in raw_ops
        if isinstance(op, dict)
    ]
    if not operations:
        return None
    try:
        return await change_service.propose(
            db,
            ws,
            target_type=target_type,
            target_id=target_id,
            base_version=base_version,
            operations=operations,
            summary=str(proposal.get("summary") or "A change from our conversation"),
            rationale=proposal.get("rationale") or None,
            origin="conversation",
            thread_id=thread_id,
            idempotency_key=f"conversation-proposal:{message_id}",
        )
    except change_service.ChangeError:
        # A refused proposal is not a failed turn. He still gets the reply.
        return None


# ---------------------------------------------------------------------------
# Rendering
# ---------------------------------------------------------------------------


def message_to_json(row: EditorialMessage) -> dict[str, Any]:
    return {
        "seq": row.seq,
        "role": row.role,
        "mode": row.mode,
        "text": row.text,
        "status": row.status,
        "status_detail": row.status_detail,
        "change_set_id": str(row.change_set_id) if row.change_set_id else None,
        "created_at": row.created_at.isoformat() if row.created_at else None,
    }


def thread_to_json(thread: EditorialThread, messages: list[EditorialMessage]) -> dict[str, Any]:
    return {
        "thread_id": str(thread.id),
        "context_type": thread.context_type,
        "context_id": str(thread.context_id),
        "context_label": thread.context_label,
        "last_mode": thread.last_mode,
        "messages": [message_to_json(m) for m in messages],
        "pending": any(m.status == "queued" for m in messages),
    }
