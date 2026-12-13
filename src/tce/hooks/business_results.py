"""Workspace-private, original-level results for Studio trends.

page(sm, ws) and record(sm, ws, body) return originals, summary, by_format and
evidence_options. record takes a candidate_id, optional whole owner_seconds,
retakes, edits and/or abandoned. For outcomes also supply window (seven_day
for the first 168 hours or latest for cumulative results as of now), all
four COUNTS and one evidence key. Only report checked counts of unique
contacts across all copies of this original per stage. We never add stages,
windows, reposts or unverified receipt annotations together. Evidence is a
creator attestation, not automatic CRM verification. No free text is stored.
"""

from __future__ import annotations

import math
import uuid
from collections import Counter, defaultdict
from datetime import UTC, datetime, timedelta

from sqlalchemy import select

from tce.editorial.common import open_session
from tce.hooks import library, studio_research
from tce.models.editorial import PublicationReceipt, RecordingUpload, TopicCandidate, VideoPublication
from tce.models.editorial_workspace import EditingRequest
from tce.models.recording_session import RecordingSession

COUNTS = ("qualified_replies", "inquiries", "quotes", "bookings")
EFFORT = ("owner_seconds", "retakes", "edits")
EVIDENCE = {
    "post_reply": "I checked replies to this video.",
    "tracking_link": "I checked the link or code unique to this video.",
    "customer_confirmed": "The customer identified this video.",
    "crm": "I checked source records linked to this video.",
    "checked_none": "I checked and found no attributable results.",
}
WEEK = timedelta(days=7)


def _utc(at):
    return at.astimezone(UTC) if at.tzinfo else at.replace(tzinfo=UTC)


def _canonical(platform, url):
    if url and platform in studio_research.PLATFORMS:
        try:
            return studio_research.clean_url(url, platform)
        except library.HookError:
            pass
    return None


