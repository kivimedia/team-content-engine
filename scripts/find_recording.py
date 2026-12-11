"""Find a recording in the Library and what is on the disk for it, and put it back.

9-Dec ("Talk with Jack, 24 Nov" showed "Something went wrong"): run on the server.

Read-only by default. It lists every video whose title matches, and every agent talk
with that agent on that day, with the status, the reason it stopped, whether the
original file is on the disk, and what the talk's folder still holds.

    python scripts/find_recording.py --title "Talk with Jack" --agent jack --day 2026-11-24

--apply UPLOAD_ID puts that one video back so the Library can edit it again. It never
deletes a file:
  * the original is on the disk: the failed status is cleared ("uploaded"), so the card
    offers Edit this now;
  * the original is gone but the talk's folder holds its joined file: the video is
    pointed at that file;
  * only the pieces are left: they are copied aside first (pieces.backup-<time>), then
    joined the way a finish joins them, and the video is pointed at the result.
It does not start an edit: tap Edit this now on the card.

12-Dec: when an edit was already made, --apply puts the EDITED video back too: the
video's own edited file if it is still on the disk, otherwise the newest
"<name>-edited.mp4" left beside the original (or in the talk's folder). The card then
shows it as edited, with Watch the edit, and nothing has to be edited again.
"""

from __future__ import annotations

import argparse
import asyncio
import shutil
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import func, or_, select

from tce.db.session import async_session
from tce.models.editorial import RecordingUpload, TopicCandidate
from tce.models.recording_session import AgentTalk
from tce.production import agent_talks
from tce.settings import settings

AUTO_MARK = "auto-edit"


def _file(path: str | None) -> str:
    if not path:
        return "(none)"
    p = Path(path)
    return f"{path}  [{'ON DISK, ' + str(p.stat().st_size) + ' bytes' if p.is_file() else 'MISSING'}]"


def _folder(talk: AgentTalk) -> Path:
    return agent_talks.talk_folder(Path(settings.evidence_upload_dir), talk.workspace_id, talk.id)


def _folder_report(folder: Path) -> list[str]:
    if not folder.exists():
        return [f"    folder {folder}: MISSING"]
    lines = [f"    folder {folder}:"]
    count, total = agent_talks.received(folder)
    lines.append(f"      pieces waiting to be joined: {count} ({total} bytes)")
    for f in sorted(folder.iterdir()):
        if f.is_file():
            lines.append(f"      {f.name}  {f.stat().st_size} bytes")
    return lines


def edits_beside(*paths: str | Path | None) -> list[Path]:
    """Every finished edit left beside these files, newest first. A render in progress
    is written to a hidden ".<name>-edited.rendering" file, so it never matches."""
    seen: dict[Path, None] = {}
    for p in paths:
        if not p:
            continue
        folder = Path(p) if Path(p).is_dir() else Path(p).parent
        if not folder.is_dir():
            continue
        for f in folder.glob("*-edited.mp4"):
            if f.is_file() and f.stat().st_size and not f.name.startswith("."):
                seen[f] = None
    return sorted(seen, key=lambda f: f.stat().st_mtime, reverse=True)


def edit_to_put_back(u: RecordingUpload, talk_folder: Path | None = None) -> Path | None:
    """The edited video to show again: its own, if still there; else the newest one left."""
    if u.edited_path and Path(u.edited_path).is_file() and Path(u.edited_path).stat().st_size:
        return Path(u.edited_path)
    found = edits_beside(u.storage_path, u.edited_path, talk_folder)
    return found[0] if found else None


async def _talks_for(s, upload_ids: list[uuid.UUID], agent: str | None, day: str | None) -> list[AgentTalk]:
    conds = [AgentTalk.upload_id.in_(upload_ids)] if upload_ids else []
    if agent:
        q = AgentTalk.agent.ilike(f"%{agent}%")
        if day:
            start = datetime.fromisoformat(day) - timedelta(hours=14)  # his clock vs UTC
            q = q & (AgentTalk.started_at >= start) & (AgentTalk.started_at < start + timedelta(hours=38))
        conds.append(q)
    if not conds:
        return []
    return list((await s.execute(select(AgentTalk).where(or_(*conds)).order_by(AgentTalk.started_at))).scalars())


