"""Keep every TCE recording on Cloudflare R2 (bucket kivi-videos, under tce/recordings/).

15-Dec-2026. A nightly cleanup deleted originals the Library still used, and the disk
they sat on had no backup. Ziv: "we need our videos saved on cloudflare r2 kivi videos".

    python3 scripts/keep_on_r2.py run        copy new files, put back missing ones, then
                                             move old videos off the server
    python3 scripts/keep_on_r2.py status     what is copied, waiting, missing
    python3 scripts/keep_on_r2.py restore <path under the recordings folder>

What it promises:
  * a copy only counts once it was read back from R2 and its sha256 matched;
  * a changed file is a NEW object (its sha is in the name); nothing on R2 is replaced.
    The bucket has an indefinite lock on tce/recordings/, so nothing can delete one;
  * it never deletes a recording. The only thing it takes off this server is the local
    bytes of a video that is a week old, has a checked copy, and reads the same through
    the R2 mount; a link to that copy stays in its place, so it still plays and can
    still be edited (a new render replaces the link, media.beside);
  * a file a Library card points at that vanished is downloaded back.
It exits 1, and run-watched.sh raises the alarm, when a copy fails, a card points at a
file that is in neither place, or a file waited more than two hours.
"""

from __future__ import annotations

import concurrent.futures as cf
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(os.environ.get("TCE_KEEP_ROOT", "/home/ziv/tce-recordings"))
STATE = Path(os.environ.get("TCE_KEEP_STATE", "/home/ziv/state/tce-r2/keep.db"))
MOUNT = Path(os.environ.get("TCE_KEEP_MOUNT", "/home/ziv/tce-r2"))
BUCKET = "kivi-videos"
PREFIX = "tce/recordings/"
INDEX_KEY = "tce-index/files.json"  # outside the lock: it is rewritten
VIDEO = {".mp4", ".mkv", ".webm", ".mov", ".m4a", ".mp3", ".wav"}
SETTLED_S = 90
SMALL_AGAIN_S = 86400  # a notes file that keeps changing: at most one version a day
OFFLOAD_AFTER_S = 7 * 86400
OFFLOAD_MIN_BYTES = 5_000_000
LATE_S = 2 * 3600
MIN_FREE = 20_000_000_000


def log(*words: object) -> None:
    print(time.strftime("%Y-%m-%d %H:%M:%S"), *words, flush=True)


def db() -> sqlite3.Connection:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(STATE, timeout=60)
    con.execute("""create table if not exists copies(
        rel text not null, size integer not null, mtime_ns integer not null, sha text not null,
        key text not null, verified_at real not null, offloaded_at real,
        primary key(rel, size, mtime_ns))""")
    con.execute("create table if not exists lost(path text primary key, noted_at real)")
    return con


def client():
    import boto3
    from botocore.config import Config

    conf = dict(
        line.split(" = ", 1)
        for line in subprocess.run(["rclone", "config", "show", "r2vids"], capture_output=True,
                                   text=True, check=True).stdout.splitlines() if " = " in line
    )
    return boto3.client(
        "s3", endpoint_url=conf["endpoint"], aws_access_key_id=conf["access_key_id"],
        aws_secret_access_key=conf["secret_access_key"], region_name="auto",
        config=Config(retries={"max_attempts": 6, "mode": "standard"}, max_pool_connections=40),
    )


def wanted(path: Path) -> bool:
    """Every recording and the files beside it; not a half-written file, not a lock, and not
    the upload pieces of a clip that was already joined."""
    name = path.name
    if name.endswith((".lock", ".tmp", ".partial")) or "rendering" in name:
        return False
    if name.startswith(".") and path.suffix in VIDEO:
        return False  # a render in progress is written to a hidden name
    if path.suffix == ".part":
        return not any(p.is_file() for p in path.parent.glob("clip.*"))
    return True


def local_files(root: Path) -> list[Path]:
    found = []
    for folder, subs, names in os.walk(root):
        subs[:] = [x for x in subs if not (x.startswith(".") and "-captions-" in x)]  # render scratch
        for name in names:
            p = Path(folder) / name
            if not p.is_symlink() and p.is_file() and wanted(p):
                found.append(p)
    return found


def sha_of(stream) -> str:
    h = hashlib.sha256()
    while block := stream.read(4 << 20):
        h.update(block)
    return h.hexdigest()


def key_for(rel: str, sha: str) -> str:
    p = Path(rel)
    return f"{PREFIX}{(p.parent / f'{p.stem}~{sha[:12]}{p.suffix}').as_posix()}"


