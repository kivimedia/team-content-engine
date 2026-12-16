"""Private Instagram experiment. No network access or publication from these routes."""

from __future__ import annotations

import hashlib
import json
import os
import re
import threading
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select

from tce.api.private_access import require_private_access, require_private_workspace
from tce.api.routers.editorial import get_editorial_sessionmaker
from tce.editorial.common import open_session
from tce.hooks import growth_experiment, growth_planner, hook_readbacks, library, opening_readback
from tce.hooks.growth_creative import creative_kit
from tce.models.editorial import RecordingPacket, RecordingUpload, TopicCandidate, VideoPublication

router = APIRouter(prefix="/growth", dependencies=[Depends(require_private_access)])
_LOCK = threading.RLock()
_ZONE = ZoneInfo("Asia/Jerusalem")


async def owner(response: Response, ws: uuid.UUID = Depends(require_private_workspace)):
    if not opening_readback.is_owner(ws):
        raise HTTPException(403, "Only available in the owner's workspace")
    response.headers["Cache-Control"] = "private, no-store"
    response.headers["Vary"] = "Authorization, X-TCE-Editor-Key, X-Workspace-Id"
    return ws


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: int = Field(ge=0)


class Assign(Change):
    slot_id: str = Field(pattern=r"^w[1-4]-[1-5]$")
    candidate_id: str = Field(pattern=r"^[a-f0-9-]{36}$")
    topic: Literal["pricing", "follow-up", "automation", "delivery", "news", "other"]
    audience: Literal["coaches", "events", "both"]
    format: Literal["walk", "demo", "talking-head"]
    length_bucket: Literal["short", "medium", "regular"]


class Confirm(Change):
    slot_id: str = Field(pattern=r"^w[1-4]-[1-5]$")
    upload_id: str = Field(pattern=r"^[a-f0-9-]{36}$")
    edit_id: str = Field(min_length=1, max_length=80)
    media_id: str = Field(pattern=r"^\d{4,40}$")
    arm: Literal["story", "curiosity", "other"]
    organic: bool
    recording_minutes: int | None = Field(None, ge=0, le=1440)
    retakes: int | None = Field(None, ge=0, le=500)


class Review(Change):
    relevant_conversations: int | None = Field(None, ge=0, le=100000)
    sustainable: bool | None = None
    flags: list[Literal["major_event", "paid", "profile_change", "outside_post"]] = Field(
        max_length=4
    )
    paused: bool


class Activity(Change):
    date: str = Field(pattern=r"^\d{4}-\d{2}-\d{2}$")
    minutes: int = Field(ge=0, le=1440)
    comments: int = Field(ge=0, le=1000)


class Footage(Change):
    upload_id: str = Field(pattern=r"^[a-f0-9-]{36}$")
    framing: Literal["wide", "detail", "demo"]
    start_s: float = Field(ge=0, allow_inf_nan=False)
    end_s: float = Field(gt=0, allow_inf_nan=False)
    approved: bool


def _path(ws):
    return library.store_path(ws).with_name("instagram-growth.json")


def _read(ws):
    try:
        state = json.loads(_path(ws).read_text(encoding="utf-8"))
        if not isinstance(state, dict) or not isinstance(state.get("revision"), int):
            raise ValueError()
        return state
    except FileNotFoundError:
        return {
            "revision": 0,
            "assignments": {},
            "confirmed": {},
            "review": {},
            "activity": {},
            "footage": {},
        }
    except (OSError, ValueError):
        raise HTTPException(503, "Campaign history unavailable. Nothing was overwritten.") from None


def _commit(ws, revision, mutate):
    # Serialize editors across tabs and processes. Never overwrite a newer choice.
    path = _path(ws)
    path.parent.mkdir(parents=True, exist_ok=True)
    with _LOCK, path.with_suffix(".lock").open("a") as lock:
        if os.name == "posix":
            import fcntl

            fcntl.flock(lock, fcntl.LOCK_EX)
        state = _read(ws)
        if state["revision"] != revision:
            raise HTTPException(409, "Newer changes exist. Refresh before saving.")
        mutate(state)
        state["revision"] += 1
        tmp = path.with_suffix(f".{uuid.uuid4().hex}.tmp")
        try:
            with tmp.open("x", encoding="utf-8") as out:
                os.chmod(tmp, 0o600)
                json.dump(state, out, allow_nan=False)
            os.replace(tmp, path)
        finally:
            tmp.unlink(missing_ok=True)
        return {"revision": state["revision"]}


