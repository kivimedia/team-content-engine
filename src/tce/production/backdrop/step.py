"""The whole step for one render: plan the scenes, have the chosen ones redrawn, check each,
and put the base picture back together with exactly the frames it had.

It runs between the engine's ``cut`` stage and its ``masks`` stage, so captions, cards, zooms
and music are made on top of the new picture and the real voice is never touched. Whatever
goes wrong here, the base picture is left as the cut made it: the render goes on with the real
backgrounds and the report says why.
"""

from __future__ import annotations

import hashlib
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from . import checks, clips, omni
from . import looks as looksmod
from . import scenes as scenesmod

VERSION = 1
REPORT = "backdrop.json"
JUDGE_STILLS = 8
FACE_STILLS = 5
FACE_MODEL = Path("models") / "face_yunet.onnx"
# 23-Nov (wait-less F12): scenes are redrawn side by side, at most this many at once
# (the render is told its own number in cfg["parallel"]; 1, or none, is one at a time).
PARALLEL = 3
# The longest a try waits for its turn or for room before it is refused (kept real).
WAIT_S = 1200.0
# A try's real bill is counted from the tokens its answer reports, and it can come in above
# the per-second estimate it was booked at (the one live ledger row so far: 36.8 s at 1080p,
# about 2% over). While a try is in flight, the others count it at its booking times this
# margin, so no try starts side by side under a looser rule than it would one after another.
# Observed about +2%; 1.5 leaves wide room.
MARGIN = 1.5


class Budget:
    """What one render may still spend, kept under ONE lock (23-Nov, wait-less F12).

    The room is the lowest of the three limits: one render ($8), the day for every render
    together ($25) and the live test for its videos ($16). limited() folds the day's and the
    test's dollars left into it before the render starts; renders run one at a time
    (creatorz.reels._one_render) and spend.jsonl is written when a render ends, so nothing
    else spends from the same day while this one runs.

    A try starts under the one-at-a-time rule, word for word: what is spent plus its own
    estimate may not pass the room. The only change side by side is that every OTHER try still
    in flight is counted too, at an upper bound (its booking, the redraw's estimate and the
    look after it, times MARGIN), because its real bill is not known yet. A booking that does
    not fit while another try is in flight waits and is decided again after each settle, so
    near a limit the scenes go one at a time on their own; a try is refused only when nothing
    is in flight and the one-at-a-time rule refuses it. A try is settled with what it really
    cost, or released when the model did not answer (counted as nothing, as before). First
    tries book in scene order, so the scene kept real at a limit is the one it was when the
    scenes ran one after another."""

    def __init__(self, room: float) -> None:
        self.room = float(room)
        self.spent = 0.0
        self.drawn_s = 0.0
        self._bounds: list[float] = []  # every try in flight, at its upper bound
        self._cond = threading.Condition()
        self._turn = 1  # the first scene whose first try has not been decided yet
        self._done: set[int] = set()
        self._closed = False

    @property
    def held(self) -> float:
        """The tries in flight, at their upper bounds (exactly 0 when none is)."""
        return float(sum(self._bounds))

    def _fits(self, usd: float) -> bool:
        # The one-at-a-time check (spent + estimate > room refuses), with the tries in flight added.
        return not self.spent + self.held + usd > self.room

    def _pass(self, turn: int) -> None:
        self._done.add(turn)
        while self._turn in self._done:
            self._turn += 1
        self._cond.notify_all()

    def book(self, usd: float, turn: int | None = None, hold: float | None = None) -> bool:
        """Start one try whose estimate is ``usd``, or say no. On a yes it is held at
        ``hold`` (``usd`` when not given) times MARGIN until it is settled. ``turn`` (a
        scene's number) makes a first try wait until every scene before it has booked or
        finished."""
        bound = (usd if hold is None else hold) * MARGIN
        with self._cond:
            try:
                ready = self._cond.wait_for(
                    lambda: self._closed
                    or ((turn is None or self._turn >= turn) and (self._fits(usd) or not self._bounds)),
                    timeout=WAIT_S,
                )
                ok = bool(ready) and not self._closed and (turn is None or self._turn >= turn) and self._fits(usd)
                if ok:
                    self._bounds.append(bound)
                return ok
            finally:
                if turn is not None:
                    self._pass(turn)

    def settle(self, booked: float, cost: float | list[float], drawn_s: float = 0.0) -> None:
        """A try is over: its bound is let go and what it really cost is spent (a list is
        added in its order: the redraw, then the look, as one at a time)."""
        bound = booked * MARGIN
        with self._cond:
            if bound in self._bounds:
                self._bounds.remove(bound)
            for usd in cost if isinstance(cost, list) else [cost]:
                self.spent += usd
            self.drawn_s += drawn_s
            self._cond.notify_all()

    def passed(self, turn: int) -> None:
        """A scene that never booked (drawn before, refused before, or broken) lets the next
        one book. Saying it twice is harmless."""
        with self._cond:
            self._pass(turn)

    def close(self) -> None:
        """Nothing more is booked (a scene broke and the render is stopping)."""
        with self._cond:
            self._closed = True
            self._cond.notify_all()


