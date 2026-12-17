"""Owner Instagram pilot. Pure calendar and scorecard, with no publishing side effects.

The caller supplies the bound owner account, verified final-edit assignments and a
fixed as-of time. Never infer the identity of a Reel from its publication time.
"""

from __future__ import annotations

import hashlib
import math
from collections import Counter
from datetime import UTC, date, datetime, time, timedelta
from statistics import median
from typing import Any
from zoneinfo import ZoneInfo

Row = dict[str, Any]
ISRAEL = ZoneInfo("Asia/Jerusalem")
READ_WINDOW = timedelta(minutes=15)
ANCHORS = (0, 14, 21, 28, 35, 42)
GROUPS = ("audience", "topic", "format", "length_bucket")
ARMS = ("story", "curiosity")


def _stamp(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        stamp = datetime.fromisoformat(value)
    except ValueError:
        return None
    return stamp.astimezone(UTC) if stamp.tzinfo else None


def _now(as_of: str) -> datetime:
    if len(as_of) == 10:
        return datetime.combine(date.fromisoformat(as_of), time.max, ISRAEL).astimezone(UTC)
    now = _stamp(as_of)
    if now is None:
        raise ValueError("as_of must be an Israel date or an offset-aware timestamp")
    return now


def _day(start: date, n: int) -> date:
    return start + timedelta(days=n)


def _boundary(start: date, n: int) -> datetime:
    return datetime.combine(_day(start, n), time(9), ISRAEL).astimezone(UTC)


def build_schedule(
    day_zero: str, per_week: int = 5, *, slot_times: list[str] | None = None
) -> Row:
    """Plan only. Day 14 closes the baseline. Day 42 locks all growth numbers."""
    start = date.fromisoformat(day_zero)
    if type(per_week) is not int or per_week not in (3, 5):
        raise ValueError("Choose either three or five originals per week")
    offsets = [0, 1, 2, 3, 4] if per_week == 5 else [0, 2, 4]
    clocks = slot_times if slot_times is not None else ["17:30"] * per_week
    if len(clocks) != per_week:
        raise ValueError("Provide one local clock time per weekly slot")
    # Freeze a balanced random assignment at the start. Each weekday gets ABBA
    # or BAAB, so neither the weekday nor round order favors an opener.
    seed = f"ig-pilot-v1:{start.isoformat()}:{per_week}"
    order = sorted(offsets, key=lambda n: hashlib.sha256(f"{seed}:{n}".encode()).digest())
    first_story = set(order[: (per_week + 1) // 2])
    slots = []
    for week in range(1, 5):
        for index, offset in enumerate(offsets):
            d = _day(start, 15 + (week - 1) * 7 + offset)
            clock = time.fromisoformat(clocks[index])
            if clock.tzinfo is not None or clock.second or clock.microsecond:
                raise ValueError("Use an Israel clock time in HH:MM")
            story = (offset in first_story) == (week in (1, 4))
            round_no = 1 if week <= 2 else 2
            slots.append({
                "slot_id": f"w{week}-{index + 1}",
                "pair_id": f"r{round_no}-{index + 1}",
                "round": round_no,
                "week": week,
                "date": d.isoformat(),
                "scheduled_at": datetime.combine(d, clock, ISRAEL).isoformat(),
                "arm": "story" if story else "curiosity",
            })
    return {
        "day_zero": start.isoformat(), "per_week": per_week, "slots": slots,
        "baseline_end": _day(start, 14).isoformat(), "campaign_start": _day(start, 14).isoformat(),
        "campaign_end": _day(start, 42).isoformat(), "review_on": _day(start, 49).isoformat(),
    }


def _count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _quantity(value: Any) -> float | None:
    if type(value) not in (float, int) or not 0 <= value < math.inf:
        return None
    return float(value)


def _text(value: Any) -> str:
    if type(value) is int and value > 0:
        return str(value)
    return value.strip() if isinstance(value, str) else ""


def _growth(
    start: date, now: datetime, snapshots: list[Row], conversations: int | None
) -> tuple[Row, Row]:
    # Prefer the earliest accepted read even if a retry arrives out of order.
    reads: dict[int, tuple[datetime, int]] = {}
    for row in snapshots:
        stamp = _stamp(row.get("at"))
        followers = _count(row.get("followers"))
        if stamp is None or stamp > now or followers is None:
            continue
        d = stamp.astimezone(ISRAEL).date()
        n = (d - start).days
        if not 0 <= n <= 42 or d.isoformat() != row.get("date"):
            continue
        if not timedelta(0) <= stamp - _boundary(start, n) <= READ_WINDOW:
            continue
        if n not in reads or stamp < reads[n][0]:
            reads[n] = stamp, followers
    missing = [
        n for n in range(43)
        if n not in reads and now > _boundary(start, n) + READ_WINDOW
    ]

    def delta(a: int, b: int) -> int | None:
        if a not in reads or b not in reads:
            return None
        return reads[b][1] - reads[a][1]

    baseline, campaign = delta(0, 14), delta(14, 42)
    pace = 2 * baseline if baseline is not None else None
    weekly = [delta(n - 7, n) for n in ANCHORS[2:]]
    wins = None if None in weekly else sum(1 for n in weekly if n is not None and n > 0)
    extra = campaign - pace if campaign is not None and pace is not None else None
    met = None
    if campaign is not None and extra is not None and wins is not None:
        met = campaign >= 10 and extra >= 5 and wins >= 3
    return {
        "baseline_net": baseline, "baseline_pace": pace, "campaign_net": campaign,
        "extra": extra, "weekly": weekly, "positive_weeks": wins, "meets_thresholds": met,
        "relevant_conversations": _count(conversations),
        "boundaries": [
            {"date": _day(start, n).isoformat(), "followers": reads[n][1] if n in reads else None}
            for n in ANCHORS
        ],
    }, {
        "missing_dates": [_day(start, n).isoformat() for n in missing],
        "missing_boundaries": [_day(start, n).isoformat() for n in missing if n in ANCHORS],
        "restart_required": any(n in missing for n in (0, 14, 42)),
    }


def _rate(count: int | None, denominator: int | None) -> float | None:
    return round(1000 * count / denominator, 2) if count is not None and denominator else None


def _read(post: Row, published: datetime, now: datetime, label: str, hours: int) -> Row | None:
    obs = post.get("observations")
    raw = obs.get(label) if isinstance(obs, dict) else None
    if not isinstance(raw, dict):
        return None
    stamp = _stamp(raw.get("at"))
    if stamp is None or stamp > now:
        return None
    # Check elapsed time in UTC, including across daylight saving changes.
    if not timedelta(0) <= stamp - published - timedelta(hours=hours) <= READ_WINDOW:
        return None
    skip = _quantity(raw.get("skip_rate"))
    result = {k: _count(raw.get(k)) for k in ("views", "reach", "saved", "shares", "follows")}
    return {
        **result, "at": raw["at"], "age_hours": (stamp - published).total_seconds() / 3600,
        "skip_rate": skip if skip is not None and skip <= 100 else None,
        "avg_watch_s": _quantity(raw.get("avg_watch_s")),
        "follows_per_1000_views": _rate(result["follows"], result["views"]),
        "saves_per_1000_reached": _rate(result["saved"], result["reach"]),
        "shares_per_1000_reached": _rate(result["shares"], result["reach"]),
    }


def _inspect(post: Row, slot: Row, now: datetime) -> Row:
    reasons: list[str] = []
    published = _stamp(post.get("published_at"))
    ids = {k: _text(post.get(k)) for k in ("original_id", "edit_id", "media_id")}
    if post.get("exact_match") is not True or not all(ids.values()):
        reasons.append("unverified_identity")
    obs = post.get("observations")
    if isinstance(obs, dict):
        for key in ("24h", "7d"):
            sample = obs.get(key)
            if isinstance(sample, dict) and any(
                field in sample and _text(sample[field]) != expected
                for field, expected in ids.items()
            ):
                # An explicitly conflicting read invalidates the entire binding.
                reasons.append("identity_mismatch")
                break
    if post.get("variant") or post.get("trial"):
        reasons.append("variant")
    if post.get("organic") is not True:
        reasons.append("organic_unconfirmed")
    if post.get("media_product_type") != "REELS" or post.get("media_type") != "VIDEO":
        reasons.append("not_reel")
    if post.get("status", "posted") not in ("posted", "published"):
        reasons.append("not_posted")
    if published is None or published > now:
        reasons.append("publication_unconfirmed")
    confirmed = not reasons
    readings: Row = {"24h": None, "7d": None}
    local = published.astimezone(ISRAEL) if published else None
    if confirmed and published and local:
        if local.date().isoformat() != slot["date"]:
            reasons.append("wrong_day")
        if local.hour != datetime.fromisoformat(slot["scheduled_at"]).hour:
            reasons.append("wrong_slot")
        for key, hours in (("24h", 24), ("7d", 168)):
            readings[key] = _read(post, published, now, key, hours)
        seven = readings["7d"]
        if now < published + timedelta(days=7):
            reasons.append("maturing")
        elif not seven or seven["reach"] is None or seven["skip_rate"] is None:
            reasons.append("missing_7d")
        elif seven["reach"] < 20:
            reasons.append("low_reach")
    if post.get("arm") != slot["arm"]:
        reasons.append("opening_changed")
    groups = {k: _text(post.get(k)) for k in GROUPS}
    if not all(groups.values()):
        reasons.append("missing_group")
    return {
        **ids, **groups, "slot_id": slot["slot_id"], "pair_id": slot["pair_id"],
        "arm": _text(post.get("arm")), "assigned_arm": slot["arm"],
        "published_at": published.isoformat() if published else None,
        "local_hour": local.hour if local else None,
        "observations": readings, "confirmed": confirmed, "reasons": reasons,
        "recording_minutes": _quantity(post.get("recording_minutes")),
        "retakes": _count(post.get("retakes")),
    }


def _pairs(slots: list[Row], rows: list[Row]) -> list[Row]:
    pairs = []
    for slot in slots:
        if slot["week"] not in (1, 3):
            continue
        members = [row for row in rows if row["pair_id"] == slot["pair_id"]]
        why = {reason for row in members for reason in row["reasons"]}
        if len(members) != 2 or len({row["slot_id"] for row in members}) != 2:
            why.add("incomplete_pair")
        elif any(members[0][k] != members[1][k] for k in GROUPS):
            why.add("unmatched_group")
        diff = None
        winner = None
        if not why:
            skip = {r["arm"]: r["observations"]["7d"]["skip_rate"] for r in members}
            diff = round(skip["curiosity"] - skip["story"], 6)
            if diff:
                winner = "story" if diff > 0 else "curiosity"
        pairs.append({
            "pair_id": slot["pair_id"], "round": slot["round"], "valid": not why,
            "reasons": sorted(why), "winner": winner, "paired_pp": diff,
        })
    return pairs


def _opening(pairs: list[Row]) -> Row:
    valid = [p for p in pairs if p["valid"]]
    needed = 8 if len(pairs) == 10 else 6
    wins = Counter(p["winner"] for p in valid)
    rounds = [Counter(p["winner"] for p in valid if p["round"] == n) for n in (1, 2)]
    effect = median(p["paired_pp"] for p in valid) if valid else None
    favorite = None
    if len(valid) >= needed and effect is not None and abs(effect) >= 5:
        best, other = ARMS if effect > 0 else ARMS[::-1]
        if 3 * wins[best] >= 2 * len(valid) and all(r[best] > r[other] for r in rounds):
            favorite = best
    return {
        "valid_pairs": len(valid), "required_pairs": needed,
        "story_wins": wins["story"], "curiosity_wins": wins["curiosity"],
        "ties": wins[None], "median_paired_pp": effect, "favorite": favorite,
    }


def _effort(rows: list[Row], sustainable: bool | None) -> Row:
    originals = {r["original_id"]: r for r in rows if r["confirmed"]}
    minutes = [r["recording_minutes"] for r in originals.values()]
    retakes = [r["retakes"] for r in originals.values()]
    total = sum(minutes) if minutes and None not in minutes else None
    return {
        "originals": len(originals),
        "recording_minutes": total,
        "minutes_per_original": round(total / len(originals), 2) if total is not None else None,
        "retakes": sum(retakes) if retakes and None not in retakes else None,
        "sustainable": sustainable if type(sustainable) is bool else None,
    }


def _decision(
    start: date, now: datetime, until: datetime, quality: Row, growth: Row, opening: Row, effort: Row
) -> tuple[str, list[str]]:
    if quality["paused"]:
        return "paused", ["Resolve the pause or identity mismatch before scoring."]
    if quality["restart_required"]:
        return "restart_window", ["A required start or end count is missing. Use a new window."]
    if now < _boundary(start, 14):
        return "baseline", ["Collect the normal routine before comparing growth."]
    if now < _boundary(start, 42):
        return "running", ["Keep the assigned openings and finish the four weeks."]
    if now < until:
        return "maturing", ["The growth window is closed. Wait for seven-day results."]
    needs = []
    if growth["meets_thresholds"] is None:
        needs.append("Weekly follower changes need complete boundary counts.")
    if quality["confounded"]:
        needs.append("A change outside the experiment affects the comparison.")
    if opening["valid_pairs"] < opening["required_pairs"]:
        needs.append("Collect more comparable pairs with seven-day results.")
    if growth["relevant_conversations"] is None:
        needs.append("Count relevant conversations with distinct people.")
    if effort["sustainable"] is None:
        needs.append("Confirm whether the recording workload is sustainable.")
    if needs:
        return "extend", needs
    if not effort["sustainable"]:
        return "revise", ["Reduce recording effort before repeating."]
    if growth["relevant_conversations"] < 2:
        return "review_fit", ["Check whether the lessons reach the intended audience."]
    if not growth["meets_thresholds"]:
        if opening["favorite"]:
            return "review_fit", ["Attention favored an opener. Review audience fit and profile clarity."]
        return "revise", ["The account missed the growth thresholds."]
    if not opening["favorite"]:
        return "repeat", ["Repeat the owner routine. The opening comparison is inconclusive."]
    return "repeat", ["Repeat with the favored opening as a hypothesis for the next owner test."]


def evaluate_experiment(
    day_zero: str,
    posts: list[Row],
    snapshots: list[Row],
    *,
    as_of: str,
    per_week: int = 5,
    paused: bool = False,
    relevant_conversations: int | None = None,
    sustainable: bool | None = None,
    flags: list[str] | None = None,
    slot_times: list[str] | None = None,
) -> Row:
    """Score owner-only collector data, with one verified TCE assignment per original.

    A date-only as_of means end of that Israel day. Each assignment adds slot_id,
    original_id, edit_id, exact_match, published arm, audience, topic, format,
    length_bucket, organic and optional recording_minutes and retakes to a Reel.
    The caller deduplicates relevant conversations by person before sending a count.
    """
    schedule = build_schedule(day_zero, per_week, slot_times=slot_times)
    start, now = date.fromisoformat(day_zero), _now(as_of)
    slots = {s["slot_id"]: s for s in schedule["slots"]}
    growth, quality = _growth(start, now, snapshots, relevant_conversations)
    issues = set(flags or [])
    rows: list[Row] = []
    until = _boundary(start, 49)
    for post in posts:
        slot = slots.get(_text(post.get("slot_id")))
        published = _stamp(post.get("published_at"))
        in_window = published and _boundary(start, 0) <= published <= min(now, _boundary(start, 42))
        if post.get("organic") is False and in_window:
            issues.add("paid")
        if not slot:
            if in_window:
                issues.add("outside_post")
            continue
        row = _inspect(post, slot, now)
        if post.get("exact_match") is False or "identity_mismatch" in row["reasons"]:
            issues.add("identity_mismatch")
        if row in rows:
            continue
        if row["confirmed"] and published:
            until = max(until, published + timedelta(days=7))
        rows.append(row)
    for key in ("media_id", "original_id", "edit_id", "slot_id"):
        seen = Counter(r[key] for r in rows if r["confirmed"])
        for row in rows:
            if row["confirmed"] and seen[row[key]] > 1:
                row["reasons"].append(f"duplicate_{key}")
                issues.add("identity_mismatch")
    pairs = _pairs(schedule["slots"], rows)
    opening, effort = _opening(pairs), _effort(rows, sustainable)
    paused = paused or bool(issues & {"identity_mismatch", "account_mismatch", "edit_mismatch"})
    confounded = bool(issues & {"paid", "ads", "major_event", "profile_change", "profile_edit"})
    quality.update({
        "paused": paused, "flags": sorted(issues), "confounded": confounded,
        "pending_until": until.astimezone(ISRAEL).isoformat(),
        "complete": not (paused or confounded or quality["missing_boundaries"])
        and now >= until and opening["valid_pairs"] >= opening["required_pairs"]
        and growth["relevant_conversations"] is not None and effort["sustainable"] is not None,
    })
    if paused or confounded or now < until or quality["missing_boundaries"]:
        opening["favorite"] = None
    decision, reasons = _decision(start, now, until, quality, growth, opening, effort)
    return {
        "schedule": schedule, "decision": decision, "reasons": reasons, "growth": growth,
        "opening": opening, "effort": effort, "quality": quality, "pairs": pairs, "posts": rows,
    }
