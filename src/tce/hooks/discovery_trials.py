"""A research shortlist can include early leads without calling them repeatable."""

from __future__ import annotations

from tce.hooks import formats


def reason(row):
    if row["views"] < 100:
        return ""
    if row["eligible_for_review"]:
        return "Beat three comparable uploads"
    peers = row["comparisons"]
    if 0 < len(peers) < 3 and row["views"] >= 1.5 * max(p["views"] for p in peers):
        return "Early lead with limited comparisons"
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


def experiments(rows, patterns):
    """Only watched examples with actual comparative evidence appear as trials."""
    occupied = {p["format_id"] for p in patterns}
    result = []
    for row in rows:
        review = row["review"]
        if not review or not reason(row) or not row["comparisons"]:
            continue
        fid = review["format_id"]
        if fid in occupied:
            continue
        name = formats.BY_ID[fid].name if fid in formats.BY_ID else review["format_name"]
        result.append(
            {
                "format_id": fid,
                "name": name,
                "candidate": fid not in formats.BY_ID,
                "examples": [{**row, **review}],
            }
        )
        occupied.add(fid)
        if len(result) >= 3:
            break
    return result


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
