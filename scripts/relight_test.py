#!/usr/bin/env python3
"""Lighting test for sunny scenes (T-27572, asked by Angel for Jennifer's videos).

Finds the sunniest scenes of one library video, asks Gemini Omni to relight them (soften the
sun glare, keep everything else), and writes side-by-side clips: original left, relit right.

    python3 scripts/relight_test.py --title "If checking your system is a chore"         # free
    python3 scripts/relight_test.py --title "If checking your system is a chore" --go    # paid

Without --go nothing is sent to Google: it prints the scenes it picked and the estimated cost.
With --go it spends at most --cap dollars (default 5): the estimate is checked before every
scene and the run stops before a scene that could pass the cap. The key comes from TCE's own
settings (TCE_BACKDROP_KEY in the environment wins), never from the command line.

Output goes to ./relight-test/: scene<N>_compare.mp4 for each relit scene and report.json with
the picks, the measured glare and what each call actually cost.

A video can be given by file instead of title with --video <path> (the dry run needs no
database then).
"""

from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

PROMPT = (
    "Relight this video only. The sun is too harsh: soften the glare and the blown-out "
    "highlights on the face, skin and background so it looks like bright open shade or an "
    "overcast day, with natural skin tones and detail back in the bright areas. Keep "
    "everything else exactly the same: the person, their face, expression, mouth movement, "
    "clothes, the camera framing and motion, the background objects and the timing. Do not "
    "add or remove anything."
)
MODEL_DEFAULT = "gemini-omni-1.2-flash"
SCENE_CUT = 0.25
CLIP_LUMA = 235


def run(cmd: list[str]) -> str:
    return subprocess.run(cmd, check=True, capture_output=True, text=True).stdout


def duration(path: Path) -> float:
    out = run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(path)])
    return float(out.strip())


def find_video(title: str, out_dir: Path) -> tuple[Path, dict]:
    """The library video whose title contains ``title``, read from TCE's own database."""
    import asyncio

    from sqlalchemy import text

    from tce.db.session import async_session  # type: ignore

    async def lookup():
        async with async_session() as s:
            return (
                await s.execute(
                    text(
                        "select u.id::text, c.title, u.storage_path from recording_uploads u "
                        "join topic_candidates c on c.id = u.candidate_id "
                        "where c.title ilike :t order by u.created_at desc limit 5"
                    ),
                    {"t": f"%{title}%"},
                )
            ).all()

    rows = asyncio.run(lookup())
    if not rows:
        raise SystemExit(f"no video with a title like: {title}")
    vid, full_title, file_path = rows[0]
    return Path(file_path), {"upload_id": vid, "title": full_title}


def scan(path: Path, work: Path) -> list[dict]:
    """Every scene with its share of blown-out pixels, from a small grayscale copy at 2 fps."""
    w, h = 135, 240
    raw = subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vf", f"fps=2,scale={w}:{h},format=gray", "-f", "rawvideo", "-"],
        check=True,
        capture_output=True,
    ).stdout
    n = w * h
    frames = len(raw) // n
    clip = [sum(1 for b in raw[i * n : (i + 1) * n] if b >= CLIP_LUMA) / n for i in range(frames)]
    mean = [sum(raw[i * n : (i + 1) * n]) / n for i in range(frames)]
    cuts_file = work / "cuts.txt"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-i", str(path), "-vf",
         f"scale={w}:{h},select='gt(scene,{SCENE_CUT})',metadata=print:file={cuts_file}", "-an", "-f", "null", "-"],
        check=True,
        capture_output=True,
    )
    cuts = [float(m.group(1)) for m in re.finditer(r"pts_time:([\d.]+)", cuts_file.read_text())]
    total = duration(path)
    bounds = [0.0, *cuts, total]
    scenes: list[list[float]] = []
    for a, b in zip(bounds, bounds[1:]):
        if scenes and b - a < 1.0:
            scenes[-1][1] = b
        else:
            scenes.append([a, b])
    out = []
    for k, (a, b) in enumerate(scenes, 1):
        idx = [i for i in range(frames) if a <= i / 2 < b] or [min(int(a * 2), frames - 1)]
        out.append({
            "scene": k, "start": round(a, 2), "end": round(b, 2), "secs": round(b - a, 2),
            "blown_out_pct": round(100 * sum(clip[i] for i in idx) / len(idx), 2),
            "mean_luma": round(sum(mean[i] for i in idx) / len(idx), 1),
        })
    return out


def pick(scenes: list[dict], count: int, max_secs: float, min_secs: float) -> list[dict]:
    long_enough = [s for s in scenes if s["secs"] >= min_secs]
    best = sorted(long_enough, key=lambda s: -s["blown_out_pct"])[:count]
    for s in best:
        s["test_start"] = s["start"]
        s["test_secs"] = round(min(s["secs"], max_secs), 2)
    return sorted(best, key=lambda s: s["start"])