def engine_view(
    plan_path: str | Path, engine_dir: str | Path
) -> tuple[dict, dict, list[tuple[float, float]]]:
    """The engine's own reading of the plan and of its cut, and the stretches of the cut where
    a full-screen card will cover the picture (no point paying for what nobody sees)."""
    if str(engine_dir) not in sys.path:
        sys.path.insert(0, str(engine_dir))
    from creatorz_reel import plan as planmod  # type: ignore[import-not-found]

    plan = planmod.load(str(plan_path))
    edit = json.loads((Path(plan["work"]) / "edit.json").read_text(encoding="utf-8"))
    hidden: list[tuple[float, float]] = []
    try:
        from creatorz_reel import compose_plan  # type: ignore[import-not-found]

        spec = compose_plan.build(plan, edit)
        hidden = [
            (float(a), float(b))
            for item in spec["items"]
            if item.get("layer") == "scene"
            for a, b in item.get("windows") or []
        ]
    except Exception:  # noqa: BLE001 - the cards are an economy, never a reason to stop
        hidden = []
    return plan, edit, hidden


def frame_spans(shots: list[dict], fps: int) -> list[tuple[int, int]]:
    """Where each shot sits in the base picture, in frames, counted the way the cut encodes them."""
    spans, at = [], 0
    for shot in shots:
        n = max(1, round((float(shot["src_out"]) - float(shot["src_in"])) * fps))
        spans.append((at, at + n))
        at += n
    return spans


def words_on_cut(
    plan: dict, shots: list[dict], spans: list[tuple[int, int]], fps: int
) -> list[dict]:
    """The spoken words with their times on the cut."""
    out: list[dict] = []
    per_shot = [shot.get("words") for shot in shots]
    if not any(per_shot):
        try:
            spoken = json.loads(Path(plan["words"]).read_text(encoding="utf-8"))
        except (OSError, ValueError, KeyError, TypeError):
            spoken = []
        per_shot = [
            [
                w
                for w in spoken
                if shot["src_in"] <= (w["start_s"] + w["end_s"]) / 2 < shot["src_out"]
            ]
            for shot in shots
        ]
    for shot, (a, _b), spoken in zip(shots, spans, per_shot, strict=True):
        for w in spoken or []:
            start = a / fps + max(0.0, float(w["start_s"]) - float(shot["src_in"]))
            end = a / fps + max(0.0, float(w["end_s"]) - float(shot["src_in"]))
            out.append({"text": str(w.get("text", "")), "start": start, "end": end})
    return out