def _summary():
    base = hook_readbacks._VIEW_ROOT / "instagram-owner"
    try:
        data = json.loads((base / "summary.json").read_text(encoding="utf-8"))
        identity = json.loads((base / "owner.json").read_text(encoding="utf-8"))
        if (
            identity.get("account_id") != data.get("account_id")
            or identity.get("username") != data.get("username")
            or data.get("version") != 1
            or data.get("timezone") != "Asia/Jerusalem"
            or data.get("username") != "therealzivraviv"
            or not data.get("account_id")
            or not data.get("day_zero")
            or not isinstance(data.get("posts"), list)
            or not isinstance(data.get("daily"), list)
        ):
            return None
        datetime.strptime(data["day_zero"], "%Y-%m-%d")
        return data
    except (AttributeError, ValueError, KeyError, TypeError, OSError):
        return None


def _exact(publication, posts):
    link = urlsplit(publication.url or "")
    code = (
        re.fullmatch(r"/(?:reel|p)/([\w-]+)/?", link.path)
        if link.hostname in {"instagram.com", "www.instagram.com"}
        else None
    )
    candidates = [
        p
        for p in posts
        if (publication.external_id and p["media_id"] == publication.external_id)
        or (code and p.get("shortcode") == code[1])
    ]
    if (
        len(candidates) != 1
        or (code and candidates[0].get("shortcode") != code[1])
        or (
            str(publication.external_id or "").isdigit()
            and str(publication.external_id) != candidates[0]["media_id"]
        )
    ):
        return None
    return candidates[0]


class Binding(Change):
    upload_id: str = Field(pattern=r"^[a-f0-9-]{36}$")
    edit_id: str = Field(min_length=1, max_length=80)
    shortcode: str = Field(pattern=r"^[A-Za-z0-9_-]{5,60}$")


def _same_render(row):
    """Never transfer proof from a submitted edit to a replacement cut."""
    revisions = getattr(row, "revisions", None) or {}
    if not isinstance(revisions, dict):
        return False
    receipt = str(getattr(row, "pub_id", ""))
    found = [
        (ref, rev["submitted_posts"][receipt])
        for ref, rev in revisions.items()
        if isinstance(rev, dict) and receipt in (rev.get("submitted_posts") or {})
    ]
    # Legacy receipts with no pin still need the owner's explicit cut check.
    return not found or found == [
        (row.render_ref, {"platform": "instagram", "external_id": str(row.external_id)})
    ]


def _linked(row, posts, links):
    if not _same_render(row):
        return None
    native = _exact(row, posts)
    if native:
        return native
    # An owner-supplied permalink can fill a gap in a queue receipt, never
    # override a conflicting native URL, numeric media ID, or later render.
    ref = links.get(str(row.id))
    if (
        not ref
        or not row.render_ref
        or row.render_ref != ref["edit_id"]
        or str(row.external_id or "").isdigit()
        or re.search(r"instagram\.com/(?:reel|p)/", row.url or "", re.I)
    ):
        return None
    hits = [
        p
        for p in posts
        if p.get("shortcode") == ref["shortcode"] and p.get("media_id") == ref["media_id"]
    ]
    return hits[0] if len(hits) == 1 else None


