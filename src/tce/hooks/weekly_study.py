"""Owner-only, read-through creator studies. A YouTube lead is never a visual observation."""

from __future__ import annotations

import asyncio

import json
import os
import re
import tempfile
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from statistics import median
from zoneinfo import ZoneInfo

import httpx

from tce.db.workspace_filter import owner_workspace_ids
from tce.hooks import library, owner_proofs, studio_research, trending
from tce.hooks.catalog import BY_ID
from tce.services.youtube_demand import YT_BASE

LANES = {
    "Software demos": (
        "small business software demo dashboard workflow",
        re.compile(
            r"software|workflow|dashboard|automation|spreadsheet|excel|saas|crm|app demo", re.I
        ),
        "payoff-rewind",
        "Which step does this save me?",
    ),
    "Coaches": (
        "business coaching clients sales tip -sports -soccer -football",
        re.compile(r"coach|client|sales|customer|lead generation|pricing", re.I),
        "comment-answer",
        "Which mistake can I avoid?",
    ),
    "Local services": (
        "local service business before after project pricing",
        re.compile(
            r"before.{0,15}after|project|service|painting|cleaning|balloon|landscap|decor|install",
            re.I,
        ),
        "blind-ab",
        "What changes when I buy the service?",
    ),
}
VID = re.compile(r"[a-zA-Z0-9_-]{11}")
EXPERIMENTS = {
    "mistake-replay": "Show the mistake, pause on it, then replay the correction.",
    "payoff-rewind": "Start on the finished result, then show the step that made it possible.",
    "comment-answer": "Open with one permitted buyer question, then show the answer.",
    "blind-ab": "Show two real options and reveal the verified winner.",
    "beat-the-clock": "Show the time limit, the action and the measured result.",
    "hands-sound-first": "Lead with the real action and its original sound.",
}


def _home(ws: uuid.UUID) -> Path:
    if ws not in owner_workspace_ids():
        raise PermissionError("Owner workspace required")
    return library.store_path(ws).parent / "weekly-hook-study"


def _read(path: Path) -> dict:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}