def scene_key(
    source_id: str,
    plan: dict,
    shots: list[dict],
    fps: int,
    look_print: str,
    model: str,
    resolution: str,
) -> str:
    """Names one redrawn scene. The same stretch of the same recording, cut and framed the same
    way and sent to the same place, is never paid for twice."""
    told = {
        "v": VERSION,
        "src": source_id,
        "grade": plan.get("grade"),
        "fps": fps,
        "look": look_print,
        "model": model,
        "res": resolution,
        "shots": [
            [
                round(float(s["src_in"]), 4),
                round(float(s["src_out"]), 4),
                s.get("crop"),
                s.get("follow"),
                s.get("scale"),
                s.get("gamma"),
            ]
            for s in shots
        ],
    }
    return hashlib.sha256(json.dumps(told, sort_keys=True, default=str).encode()).hexdigest()[:32]


def spent_since(
    ledger: str | Path | None, hours: float | None = 24.0, labels: set[str] | None = None
) -> float:
    """Dollars the step spent in the last ``hours`` (None: ever), for every video or only for
    the renders named in ``labels`` (from its own ledger)."""
    if not ledger:
        return 0.0
    since = datetime.now(UTC).timestamp() - hours * 3600 if hours is not None else None
    total = 0.0
    try:
        lines = Path(ledger).read_text(encoding="utf-8").splitlines()
    except OSError:
        return 0.0
    for line in lines:
        try:
            row = json.loads(line)
            if labels is not None and row.get("label") not in labels:
                continue
            if since is None or datetime.fromisoformat(row["at"]).timestamp() >= since:
                total += float(row["cost_usd"])
        except (ValueError, KeyError, TypeError, AttributeError):
            continue
    return total


def limited(cfg: dict[str, Any]) -> tuple[dict[str, Any], str | None]:
    """What this render may spend under the limits above it, and why it may spend nothing.

    A video that is made again and again (a note, a fix, another note) must not add up without
    anyone looking: all renders together stop at the day's limit. A video in the live test
    (19-Nov) also stops at the test's total for all its videos. Each limit that is lower than the
    one-render limit names itself in what the card says about a scene kept real."""
    out = dict(cfg)
    day = float(cfg.get("day_usd") or 0.0)
    if day > 0:
        left = day - spent_since(cfg.get("ledger"))
        if left <= 0:
            return out, f"the spend limit for one day (${day:.2f}) was reached"
        if left < float(out.get("max_usd") or 0.0):
            out["max_usd"], out["limit_why"] = left, f"the spend limit for one day (${day:.2f}) was reached"
    test = cfg.get("trial") or {}
    if test:
        cap = float(test.get("usd") or 0.0)
        left = cap - spent_since(cfg.get("ledger"), None, set(test.get("labels") or []))
        why = f"the live test's limit (${cap:.2f} for its videos) was reached"
        if left <= 0:
            return out, why
        if left < float(out.get("max_usd") or 0.0):
            out["max_usd"], out["limit_why"] = left, why
    return out, None


def _stills(path: Path, seconds: float, count: int) -> list[bytes]:
    edge = min(0.15, seconds / 4)
    gap = (seconds - 2 * edge) / max(1, count - 1)
    return [clips.jpeg(path, edge + i * gap) for i in range(count)]