def copy_one(s3, path: Path, rel: str) -> tuple | None:
    """Upload one file and read it back. None when it changed meanwhile (next run takes it)."""
    before = path.stat()
    with path.open("rb") as fh:
        sha = sha_of(fh)
    key = key_for(rel, sha)
    there = True
    try:
        s3.head_object(Bucket=BUCKET, Key=key)
    except Exception as exc:
        if getattr(exc, "response", {}).get("ResponseMetadata", {}).get("HTTPStatusCode") != 404:
            raise
        there = False
    if not there:
        s3.upload_file(str(path), BUCKET, key, ExtraArgs={"Metadata": {
            "mtime": f"{before.st_mtime_ns // 10**9}.{before.st_mtime_ns % 10**9:09d}", "sha256": sha}})
    after = path.stat()
    if (after.st_size, after.st_mtime_ns) != (before.st_size, before.st_mtime_ns):
        return None
    back = sha_of(s3.get_object(Bucket=BUCKET, Key=key)["Body"])
    if back != sha:
        raise RuntimeError(f"the copy of {rel} reads back different")
    return rel, before.st_size, before.st_mtime_ns, sha, key, time.time()


def waiting(con: sqlite3.Connection, root: Path, now: float) -> list[tuple[Path, str]]:
    done = {(r, s, m) for r, s, m in con.execute("select rel,size,mtime_ns from copies")}
    last = dict(con.execute("select rel,max(verified_at) from copies group by rel"))
    out = []
    for p in local_files(root):
        rel = p.relative_to(root).as_posix()
        try:
            st = p.stat()
        except FileNotFoundError:
            continue
        if not st.st_size or now - st.st_mtime < SETTLED_S or (rel, st.st_size, st.st_mtime_ns) in done:
            continue
        if p.suffix not in VIDEO and now - last.get(rel, 0) < SMALL_AGAIN_S:
            continue
        out.append((p, rel))
    # what cannot be made again goes first: originals, then edits, then the notes
    return sorted(out, key=lambda x: (x[0].suffix not in VIDEO, "-edited" in x[0].name))


def copy_all(con, s3, root: Path) -> list[str]:
    todo = waiting(con, root, time.time())
    errors: list[str] = []
    if not todo:
        return errors
    log(f"copying {len(todo)} file(s)")
    n = size = 0
    with cf.ThreadPoolExecutor(6) as pool:
        jobs = {pool.submit(copy_one, s3, p, rel): rel for p, rel in todo}
        for job in cf.as_completed(jobs):
            try:
                row = job.result()
            except FileNotFoundError:
                continue  # replaced by a newer render while we worked
            except Exception as exc:
                errors.append(f"{jobs[job]}: {type(exc).__name__} {str(exc)[:160]}")
                continue
            if row is None:
                continue
            con.execute("insert or replace into copies(rel,size,mtime_ns,sha,key,verified_at) "
                        "values(?,?,?,?,?,?)", row)
            con.commit()
            n, size = n + 1, size + row[1]
            if n % 100 == 0:
                log(f"  {n}/{len(todo)} copied and checked, {size / 1e9:.1f} GB")
    log(f"copied and checked {n} file(s), {size / 1e9:.2f} GB; {len(errors)} failed")
    return errors


