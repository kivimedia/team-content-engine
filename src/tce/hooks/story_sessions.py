"""Private, resumable shooting sessions for the single-process TCE owner studio.

State and output are written atomically beside the owner's existing recording store.
A replacement clip only supersedes the earlier take after it passes inspection.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime

from tce.hooks import library, story_catalog, story_edit

_LOCK = threading.RLock()
_QUEUE = ThreadPoolExecutor(max_workers=1, thread_name_prefix="tce-story")
_PROCESS = uuid.uuid4().hex
MAX_BYTES = 128 * 1024 * 1024
log = logging.getLogger(__name__)


class Problem(Exception):
    def __init__(self, message, status=422):
        self.status = status
        super().__init__(message)


def root(ws):
    return (library.store_path(ws).parent / "storytelling").resolve()


def _folder(ws, session_id):
    return root(ws) / str(uuid.UUID(str(session_id)))


def _save(folder, data):
    data["updated_at"] = datetime.now(UTC).isoformat()
    tmp = folder / "state.tmp"
    tmp.write_text(json.dumps(data, ensure_ascii=False), encoding="utf8")
    os.replace(tmp, folder / "state.json")


def _load(folder):
    try:
        data = json.loads((folder / "state.json").read_text(encoding="utf8"))
    except (OSError, ValueError):
        raise Problem("Recording session unavailable.", 404) from None
    if data.get("id") != folder.name or data.get("workspace") != folder.parent.parent.name:
        raise Problem("Recording session unavailable.", 404)
    if data["status"] in ("queued", "editing") and data.get("process") != _PROCESS:
        data.update(
            status="failed",
            message="Editing was interrupted. Your takes are saved. Run the edit again.",
        )
        _save(folder, data)
    return data


def _view(data):
    previous = _folder(data["workspace"], data["id"]) / "last-good.mp4"
    result = {
        key: value for key, value in data.items() if key not in {"workspace", "process", "revision", "take_requests", "latest_take"}
    }
    if previous.is_file():
        result["last_good_url"] = f"/api/v1/hooks/business/storytelling/sessions/{data['id']}/previous"
    return result


def previous_output(ws, session_id):
    with _LOCK:
        folder = _folder(ws, session_id)
        data = _load(folder)
        path = folder / "last-good.mp4"
        if not path.is_file():
            raise Problem("No earlier edit available.", 404)
        return path, data["format_id"]


def read(ws, session_id):
    with _LOCK:
        return _view(_load(_folder(ws, session_id)))


def history(ws):
    all_sessions = []
    with _LOCK:
        for state in root(ws).glob("*/state.json"):
            try:
                data = _load(state.parent)
            except Problem:
                continue
            if data["recorded"]:
                all_sessions.append(_view(data))
    return sorted(all_sessions, key=lambda d: d["updated_at"], reverse=True)


def create(ws, key, lines):
    try:
        fmt = story_catalog.story(key, lines)
        if key == "numbered-list":
            from tce.hooks.story_boards import checklist

            checklist(fmt["lines"])
    except KeyError:
        raise Problem("Unknown storytelling format.", 404) from None
    except ValueError as exc:
        raise Problem(str(exc)) from None
    session_id = str(uuid.uuid4())
    folder = _folder(ws, session_id)
    folder.mkdir(mode=0o700, parents=True)
    data = dict(
        id=session_id,
        workspace=str(ws),
        format_id=key,
        lines=fmt["lines"],
        steps=fmt["steps"],
        recorded=[],
        status="recording",
        progress=0,
        message="Ready for your first take.",
        warnings=[],
        revision=0,
    )
    with _LOCK:
        _save(folder, data)
    return _view(data)


def prepare(ws, session_id, step_id):
    folder = _folder(ws, session_id)
    with _LOCK:
        data = _load(folder)
        if data["status"] in ("queued", "editing"):
            raise Problem("Wait until this edit finishes to replace a take.", 409)
        step = next(
            (s for s in data["steps"] if s["id"] == step_id and s["kind"] != "action"), None
        )
        if not step:
            raise Problem("This step does not take a recording.", 404)
        if shutil.disk_usage(folder).free < 2 * 1024**3:
            raise Problem("Not enough space to safely store another take.", 507)
        return folder / f".{uuid.uuid4().hex}.upload", step, data["revision"]


def accept(path, step, revision, request_id=None):
    # Safari can send fragmented MP4. Chrome often sends WebM without a duration.
    with path.open("rb") as stream:
        head = stream.read(12)
    if not (head.startswith(b"\x1aE\xdf\xa3") or head[4:8] == b"ftyp"):
        raise Problem("Record a video or choose an MP4, MOV or WebM camera file.")
    try:
        clip = story_edit._probe(path, step)
    except ValueError as exc:
        raise Problem(str(exc)) from None
    if clip.duration > 90:
        raise Problem("Use a take up to 90 seconds long.")
    folder = path.parent
    with _LOCK:
        data = _load(folder)
        key = step["id"]
        if request_id:
            import hashlib
            with path.open("rb") as fh:
                digest = hashlib.file_digest(fh, "sha256").hexdigest()
            receipts = data.setdefault("take_requests", {})
            if request_id in receipts:
                saved = receipts[request_id]
                if saved != [key, digest] or data.get("latest_take", {}).get(key) != request_id:
                    raise Problem("This take changed. Reopen it before replacing it.", 409)
                return _view(data)
            receipts[request_id] = [key, digest]
        data.setdefault("latest_take", {})[key] = request_id
        if data["revision"] != revision or data["status"] in ("queued", "editing"):
            raise Problem("The session changed during upload. Reopen it and try again.", 409)
        key = step["id"]
        if key not in data["recorded"]:
            data["recorded"].append(key)
        # Invalidate the old preview before installing new media. A failed transfer
        # never changes the recorded list or exposes a stale edit as the new result.
        data.update(
            status="recording",
            progress=0,
            warnings=[],
            revision=revision + 1,
            message="Take saved.",
        )
        dest = folder / (key + ".take")
        prior = folder / f"{key}.previous"
        if dest.is_file():
            prior.unlink(missing_ok=True)
            os.link(dest, prior)
        last = folder / "story.mp4"
        if last.is_file() and not (folder / "last-good.mp4").exists():
            os.link(last, folder / "last-good.mp4")
        os.replace(path, dest)
        try:
            _save(folder, data)
        except BaseException:
            if prior.is_file():
                os.replace(prior, dest)
            else:
                dest.unlink(missing_ok=True)
            raise
        return _view(data)


def _render(folder):
    def mark(**values):
        with _LOCK:
            data = _load(folder)
            data.update(**values)
            _save(folder, data)

    def progress(percent, text):
        mark(status="editing", progress=percent, message=text)

    try:
        progress(0, "Preparing the camera takes")
        with _LOCK:
            data = _load(folder)
        fmt = story_catalog.story(data["format_id"], data["lines"])
        clips = {key: folder / (key + ".take") for key in data["recorded"]}
        warnings = story_edit.render_story(fmt, clips, folder / "story.mp4", progress)
        (folder / "last-good.mp4").unlink(missing_ok=True)
        mark(
            status="ready",
            progress=100,
            message="Your edited video is ready.",
            warnings=warnings or [],
        )
    except ValueError as exc:
        mark(status="failed", message=str(exc))
    except Exception:
        log.exception("Story edit failed for %s", folder.name)
        mark(status="failed", message="Editing failed. Your takes are saved. Retry the edit.")


def finish(ws, session_id):
    folder = _folder(ws, session_id)
    with _LOCK:
        data = _load(folder)
        if data["status"] in ("queued", "editing", "ready"):
            return _view(data)
        for step in data["steps"]:
            if step["kind"] == "action":
                continue
            key = step["id"]
            if key not in data["recorded"] or not (folder / (key + ".take")).is_file():
                raise Problem("Record the missing step first. " + step["label"], 409)
        if shutil.disk_usage(folder).free < 2 * 1024**3:
            raise Problem("Not enough storage for this edit. Your takes are safe.", 507)
        data.update(
            status="queued",
            progress=0,
            process=_PROCESS,
            message="Waiting for the video editor.",
            revision=data["revision"] + 1,
        )
        _save(folder, data)
        _QUEUE.submit(_render, folder)
        return _view(data)


def output(ws, session_id):
    with _LOCK:
        data = read(ws, session_id)
        path = _folder(ws, session_id) / "story.mp4"
        if data["status"] != "ready" or not path.is_file():
            raise Problem("The edited video is not ready yet.", 409)
        return path, data["format_id"]
