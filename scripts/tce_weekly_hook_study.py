"""Unattended weekly TCE hook study. Run from the deployment root with PYTHONPATH=src."""

import argparse
import asyncio
import json
import uuid
from pathlib import Path
from datetime import UTC, datetime

from tce.hooks import weekly_study as study
from tce.settings import settings


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    action = parser.add_mutually_exclusive_group()
    action.add_argument(
        "--dry-run", action="store_true", help="Offline fixtures only. No network or writes."
    )
    action.add_argument(
        "--status", action="store_true", help="Read the last observation and attempt."
    )
    action.add_argument(
        "--licensed-clip", type=Path, help="Analyse a local clip you have permission to study."
    )
    parser.add_argument(
        "--video-id", help="Current study video ID corresponding to the permitted clip."
    )
    parser.add_argument(
        "--first-line", default="", help="First spoken line from a permitted transcript."
    )
    opts = parser.parse_args()
    if opts.dry_run:
        demo = study.example()
        demo["channel_id"] = "fixture"
        controls = [dict(demo, id=f"previous-{n}", views=240) for n in range(5)]
        print(
            json.dumps(
                {
                    "state": "offline",
                    "categories": list(study.LANES),
                    "baseline": study.baseline(demo, controls),
                    "prototype": study.suggestion(demo["title"], demo["lane"]),
                }
            )
        )
        return 0
    ws = uuid.UUID(str(settings.editor_default_workspace_id))
    if opts.licensed_clip:
        if not opts.video_id:
            parser.error("A clip needs --video-id.")
        study.prepare_sample(ws, opts.video_id, opts.licensed_clip, opts.first_line)
        print(json.dumps({"state": "sample_prepared", "seconds": [0, 1, 3]}))
        return 0
    if opts.status:
        saved = study.load(ws)
        print(
            json.dumps(
                {k: saved.get(k) for k in ("week", "state", "attempt", "observed")}
                | {"saved": len(saved.get("videos", []))}
            )
        )
        return 0
    result = asyncio.run(study.run_week(ws, datetime.now(UTC)))
    print(json.dumps(result))
    return 0 if result["state"] in {"ok", "cached", "empty"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