def card_files() -> list[str]:
    """Every file a Library card needs, from the content engine's own database."""
    sql = ("select storage_path from recording_uploads union select edited_path from recording_uploads "
           "where edited_path is not null")
    r = subprocess.run(["docker", "exec", "tce-db", "psql", "-U", "tce", "-d", "tce", "-At", "-v",
                        "ON_ERROR_STOP=1", "-c", sql], capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise RuntimeError("could not read the Library: " + r.stderr.strip()[:200])
    return [x for x in r.stdout.splitlines() if x]


def download(con, s3, root: Path, rel: str) -> bool:
    row = con.execute("select key,sha,mtime_ns,size from copies where rel=? order by mtime_ns desc limit 1",
                      (rel,)).fetchone()
    if not row:
        return False
    key, sha, mtime_ns, size = row
    st = os.statvfs(root)
    if st.f_bavail * st.f_frsize < size + MIN_FREE:
        raise RuntimeError(f"no room to bring {rel} back")
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    part = target.parent / f".{target.name}.{os.getpid()}.partial"
    try:
        s3.download_file(BUCKET, key, str(part))
        with part.open("rb") as fh:
            if sha_of(fh) != sha:
                raise RuntimeError(f"{rel} came back different")
        os.utime(part, ns=(mtime_ns, mtime_ns))
        if target.is_file() and not target.is_symlink():
            return True  # it reappeared meanwhile: never write over it
        os.replace(part, target)
    finally:
        part.unlink(missing_ok=True)
    return True


def heal(con, s3, root: Path, paths: list[str], first: bool) -> list[str]:
    errors = []
    known = {p for (p,) in con.execute("select path from lost")}
    for raw in paths:
        p = Path(raw)
        if p.is_file() or raw in known:
            continue
        try:
            rel = p.relative_to(root).as_posix()
        except ValueError:
            continue
        if p.is_symlink() and not MOUNT.is_mount():
            errors.append("the R2 mount is down")
            break
        if download(con, s3, root, rel):
            log("put back", rel)
        elif first:
            con.execute("insert or ignore into lost values(?,?)", (raw, time.time()))
        else:
            errors.append(f"a Library card points at a file that is nowhere: {rel}")
    con.commit()
    return errors


def open_files() -> set[str]:
    out = set()
    for fd in Path("/proc").glob("[0-9]*/fd/*"):
        try:
            out.add(os.readlink(fd))
        except OSError:
            pass
    return out


def movable(path: Path, st: os.stat_result, now: float) -> bool:
    """A week-old recording or edit. The small phone preview stays, it plays faster here."""
    return (path.suffix in VIDEO and "preview" not in path.name
            and st.st_size >= OFFLOAD_MIN_BYTES and now - st.st_mtime > OFFLOAD_AFTER_S)


def offload(con, root: Path, mount: Path) -> tuple[int, int]:
    if not mount.is_mount() and "TCE_KEEP_MOUNT" not in os.environ:
        raise RuntimeError("the R2 mount is down, nothing was moved")
    now, busy, n, freed = time.time(), open_files(), 0, 0
    for rel, size, mtime_ns, sha, key in con.execute(
            "select rel,size,mtime_ns,sha,key from copies where offloaded_at is null").fetchall():
        p = root / rel
        if p.is_symlink() or not p.is_file():
            continue
        st = p.stat()
        if (st.st_size, st.st_mtime_ns) != (size, mtime_ns) or not movable(p, st, now):
            continue
        if str(p) in busy or str(p.resolve()) in busy:
            continue
        far = mount / key[len(PREFIX):]
        fst = far.stat()
        with far.open("rb") as fh:
            same = fst.st_size == size and fst.st_mtime_ns == mtime_ns and sha_of(fh) == sha
        if not same:
            raise RuntimeError(f"{rel} does not read the same through the R2 mount, left in place")
        link = p.parent / f".{p.name}.link"
        link.unlink(missing_ok=True)
        link.symlink_to(far)
        os.replace(link, p)
        con.execute("update copies set offloaded_at=? where rel=? and size=? and mtime_ns=?",
                    (time.time(), rel, size, mtime_ns))
        con.commit()
        n, freed = n + 1, freed + size
    return n, freed


def run(move: bool) -> int:
    con, s3 = db(), client()
    first = not con.execute("select 1 from copies limit 1").fetchone()
    paths = card_files()
    errors = heal(con, s3, ROOT, paths, first)
    errors += copy_all(con, s3, ROOT)
    late = [rel for p, rel in waiting(con, ROOT, time.time())
            if p.suffix in VIDEO and p.exists() and time.time() - p.stat().st_mtime > LATE_S]
    if late:
        errors.append(f"{len(late)} recording(s) have waited over two hours for a copy")
    if move and not errors:
        n, freed = offload(con, ROOT, MOUNT)
        if n:
            log(f"moved {n} old video(s) off the server, {freed / 1e9:.2f} GB; a link plays them from R2")
    rows = con.execute("select rel,size,mtime_ns,sha,key from copies order by rel").fetchall()
    s3.put_object(Bucket=BUCKET, Key=INDEX_KEY, ContentType="application/json",
                  Body=json.dumps([dict(zip(("rel", "size", "mtime_ns", "sha256", "key"), r)) for r in rows]))
    for e in errors:
        print("PROBLEM:", e, file=sys.stderr)
    return 1 if errors else 0


def status() -> int:
    con = db()
    n, size, off = con.execute("select count(*),sum(size),count(offloaded_at) from copies").fetchone()
    wait = waiting(con, ROOT, time.time())
    print(f"on R2, read back and matching: {n} file(s), {(size or 0) / 1e9:.2f} GB; {off} play from R2 only")
    print(f"waiting for a copy: {len(wait)} file(s), of them recordings: "
          f"{sum(p.suffix in VIDEO for p, _ in wait)}")
    copied = {str(ROOT / r) for (r,) in con.execute("select distinct rel from copies")}
    paths = card_files()
    lost = {p for (p,) in con.execute("select path from lost")}
    print(f"files Library cards need: {len(paths)}; with a copy: {sum(p in copied for p in paths)}; "
          f"lost before 15 Dec: {sum(p in lost for p in paths)}; "
          f"neither: {sum(p not in copied and p not in lost for p in paths)}")
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["run"]:
        return run(move="--no-move" not in argv)
    if argv == ["status"]:
        return status()
    if len(argv) == 2 and argv[0] == "restore":
        ok = download(db(), client(), ROOT, argv[1])
        print("restored" if ok else "no copy of that on R2")
        return 0 if ok else 1
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