def _write(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(
        "w", dir=path.parent, encoding="utf-8", delete=False
    ) as handle:
        json.dump(data, handle, ensure_ascii=False, allow_nan=False)
    os.replace(handle.name, path)


def load(ws: uuid.UUID) -> dict:
    return _read(_home(ws) / "recent.json")


def _lead(item: dict, lane: str, now: datetime) -> dict | None:
    """Only short, public, published videos with visible views. Do not infer vertical format."""
    try:
        s = item["snippet"]
        match = re.fullmatch(r"PT(?:(\d+)M)?(?:(\d+)S)?", item["contentDetails"]["duration"])
        if (
            not match
            or item["status"]["privacyStatus"] != "public"
            or not VID.fullmatch(item["id"])
        ):
            return None
        seconds = int(match[1] or 0) * 60 + int(match[2] or 0)
        age = (
            now - datetime.fromisoformat(s["publishedAt"].replace("Z", "+00:00"))
        ).total_seconds() / 3600
        views = int(item["statistics"]["viewCount"])
        if not (4 <= seconds <= 180 and 6 <= age <= 24 * 30):
            return None
        title = str(s["title"])[:160]
        if lane:
            if not LANES[lane][1].search(title) or not trending._shown_in_field(
                {
                    "title": title,
                    "category_id": s.get("categoryId"),
                    "language": s.get("defaultAudioLanguage"),
                }
            ):
                return None
            if age > 168:
                return None
        return dict(
            id=item["id"],
            channel_id=s["channelId"],
            title=title,
            channel=s["channelTitle"][:120],
            hours=round(age, 2),
            seconds=seconds,
            views=views,
            lane=lane,
            embeddable=item["status"].get("embeddable") is True,
        )
    except (ValueError, KeyError, TypeError):
        return None


def baseline(video: dict, others: list[dict]) -> dict:
    comparable = {
        row["id"]: row["views"] / row["hours"]
        for row in others
        if row["id"] != video["id"]
        and row["channel_id"] == video["channel_id"]
        and 6 <= row["hours"] <= 720
        and 0.5 * video["seconds"] <= row["seconds"] <= min(180, 2 * video["seconds"])
    }
    typical = median(comparable.values()) if len(comparable) >= 3 else None
    speed = video["views"] / video["hours"]
    return {
        "sample": len(comparable),
        "views_per_hour": round(speed, 2),
        "typical_per_hour": round(typical, 2) if typical else None,
        "multiple": round(speed / typical, 2) if typical else None,
    }


def suggestion(title: str, lane: str) -> str:
    for pattern, hook in [
        (r"mistake|avoid|wrong", "mistake-replay"),
        (r"\bvs\b|versus|which one|comparison", "blind-ab"),
        (r"before.{0,18}after|result|transformation", "payoff-rewind"),
        (r"how long|in \d+ seconds", "beat-the-clock"),
        (r"asmr", "hands-sound-first"),
    ]:
        if re.search(pattern, title, re.I):
            return hook
    return LANES[lane][2]


async def collect(key: str, now: datetime) -> list[dict]:
    """Three search calls, one video batch, one channels call and at most 6 playlists + 3 batches."""
    async with httpx.AsyncClient(
        timeout=httpx.Timeout(8, connect=4), headers={"X-Goog-Api-Key": key}
    ) as client:

        async def items(resource: str, **params):
            resp = await client.get(f"{YT_BASE}/{resource}", params=params)
            resp.raise_for_status()
            return resp.json().get("items", [])

        async def stats(ids: list[str]) -> list[dict]:
            result = []
            for start in range(0, len(ids), 50):
                result.extend(
                    await items(
                        "videos",
                        id=",".join(ids[start : start + 50]),
                        part="snippet,statistics,contentDetails,status",
                    )
                )
            return result

        queries = {}
        for lane, (query, *_) in LANES.items():
            for hit in await items(
                "search",
                part="snippet",
                type="video",
                videoDuration="short",
                q=query,
                maxResults=12,
                relevanceLanguage="en",
                order="viewCount",
                publishedAfter=(now - timedelta(days=7)).isoformat(timespec="seconds"),
            ):
                vid = hit.get("id", {}).get("videoId", "")
                if VID.fullmatch(vid):
                    queries.setdefault(vid, lane)
        leads = [
            v
            for item in await stats(list(queries))
            if item.get("id") in queries and (v := _lead(item, queries[item["id"]], now))
        ]
        leads.sort(key=lambda v: v["views"] / v["hours"], reverse=True)
        picked = {}
        for lane in LANES:
            for row in leads:
                if row["lane"] == lane and row["channel_id"] not in picked:
                    picked[row["channel_id"]] = row
                    if sum(r["lane"] == lane for r in picked.values()) == 2:
                        break
        if not picked:
            return []
        previous = {}
        for channel in await items("channels", part="contentDetails", id=",".join(picked)):
            playlist = channel.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads")
            if not playlist:
                continue
            try:
                recent = await items(
                    "playlistItems", part="contentDetails", playlistId=playlist, maxResults=24
                )
            except httpx.HTTPStatusError as exc:
                if exc.response.status_code == 404:
                    continue
                raise
            for row in recent:
                vid = row.get("contentDetails", {}).get("videoId", "")
                if VID.fullmatch(vid):
                    previous[vid] = True
        history = [v for item in await stats(list(previous)) if (v := _lead(item, "", now))]
    result = []
    for video in picked.values():
        result.append(
            {
                **video,
                **baseline(video, history),
                "hook": suggestion(video["title"], video["lane"]),
                "question": LANES[video["lane"]][3],
            }
        )
    return sorted(result, key=lambda v: (v["multiple"] or 0, v["views_per_hour"]), reverse=True)


def example() -> dict:
    """Offline dry-run example. Never persisted by the production collector."""
    return {
        "id": "kTstVideo01",
        "title": "Example dashboard demo",
        "lane": "Software demos",
        "channel": "Offline fixture",
        "question": LANES["Software demos"][3],
        "hook": "payoff-rewind",
        "views": 480,
        "hours": 24,
        "seconds": 60,
        "embeddable": False,
        "multiple": 2,
        "sample": 5,
        "views_per_hour": 20,
        "typical_per_hour": 10,
    }


async def run_week(ws: uuid.UUID, now: datetime) -> dict:
    """One scheduled caller, externally locked. Reserve the attempt before using any quota."""
    dest = _home(ws) / "recent.json"
    last = load(ws)
    week = now.astimezone(ZoneInfo("Asia/Jerusalem")).strftime("%G-W%V")
    if last.get("week") == week and last.get("state") in {"ok", "empty"}:
        return {"state": "cached", "week": week}
    if last.get("attempt") and now - datetime.fromisoformat(last["attempt"]) < trending.FRESH_FOR:
        return {"state": "cached", "week": week}
    state = {**last, "attempt": now.isoformat(), "state": "checking", "week": week}
    _write(dest, state)
    key = trending.youtube_key()
    if not key:
        state["state"] = "no_key"
    else:
        try:
            results = await asyncio.wait_for(collect(key, now), timeout=75)
        except (httpx.HTTPError, OSError, ValueError, RuntimeError) as exc:
            state["state"] = trending.failure_state(exc)
        else:
            state["state"] = "ok" if results else "empty"
            if results:
                state.update(videos=results, observed=now.date().isoformat())
    _write(dest, state)
    return {
        "state": state["state"],
        "week": week,
        "saved": len(state.get("videos", [])),
        "observed": state.get("observed"),
    }


async def prototypes(ws: uuid.UUID) -> dict:
    _home(ws)
    result = {}
    for hook, experiment in EXPERIMENTS.items():
        proof = await owner_proofs.read(ws, hook)
        result[hook] = {
            "version": proof.version if proof else None,
            "name": BY_ID[hook].name,
            "experiment": experiment,
            "preview": proof.card(hook)["edited_url"] if proof else None,
            "footage": proof.source_label if proof else None,
        }
    return result


def _sample_path(ws: uuid.UUID, video_id: str) -> Path:
    if not VID.fullmatch(video_id) or not any(
        v["id"] == video_id for v in load(ws).get("videos", [])
    ):
        raise ValueError("Choose a video from the current creator study.")
    return _home(ws) / f"{video_id}.json"


def prepare_sample(ws: uuid.UUID, video_id: str, clip: Path, line: str) -> None:
    """Only authorised local clips can be analysed. No edits or downloads of remote video."""
    from tce.hooks.study_clip import analyse

    path = _sample_path(ws, video_id)
    analysis = analyse(clip, line)
    analysis["at"] = datetime.now(UTC).isoformat()
    _write(path, analysis)


def entries(ws: uuid.UUID) -> list[dict]:
    saved = load(ws)
    results = []
    for v in saved.get("videos", []):
        path = _sample_path(ws, v["id"])
        sample = _read(path)
        review = _read(path.with_name(f"{v['id']}.review.json"))
        row = {**v, "sample": sample, "review": review}
        if sample.get("first_line"):
            row["hook"] = suggestion(sample["first_line"], v["lane"])
        results.append(row)
    return results


async def approve(ws: uuid.UUID, video_id: str, body: dict, trials: list[dict]) -> dict:
    """Require measured visual notes and a real matching recorded edit. This never publishes."""
    path = _sample_path(ws, video_id)
    lead = next(v for v in load(ws)["videos"] if v["id"] == video_id)
    hook = body["hook"]
    if hook not in EXPERIMENTS:
        raise ValueError("Choose a supported opening.")
    if not lead["embeddable"] and not path.is_file():
        raise ValueError("The opening is unverified. A permitted video is needed for review.")
    if not all(body.get(k) is True for k in ("checked_muted", "checked_sound", "checked_mobile")):
        raise ValueError(
            "Watch the source muted and with sound, then check the prototype on a phone."
        )
    if not all(
        str(body.get(k) or "").strip()
        for k in ("zero", "one", "three", "line", "question", "effort", "audio")
    ):
        raise ValueError("Complete the opening observations before saving.")
    trial = next(
        (
            t
            for t in trials
            if t["hook_id"] == hook
            and t["render_ref"] == body["render_ref"]
            and str(t["upload_id"]) == body["upload_id"]
        ),
        None,
    )
    if not trial:
        raise ValueError("A completed trial of this opening is required.")
    proof = await owner_proofs.read(ws, hook)
    if not proof:
        raise ValueError("The prototype on your footage is unavailable.")
    if proof.version != body["prototype_version"]:
        raise ValueError("The prototype has changed. Check the current version on your phone.")
    observation = (
        f"{BY_ID[hook].name}. 0s {body['zero']} · 1s {body['one']} · 3s {body['three']}. "
        f"Sound {body['audio']}. Buyer asks {body['question']}. Effort {body['effort']}."
    )
    signal = await studio_research.import_signal(
        ws,
        {
            "kind": "evergreen",
            "platform": "youtube",
            "region": "Global",
            "url": f"https://youtu.be/{video_id}",
            "title": lead["title"],
            "observation": observation,
            "observed_on": studio_research._day().isoformat(),
        },
    )
    review = {
        **body,
        "signal_id": signal["id"],
        "at": datetime.now(UTC).isoformat(),
        "source": lead,
        "prototype_version": proof.version,
    }
    _write(path.with_name(f"{video_id}.review.json"), review)
    return review