class _Run:
    """One render's pass over its scenes."""

    def __init__(
        self, cfg: dict[str, Any], api: Any, say, plan: dict, edit: dict, size: tuple[int, int]
    ) -> None:
        self.cfg, self.api, self.plan, self.size = cfg, api, plan, size
        said = threading.Lock()  # scenes run side by side: one whole line at a time

        def say_line(line: str) -> None:
            with said:
                say(line)

        self.say = say_line
        self.fps = int(edit["fps"])
        self.shots: list[dict] = edit["shots"]
        self.work = Path(plan["work"])
        self.tmp = self.work / "backdrop"
        self.tmp.mkdir(parents=True, exist_ok=True)
        # Frames are found by number through their real times, never by n / fps (clips.frame_times).
        self.times = clips.frame_times(self.work / "base.mp4")
        self.cache = Path(cfg["cache_dir"]) if cfg.get("cache_dir") else None
        self.model = str(cfg.get("model") or "gemini-omni-1.2-flash")
        self.judge_model = str(cfg.get("judge_model") or "")
        self.resolution = str(cfg.get("resolution") or "1080p")
        self.max_usd = float(cfg.get("max_usd") or 0.0)
        self.limit_why = str(cfg.get("limit_why") or "")
        self.face_model = str(Path(cfg["engine_dir"]) / FACE_MODEL)
        self.budget = Budget(self.max_usd)
        self._refs: dict[str, list[str]] = {}
        self._refs_lock = threading.Lock()
        source = Path(plan["source"])
        self.source_id = f"{source.name}:{source.stat().st_size if source.exists() else 0}"

    @property
    def spent(self) -> float:
        return self.budget.spent

    @property
    def drawn_s(self) -> float:
        return self.budget.drawn_s

    def refs(self, look: looksmod.Look) -> list[str]:
        with self._refs_lock:
            if look.id not in self._refs:
                self._refs[look.id] = [self.api.upload(ref) for ref in look.refs]
            return self._refs[look.id]

    # ------------------------------------------------------------ the checks
    def check(
        self,
        clip: Path,
        raw: Path,
        fitted: Path,
        frames: int,
        size: tuple[int, int],
        paid: list[float] | None = None,
    ) -> list[checks.Finding]:
        """``paid`` collects what the look cost (this scene's own, never another's)."""
        paid = paid if paid is not None else []
        seconds = frames / self.fps
        found = [checks.length(seconds, clips.info(raw)["seconds"])]
        if not found[-1].ok:
            return found
        if not clips.has_sound(raw):
            return [
                *found,
                checks.Finding("timing", False, "the result has no sound to time the speech by"),
            ]
        found.append(
            checks.timing(
                checks.envelope(clips.sound(clip), 8000),
                checks.envelope(clips.sound(raw), 8000),
            )
        )
        clips.conform(raw, frames, self.fps, size, fitted)
        real = _stills(clip, seconds, FACE_STILLS)
        new = _stills(fitted, seconds, FACE_STILLS)
        real_faces = checks.detect_faces(real, self.face_model)
        found.append(checks.faces(real_faces, checks.detect_faces(new, self.face_model)))
        found.append(checks.replaced(checks.background_change(real, new, real_faces)))
        if not all(f.ok for f in found):
            return found
        answer = None
        for _ in range(2):  # the look is cheap; a paid redraw is not, so ask the look twice first
            try:
                answer = self.api.look(
                    self.judge_model,
                    [real[len(real) // 2], *_stills(fitted, seconds, JUDGE_STILLS)],
                    checks.JUDGE_PROMPT,
                )
                paid.append(omni.LOOK_USD)
                break
            except omni.OmniError:
                continue
        if answer is None:
            return [*found, checks.Finding("look", False, "the look at the result did not answer")]
        return found + checks.judged(answer)

    # ------------------------------------------------------------- one scene
    def scene(
        self,
        scene: scenesmod.Scene,
        a: int,
        b: int,
        look: looksmod.Look,
        speaker: str,
        n: int,
        total: int,
    ) -> dict[str, Any]:
        """Returns the report entry; entry["clip"] is the fitted file when the scene changed."""
        frames, seconds = b - a, (b - a) / self.fps
        size = self.size
        entry: dict[str, Any] = {"look": look.id, "attempts": [], "cost_usd": 0.0}
        key = scene_key(
            self.source_id,
            self.plan,
            [self.shots[i] for i in scene.keeps],
            self.fps,
            looksmod.fingerprint(look, speaker),
            self.model,
            self.resolution,
        )
        fitted = self.tmp / f"scene{scene.index:02d}.mkv"
        saved = self.cache / f"{key}.mp4" if self.cache else None
        if saved and saved.exists():
            try:
                clips.conform(saved, frames, self.fps, size, fitted)
                self.say(f"backdrop: scene {n}/{total} look {look.id} from an earlier render")
                return {**entry, "result": "new", "cached": True, "clip": str(fitted)}
            except clips.ClipError:
                pass  # a broken saved file is drawn again
        # A scene that was drawn twice and refused twice is not paid for a third time: the same
        # stretch, sent to the same place with the same words, fails the same way. It is tried
        # again when the cut, the look or the instructions change (that changes its name).
        refused = saved.with_suffix(".refused.json") if saved else None
        if refused and refused.exists():
            try:
                before = str(json.loads(refused.read_text(encoding="utf-8")).get("why") or "")
            except (OSError, ValueError):
                before = ""
            self.say(f"backdrop: scene {n}/{total} kept real (refused on an earlier render)")
            return {
                **entry,
                "result": "real",
                "refused_before": True,
                "why": f"refused on an earlier render: {before}"[:240],
            }
        clip = self.tmp / f"scene{scene.index:02d}-real.mp4"
        clips.scene_clip(
            self.work / "base.mp4", self.work / "voice.wav", a, b, self.fps, clip, self.times
        )
        video_uri, fix, why = None, "", ""
        for attempt in (1, 2):
            # Booked under the budget's one lock before anything is sent (see Budget): the
            # one-at-a-time check on the estimate, held at the estimate and the look after it.
            estimate = omni.estimate_usd(seconds, self.resolution)
            booked = estimate + omni.LOOK_USD
            if not self.budget.book(estimate, n if attempt == 1 else None, hold=booked):
                why = self.limit_why or f"the spend limit for one video (${self.max_usd:.2f}) was reached"
                self.say(f"backdrop: scene {n}/{total} kept real (spend limit)")
                break
            raw = self.tmp / f"scene{scene.index:02d}-try{attempt}.mp4"
            began = time.monotonic()
            draw, drew = 0.0, False
            paid: list[float] = []
            try:
                self.say(
                    f"backdrop: scene {n}/{total} look {look.id} sent (try {attempt}, {seconds:.1f} s)"
                )
                try:
                    video_uri = video_uri or self.api.upload(clip, "video/mp4")
                    usage = self.api.edit(
                        video_uri,
                        self.refs(look),
                        looksmod.prompt(look, speaker, fix),
                        model=self.model,
                        resolution=self.resolution,
                        out=raw,
                    )
                except omni.OmniError as exc:
                    why = str(exc)[:200]
                    entry["attempts"].append({"try": attempt, "cost_usd": 0.0, "error": why})
                    self.say(
                        f"backdrop: scene {n}/{total} {'retry' if attempt == 1 else 'kept real'} (the model did not answer)"
                    )
                    continue
                draw = omni.cost_usd(usage) or omni.estimate_usd(seconds, self.resolution)
                drew = True
                try:
                    found = self.check(clip, raw, fitted, frames, size, paid)
                except clips.ClipError as exc:
                    found = [checks.Finding("read", False, str(exc)[:160])]
            finally:
                # Settled even when something broke: what was really spent is never lost.
                self.budget.settle(booked, [draw, *paid], seconds if drew else 0.0)
            cost = draw + sum(paid)  # the look, when it ran
            entry["cost_usd"] = round(entry["cost_usd"] + cost, 4)
            entry["attempts"].append(
                {
                    "try": attempt,
                    "cost_usd": round(cost, 4),
                    "took_s": round(time.monotonic() - began),
                    "checks": [f.as_dict() for f in found],
                }
            )
            bad = [f for f in found if not f.ok]
            if not bad:
                if saved:
                    saved.parent.mkdir(parents=True, exist_ok=True)
                    part = saved.with_suffix(".part")
                    part.write_bytes(raw.read_bytes())
                    part.replace(saved)
                    saved.with_suffix(".json").write_text(
                        json.dumps(
                            {
                                "look": look.id,
                                "seconds": round(seconds, 3),
                                "cost_usd": entry["cost_usd"],
                                "model": self.model,
                                "resolution": self.resolution,
                                "checks": [f.as_dict() for f in found],
                            },
                            indent=1,
                        ),
                        encoding="utf-8",
                    )
                self.say(f"backdrop: scene {n}/{total} ok")
                return {**entry, "result": "new", "cached": False, "clip": str(fitted)}
            why = "; ".join(f.detail for f in bad)[:240]
            fix = " ".join(dict.fromkeys(f.fix for f in bad if f.fix))
            # Nobody could look at it: a second paid draw would not be looked at either.
            last = attempt == 2 or any(f.name == "look" for f in bad)
            self.say(
                f"backdrop: scene {n}/{total} {'kept real' if last else 'retry'} ({bad[0].detail[:80]})"
            )
            if last:
                break
        checked = [a for a in entry["attempts"] if a.get("checks")]
        looked = all(c["name"] != "look" for a in checked for c in a["checks"])
        if refused and len(checked) >= 2 and looked:
            refused.parent.mkdir(parents=True, exist_ok=True)
            refused.write_text(
                json.dumps(
                    {
                        "look": look.id,
                        "why": why,
                        "cost_usd": entry["cost_usd"],
                        "attempts": entry["attempts"],
                    },
                    indent=1,
                ),
                encoding="utf-8",
            )
        return {**entry, "result": "real", "why": why or "it did not pass the checks"}


def run(
    plan_path: str | Path, cfg: dict[str, Any], *, api: Any = None, say=print
) -> dict[str, Any]:
    """Runs the step and returns its report (also written to ``<work>/backdrop.json``)."""
    plan, edit, hidden = engine_view(plan_path, cfg["engine_dir"])
    work = Path(plan["work"])
    if cfg.get("method") == "local":
        from . import local

        try:
            report = local.render(plan, edit, hidden, cfg, say=say)
        except (clips.ClipError, OSError, ValueError, RuntimeError, ImportError) as exc:
            report = {"method": "local", "asked": 0, "changed": 0, "cost_usd": 0, "scenes": [],
                      "note": str(exc)[:220]}
        (work / REPORT).write_text(json.dumps(report, indent=1), encoding="utf-8")
        return report
    report: dict[str, Any] = {
        "version": VERSION,
        "model": cfg.get("model"),
        "resolution": cfg.get("resolution"),
        "scenes": [],
        "asked": 0,
        "changed": 0,
        "cost_usd": 0.0,
        "note": "",
    }
    state: _Run | None = None

    def close(note: str = "") -> dict[str, Any]:
        report["note"] = note
        if state is not None:
            report["cost_usd"] = round(state.spent, 4)
            ledger = cfg.get("ledger")
            if ledger and state.spent > 0:
                line = {
                    "at": datetime.now(UTC).isoformat(timespec="seconds"),
                    "label": cfg.get("label") or "",
                    "model": state.model,
                    "resolution": state.resolution,
                    "drawn_s": round(state.drawn_s, 2),
                    "cost_usd": round(state.spent, 4),
                    "changed": report["changed"],
                    "asked": report["asked"],
                }
                try:
                    Path(ledger).parent.mkdir(parents=True, exist_ok=True)
                    with open(ledger, "a", encoding="utf-8") as f:
                        f.write(json.dumps(line) + "\n")
                except OSError:
                    pass
        (work / REPORT).write_text(
            json.dumps(report, indent=1, ensure_ascii=False), encoding="utf-8"
        )
        return report

    lookset = looksmod.load(cfg.get("looks_dir"))
    if lookset is None:
        return close("there is no set of looks for this workspace")
    base, voice = work / "base.mp4", work / "voice.wav"
    if not base.exists() or not voice.exists():
        return close("the cut left no picture or voice to work on")
    fps = int(edit["fps"])
    spans = frame_spans(edit["shots"], fps)
    picture = clips.info(base)
    if not spans or spans[-1][1] != picture["frames"]:
        return close("the cut's picture does not match its list of shots")
    words = words_on_cut(plan, edit["shots"], spans, fps)
    planned = scenesmod.plan_scenes(
        [[a / fps, b / fps] for a, b in spans],
        words,
        lookset.ids,
        hidden=hidden,
        start_look=int(cfg.get("start_look") or 0),
        # 1-Dec: random runs of 1-3 by default; a config may still ask for every other scene.
        alternate=bool(cfg.get("alternate")),
    )
    todo = [s for s in planned if s.swap]
    report["asked"] = len(todo)
    say(f"backdrop: {len(planned)} scenes, {len(todo)} to change")
    if not todo:
        report["scenes"] = [_entry(s) for s in planned]
        return close("no scene to change in this cut")
    cfg, stop = limited(cfg)
    if stop:
        report["scenes"] = [_entry(s) for s in planned]
        say(f"backdrop: kept the real backgrounds ({stop})")
        return close(stop)
    state = _Run(cfg, api, say, plan, edit, (int(picture["width"]), int(picture["height"])))
    swaps: list[tuple[int, int, str]] = []
    jobs: list[tuple[scenesmod.Scene, int, int, looksmod.Look, int]] = []
    for s in todo:
        jobs.append(
            (s, spans[s.keeps[0]][0], spans[s.keeps[-1]][1], lookset.get(s.look or ""), len(jobs) + 1)
        )

    def one(job: tuple[scenesmod.Scene, int, int, looksmod.Look, int]) -> dict[str, Any]:
        s, a, b, look, nth = job
        try:
            return state.scene(s, a, b, look, lookset.speaker, nth, len(todo))
        except clips.ClipError as exc:
            return {"look": s.look, "result": "real", "why": str(exc)[:200], "attempts": [], "cost_usd": 0.0}
        except BaseException:
            state.budget.close()  # nothing more is booked once a scene broke
            raise
        finally:
            state.budget.passed(nth)

    # 23-Nov (wait-less F12): up to PARALLEL scenes are drawn at once when the app says so
    # (a config without the number runs one at a time, as before); the budget keeps the three
    # limits the way one at a time did. The report keeps the plan's order.
    workers = max(1, min(PARALLEL, int(cfg.get("parallel") or 1)))
    try:
        with ThreadPoolExecutor(max_workers=workers, thread_name_prefix="backdrop") as pool:
            done = iter(list(pool.map(one, jobs)))
        for s in planned:
            entry = _entry(s)
            if s.swap:
                a, b = spans[s.keeps[0]][0], spans[s.keeps[-1]][1]
                got = next(done)
                clip = got.pop("clip", None)
                entry.update(got)
                if clip:
                    swaps.append((a, b, clip))
            report["scenes"].append(entry)
        report["changed"] = len(swaps)
        if swaps:
            new = clips.rebuild(base, swaps, fps, state.tmp)
            clips.replace(new, base, keep_as=work / "base.real.mp4")
        say(f"backdrop: joined {len(swaps)}/{len(todo)}, ${state.spent:.2f}")
    except clips.ClipError as exc:
        report["changed"] = 0
        say(f"backdrop: kept the real backgrounds ({str(exc)[:120]})")
        return close(f"the picture could not be put back together: {str(exc)[:200]}")
    return close()


def _entry(s: scenesmod.Scene) -> dict[str, Any]:
    return {
        "index": s.index,
        "start_s": round(s.start_s, 3),
        "end_s": round(s.end_s, 3),
        "result": "real",
        "why": s.reason,
        "look": s.look,
    }