async def report(title: str | None, agent: str | None, day: str | None) -> None:
    async with async_session() as s:
        uploads: list[tuple[RecordingUpload, str]] = []
        if title:
            rows = await s.execute(
                select(RecordingUpload, TopicCandidate.title)
                .join(TopicCandidate, TopicCandidate.id == RecordingUpload.candidate_id)
                .where(func.lower(TopicCandidate.title).like(f"%{title.lower()}%"))
                .order_by(RecordingUpload.created_at)
            )
            uploads = [(u, t) for u, t in rows.all()]
        talks = await _talks_for(s, [u.id for u, _ in uploads], agent, day)
        known = {u.id for u, _ in uploads}
        for talk in talks:  # a talk whose video the title search missed
            if talk.upload_id and talk.upload_id not in known:
                u = await s.get(RecordingUpload, talk.upload_id)
                if u is not None:
                    uploads.append((u, "(found through its talk)"))
                    known.add(u.id)
        print(f"== {len(uploads)} video(s)")
        for u, t in uploads:
            print(f"\nUPLOAD {u.id}  workspace {u.workspace_id}")
            print(f"  title:     {t}")
            print(f"  created:   {u.created_at}   status: {u.status}   archived: {u.archived_at}")
            print(f"  reason:    {u.status_detail}")
            print(f"  original:  {_file(u.storage_path)}")
            print(f"  edit:      {_file(u.edited_path)}")
            for f in edits_beside(u.storage_path, u.edited_path):
                print(f"  edit left: {_file(str(f))}")
            print(f"  job_ids:   {u.job_ids}")
        print(f"\n== {len(talks)} agent talk(s)")
        for talk in talks:
            print(f"\nTALK {talk.id}  agent {talk.agent}  started {talk.started_at}")
            print(f"  status:    {talk.status}   video: {talk.upload_id or '(none: never joined)'}")
            print(f"  reason:    {talk.status_detail}")
            print(f"  join_meta: {talk.join_meta}")
            print("\n".join(_folder_report(_folder(talk))))


async def apply(upload_id: uuid.UUID) -> None:
    async with async_session() as s:
        u = await s.get(RecordingUpload, upload_id)
        if u is None:
            raise SystemExit(f"No video {upload_id}")
        if AUTO_MARK in (u.job_ids or []) or u.status in ("transcribing", "proofreading", "rendering", "checking"):
            raise SystemExit("An edit is running on it now; wait for it to end, then run again.")
        before = (u.status, u.storage_path, u.edited_path)
        note = ""
        talk = (await s.execute(select(AgentTalk).where(AgentTalk.upload_id == u.id))).scalar_one_or_none()
        edit = edit_to_put_back(u, _folder(talk) if talk is not None else None)
        if not (u.storage_path and Path(u.storage_path).is_file()):
            if talk is None and edit is None:
                raise SystemExit("The original is missing and this video is not an agent talk: nothing to rebuild it from.")
            folder = _folder(talk) if talk is not None else None
            joined = None if folder is None else next(
                (folder / f"talk.{c}" for c in ("mp4", "webm", "mov", "mkv", "m4a", "ogg", "wav")
                 if (folder / f"talk.{c}").is_file() and (folder / f"talk.{c}").stat().st_size),
                None,
            )
            if joined is None and (folder is None or (edit is not None and not agent_talks.received(folder)[0])):
                pass  # nothing to rebuild the original from; the edit below is what comes back
            elif joined is None:
                if not agent_talks.received(folder)[0]:
                    raise SystemExit(f"Nothing left in {folder}: no joined file and no pieces.")
                backup = folder / f"pieces.backup-{datetime.now():%Y%m%d-%H%M%S}"
                shutil.copytree(folder / "pieces", backup)
                print(f"Pieces copied aside to {backup}")
                joined = (await agent_talks.join(folder, talk.file_extension)).path
                note = " Joined again from its pieces."
            if joined is not None:
                u.storage_path = str(joined)
        if edit is not None:
            # The edit he already had comes back as it was: watch it, change it, post it.
            if str(edit) != u.edited_path:
                u.render_ref = None  # the player asks for this file, not an older render's pieces
                u.rendered_keep = None
            u.edited_path = str(edit)
            srt = edit.with_suffix(".srt")
            u.captions_path = str(srt) if srt.is_file() else u.captions_path
            u.status = "edited"
            u.status_detail = None
            u.archived_at = None
        else:
            u.status = "uploaded"
            u.status_detail = (
                f"Put back on {datetime.now():%d %b}: the original is on the server.{note} "
                "Tap Edit this now to edit it."
            )[:500]
        await s.commit()
        print(f"Done. {before} -> {(u.status, u.storage_path, u.edited_path)}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--title", help='part of the Library title, e.g. "Talk with Jack"')
    ap.add_argument("--agent", help="the agent's name, e.g. jack")
    ap.add_argument("--day", help="the day of the talk, YYYY-MM-DD")
    ap.add_argument("--apply", metavar="UPLOAD_ID", help="put this video back (see above)")
    a = ap.parse_args()
    if a.apply:
        asyncio.run(apply(uuid.UUID(a.apply)))
    else:
        if not (a.title or a.agent):
            ap.error("give --title or --agent")
        asyncio.run(report(a.title, a.agent, a.day))


if __name__ == "__main__":
    main()