async def _load(sm, ws, now):
    """Select only lineage and counters. Never load transcripts, copy or customer notes."""
    async with open_session(sm) as db:
        c = TopicCandidate
        topics = await db.execute(
            select(c.id, c.title, c.status, c.created_at, c.gates["_studio_draft"].label("plan"))
            .where(c.workspace_id == ws, c.gates["_studio_draft"]["format_id"].as_string().is_not(None),
                   c.origin != "technical_validation", c.gates["_technical_validation"].as_string().is_(None))
            .order_by(c.created_at.desc(), c.id)
        )
        drafts = {t.id: t for t in topics if isinstance(t.plan, dict) and t.plan.get("format_id")
                  and not t.title.casefold().startswith("technical validation")}
        if not drafts:
            return {}
        u = RecordingUpload
        uploads = await db.execute(
            select(u.id, u.candidate_id, u.packet_id, u.status, u.render_ref,
                   u.edit_plan["studio_revisions"].label("versions"))
            .where(u.workspace_id == ws, u.candidate_id.in_(drafts))
            .order_by(u.created_at, u.id)
        )
        e = EditingRequest
        changes = await db.execute(
            select(u.candidate_id.label("owner"), e.candidate_id, e.id, e.session_id)
            .join(u, u.id == e.upload_id)
            .where(e.workspace_id == ws, u.workspace_id == ws, u.candidate_id.in_(drafts), e.state == "done")
        )
        s = RecordingSession
        sessions = await db.execute(
            select(s.candidate_id, s.packet_id, s.continues_upload_id, s.active_duration_s)
            .where(s.workspace_id == ws, s.candidate_id.in_(drafts), s.active_duration_s > 0)
        )
        # Check post identity collisions even with an unrelated video in this workspace.
        p = VideoPublication
        posted = await db.execute(
            select(p.id, p.platform, p.url, p.external_id, p.posted_at, p.upload_id, p.candidate_id,
                   u.candidate_id.label("owner"))
            .join(u, u.id == p.upload_id)
            .where(p.workspace_id == ws, u.workspace_id == ws, p.status == "posted",
                   p.posted_at.is_not(None), p.posted_at <= now.replace(tzinfo=None))
        )
        r = PublicationReceipt
        receipts = await db.execute(
            select(r.id, r.platform, r.url, r.external_post_id, r.published_at, r.candidate_id,
                   r.outcome["studio_opening"].label("binding"))
            .where(r.workspace_id == ws, r.published_at.is_not(None),
                   r.published_at <= now.replace(tzinfo=None))
        )
    rows = {}
    for cid, topic in drafts.items():
        plan = topic.plan
        rows[str(cid)] = dict(
            candidate_id=str(cid), title=topic.title, format_id=plan["format_id"],
            ready_id=plan.get("ready_id"), source_kind=plan.get("source_kind"),
            generated=plan.get("generated"), script_edits=plan.get("edits"), completed_edit_sessions=0,
            reference_ids=plan.get("reference_ids") or plan.get("source_ids") or [],
            started_at=plan.get("started_at") or _utc(topic.created_at).isoformat(),
            prep_seconds=plan.get("prep_seconds"), recording_seconds=None, retakes=None,
            edits=plan.get("edits"), abandoned=topic.status in {"withdrawn", "rejected"},
            uploads=[], posts=[], metrics=[],
        )
    versions = {}
    for item in uploads:
        uid = str(item.id)
        versions[uid] = (str(item.candidate_id), item.versions or {})
        rows[str(item.candidate_id)]["uploads"].append(dict(
            upload_id=uid, packet_id=str(item.packet_id) if item.packet_id else None,
            status=item.status, render_ref=item.render_ref,
        ))
    # A batch of notes handled in the same editing session is one completed edit.
    edited = defaultdict(set)
    for edit in changes:
        if edit.candidate_id in (None, edit.owner):
            edited[str(edit.owner)].add(edit.session_id or edit.id)
    for cid, items in edited.items():
        rows[cid]["completed_edit_sessions"] = len(items)
    # An empty session is just a visit. A continuation is not a retake.
    durations = Counter()
    attempts = defaultdict(Counter)
    for entry in sessions:
        if math.isfinite(entry.active_duration_s):
            cid = str(entry.candidate_id)
            durations[cid] += entry.active_duration_s
            attempts[cid][entry.packet_id, entry.continues_upload_id] += 1
    for cid, seconds in durations.items():
        rows[cid].update(recording_seconds=round(seconds),
                         retakes=sum(n - 1 for n in attempts[cid].values()))
    _link_posts(rows, versions, posted, receipts, studio_research.stored(ws).get("outcomes", {}))
    return rows


def _link_posts(rows, versions, posted, receipts, observations):
    # A scheduler ID and a native post ID may differ. Group by either shared
    # platform ID or canonical post URL, including transitive matches.
    groups = {}
    aliases = {}

    def add(platform, external, url, at, cid, uid, ref, source, pk):
        url = _canonical(platform, url)
        keys = set()
        if external:
            keys.add((platform, "id", external))
        if url:
            keys.add((platform, "url", url))
        if not keys:
            return
        group = []
        for index in {aliases[key] for key in keys if key in aliases}:
            previous, old_keys = groups.pop(index)
            keys.update(old_keys)
            group.extend(previous)
        group.append((str(cid), str(uid) if uid else None, ref, url, _utc(at), source, str(pk)))
        index = (source, pk)
        groups[index] = (group, keys)
        for key in keys:
            aliases[key] = index

    for post in posted:
        cid = post.owner if post.candidate_id in (None, post.owner) else None
        add(post.platform, post.external_id, post.url, post.posted_at, cid, post.upload_id,
            None, "publication_ids", post.id)
    for record in receipts:
        binding = record.binding if isinstance(record.binding, dict) else {}
        cid = record.candidate_id
        if binding.get("candidate_id") and binding["candidate_id"] != str(cid):
            cid = None
        add(record.platform, record.external_post_id, record.url, record.published_at, cid,
            binding.get("upload_id"), binding.get("render_ref"), "receipt_ids", record.id)

    insights = defaultdict(list)
    for obs in observations.values():
        platform = obs.get("platform")
        if url := _canonical(platform, obs.get("post_url")):
            insights[platform, url].append(obs)
    for group, keys in groups.values():
        platform = next(iter(keys))[0]
        cids, uids, refs, urls, dates, _, _ = zip(*group, strict=True)
        cid = cids[0]
        if cid not in rows or len(set(cids)) != 1:
            continue
        uploads, edits, links = (set(values) - {None} for values in (uids, refs, urls))
        if max(len(uploads), len(edits), len(links)) > 1:
            continue
        uid, ref, link = (next(iter(values), None) for values in (uploads, edits, links))
        if uid and versions.get(uid, (None,))[0] != cid:
            continue
        # The current render can have changed since posting. Only a receipt
        # can attest the sent revision. Keep creator-linked metrics separate.
        post = dict(platform=platform, published_at=min(dates).isoformat(), post_url=link,
                    upload_id=uid, render_ref=ref if uid else None, receipt_ids=[],
                    publication_ids=[], metrics=[])
        for *_, source, pk in group:
            post[source].append(pk)
        rows[cid]["posts"].append(post)
        for obs in insights[platform, link]:
            owner, history = versions.get(obs.get("upload_id"), (None, {}))
            version = obs.get("render_ref")
            if (owner != cid or obs.get("candidate_id") != cid
                    or (uid and uid != obs.get("upload_id")) or not version
                    or (ref and ref != version)
                    or (not ref and history.get(version, {}).get("state") != "applied")
                    or obs.get("metric") not in studio_research.PLATFORMS[platform]
                    or obs.get("published_on") != str(min(dates).date())):
                continue
            metric = {k: obs.get(k) for k in (
                "metric", "value", "observed_on", "exposures", "organic", "upload_id", "render_ref",
            )}
            metric.update(platform=platform, post_url=link, attribution="receipt" if ref else "creator")
            post["metrics"].append(metric)
            rows[cid]["metrics"].append(metric)


