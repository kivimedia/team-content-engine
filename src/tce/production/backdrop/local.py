"""Composite a location plate behind the speaker with the existing free Creatorz person model.

This runs in the isolated video-engine Python. Flow is measured in the original shot, outside
the foreground mask. The original voice track never enters the picture compositor.
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import re
import subprocess
import tempfile
from functools import lru_cache
from pathlib import Path

from . import clips, looks, scenes


def plates(folder: str | Path | None) -> dict[str, Path]:
    """Only offer plates installed beside the looks approved for this workspace."""
    if folder is None:
        return {}
    root = Path(folder)
    try:
        return _registered(root, root.stat().st_mtime_ns, (root / looks.FILE).stat().st_mtime_ns)
    except OSError:
        return {}


@lru_cache(maxsize=64)
def _registered(root: Path, _folder_stamp: int, _looks_stamp: int) -> dict[str, Path]:
    found = looks.load(root)
    if not found:
        return {}
    return {
        look.id: file
        for look in found.looks
        if Path(look.id).name == look.id and (file := root / (look.id + ".webp")).is_file()
    }


def _session():
    from rembg import new_session

    # Use the installed Creatorz model with the CPU budget of one video worker.
    os.environ.setdefault("OMP_NUM_THREADS", "4")
    return new_session("u2net_human_seg", providers=["CPUExecutionProvider"])


# 7-Dec (Ziv: "they don't look good. they must look very seamless"): the plate is made to
# look like it was filmed by the same phone in the same moment, and the speaker's outline
# sits in it like a real edge. Each step is a pure function with its own test.
ANALYSIS_PX = 360  # long side the person model and the flow work at (was 300)
MATTE_HZ = 10  # person model runs this many times a second; flow carries the matte between
TIGHTEN = 0.08  # the matte's faint outer fringe still holds the old background: cut it off
WRAP = 0.30  # how much of the new place's light falls on the speaker's outline
COLOUR = 0.8  # how far the plate's color and light move toward the real shot's (0..1)
FOLLOW = (0.8, 1.25)  # the exposure follow never brightens or darkens the plate past this


def guided(guide, p, radius: int, eps: float = 1e-3):
    """He's guided filter: ``p`` (a soft matte, 0..1) snapped to the edges of ``guide`` (gray
    0..1), so the outline follows hair and shoulders instead of a blurry upscaled blob."""
    import cv2
    import numpy as np

    size = (2 * radius + 1, 2 * radius + 1)

    def mean(x):
        return cv2.boxFilter(x, -1, size)

    guide = guide.astype(np.float32)
    p = p.astype(np.float32)
    mi, mp = mean(guide), mean(p)
    a = (mean(guide * p) - mi * mp) / (mean(guide * guide) - mi * mi + eps)
    b = mp - a * mi
    return np.clip(mean(a) * guide + mean(b), 0.0, 1.0)


def refine(matte, frame, tighten: float = TIGHTEN):
    """The small matte at full size: snapped to the frame's edges at half size, its fringe
    cut, then a one-pixel feather so no edge is hard."""
    import cv2
    import numpy as np

    h, w = frame.shape[:2]
    hw, hh = max(16, w // 2), max(16, h // 2)
    gray = cv2.cvtColor(cv2.resize(frame, (hw, hh), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
    soft = cv2.resize(matte.astype(np.float32), (hw, hh), interpolation=cv2.INTER_LINEAR)
    snapped = guided(gray.astype(np.float32) / 255.0, soft, max(2, round(max(hw, hh) / 120)))
    snapped = np.clip((snapped - tighten) / (1.0 - 2 * tighten), 0.0, 1.0)
    full = cv2.resize(snapped, (w, h), interpolation=cv2.INTER_LINEAR)
    return cv2.GaussianBlur(full, (0, 0), 0.8)


def match_colour(plate, reference, strength: float = COLOUR):
    """The plate's light, contrast and color moved toward ``reference`` (the real background
    pixels, N x 3 BGR): a photo from another day reads as this walk, this sky, this phone."""
    import cv2
    import numpy as np

    reference = np.asarray(reference, dtype=np.uint8).reshape(-1, 1, 3)
    if len(reference) < 500:
        return plate
    lab = cv2.cvtColor(plate, cv2.COLOR_BGR2LAB).astype(np.float32)
    ref = cv2.cvtColor(reference, cv2.COLOR_BGR2LAB).astype(np.float32).reshape(-1, 3)
    flat = lab.reshape(-1, 3)
    pm, ps = flat.mean(0), flat.std(0) + 1e-3
    rm, rs = ref.mean(0), ref.std(0) + 1e-3
    want_m = pm + strength * (rm - pm)
    want_s = ps * (1.0 + strength * (rs / ps - 1.0))
    out = (lab - pm) / ps * want_s + want_m
    return cv2.cvtColor(np.clip(out, 0, 255).astype(np.uint8), cv2.COLOR_LAB2BGR)


def sharpness(gray, mask=None) -> float:
    import cv2
    import numpy as np

    lap = cv2.Laplacian(gray.astype(np.float32), cv2.CV_32F)
    seen = lap[mask] if mask is not None else lap
    return float(seen.var()) if seen.size else 0.0


def soften_to(plate, target: float):
    """A phone's background is never as crisp as a still photo: blur the plate until it is no
    sharper than the real background was."""
    import cv2

    out = plate
    for sigma in (0.0, 0.7, 1.2, 1.8, 2.6, 3.6):
        out = plate if not sigma else cv2.GaussianBlur(plate, (0, 0), sigma)
        if sharpness(cv2.cvtColor(out, cv2.COLOR_BGR2GRAY)) <= target * 1.15:
            break
    return out


def grain(gray, mask=None) -> float:
    """The sensor noise in a picture, as a standard deviation (0-255)."""
    import cv2
    import numpy as np

    g = gray.astype(np.float32)
    high = g - cv2.GaussianBlur(g, (0, 0), 1.2)
    seen = high[mask] if mask is not None else high
    return float(1.4826 * np.median(np.abs(seen))) if seen.size else 0.0


def light_wrap(frame, background, alpha, strength: float = WRAP):
    """The new place's light on the inside of the speaker's outline, as real light falls."""
    import cv2
    import numpy as np

    h, w = alpha.shape[:2]
    sw, sh = max(8, w // 4), max(8, h // 4)
    glow = cv2.resize(
        cv2.GaussianBlur(cv2.resize(background, (sw, sh), interpolation=cv2.INTER_AREA), (0, 0), max(1.0, sw / 90)),
        (w, h), interpolation=cv2.INTER_LINEAR,
    ).astype(np.float32)
    outside = cv2.resize(
        cv2.GaussianBlur(cv2.resize(1.0 - alpha, (sw, sh), interpolation=cv2.INTER_AREA), (0, 0), max(1.0, sw / 110)),
        (w, h), interpolation=cv2.INTER_LINEAR,
    )
    weight = (strength * outside * alpha)[:, :, None]
    return frame.astype(np.float32) * (1.0 - weight) + glow * weight


def blend(frame, background, alpha):
    """Speaker over plate, with the light wrap. All float, one rounding at the end."""
    import numpy as np

    lit = light_wrap(frame, background, alpha)
    a = alpha[:, :, None]
    return (lit * a + background.astype(np.float32) * (1.0 - a)).clip(0, 255).astype(np.uint8)


def _rembg_cutout(session):
    from PIL import Image
    from rembg import remove
    import cv2
    import numpy as np

    def cutout(small_bgr):
        rgb = Image.fromarray(cv2.cvtColor(small_bgr, cv2.COLOR_BGR2RGB))
        return np.asarray(remove(rgb, session=session, only_mask=True), dtype=np.float32) / 255.0

    return cutout


def _composite(source, target, plate, fps, expected, session, say, cutout=None):
    import cv2
    import numpy as np
    from PIL import Image

    cutout = cutout or _rembg_cutout(session)
    capture = cv2.VideoCapture(str(source))
    w = int(capture.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(capture.get(cv2.CAP_PROP_FRAME_HEIGHT))
    if min(w, h) < 8:
        capture.release()
        raise clips.ClipError("the scene could not be decoded")
    with Image.open(plate) as photo:
        backdrop = cv2.cvtColor(np.asarray(photo.convert("RGB")), cv2.COLOR_RGB2BGR)
    scale = 1.13 * max(w / backdrop.shape[1], h / backdrop.shape[0])
    backdrop = cv2.resize(backdrop, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA if scale < 1 else cv2.INTER_CUBIC)
    bh, bw = backdrop.shape[:2]
    sw = max(32, round(w * min(1, ANALYSIS_PX / max(w, h))))
    sh = max(32, round(h * min(1, ANALYSIS_PX / max(w, h))))
    yy, xx = np.indices((sh, sw), dtype=np.float32)
    prev = matte = None
    dx = dy = 0.0
    angle = log_scale = 0.0
    sampled = useful = 0
    looked = False  # the plate is matched to this scene once, on its first frame
    base_light = gain = 1.0
    noise = 0.0
    rng = np.random.default_rng(expected)
    encoder = subprocess.Popen(
        [
            "ffmpeg", "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgr24",
            "-s", f"{w}x{h}", "-r", str(fps), "-i", "-", "-an", "-g", str(fps),
            *clips._X264, str(target),
        ],
        stdin=subprocess.PIPE,
    )
    try:
        for i in range(expected):
            ok, frame = capture.read()
            if not ok:
                raise clips.ClipError("the scene ended before its last frame")
            small = cv2.resize(frame, (sw, sh), interpolation=cv2.INTER_AREA)
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            reset = prev is None or cv2.absdiff(prev, gray).mean() > 45
            if reset:
                dx = dy = angle = log_scale = 0.0
            else:
                # Backward flow maps this frame to its predecessor, including the speaker.
                flow = cv2.calcOpticalFlowFarneback(gray, prev, None, 0.5, 3, 15, 3, 5, 1.2, 0)
                matte = cv2.remap(
                    matte, xx + flow[:, :, 0], yy + flow[:, :, 1], cv2.INTER_LINEAR,
                    borderMode=cv2.BORDER_REPLICATE,
                )
                eligible = matte[::5, ::5] < 0.12
                samples = flow[::5, ::5][eligible]
                if len(samples) >= 20:
                    current = np.stack((xx[::5, ::5], yy[::5, ::5]), axis=-1)[eligible]
                    prev_xy = current + samples
                    motion, _ = cv2.estimateAffinePartial2D(
                        prev_xy, current, method=cv2.RANSAC, ransacReprojThreshold=1.5
                    )
                    shift = -np.median(samples, axis=0)
                    if motion is not None:
                        centre = np.array([sw / 2, sh / 2])
                        shift = motion[:, :2] @ centre + motion[:, 2] - centre
                        zoom = math.hypot(motion[0, 0], motion[1, 0])
                        if 0.92 < zoom < 1.08:
                            log_scale = float(np.clip(0.99 * log_scale + math.log(zoom), -0.025, 0.065))
                        rotation = math.degrees(math.atan2(motion[0, 1], motion[0, 0]))
                        angle = float(np.clip(0.98 * angle + rotation, -2, 2))
                    dx = float(np.clip(0.985 * dx + shift[0] * w / sw, -0.035 * w, 0.035 * w))
                    dy = float(np.clip(0.985 * dy + shift[1] * h / sh, -0.035 * h, 0.035 * h))
            if reset or i % max(1, round(fps / MATTE_HZ)) == 0:
                fresh = np.asarray(cutout(small), dtype=np.float32)
                coverage = float(np.mean(fresh > 0.5))
                if not 0.025 <= coverage <= 0.96:
                    raise clips.ClipError("the subject could not be separated clearly")
                matte = fresh if reset else 0.85 * fresh + 0.15 * matte
                sampled += 1
            alpha = refine(matte, frame)
            behind = alpha < 0.05
            real_bg = frame[behind]
            if not looked and len(real_bg) >= 500:
                # This walk's light, color, softness and grain, taken from the real background.
                full_gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
                backdrop = match_colour(backdrop, real_bg[:: max(1, len(real_bg) // 20000)])
                backdrop = soften_to(backdrop, sharpness(full_gray, behind))
                noise = max(0.0, grain(full_gray, behind) - grain(cv2.cvtColor(backdrop, cv2.COLOR_BGR2GRAY)))
                base_light = float(real_bg.mean()) or 1.0
                looked = True
            elif looked and len(real_bg) >= 500:
                # The phone's exposure moves as he walks into sun or shade: the plate moves with it.
                now = float(np.clip(real_bg.mean() / base_light, *FOLLOW))
                gain = 0.85 * gain + 0.15 * now
            transform = cv2.getRotationMatrix2D((bw / 2, bh / 2), angle, math.exp(log_scale))
            transform[:, 2] += (w / 2 - bw / 2 + dx, h / 2 - bh / 2 + dy)
            background = cv2.warpAffine(backdrop, transform, (w, h), borderMode=cv2.BORDER_REPLICATE)
            if gain != 1.0 or noise > 0.3:
                lit = background.astype(np.float32) * gain
                if noise > 0.3:
                    lit += rng.normal(0.0, noise, lit.shape[:2]).astype(np.float32)[:, :, None]
                background = lit.clip(0, 255).astype(np.uint8)
            if i % max(1, fps) == 0:
                area = alpha < 0.1
                if area.any() and cv2.absdiff(frame, background)[area].mean() > 8:
                    useful += 1
            encoder.stdin.write(blend(frame, background, alpha).tobytes())
            prev = gray
            if i % max(1, fps * 2) == 0:
                say(f"New Places: drawing frame {i + 1} of {expected}")
        if not sampled or not useful:
            raise clips.ClipError("the background change was too small to see")
    finally:
        capture.release()
        try:
            encoder.stdin.close()
        finally:
            code = encoder.wait()
    if code:
        raise clips.ClipError("the background scene could not be encoded")


def render(plan, edit, hidden, cfg, say=print):
    from .step import frame_spans

    work = Path(plan["work"])
    base = work / "base.mp4"
    fps = int(edit["fps"])
    spans = frame_spans(edit["shots"], fps)
    files = plates(cfg["looks_dir"])
    report = {
        "version": 2,
        "method": "local",
        "available_places": len(files),
        "asked": 0,
        "changed": 0,
        "cost_usd": 0,
        "scenes": [],
        "note": "",
    }
    if not files:
        report["note"] = "This workspace has no prepared local scenery"
        return report
    times = clips.frame_times(base)
    if not spans or spans[-1][1] != len(times):
        raise clips.ClipError("the cut does not match its actual frames")
    src = Path(plan["source"])
    t = src.stat()
    cut = hashlib.sha256(
        json.dumps(
            [
                src.name,
                t.st_size,
                t.st_mtime_ns,
                fps,
                plan.get("grade"),
                [
                    [s.get(k) for k in ("src_in", "src_out", "crop", "follow", "scale", "gamma")]
                    for s in edit["shots"]
                ],
            ],
            sort_keys=True,
            default=str,
        ).encode()
    ).hexdigest()[:24]
    choices = list(files)
    rows = scenes.natural_runs(spans, fps, choices, hidden, int(cfg.get("start_look", 0)))
    cache = Path(cfg["cache_dir"]) / "local-v3"  # 7-Dec: the seamless compositor redraws every scene
    cache.mkdir(parents=True, exist_ok=True)
    swaps = []
    session = None
    for index, group in enumerate(rows):
        a, b = group["start"], group["end"]
        scene_id = f"{cut}-{a}-{b}"
        revision = int(cfg.get("scene_redos", {}).get(scene_id, 0))
        look = group["look"]
        if revision:
            prior = choices.index(look) if look in choices else -1
            look = choices[(prior + revision) % len(choices)]
        row = {
            "index": index,
            "shots": group["shots"],
            "scene_id": scene_id,
            "start_s": round(a / fps, 3),
            "end_s": round(b / fps, 3),
            "result": "real",
            "look": look,
            "revision": revision,
        }
        report["scenes"].append(row)
        if look is None:
            continue
        report["asked"] += 1
        fingerprint = hashlib.sha256(files[look].read_bytes()).hexdigest()[:12]
        target = cache / f"{scene_id}-{fingerprint}.mkv"
        try:
            cached = target.is_file() and clips.info(target)["frames"] == b - a
            if not cached:
                with tempfile.TemporaryDirectory(prefix="scene-", dir=cache) as folder:
                    piece = Path(folder) / "original.mkv"
                    tmp = Path(folder) / "new.mkv"
                    clips.real_piece(base, a, b, fps, piece, times)
                    session = session or _session()
                    say(f"New Places: scene {index + 1}/{len(rows)}, {look}")
                    _composite(piece, tmp, files[look], fps, b - a, session, say)
                    if clips.info(tmp)["frames"] != b - a:
                        raise clips.ClipError("rendered scene frame count changed")
                    os.replace(tmp, target)
            swaps.append((a, b, target))
            row.update(result="new", cached=cached)
        except (clips.ClipError, OSError, ValueError, RuntimeError, ImportError) as exc:
            row["why"] = str(exc)[:220]
    if swaps:
        tmp_dir = work / "backdrop-local"
        merged = clips.rebuild(base, swaps, fps, tmp_dir)
        clips.replace(merged, base, keep_as=work / "base.real.mp4")
        report["changed"] = len(swaps)
    if report["changed"] < report["asked"]:
        report["note"] = next(
            (s["why"] for s in report["scenes"] if s.get("why")), "Some scenes kept the original"
        )
    if not report["asked"]:
        report["note"] = "This cut was too short or hidden by other visuals"
    return report


def background_request(words: str) -> bool:
    """Recognize an explicit request to redo a background, never an instruction to keep it."""
    text = " ".join(str(words or "").lower().replace("’", "'").split())
    if re.search(
        r"\b(?:don't|do not|never)\s+(?:redo|regenerate|replace|change|swap|redraw)\b"
        r"|\b(?:keep|leave) (?:the|this) (?:background|scenery|backdrop)\b",
        text,
    ):
        return False
    return bool(
        re.search(
            r"\b(?:redo|regenerate|replace|change|swap|redraw|(?:use|try|want|give me) (?:a )?(?:new|different))\b.{0,60}\b(?:background|backdrop|scenery)\b",
            text,
        )
        or re.search(
            r"\b(?:background|backdrop|scenery)\b.{0,40}\b(?:again|redo|regenerate|replace|redraw)\b",
            text,
        )
    )


def apply_scene_notes(batch, notes, rendered):
    """Bind the request to the exact watched scene. Re-edits reuse every other cached scene."""
    for note, outcome in zip(notes, batch["notes"], strict=True):
        if not background_request(note.get("said", "")):
            continue
        at = note.get("edit_s")
        target = next(
            (
                s
                for s in rendered.get("scenes") or []
                if at is not None and s.get("scene_id") and s["start_s"] <= at < s["end_s"]
            ),
            None,
        )
        if not target:
            outcome.update(
                outcome="question",
                question="Pause on a scene in an edit made with local New Places, then ask me to redo its background.",
            )
            continue
        if rendered.get("available_places") == 1 and target.get("result") == "new":
            outcome.update(
                outcome="question",
                question="This edit already uses the only prepared location here. Add a second location to redo it.",
            )
            continue
        overrides = dict(batch.get("overrides") or {})
        revisions = dict(overrides.get("backdrop_redos") or {})
        key = target["scene_id"]
        revision = max(int(revisions.get(key, 0)), int(target.get("revision", 0))) + 1
        revisions[key] = revision
        overrides.update(backdrop="local", backdrop_redos=revisions)
        batch.update(overrides=overrides, changed=True)
        outcome.update(
            outcome="change",
            backdrop_scene=key,
            backdrop_revision=revision,
            reply=f"Replace the background from {target['start_s']:g}s to {target['end_s']:g}s.",
            backdrop_range=[target["start_s"], target["end_s"]],
        )


def simple_redo(words: str) -> bool:
    """Only skip the language worker when no second edit is joined to the request."""
    return background_request(words) and not re.search(r"\b(and|also|then|but)\b", words, re.I)
