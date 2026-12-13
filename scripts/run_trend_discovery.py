"""Run with PYTHONPATH=src. Run --run once daily, in a separate worker from the API.

--dry-run reads the schedule without contacting external services or writing storage.
--review-queue lists public sources to watch. --review-file takes a JSON array of
{video_id, observed_at, watched:true, format_id, opening, proof, next_step}.
Optionally supply trial_lines with four original spoken lines for the reader.
--external-review-file - requires --workspace and accepts owner research from public
playback. Supply url, creator (handle without @), observed_at (ISO timestamp), watched:true,
format_id, format_name for candidates, opening, proof, next_step, optional trial_lines.
Counts require views, views_source and views_date (YYYY-MM-DD). Optionally include
median_views and comparison_count when the report compares at least three other posts.
A new format needs format_id starting with candidate- plus a lowercase slug and
format_name. It remains a nomination. Use --review-file - to read stdin. No inferred formats or model API calls.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys
from datetime import UTC, datetime
from uuid import UUID

from tce.hooks import discovery, formats
from tce.hooks.discovery_feed import MAX_CALLS, MAX_SEARCHES, batches, workspaces


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--run", action="store_true")
    mode.add_argument("--dry-run", action="store_true")
    mode.add_argument("--review-queue", action="store_true")
    mode.add_argument("--review-file", metavar="FILE")
    mode.add_argument("--external-review-file", metavar="FILE")
    parser.add_argument("--workspace", type=UUID)
    args = parser.parse_args(argv)
    try:
        scopes = [f for f in workspaces() if not args.workspace or args.workspace == f.workspace]
    except (TypeError, ValueError):
        parser.error("Check the owner and opted-in pilot configuration.")
    if not scopes or (args.review_file and len(scopes) != 1):
        parser.error("Select one eligible workspace for a review file.")
    if args.external_review_file is not None and (
        not args.workspace or len(scopes) != 1 or not scopes[0].owner
    ):
        parser.error("Choose the configured owner workspace for external reviews.")
    results = []
    failed = False
    for focus in scopes:
        ws = focus.workspace
        try:
            if args.run:
                result = discovery.refresh(focus)
                failed |= result["state"] == "failed"
            elif args.review_queue:
                result = {"formats": list(formats.BY_ID), "queue": discovery.review_queue(ws)}
            elif args.review_file or args.external_review_file:
                file = args.review_file or args.external_review_file
                raw = sys.stdin.read() if file == "-" else Path(file).read_text("utf-8-sig")
                save = discovery.review_external if args.external_review_file else discovery.review
                result = save(ws, json.loads(raw))
            else:
                passes = len(batches(focus, datetime.now(UTC)))
                result = {
                    **discovery.summary(ws),
                    "dry_run": True,
                    "max_calls": MAX_CALLS * passes,
                    "max_searches": MAX_SEARCHES * passes,
                    "example_seeds": len(focus.seeds),
                }
        except (ValueError, KeyError, TypeError, OSError) as exc:
            failed = True
            result = {
                "state": "failed",
                "error": type(exc).__name__,
                "detail": "Check the review input, workspace storage and process lock.",
            }
        results.append({"workspace": str(ws), **result})
    print(json.dumps(results, ensure_ascii=True))
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
