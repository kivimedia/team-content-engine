"""Weekly evidence, separate from manual searches and from evergreen recipes.

The job is the only writer. The web process just reads one atomic file per workspace.
An editor watches each candidate. A title never proves an opening or a video format.
"""

from __future__ import annotations

from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
import json
import os
import re
from pathlib import Path
import tempfile
import uuid

import httpx

from tce.hooks import discovery_external, formats, library, trending
from tce.hooks.discovery_feed import Focus, collect_week, workspaces
from tce.hooks.discovery_trials import experiments, reason, shortlist, spoken_example

WEEK = timedelta(days=7)
MIN_REVIEW_VIEWS = 100  # Keep very small samples out of the recommendation queue.
RETRY = timedelta(hours=12)
KEEP = timedelta(days=28)


def _now() -> datetime:
    return datetime.now(UTC).replace(microsecond=0)


def _path(ws: uuid.UUID) -> Path:
    return library.store_path(uuid.UUID(str(ws))).with_name("trend-discovery.json")


def _read(ws: uuid.UUID) -> dict:
    try:
        value = json.loads(_path(ws).read_text("utf-8"))
    except FileNotFoundError:
        return {}
    if not isinstance(value, dict) or value.get("workspace") != str(ws):
        raise ValueError("Invalid workspace research file.")
    return value


@contextmanager
def _exclusive(ws: uuid.UUID):
    """OS lock released on exit, even if a cron process is interrupted."""
    folder = _path(ws).parent
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / ".trend-discovery.lock").open("a+b") as f:
        if os.name == "nt":
            import msvcrt

            f.seek(0)
            msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


def _save(ws: uuid.UUID, data: dict) -> None:
    path = _path(ws)
    with tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False) as out:
        tmp = Path(out.name)
        try:
            json.dump({**data, "workspace": str(ws)}, out, ensure_ascii=False)
            out.flush()
            os.fsync(out.fileno())
        except BaseException:
            out.close()
            tmp.unlink(missing_ok=True)
            raise
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _fresh(data: dict, at: datetime) -> bool:
    last = data.get("observed_at")
    return bool(last and timedelta(0) <= at - datetime.fromisoformat(last) < WEEK)


def _prune(data: dict, at: datetime) -> None:
    data["samples"] = [
        s
        for s in data.get("samples", [])
        if timedelta(0) <= at - datetime.fromisoformat(s["observed_at"]) < KEEP
    ]
    data["external"] = discovery_external.recent(data, at, KEEP)
    ids = {s["video_id"] for s in data["samples"]}
    data["reviews"] = {k: v for k, v in data.get("reviews", {}).items() if k in ids}


def _receipt(v: dict) -> dict:
    return dict(
        video_id=v["video_id"],
        title=v["title"],
        channel=v["channel"],
        views=v["views"],
        url="https://youtu.be/" + v["video_id"],
        published_on=v["published_at"][:10],
        observed_on=v["observed_at"][:10],
        observed_at=v["observed_at"],
        published_at=v["published_at"],
    )


def _age(v: dict) -> timedelta:
    return datetime.fromisoformat(v["observed_at"]) - datetime.fromisoformat(v["published_at"])


def _peers(data: dict, row: dict) -> list[dict]:
    """Three distinct earlier uploads at the closest observed ages, never chosen by views."""
    age = _age(row)
    if age < timedelta(hours=12):
        return []
    pool = {}
    for sample in data["samples"]:
        if (
            sample["channel_id"] != row["channel_id"]
            or sample["video_id"] == row["video_id"]
            or sample["published_at"] >= row["published_at"]
            or sample["observed_at"] > row["observed_at"]
            or (sample["seconds"] <= 60) != (row["seconds"] <= 60)
        ):
            continue
        diff = abs(_age(sample) - age)
        vid = sample["video_id"]
        if diff <= age / 4 and (vid not in pool or diff < pool[vid][0]):
            pool[vid] = (diff, sample)
    return [s for _, s in sorted(pool.values(), key=lambda x: (x[0], x[1]["video_id"]))[:3]]