@router.post("/link")
async def bind(
    body: Binding, ws: uuid.UUID = Depends(owner), sm: Any = Depends(get_editorial_sessionmaker)
):
    data, state = _summary(), _read(ws)
    _check(state, data)
    hits = [
        p
        for p in data["posts"]
        if p.get("shortcode") == body.shortcode
        and p.get("media_product_type") == "REELS"
        and p.get("media_type") == "VIDEO"
    ]
    if len(hits) != 1:
        raise HTTPException(422, "No single verified Reel on this account matches that link.")
    hit = hits[0]
    p, u = VideoPublication, RecordingUpload
    async with open_session(sm) as db:
        rows = (
            await db.execute(
                select(
                    p.external_id,
                    p.url,
                    p.candidate_id,
                    u.id,
                    u.render_ref,
                    p.id.label("pub_id"),
                    u.edit_plan["studio_revisions"].label("revisions"),
                )
                .join(u, u.id == p.upload_id)
                .where(
                    u.workspace_id == ws,
                    p.workspace_id == ws,
                    p.platform == "instagram",
                    p.status == "posted",
                    p.posted_at.is_not(None),
                    u.candidate_id == p.candidate_id,
                )
            )
        ).all()
    proposed = {"shortcode": body.shortcode, "media_id": hit["media_id"], "edit_id": body.edit_id}
    pubs = [r for r in rows if str(r.id) == body.upload_id]
    if (
        len(pubs) != 1
        or pubs[0].render_ref != body.edit_id
        or _linked(pubs[0], data["posts"], {body.upload_id: proposed}) != hit
    ):
        raise HTTPException(409, "Check the original post and the exact cut in Library.")
    cid = str(pubs[0].candidate_id)
    assignment = next((a for a in state["assignments"].values() if a["candidate_id"] == cid), None)
    if not assignment or datetime.fromisoformat(
        hit["published_at"].replace("Z", "+00:00")
    ) <= datetime.fromisoformat(assignment["assigned_at"]):
        raise HTTPException(
            409, "Only posts made after their assignment can enter this comparison."
        )

    def update(state):
        _check(state, data)
        links = state.setdefault("links", {})
        if any(
            str(r.id) != body.upload_id and _linked(r, data["posts"], links) == hit for r in rows
        ):
            raise HTTPException(409, "This Reel already belongs to another publication.")
        links[body.upload_id] = proposed

    return _commit(ws, body.revision, update)


def _identity(data):
    return hashlib.sha256(str(data["account_id"]).encode()).hexdigest()


def _check(state, data):
    if not data:
        raise HTTPException(503, "Waiting for the verified owner snapshot.")
    if state.get("campaign") not in (None, [_identity(data), data["day_zero"]]):
        raise HTTPException(
            409, "Campaign identity or dates changed. Verify the account before resuming."
        )
    state["campaign"] = [_identity(data), data["day_zero"]]


def _ident(value):
    try:
        return uuid.UUID(value)
    except ValueError:
        raise HTTPException(422, "Invalid recording reference") from None


async def _topics(sm, ws, pinned):
    async with open_session(sm) as db:
        rows = await growth_planner.inventory(db, ws)
        pins = {str(cid) for cid in pinned}
        return [r for i, r in enumerate(rows) if i < 140 or r["candidate_id"] in pins]


async def _matches(sm, ws, state, data):
    """Only a posted Instagram publication tied to the same owner, upload and original."""
    assignments = {a["candidate_id"]: (slot, a) for slot, a in state["assignments"].items()}
    if not assignments:
        return []
    p, u = VideoPublication, RecordingUpload
    async with open_session(sm) as db:
        items = (
            await db.execute(
                select(
                    p.external_id,
                    p.url,
                    p.candidate_id,
                    p.posted_at,
                    p.id.label("pub_id"),
                    u.edit_plan["studio_revisions"].label("revisions"),
                    u.id,
                    u.render_ref,
                    u.edit_plan["kept_text"].label("kept"),
                )
                .join(u, u.id == p.upload_id)
                .where(
                    u.workspace_id == ws,
                    p.workspace_id == ws,
                    p.candidate_id == u.candidate_id,
                    p.candidate_id.in_([_ident(cid) for cid in assignments]),
                    p.platform == "instagram",
                    p.status == "posted",
                    p.posted_at.is_not(None),
                )
            )
        ).all()
    matches = []
    for row in items:
        post = _linked(row, data["posts"], state.get("links", {}))
        if not post or not row.render_ref:
            continue
        slot, assignment = assignments[str(row.candidate_id)]
        item = {
            k: post.get(k)
            for k in (
                "media_id",
                "published_at",
                "media_product_type",
                "media_type",
                "observations",
            )
        }
        item.update(
            assignment,
            original_id=str(row.candidate_id),
            upload_id=str(row.id),
            edit_id=row.render_ref,
            first_words=" ".join(str(row.kept or "").split()[:18]),
            slot_id=slot,
            exact_match=False,
        )
        matches.append(item)
    # A later re-render, duplicate or ambiguous platform binding requires rechecking.
    for m in matches:
        saved = state["confirmed"].get(m["slot_id"])
        if (
            saved
            and all(m[k] == saved[k] for k in ("upload_id", "edit_id", "media_id"))
            and sum(other["media_id"] == m["media_id"] for other in matches) == 1
        ):
            m.update(saved, exact_match=True)
    return matches


