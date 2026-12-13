"""Hourly catch-up for weekly public research and subscriber-written owner drafts.

The file lock protects only the scheduler. The API is the sole writer of
hooks.json. This command never creates a recording packet or publishes.
"""

import fcntl
import json
import os
import uuid
from datetime import UTC, datetime, timedelta

import httpx

from tce.hooks import discovery, library
from tce.hooks.discovery_feed import workspaces
from tce.settings import settings


def prepare(ws: uuid.UUID, now: datetime, api: httpx.Client) -> str:
    directory = library.store_path(ws).parent
    directory.mkdir(parents=True, exist_ok=True)
    checkpoint = directory / ".weekly-trend-writer.json"
    with (directory / ".weekly-trend-writer.lock").open("a+b") as guard:
        try:
            fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return "running"
        if checkpoint.exists():
            last = json.loads(checkpoint.read_text("utf8"))
            if now < datetime.fromisoformat(last["next"]):
                return "waiting"

        def mark(delay):
            tmp = checkpoint.with_suffix(".tmp")
            tmp.write_text(json.dumps({"next": (now + delay).isoformat()}), encoding="utf8")
            os.replace(tmp, checkpoint)

        # Throttle timeouts and restarts, even if the HTTP response was lost.
        mark(timedelta(hours=12))
        headers = {
            "X-TCE-Editor-Key": settings.private_access_key.get_secret_value(),
            "X-Workspace-Id": str(ws),
        }
        route = "/api/v1/hooks/business/"
        result = api.post(route + "refresh", headers=headers)
        result.raise_for_status()
        import time

        deadline = time.monotonic() + 285
        while result.json().get("state") == "writing" and time.monotonic() < deadline:
            time.sleep(8)
            result = api.get(route + "writer", headers=headers)
            result.raise_for_status()
        if result.json().get("state") != "ready":
            return "failed"
        mark(timedelta(days=7))
        return "ready"


def main():
    failed = False
    with httpx.Client(base_url="http://127.0.0.1:8200", trust_env=False, timeout=15) as api:
        for focus in workspaces():
            ws = focus.workspace
            stamp = datetime.now(UTC)
            report = {"at": stamp.isoformat(), "workspace": str(ws)[:8]}
            try:
                observation = discovery.refresh(focus)
                report["research"] = observation["state"]
                report["videos"] = observation["videos"]
                failed |= observation["state"] == "failed"
            except Exception as exc:
                report["research_error"] = type(exc).__name__
                failed = True
            try:
                if settings.llm_provider == "subscription":
                    report["writer"] = prepare(ws, stamp, api)
                    failed |= report["writer"] == "failed"
                else:
                    report["writer"] = "subscription unavailable"
            except Exception as exc:
                report["writer_error"] = type(exc).__name__
                failed = True
            print(json.dumps(report), flush=True)
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