def _observations(data: dict, at: datetime, *, historical: bool) -> list[dict]:
    """One eligible measurement per upload. Older evidence may only corroborate a fresh hit."""
    if not _fresh(data, at):
        return []
    samples = data["samples"]
    early = {(s["video_id"], s["published_at"]) for s in samples if _age(s) < timedelta(hours=12)}
    latest = {}
    for row in samples:
        elapsed = at - datetime.fromisoformat(row["observed_at"])
        if not timedelta(0) <= elapsed < KEEP or historical != (elapsed >= WEEK):
            continue
        vid = row["video_id"]
        if not row["fits"] or historical and vid not in data.get("reviews", {}):
            continue
        # A first look before 12h cannot be compared. Permit its next weekly
        # measurement only if the earlier snapshot of the same upload exists.
        age = _age(row)
        if age > WEEK and (age > timedelta(days=8) or (vid, row["published_at"]) not in early):
            continue
        if vid not in latest or row["observed_at"] > latest[vid]["observed_at"]:
            latest[vid] = row
    found = []
    for row in latest.values():
        review = data.get("reviews", {}).get(row["video_id"])
        peers = _peers(data, row)
        qualifies = len(peers) == 3 and all(row["views"] > p["views"] for p in peers)
        # Once weekly creators can lose the oldest baseline by the next scan.
        # Keep the exact qualified observation date, never extend its lifetime
        # or carry that decision over to a newer measurement of the same clip.
        if historical and review and review.get("qualified_at") == row["observed_at"]:
            qualifies = True
        found.append(
            {
                **_receipt(row),
                "channel_id": row["channel_id"],
                "comparisons": [_receipt(p) for p in peers],
                "exceeds_comparisons": qualifies,
                "eligible_for_review": qualifies and row["views"] >= MIN_REVIEW_VIEWS,
                "review": review,
                "historical": historical,
            }
        )
    return sorted(found, key=lambda x: (x["exceeds_comparisons"], x["views"]), reverse=True)


def _candidates(data: dict, at: datetime) -> list[dict]:
    return _observations(data, at, historical=False)


def _history(data: dict, at: datetime) -> list[dict]:
    return _observations(data, at, historical=True) if data.get("reviews") else []


def _candidate(item: dict) -> bool:
    # A nomination remains a review item until it has its own filming and editing recipe.
    return bool(
        re.fullmatch(r"candidate-[a-z0-9]+(?:-[a-z0-9]+)*", str(item.get("format_id", "")))
        and len(item["format_id"]) <= 64
        and isinstance(item.get("format_name"), str)
        and re.fullmatch(r"[\w][\w ,&'\u2019-]{4,79}", item["format_name"])
        and item["format_name"].strip().casefold()
        not in {f.name.casefold() for f in formats.FORMATS}
    )


def _patterns(rows: list[dict], history: list[dict] | None = None) -> list[dict]:
    groups: dict[str, dict[str, dict]] = {}
    current_ids = {v.get("video_id") for v in rows}
    for v in [*rows, *(history or [])]:
        review = v["review"]
        if v["views"] < MIN_REVIEW_VIEWS or not v["exceeds_comparisons"] or not review:
            continue
        fid = review["format_id"]
        if fid not in formats.BY_ID and not _candidate(review):
            continue
        if v.get("historical") and (fid not in groups or v.get("video_id") in current_ids):
            continue
        group = groups.setdefault(fid, {})
        group.setdefault(
            v["channel_id"], {**{k: val for k, val in v.items() if k != "review"}, **review}
        )
    return [
        {
            "format_id": fid,
            "name": formats.BY_ID[fid].name
            if fid in formats.BY_ID
            else next(iter(examples.values()))["format_name"],
            "candidate": fid not in formats.BY_ID,
            "creators": len(examples),
            "examples": list(examples.values())[:4],
        }
        for fid, examples in groups.items()
        if len(examples) >= 2
    ]