@router.get("")
async def overview(ws: uuid.UUID = Depends(owner), sm: Any = Depends(get_editorial_sessionmaker)):
    state, data = _read(ws), _summary()
    pinned = [_ident(a["candidate_id"]) for a in state["assignments"].values()]
    topics = await _topics(sm, ws, pinned)
    result = {"state": state, "topics": topics, "report": None, "matches": [], "readiness": {}}
    if not data:
        return result
    _check(state, data)
    matches = await _matches(sm, ws, state, data)
    now = datetime.now(timezone.utc).isoformat()
    review_values = dict(state["review"])
    changed = sorted(set(state["confirmed"]) - {m["slot_id"] for m in matches if m["exact_match"]})
    if changed:
        review_values["paused"] = True
    confirmed_ids = {m["media_id"] for m in matches if m["exact_match"]}
    other = []
    for post in data["posts"]:
        if not post.get("published_at") or post.get("media_id") in confirmed_ids:
            continue
        try:
            when = datetime.fromisoformat(post["published_at"].replace("Z", "+00:00")).astimezone(
                _ZONE
            )
        except (ValueError, TypeError, AttributeError):
            continue
        start = datetime.fromisoformat(data["day_zero"]).replace(hour=9, tzinfo=_ZONE)
        if start <= when <= min(datetime.fromisoformat(now), start + timedelta(days=42)):
            other.append(
                {
                    "date": when.date().isoformat(),
                    "kind": post.get("media_product_type"),
                    "code": post.get("shortcode"),
                }
            )
    result["other_posts"] = other
    if other:
        review_values["flags"] = list(set(review_values.get("flags", [])) | {"outside_post"})
    report = growth_experiment.evaluate_experiment(
        data["day_zero"],
        [m for m in matches if m["exact_match"]],
        data["daily"],
        as_of=now,
        **review_values,
    )
    if changed:
        report["reasons"].insert(
            0, "Recheck a changed or missing cut in " + ", ".join(changed) + "."
        )
    result.update(
        report=report,
        readiness=growth_planner.readiness(
            report.get("schedule", {}).get("slots", []),
            {**state, "review": review_values},
            topics,
            datetime.fromisoformat(now),
        ),
        matches=matches,
        updated_at=data.get("updated_at"),
        readings=data["daily"],
        username=data["username"],
    )
    return result


@router.post("/plan")
async def plan(
    body: Change, ws: uuid.UUID = Depends(owner), sm: Any = Depends(get_editorial_sessionmaker)
):
    data, state = _summary(), _read(ws)
    _check(state, data)
    if state["revision"] != body.revision:
        raise HTTPException(409, "Newer changes exist. Refresh before planning.")
    if state["review"].get("paused"):
        raise HTTPException(409, "Resume the campaign before adding lessons.")
    slots = growth_experiment.build_schedule(data["day_zero"])["slots"]
    async with open_session(sm) as db:
        topics = await growth_planner.inventory(db, ws)
        now = datetime.now(timezone.utc)
        additions, unfilled = growth_planner.propose(slots, state, topics, now)
        for key, row in additions.items():
            Assign(
                revision=body.revision,
                slot_id=key,
                **{k: v for k, v in row.items() if k != "assigned_at"},
            )
        result = {
            "added": list(additions),
            "unchanged": len(state["assignments"]),
            "unfilled": unfilled,
        }

        def update(current):
            _check(current, data)
            _check(current, _summary())
            if current["review"].get("paused") or any(
                k in current["assignments"] or k in current["confirmed"] for k in additions
            ):
                raise HTTPException(409, "The campaign changed. Refresh before planning.")
            current["assignments"].update(additions)

        if not additions:
            return {**result, "revision": body.revision}
        return {**result, **_commit(ws, body.revision, update)}