def _decorate(row, stored, now):
    row["posts"].sort(key=lambda post: post["published_at"])
    first = row["posts"][0]["published_at"] if row["posts"] else None
    mature = bool(first and datetime.fromisoformat(first) + WEEK <= now)
    for name in ("seven_day", "latest"):
        snapshot = stored.get(name)
        # A newly discovered older publication changes what the first week meant.
        row[name] = snapshot if snapshot and first and snapshot["published_at"] == first else None
    row.update(published_at=first, day7_due=mature and not row["seven_day"], day7_eligible=mature)
    row["abandoned"] = not first and stored.get("abandoned", row["abandoned"])
    row["status"] = ("published" if first else "abandoned" if row["abandoned"]
                     else "recorded" if row["uploads"] else "draft")
    for key in ("retakes", "edits"):
        row[key] = stored.get(key, row[key])
    prep, recording = row["prep_seconds"], row["recording_seconds"]
    known = [value for value in (prep, recording) if value is not None]
    row["owner_seconds"] = stored.get("owner_seconds", sum(known) if known else None)
    row["owner_time_source"] = (
        "manual" if "owner_seconds" in stored else "combined" if len(known) == 2
        else "recording" if recording is not None else "prep" if prep is not None else None
    )


def _week_one(rows):
    matched = [r for r in rows if r["seven_day"]]
    timed = [r for r in matched if r["owner_time_source"] in {"manual", "combined"}
             and r["owner_seconds"] and r["owner_seconds"] > 0]
    seconds = sum(r["owner_seconds"] for r in timed)
    totals = {k: sum(r["seven_day"][k] for r in matched) for k in COUNTS}
    return {
        "originals": len(matched), "timed": len(timed), "seconds": seconds,
        "totals": totals,
        "per_original": {k: v / len(matched) if matched else None for k, v in totals.items()},
        "per_minute": {
            k: sum(r["seven_day"][k] for r in timed) * 60 / seconds if seconds else None
            for k in COUNTS
        },
    }