def _status(data: dict, at: datetime) -> dict:
    state = data.get("state", "never")
    if state in {"ok", "partial"} and not _fresh(data, at):
        state = "stale"
    rows = _candidates(data, at)
    history = _history(data, at)
    patterns = _patterns(rows, history)
    external = discovery_external.observations(data, at, KEEP, WEEK)
    suggested = experiments(rows, patterns, external, history)
    detail = data.get("detail") or "No weekly YouTube observations yet."
    if state == "stale":
        detail = "The YouTube scan expired. A fresh search is due."
    elif state == "ok":
        if not rows:
            detail = "No recent YouTube matches for this audience this week."
        elif patterns:
            detail = "TCE found the same reviewed format on multiple channels above earlier comparable uploads."
        elif suggested:
            detail = "These are storytelling experiments. Business results are unmeasured."
        else:
            detail = (
                "Research only. No reviewed format has cleared the comparison on two channels yet."
            )
    return {
        "state": state,
        "last_run_at": data.get("attempt_at"),
        "observed_at": data.get("observed_at"),
        "next_due_at": data.get("next_due_at"),
        "channels": data.get("channels", 0) if _fresh(data, at) else 0,
        "videos": len(rows),
        "matched_channels": len({v["channel_id"] for v in rows}),
        "shortlisted": len(shortlist(rows)),
        "experiments": suggested,
        "external_reviewed": sum(not row["historical"] for row in external),
        "patterns": patterns,
        "detail": detail,
        "reviewed": sum(bool(r["review"]) for r in rows),
        "awaiting_review": sum(
            r["views"] >= MIN_REVIEW_VIEWS and r["exceeds_comparisons"] and not r["review"]
            for r in rows
        ),
    }


def summary(ws: uuid.UUID) -> dict:
    """A local read only. Never calls YouTube or updates a timestamp."""
    try:
        return _status(_read(ws), _now())
    except (ValueError, TypeError, KeyError, OSError):
        return _status({"state": "failed", "detail": "Weekly research could not be read."}, _now())


def signals(ws: uuid.UUID) -> list[dict]:
    """Dated source cards. Keep unreviewed examples clearly separated from patterns."""
    try:
        data = _read(ws)
        at = _now()
        rows = _candidates(data, at)
        verified = {
            e["video_id"] for p in _patterns(rows, _history(data, at)) for e in p["examples"]
        }
    except (ValueError, TypeError, KeyError, OSError):
        return []
    signals = []
    for row in sorted(rows, key=lambda r: r["video_id"] in verified, reverse=True)[:12]:
        confirmed = row["video_id"] in verified
        review = row["review"]
        note = f"YouTube showed {row['views']:,} views on {row['observed_on']}. "
        if review:
            note += f"TCE review. {review['opening']} {review['proof']} {review['next_step']}"
        else:
            note += "Video reference only. The opening and format have not been checked."
        signals.append(
            {
                "id": "weekly-" + row["video_id"],
                "platform": "youtube",
                "region": "Global",
                "kind": "trend" if confirmed else "video_reference",
                "title": row["title"],
                "observed_on": row["observed_on"],
                "expires_on": (datetime.fromisoformat(row["observed_at"]) + WEEK)
                .date()
                .isoformat(),
                "url": row["url"],
                "fits": True,
                "origin": "Weekly YouTube research",
                "observation": note,
            }
        )
    return signals


def review_queue(ws: uuid.UUID) -> list[dict]:
    rows = [v for v in _candidates(_read(ws), _now()) if not v["review"]]
    first = shortlist(rows)
    for v in rows:
        v["shortlisted"] = v["video_id"] in first
        v["research_reason"] = reason(v)
    return sorted(
        rows, key=lambda v: first.index(v["video_id"]) if v["shortlisted"] else len(first)
    )