@router.post("/assign")
async def assign(
    body: Assign, ws: uuid.UUID = Depends(owner), sm: Any = Depends(get_editorial_sessionmaker)
):
    data = _summary()
    _check({}, data)
    slots = growth_experiment.build_schedule(data["day_zero"])["slots"]
    slot = next((s for s in slots if s["slot_id"] == body.slot_id), None)
    if not slot:
        raise HTTPException(422, "Unknown slot")
    cid = _ident(body.candidate_id)
    topic = next((t for t in await _topics(sm, ws, [cid]) if t["candidate_id"] == str(cid)), None)
    if not topic:
        raise HTTPException(404, "Topic unavailable")
    if topic.get("used"):
        raise HTTPException(409, "This lesson is already posted or queued for Instagram.")
    if bool(topic.get("news")) != (body.topic == "news"):
        raise HTTPException(422, "For AI news, choose a news lesson with a linked source.")

    def update(state):
        _check(state, data)
        if (
            body.slot_id in state["confirmed"]
            or slot["date"] < datetime.now(_ZONE).date().isoformat()
        ):
            raise HTTPException(409, "The assignment is already locked.")
        if any(
            a["candidate_id"] == str(cid) and k != body.slot_id
            for k, a in state["assignments"].items()
        ):
            raise HTTPException(409, "Already used in another slot. Choose a different lesson.")
        row = body.model_dump(exclude={"revision", "slot_id"})
        row.update(candidate_id=str(cid), assigned_at=datetime.now(timezone.utc).isoformat())
        state["assignments"][body.slot_id] = row

    return _commit(ws, body.revision, update)


@router.post("/confirm")
async def confirm(
    body: Confirm, ws: uuid.UUID = Depends(owner), sm: Any = Depends(get_editorial_sessionmaker)
):
    data, state = _summary(), _read(ws)
    _check(state, data)
    matches = await _matches(sm, ws, state, data)
    actual = [m for m in matches if m["media_id"] == body.media_id]
    if len(actual) != 1 or any(
        actual[0][key] != getattr(body, key) for key in ("slot_id", "upload_id", "edit_id")
    ):
        raise HTTPException(409, "No unique Instagram publication for this edit.")
    when = datetime.fromisoformat(actual[0]["published_at"].replace("Z", "+00:00"))
    if when <= datetime.fromisoformat(actual[0]["assigned_at"]):
        raise HTTPException(409, "This post predates the assignment.")

    def update(state):
        _check(state, data)
        row = body.model_dump(exclude={"revision"})
        row["confirmed_at"] = datetime.now(timezone.utc).isoformat()
        state["confirmed"][body.slot_id] = row

    return _commit(ws, body.revision, update)


@router.post("/review")
async def review(body: Review, ws: uuid.UUID = Depends(owner)):
    def update(state):
        _check(state, _summary())
        state["review"] = body.model_dump(exclude={"revision"})

    return _commit(ws, body.revision, update)


@router.post("/activity")
async def activity(body: Activity, ws: uuid.UUID = Depends(owner)):
    def update(state):
        data = _summary()
        _check(state, data)
        try:
            when = datetime.strptime(body.date, "%Y-%m-%d").date()
        except ValueError:
            raise HTTPException(422, "Invalid activity date") from None
        if body.date < data["day_zero"] or when > datetime.now(_ZONE).date():
            raise HTTPException(422, "Use a campaign date through today.")
        state["activity"][body.date] = {"minutes": body.minutes, "comments": body.comments}

    return _commit(ws, body.revision, update)


async def _record(sm, ws, uid):
    async with open_session(sm) as db:
        u = RecordingUpload
        upload = (
            await db.execute(
                select(
                    u.id,
                    u.candidate_id,
                    u.packet_id,
                    u.duration_s,
                    u.render_ref,
                    u.edit_plan["kept_text"].label("kept"),
                ).where(u.id == uid, u.workspace_id == ws, u.archived_at.is_(None))
            )
        ).first()
    if upload is None:
        raise HTTPException(404, "Recording unavailable")
    return upload