def key_from_settings() -> str:
    key = os.environ.pop("TCE_BACKDROP_KEY", "")
    if key:
        return key
    from tce.settings import settings  # type: ignore

    return str(getattr(settings, "production_backdrop_key", "") or "")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument("--title")
    src.add_argument("--video")
    ap.add_argument("--go", action="store_true", help="send the picked scenes to Google (paid)")
    ap.add_argument("--cap", type=float, default=5.0, help="dollars, hard stop")
    ap.add_argument("--scenes", type=int, default=3)
    ap.add_argument("--max-secs", type=float, default=6.0)
    ap.add_argument("--min-secs", type=float, default=2.0)
    ap.add_argument("--resolution", default="1080p", choices=["720p", "1080p", "4k"])
    ap.add_argument("--model", default="")
    ap.add_argument("--out", default="relight-test")
    a = ap.parse_args()

    from tce.production.backdrop import omni

    out = Path(a.out).resolve()
    out.mkdir(parents=True, exist_ok=True)
    if a.video:
        path, meta = Path(a.video), {"file": a.video}
    else:
        path, meta = find_video(a.title, out)
    scenes = scan(path, out)
    picks = pick(scenes, a.scenes, a.max_secs, a.min_secs)
    estimate = round(sum(omni.estimate_usd(p["test_secs"], a.resolution) + omni.LOOK_USD for p in picks), 4)
    report = {"video": meta, "scenes_found": len(scenes), "picked": picks,
              "resolution": a.resolution, "cap_usd": a.cap, "estimate_usd": estimate,
              "prompt": PROMPT, "results": [], "actual_usd": 0.0}
    print(f"video: {meta}  ({len(scenes)} scenes)")
    for p in picks:
        print(f"  scene {p['scene']}: {p['test_start']:.1f}s for {p['test_secs']:.1f}s, "
              f"{p['blown_out_pct']:.1f}% blown out")
    print(f"estimated cost: ${estimate:.2f} (cap ${a.cap:.2f})")
    if not a.go:
        (out / "report.json").write_text(json.dumps(report, indent=1))
        print("dry run: nothing sent to Google. Add --go to run it.")
        return 0
    if estimate > a.cap:
        print("the estimate is over the cap: nothing sent")
        return 3
    if a.model:
        model = a.model
    else:
        try:
            from tce.settings import settings  # type: ignore

            model = getattr(settings, "production_backdrop_model", "") or MODEL_DEFAULT
        except Exception:  # noqa: BLE001
            model = MODEL_DEFAULT
    api = omni.Api(key_from_settings())
    spent = 0.0
    for p in picks:
        n = p["scene"]
        guess = omni.estimate_usd(p["test_secs"], a.resolution)
        if spent + guess > a.cap:
            report["results"].append({"scene": n, "skipped": "would pass the cap"})
            break
        clip = out / f"scene{n}_original.mp4"
        relit = out / f"scene{n}_relit.mp4"
        run(["ffmpeg", "-y", "-v", "error", "-ss", str(p["test_start"]), "-i", str(path), "-t", str(p["test_secs"]),
             "-c:v", "libx264", "-crf", "18", "-c:a", "aac", str(clip)])
        try:
            uri = api.upload(clip, "video/mp4")
            usage = api.edit(uri, [], PROMPT, model=model, resolution=a.resolution, out=relit)
        except omni.OmniError as exc:
            report["results"].append({"scene": n, "error": str(exc)[:200]})
            print(f"scene {n}: the model did not answer ({str(exc)[:120]})")
            continue
        cost = omni.cost_usd(usage) or guess
        spent += cost
        compare = out / f"scene{n}_compare.mp4"
        run(["ffmpeg", "-y", "-v", "error", "-i", str(clip), "-i", str(relit), "-filter_complex",
             "[0:v]scale=540:960,setsar=1[l];[1:v]scale=540:960,setsar=1[r];[l][r]hstack=inputs=2[v]",
             "-map", "[v]", "-map", "0:a?", "-shortest", "-c:v", "libx264", "-crf", "20", "-c:a", "aac",
             str(compare)])
        report["results"].append({"scene": n, "cost_usd": cost, "usage": usage, "compare": compare.name})
        print(f"scene {n}: relit, ${cost:.3f}, {compare.name}")
    report["actual_usd"] = round(spent, 4)
    (out / "report.json").write_text(json.dumps(report, indent=1))
    print(f"done: ${spent:.2f} spent, files in {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
