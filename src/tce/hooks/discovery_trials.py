"""A research shortlist can include early leads without calling them repeatable."""

from __future__ import annotations

from tce.hooks import formats


HIGH_REACH = 100_000


def _early_breakout(row):
    peers = row["comparisons"]
    return (
        (row["views"] or 0) >= 100
        and 0 < len(peers) < 3
        and row["views"] >= 1.5 * max(p["views"] for p in peers)
    )


def reason(row):
    if row["views"] < 100:
        return ""
    if row["eligible_for_review"]:
        return "Beat three comparable uploads"
    peers = row["comparisons"]
    if _early_breakout(row):
        return "Early lead with limited comparisons"
    if row["views"] >= HIGH_REACH:
        return "High reach, check the structure"
    if not peers and row["views"] >= 1000:
        return "Reach only, no comparison yet"
    return ""


def shortlist(rows):
    """Cover different channels first. Reach alone can only prompt a visual check."""

    def rank(v):
        return (v["eligible_for_review"], len(v["comparisons"]), v["views"])

    ordered = sorted((v for v in rows if not v["review"] and reason(v)), key=rank, reverse=True)
    selected, channels = [], {}
    for cap in (1, 2):
        for v in ordered:
            key = v["channel_id"]
            if channels.get(key, 0) >= cap or v["video_id"] in selected:
                continue
            selected.append(v["video_id"])
            channels[key] = channels.get(key, 0) + 1
            if len(selected) == 8:
                return selected
    return selected


def experiments(rows, patterns, external=(), history=()):
    """Experiments are suggestions, never evidence of repeatable business results."""
    occupied = {p["format_id"] for p in patterns}
    groups = {}
    # Prefer exact scan observations to avoid double-counting a YouTube URL submitted twice.
    scanned = {row["video_id"] for row in [*rows, *history] if row["review"]}
    for row in [*rows, *history]:
        if row["review"]:
            content = {key: value for key, value in row.items() if key != "review"}
            groups.setdefault(row["review"]["format_id"], []).append(
                {**content, **row["review"], "platform": "youtube"}
            )
    for row in external:
        if row["video_id"] not in scanned:
            groups.setdefault(row["format_id"], []).append(row)

    result = []
    for fid, group in groups.items():
        if fid in occupied:
            continue
        # Only a current watch can start a test. A past example can corroborate it.
        group.sort(
            key=lambda row: (
                bool(row.get("historical")),
                not row.get("trial_lines"),
                -(row.get("views") or 0),
            )
        )
        current = [row for row in group if not row.get("historical")]
        if not current:
            continue
        creators = {}
        handles = set()
        observed = set()
        for row in group:
            handle = row["channel"].strip().lstrip("@").casefold()
            if handle in handles or row["video_id"] in observed:
                continue
            creators.setdefault(row["channel_id"], row)
            handles.add(handle)
            observed.add(row["video_id"])
        compared = next(
            (v for v in current if v.get("eligible_for_review") or _early_breakout(v)),
            None,
        )
        above_median = next(
            (
                v
                for v in current
                if v.get("median_views") and v["views"] >= max(100, v["median_views"] * 2)
            ),
            None,
        )
        reach = next((v for v in current if (v.get("views") or 0) >= HIGH_REACH), None)
        if len(creators) >= 2:
            why = "Same structure across creators"
            examples = list(creators.values())[:4]
        elif compared or above_median or reach:
            why = (
                "Above earlier comparable uploads"
                if compared
                else "At least twice the reported median"
                if above_median
                else "High reported reach only"
            )
            examples = [compared or above_median or reach]
        else:
            continue
        name = formats.BY_ID[fid].name if fid in formats.BY_ID else examples[0]["format_name"]
        result.append(
            {
                "format_id": fid,
                "name": name,
                "candidate": fid not in formats.BY_ID,
                "reason": why,
                "creators": len(creators),
                "examples": examples,
            }
        )
    result.sort(
        key=lambda g: (
            any(x.get("trial_lines") and not x.get("historical") for x in g["examples"]),
            max(x["observed_at"] for x in g["examples"]),
            g["creators"],
        ),
        reverse=True,
    )
    return result[:8]


def spoken_example(lines):
    """Only original speech may be supplied by the weekly reviewer."""
    from tce.editorial.safety import scan_public_text
    from tce.hooks.ready_scripts import _UNSPOKEN

    if not isinstance(lines, list) or len(lines) != 4 or any(not isinstance(x, str) for x in lines):
        raise ValueError("Supply four original spoken lines.")
    clean = [" ".join(line.split()) for line in lines]
    if (
        any(
            not x
            or len(x) > 180
            or len(x.split()) > 25
            or _UNSPOKEN.search(x)
            or "\u2014" in x
            or "--" in x
            for x in clean
        )
        or len(set(clean)) != 4
        or scan_public_text({"script_phrases": clean})["status"] != "clean"
    ):
        raise ValueError("Use four distinct short lines without claims or directions.")
    return clean


def trial_scripts(ws, report):
    """A watched, dated format can be tested through the ordinary one-take reader."""
    from tce.hooks.ready_scripts import _digest

    scripts = []
    for group in report.get("experiments", []) + report.get("patterns", []):
        for item in group["examples"]:
            if item.get("historical") or not item.get("trial_lines"):
                continue
            try:
                lines = spoken_example(item["trial_lines"])
            except ValueError:
                continue
            ref = "weekly-" + item["video_id"]
            scripts.append(
                dict(
                    id="trial-" + _digest(ws, group["format_id"], ref, lines),
                    kind="trial",
                    format_id=group["format_id"],
                    title=group["name"],
                    lines=lines,
                    generated=False,
                    reference_ids=[ref],
                    source_kind="reviewed_trial",
                    source_label="Experiment from a reviewed example",
                    confirmation=None,
                )
            )
            break
    return scripts