@router.get("/kit/{candidate_id}")
async def kit(
    candidate_id: uuid.UUID,
    upload_id: uuid.UUID | None = None,
    ws: uuid.UUID = Depends(owner),
    sm: Any = Depends(get_editorial_sessionmaker),
):
    async with open_session(sm) as db:
        t, p, u = TopicCandidate, RecordingPacket, RecordingUpload
        title = (
            await db.execute(select(t.title).where(t.workspace_id == ws, t.id == candidate_id))
        ).scalar()
        if not title:
            raise HTTPException(404, "Topic unavailable")
        packet = (
            (
                await db.execute(
                    select(p)
                    .where(p.candidate_id == candidate_id, p.workspace_id == ws)
                    .order_by(p.version.desc())
                    .limit(1)
                )
            )
            .scalars()
            .first()
        )
        uploads = (
            await db.execute(
                select(u.id, u.duration_s, u.render_ref)
                .where(
                    u.workspace_id == ws, u.candidate_id == candidate_id, u.archived_at.is_(None)
                )
                .order_by(u.created_at.desc())
            )
        ).all()
    upload = await _record(sm, ws, upload_id) if upload_id else None
    if upload and upload.candidate_id != candidate_id:
        raise HTTPException(404, "Recording unavailable")
    state, data = _read(ws), _summary()
    cid = str(candidate_id)
    slot = next((k for k, a in state["assignments"].items() if a["candidate_id"] == cid), None)
    arm = None
    if slot and data:
        _check(state, data)
        arm = next(
            (
                s["arm"]
                for s in growth_experiment.build_schedule(data["day_zero"])["slots"]
                if s["slot_id"] == slot
            ),
            None,
        )
    if upload and upload.packet_id:
        async with open_session(sm) as db:
            packet = (
                (
                    await db.execute(
                        select(p).where(
                            p.id == upload.packet_id,
                            p.candidate_id == candidate_id,
                            p.workspace_id == ws,
                        )
                    )
                )
                .scalars()
                .first()
            )
    valid = {str(x.id) for x in uploads}
    clips = [f for f in state["footage"].values() if f["source_id"] in valid and f["approved"]]
    preview = creative_kit(
        title=title,
        original_id=cid,
        owner=True,
        footage=clips,
        assigned_style="scene" if arm == "story" else arm,
        packet=packet
        if packet
        and (not upload or (upload.render_ref and upload.kept and upload.packet_id == packet.id))
        and packet.status in ("ready", "exported")
        and (packet.public_safety or {}).get("status") == "clean"
        else None,
        spoken_text=str(upload.kept or "") if upload and upload.render_ref else "",
        edit_id=upload.render_ref if upload else "",
    )
    return {
        "title": title,
        "kit": preview,
        "revision": state["revision"],
        "slot_id": slot,
        "can_link": bool(slot and upload and upload.render_ref and data),
        "uploads": [
            {"id": str(x.id), "duration_s": x.duration_s, "edit_id": x.render_ref} for x in uploads
        ],
        "footage": clips,
    }


@router.post("/footage")
async def footage(
    body: Footage, ws: uuid.UUID = Depends(owner), sm: Any = Depends(get_editorial_sessionmaker)
):
    u = await _record(sm, ws, _ident(body.upload_id))
    if not u.duration_s or body.start_s >= body.end_s or body.end_s > u.duration_s:
        raise HTTPException(422, "Check the start and end against the recording length.")

    def update(state):
        clip = {
            "source_id": str(u.id),
            "original_id": str(u.candidate_id),
            "approved": body.approved,
            "framing": body.framing,
            "start_s": body.start_s,
            "end_s": body.end_s,
        }
        key = f"{u.id}:{body.framing}:{body.start_s}:{body.end_s}"
        if body.approved:
            state["footage"][key] = clip
        else:
            state["footage"].pop(key, None)

    return _commit(ws, body.revision, update)