def review(ws: uuid.UUID, items: list[dict]) -> dict:
    """Only an explicit visual observation on the current evidence can identify a format."""
    with _exclusive(ws):
        data, at = _read(ws), _now()
        available = {v["video_id"]: v for v in _candidates(data, at)}
        if not isinstance(items, list) or not 1 <= len(items) <= 50:
            raise ValueError("Supply 1 to 50 watched videos.")
        reviews = data.setdefault("reviews", {})
        seen = set()
        for item in items:
            if not isinstance(item, dict):
                raise ValueError("Supply one object per reviewed source.")
            vid = item.get("video_id")
            if (
                not isinstance(vid, str)
                or vid not in available
                or vid in seen
                or item.get("observed_at") != available[vid]["observed_at"]
                or item.get("watched") is not True
                or not isinstance(item.get("format_id"), str)
                or (item["format_id"] not in formats.BY_ID and not _candidate(item))
            ):
                raise ValueError(
                    "Use a current video, observation time and known format or named candidate after watching it."
                )
            if _candidate(item) and any(
                r.get("format_id") == item["format_id"]
                and r.get("format_name") != item["format_name"].strip()
                for r in [*reviews.values(), *data.get("external", {}).values()]
            ):
                raise ValueError("Use the same name for repeated observations of this new format.")
            seen.add(vid)
            fields = ("opening", "proof", "next_step")
            if any(
                not isinstance(item.get(k), str)
                or not 8 <= len(item[k].strip()) <= 280
                or "://" in item[k]
                for k in fields
            ):
                raise ValueError(
                    "Describe the opening, visible proof and next step in your own words."
                )
            trial = spoken_example(item["trial_lines"]) if "trial_lines" in item else None
            reviews[vid] = {
                **({"trial_lines": trial} if trial else {}),
                "reviewed_at": at.isoformat(),
                **(
                    {"qualified_at": available[vid]["observed_at"]}
                    if available[vid]["eligible_for_review"]
                    else {}
                ),
                "format_id": item["format_id"],
                **({"format_name": item["format_name"].strip()} if _candidate(item) else {}),
                **{k: item[k].strip() for k in fields},
            }
        _save(ws, data)
        return _status(data, at)


def review_external(ws: uuid.UUID, items: list[dict]) -> dict:
    """Import watched public examples atomically without redating the automated scan."""
    if not any(f.workspace == ws and f.owner for f in workspaces()):
        raise ValueError("External research is restricted to the owner.")
    if not isinstance(items, list) or not 1 <= len(items) <= 50:
        raise ValueError("Supply 1 to 50 watched public examples.")
    with _exclusive(ws):
        data, at = _read(ws), _now()
        entries = discovery_external.recent(data, at, KEEP)
        names = {
            r["format_id"]: r.get("format_name")
            for r in [*data.get("reviews", {}).values(), *entries.values()]
        }
        for item in items:
            row = discovery_external.prepare(item, at, _candidate)
            vid, fid = row["video_id"], row["format_id"]
            if vid in entries and entries[vid] != row:
                raise ValueError("This post was already reviewed. Do not relabel or redate it.")
            if (
                fid not in formats.BY_ID
                and names.setdefault(fid, row["format_name"]) != row["format_name"]
            ):
                raise ValueError("Use a consistent name for this format.")
            entries[vid] = row
        data["external"] = entries
        result = _status(data, at)
        _save(ws, data)
        return result


def refresh(focus: Focus) -> dict:
    """At most once per seven days after success. Failed scans keep original evidence dates."""
    ws = focus.workspace
    with _exclusive(ws):
        data, at = _read(ws), _now()
        if data.get("next_due_at") and at < datetime.fromisoformat(data["next_due_at"]):
            return {**_status(data, at), "skipped": True, "calls": 0}
        _prune(data, at)
        data["attempt_at"] = at.isoformat()
        # A crashed or interrupted worker must not spend the same quota immediately again.
        data.update(
            state="failed",
            detail="Weekly research was interrupted.",
            next_due_at=(at + RETRY).isoformat(),
        )
        _save(ws, data)
        calls = searches = 0
        try:
            key = trending.youtube_key()
            if key:
                with httpx.Client(timeout=12) as http:
                    samples, channels, calls, searches, partial = collect_week(http, key, focus, at)
                data["samples"].extend(samples)
                data.update(
                    state="partial" if partial else "ok",
                    detail="Only part of the weekly search finished." if partial else "",
                    observed_at=at.isoformat(),
                    channels=channels,
                    next_due_at=(at.replace(minute=0, second=0) + WEEK).isoformat(),
                )
            else:
                data["detail"] = "Weekly research needs a YouTube key."
        except (httpx.HTTPError, ValueError, KeyError, TypeError, RuntimeError) as exc:
            data["detail"] = {
                "quota": "YouTube's allowance was reached. TCE will retry later.",
                "refused": "YouTube refused the research request. Check key permissions.",
            }.get(
                trending.failure_state(exc),
                "Weekly research could not finish. TCE will retry later.",
            )
        _save(ws, data)
        return {
            **_status(data, at),
            "calls": calls,
            "searches": searches,
        }
