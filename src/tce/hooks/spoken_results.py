"""Compare the chosen line with the opening heard on each cut. No transcript leaves TCE."""

from collections import Counter, defaultdict
from datetime import date
from re import findall
from statistics import mean

from sqlalchemy import select

from tce.db.workspace_filter import owner_workspace_ids
from tce.editorial import video_formats
from tce.models.editorial import RecordingPacket, TopicCandidate
from tce.editorial.spoken_hooks import STYLES
from tce.hooks import studio_research as research

PLAIN = "spoken-only"
_METRICS = {"skip_rate", "stayed_to_watch", "completion_rate", "three_second_views"}


def _words(text):
    return findall(r"\w+", text.casefold().replace("’", "").replace("'", ""))


def _match(options, text):
    words = _words(text)
    matches = []
    for option in options:
        tokens = _words(option.get("text") or "")
        if tokens and words[:len(tokens)] == tokens:
            matches.append(option)
    # Even an unlabelled shorter alternative can make the attribution ambiguous.
    if len(matches) == 1 and len(_words(matches[0]["text"])) >= 3:
        style = matches[0].get("opening_style")
        if style in STYLES:
            return style
    return None


def receipt(packet, raw, kept, length):
    """Freeze the actual take and final cut separately, before a later re-edit."""
    options = packet.hook_options or []
    selected = next((o for o in options if o["id"] == packet.selected_hook_id), {})
    active = selected.get("opening_style")
    if active not in STYLES or not packet.script_phrases or selected["text"] != packet.script_phrases[0]:
        active = None
    return {
        "length": length or "unassigned",
        "selected": active,
        "picked": bool(active and selected.get("chosen_by") == "owner"),
        "recorded": _match(options, raw),
        "delivered": _match(options, kept),
    }


def summary(openings, outcomes):
    """One take per upload. Within a comparable group give every original one vote."""
    by_cut = {}
    takes = {}
    for item in openings:
        info = item.get("spoken")
        if not info or not item.get("candidate_id"):
            continue
        by_cut[item["upload_id"], item["render_ref"]] = item
        takes.setdefault(item["upload_id"], info)
    counts = Counter(
        (t["selected"], t["picked"], t["recorded"]) for t in takes.values()
    )
    groups = defaultdict(lambda: defaultdict(list))
    for row in outcomes:
        # A saved result already contains the immutable render receipt. Keep
        # measuring it even as the upload ages out of the recent picker.
        cut = by_cut.get((row.get("upload_id"), row.get("render_ref")))
        if not cut and row.get("spoken") and row.get("candidate_id"):
            cut = row
        if not cut or row.get("candidate_id") != cut["candidate_id"]:
            continue
        info = cut["spoken"]
        style = info.get("delivered")
        if style not in STYLES or row["metric"] not in _METRICS:
            continue
        if row.get("attribution") not in {"TCE publication receipt", "creator-confirmed version"}:
            continue
        if not row.get("exposures"):
            continue
        age = (date.fromisoformat(row["observed_on"]) - date.fromisoformat(row["published_on"])).days
        key = (info["length"], row["platform"], row["metric"], age,
               row["organic"], cut["hook_id"], style)
        groups[key][cut["candidate_id"]].append(research.measure(row))
    return {
        "takes": [
            dict(selected=s, picked=p, recorded=r, count=n)
            for (s, p, r), n in counts.items()
        ],
        "metrics": [
            dict(length=length, platform=platform, metric=metric, days=days, organic=organic,
                 visual=visual, style=style, originals=len(results),
                 value=round(mean(mean(values) for values in results.values()), 2))
            for (length, platform, metric, days, organic, visual, style), results in sorted(groups.items())
        ],
    }


async def source(db, ws, packet_id, candidate_id):
    if not packet_id or not candidate_id or ws not in owner_workspace_ids():
        return None
    result = await db.execute(
        select(RecordingPacket, TopicCandidate)
        .join(TopicCandidate, RecordingPacket.candidate_id == TopicCandidate.id)
        .where(
            RecordingPacket.workspace_id == ws,
            TopicCandidate.workspace_id == ws,
            RecordingPacket.id == packet_id,
            TopicCandidate.id == candidate_id,
            TopicCandidate.origin != "technical_validation",
        )
    )
    pair = result.one_or_none()
    if not pair or not any(o.get("opening_style") in STYLES for o in pair[0].hook_options or []):
        return None
    return pair[0], video_formats.version_length(pair[1], pair[0])
