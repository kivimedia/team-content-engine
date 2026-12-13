"""Run the owner's hourly pitch pass and reconcile linked Docs at each cron tick.

The existing VPS launcher holds a nonblocking lock during the entire pass. The
per-workspace checkpoint survives restarts, and a late tick catches up once.
"""
from __future__ import annotations

import argparse
import asyncio
import json
import uuid
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from tce.editorial import news_rules


async def _review(sm, ws, **kwargs):
    from tce.editorial.auto_review import run_hourly

    return await run_hourly(sm, ws, **kwargs)


async def _sync(sm, ws, **kwargs):
    from tce.editorial.doc_sync import sync_pending
    from tce.settings import settings

    if settings.production_google_export.strip().lower() != "gws":
        return []
    return await sync_pending(sm, ws, **kwargs)


async def tick(sm, ws, state: Path, *, now=None, preview=False) -> dict[str, Any]:
    if not news_rules.owner_policy(ws):
        return {"status": "outside_owner_scope"}
    at = (now or datetime.now(UTC)).astimezone(UTC)
    hour = at.strftime("%Y-%m-%dT%H")
    checkpoint = state / f"pitch-review-{ws}.hour"
    result: dict[str, Any] = {"workspace": str(ws)[:8], "at": at.isoformat()}
    try:
        if preview or not checkpoint.exists() or checkpoint.read_text().strip() != hour:
            review = await _review(sm, ws, now=at, preview=preview)
            result["review"] = {
                k: v if isinstance(v, int) else len(v)
                for k, v in review.items()
                if k in {"inspected", "eligible", "started", "failed", "skipped"}
                and isinstance(v, (int, list, dict))
            }
            if not preview:
                state.mkdir(parents=True, exist_ok=True)
                staging = checkpoint.with_suffix(".tmp")
                staging.write_text(hour, encoding="ascii")
                staging.replace(checkpoint)
    except Exception as exc:
        # A transient review error leaves the hour unclaimed for the next tick.
        result["review_error"] = type(exc).__name__

    try:
        outcomes = await _sync(sm, ws, dry_run=preview)
        result["docs"] = dict(Counter(row["status"] for row in outcomes))
    except Exception as exc:
        result["docs_error"] = type(exc).__name__
    return result


async def main() -> None:
    from tce.db.session import async_session, engine

    parser = argparse.ArgumentParser()
    parser.add_argument("--workspaces", required=True)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--preview", action="store_true")
    args = parser.parse_args()
    try:
        for raw in dict.fromkeys(args.workspaces.split(",")):
            try:
                ws = uuid.UUID(raw.strip())
            except ValueError:
                continue
            if news_rules.owner_policy(ws):
                result = await tick(async_session, ws, args.state, preview=args.preview)
                print(json.dumps(result, sort_keys=True), flush=True)
    finally:
        await engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
