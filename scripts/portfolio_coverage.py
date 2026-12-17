"""Refresh Ziv's private GitHub portfolio proof. Run on the Linux TCE host under its service user."""
import argparse
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from tce.evidence.portfolio import summary, tick


def write_state(path, data):
    with tempfile.NamedTemporaryFile(mode="w", dir=path.parent, prefix=path.name + ".",
                                     encoding="utf-8", delete=False) as out:
        try:
            json.dump(data, out, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
            out.close()
            os.replace(out.name, path)
        finally:
            Path(out.name).unlink(missing_ok=True)


async def run(args, state, save):
    from tce.db.session import async_session
    from tce.evidence.github import GitHubClient
    from tce.evidence.common import RetryPolicy
    from tce.settings import settings

    ws = uuid.UUID(settings.editor_default_workspace_id)
    if settings.llm_provider != "subscription":
        raise RuntimeError("TCE subscription provider required")
    async with GitHubClient(settings.github_pat, retry=RetryPolicy(max_attempts=2, max_wait_s=20)) as gh:
        return await tick(async_session, gh, ws, args.owner, state, save, limit=args.limit)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--owner", default="kivimedia")
    parser.add_argument("--limit", type=int, default=3, choices=range(1, 13))
    parser.add_argument("--state", type=Path, default=Path.home() / "state/tce/github-portfolio.json")
    parser.add_argument("--status", action="store_true")
    parser.add_argument("--details", action="store_true", help="Include repository proof rows in status")
    args = parser.parse_args()
    if args.status:
        state = json.loads(args.state.read_text()) if args.state.exists() else {}
        report = summary(state)
        if args.details:
            report["repositories"] = state.get("repositories", {})
        print(json.dumps(report, indent=2))
        return

    import fcntl
    args.state.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with args.state.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print("Portfolio coverage already running")
            return
        state = json.loads(args.state.read_text()) if args.state.exists() else {}
        report = asyncio.run(run(args, state, lambda value: write_state(args.state, value)))
        print(json.dumps(report, sort_keys=True))


if __name__ == "__main__":
    main()