def _summary(rows):
    # A latest observation made before day 7 must not supersede a full first week.
    checked = []
    for row in rows:
        windows = [item for item in (row["seven_day"], row["latest"]) if item]
        if windows:
            checked.append(max(windows, key=lambda item: item["through"]))
    times = [row["owner_seconds"] for row in rows if row["owner_seconds"] is not None]
    published = sum(bool(r["published_at"]) for r in rows)
    return {
        "originals": len(rows), "published": published, "posts": sum(len(r["posts"]) for r in rows),
        "abandoned": sum(r["abandoned"] for r in rows), "measured": len(checked),
        "missing": published - len(checked), "timed": len(times),
        "owner_seconds": sum(times) if times else None, "day7_due": sum(r["day7_due"] for r in rows),
        "day7_measured": sum(bool(r["seven_day"]) for r in rows), "week_one": _week_one(rows),
        **{key: sum(s[key] for s in checked) for key in COUNTS},
    }


def _payload(rows, saved, now):
    formats = defaultdict(list)
    for cid, row in rows.items():
        _decorate(row, saved.get(cid, {}), now)
        formats[row["format_id"]].append(row)
    originals = list(rows.values())
    return dict(originals=originals, summary=_summary(originals), evidence_options=EVIDENCE,
                by_format=[dict(format_id=k, **_summary(v)) for k, v in formats.items()])


async def page(sm, ws):
    now = datetime.now(UTC)
    rows = await _load(sm, ws, now)
    return _payload(rows, studio_research.stored(ws).get("business_results", {}), now)


def _checked(body, row, previous, now):
    def reject(message):
        raise library.HookError("invalid_result", message, 422)

    if set(body) - {"candidate_id", "window", "abandoned", "evidence", *EFFORT, *COUNTS}:
        reject("Only record counts and the source of attribution. Leave out personal details.")
    changes = {key: body[key] for key in (*EFFORT, "abandoned") if body.get(key) is not None}
    for key in (*COUNTS, *EFFORT):
        value = body.get(key)
        if value is not None and (type(value) is not int or not 0 <= value <= 1_000_000_000):
            reject("Use nonnegative whole numbers for counts and time.")
    first = row["published_at"]
    if "abandoned" in changes:
        if type(changes["abandoned"]) is not bool or (first and changes["abandoned"]):
            reject("Only an unpublished draft can be marked abandoned.")
    if any(body.get(k) is not None for k in (*COUNTS, "window", "evidence")):
        window = body.get("window")
        if not first:
            reject("This original needs a dated publication before reporting outcomes.")
        if window not in ("seven_day", "latest") or any(body.get(k) is None for k in COUNTS):
            reject("Select a results window and enter each checked count, including zeros.")
        if window == "seven_day" and not row["day7_eligible"]:
            reject("The first seven days have not finished.")
        evidence = body.get("evidence")
        if not isinstance(evidence, str) or evidence not in EVIDENCE:
            reject("Choose how you verified these results.")
        counts = {k: body[k] for k in COUNTS}
        if evidence == "checked_none" and any(counts.values()):
            reject("Choose how these contacts identified this video.")
        through = datetime.fromisoformat(first) + WEEK if window == "seven_day" else now
        other = row["latest" if window == "seven_day" else "seven_day"]
        if other:
            earlier, later = (counts, other) if through.isoformat() < other["through"] else (other, counts)
            if any(earlier[key] > later[key] for key in COUNTS):
                reject("A later cumulative total cannot be lower than an earlier one.")
        changes[window] = dict(**counts, evidence=evidence, evidence_note=EVIDENCE[evidence],
                               recorded_at=now.isoformat(), through=through.isoformat(),
                               published_at=first)
    if not changes:
        reject("Enter at least one measurement.")
    return {**previous, **changes}


async def record(sm, ws, body):
    try:
        cid = str(uuid.UUID(str(body.get("candidate_id"))))
    except (ValueError, AttributeError) as exc:
        raise library.HookError("invalid_candidate", "Choose a Studio original.", 422) from exc
    now = datetime.now(UTC)
    rows = await _load(sm, ws, now)
    if cid not in rows:
        raise library.HookError("unknown_candidate", "This original is unavailable.", 404)
    async with library._LOCK:
        data = library.read_store(ws)
        saved = data.setdefault("studio_research", {}).setdefault("business_results", {})
        previous = saved.get(cid, {})
        row = rows[cid].copy()
        _decorate(row, previous, now)
        saved[cid] = _checked(body, row, previous, now)
        library.write_store(ws, data)
    return _payload(rows, saved, now)
