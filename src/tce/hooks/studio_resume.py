"""Resume only explicit Studio writing jobs after a process restart.

The pick and its generation are the durable queue. A changed script, an expired
job or a different selection must never be replayed by recovery.
"""
from __future__ import annotations

import asyncio
import logging
from datetime import UTC, datetime
import uuid
from pathlib import Path

from tce.hooks import library, format_library, format_script, script_fit, trend_idea

log = logging.getLogger(__name__)


def pending(store, week):
    for section, kind, field in (("weeks","hook","hook_id"),("format_weeks","format","format_id")):
        for entry in store.get(section,{}).get(week,[]):
            state = entry.get("script") or {}
            if entry.get("candidate_id") and state.get("state")=="writing" and entry.get("request_id"):
                yield kind, entry[field], entry["candidate_id"], entry.get("generation") or entry["request_id"], state
    for fmt, item in store.get("format_wants",{}).items():
        state = item.get("idea") or {}
        if item.get("choice")=="want" and state.get("state")=="writing" and state.get("generation") and item.get("request_id"):
            yield "idea", fmt, None, state["generation"], state


async def resume(sm, ws, week, cutoff, lineup):
    store = library.read_store(ws)
    for kind, key, cid, token, state in list(pending(store, week)):
        try:
            when = datetime.fromisoformat(state["at"]).astimezone(UTC)
        except (KeyError, TypeError, ValueError):
            when = datetime.min.replace(tzinfo=UTC)
        if when >= cutoff:
            continue
        current = pending(library.read_store(ws),week)
        if not any((k,i,c,g,s)==(kind,key,cid,token,state) for k,i,c,g,s in current):
            continue
        # Old edits need a fresh choice. Never generate a new script for last week's video.
        topic = next((v for v in library.week_videos(lineup) if v["candidate_id"] == cid), None)
        if (cutoff-when).total_seconds() < 1200 and (topic or kind=="idea"):
            try:
                if kind=="idea":
                    job = trend_idea.think(sm, ws, key, token)
                elif kind=="format":
                    job = format_script.fill(sm, ws, week, key, cid, dict(topic))
                else:
                    job = script_fit.fit_script(sm, ws, week, cid, key)
                await asyncio.wait_for(job,timeout=600)
                continue
            except Exception:
                log.warning("Studio writer interrupted during recovery (%s)",kind)
        detail = "Writing was interrupted. Your previous words are safe. Retry this choice."
        failed = {"state":"failed","detail":detail}
        if kind=="idea":
            await trend_idea.save(ws,key,failed,generation=token)
        elif kind=="format":
            await format_library.set_script(ws,week,key,cid,failed,expected_request=token)
        else:
            await library.set_script(ws,week,key,cid,"failed",detail,_generation=token)


async def recover(sm, cutoff):
    from tce.api.routers.hooks import _lineup, _week_key
    from tce.api.private_access import studio_pilot
    from tce.db.workspace_filter import owner_workspace_ids
    from tce.api.routers import trends_business
    week = _week_key()
    root = Path(library.settings.evidence_upload_dir)
    for directory in {p.parent for n in ("hooks.json","business-writer.json") for p in root.glob("*/"+n)}:
        try:
            ws = uuid.UUID(directory.name)
            if not studio_pilot(ws) and ws not in owner_workspace_ids():
                continue
            trends_business.recover_writer(sm, ws, cutoff)
            if any(pending(library.read_store(ws),week)):
                await resume(sm,ws,week,cutoff,await _lineup(sm,ws))
        except ValueError:
            continue
        except Exception:
            log.exception("Could not reconcile an interrupted Studio request.")
