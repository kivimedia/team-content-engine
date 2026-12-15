"""Owner-only, observational hook trials. Never schedule a post or change a saved choice."""

from __future__ import annotations

from collections import defaultdict
from statistics import mean

from tce.db.workspace_filter import owner_workspace_ids
from tce.hooks import studio_research as research

TARGET = 12
_PROOF = {
    "comment-answer",
    "proof-pop",
    "payoff-rewind",
    "mistake-replay",
    "split-screen",
    "blind-ab",
    "beat-the-clock",
    "hands-sound-first",
}
_TITLE = {
    "word-behind",
    "word-by-word",
    "outline-behind-title",
    "window-grow",
    "freeze-stamp",
    "big-number",
}


def _contrast(hooks) -> bool:
    return bool(_PROOF.intersection(hooks) and _TITLE.intersection(hooks))


# Repeated measurements of a single post must not train the entire catalog.
_MIN_TOPICS = 3
_PRIORITY = {
    "bookings": 5,
    "qualified_inquiries": 4,
    "stayed_to_watch": 3,
    "skip_rate": 3,
    "completion_rate": 3,
    "average_percentage_viewed": 3,
    "average_watch_seconds": 3,
    "three_second_views": 3,
    "saves": 2,
    "shares": 1,
}
_PROVENANCE = {"TCE publication receipt", "creator-confirmed version"}


def _usable(pair: dict) -> bool:
    a, b = pair["first"], pair["second"]
    return (
        all(r.get("hook_id") != "spoken-only" for r in (a, b))
        and pair["metric"] in _PRIORITY
        and a.get("upload_id")
        and a.get("upload_id") == b.get("upload_id")
        and a.get("body_signature")
        and a.get("body_signature") == b.get("body_signature")
        and all(r.get("attribution") in _PROVENANCE for r in (a, b))
    )


def _fair(outcomes):
    return [pair for pair in research.compare(outcomes, limit=None) if _usable(pair)]


def ranking(ws) -> dict[str, float]:
    """Return directional tie-breaks. One vote per topic, never raw popular post counts."""
    if ws not in owner_workspace_ids():
        return {}
    rows = list(research.stored(ws).get("outcomes", {}).values())
    # Repeated measurements can replace a vote but cannot multiply it. Prefer
    # specific business goals over a watch metric for the same two openings.
    trials = {}
    effort = {}
    for pair in research.compare(rows, limit=None):
        a, b = pair["first"], pair["second"]
        key = (
            a["candidate_id"],
            a.get("upload_id"),
            a["platform"],
            a["organic"],
            tuple(sorted((a["render_ref"], b["render_ref"]))),
        )
        if pair["metric"] == "creator_minutes":
            effort[key] = pair
        if not _usable(pair):
            continue
        if key not in trials or _PRIORITY[pair["metric"]] >= _PRIORITY[trials[key]["metric"]]:
            trials[key] = pair
    scores = defaultdict(lambda: defaultdict(list))
    for key, pair in trials.items():
        winner = pair["winner"]
        if not winner:
            continue
        # An opening that saved no creator time and took more work cannot move
        # up solely because another post performed a little better.
        if key in effort and effort[key]["winner"] not in (None, winner):
            continue
        for row in (pair["first"], pair["second"]):
            scores[row["hook_id"]][row["candidate_id"]].append(
                1 if row["hook_id"] == winner else -1
            )
    return {
        hook: round(mean(mean(group) for group in topics.values()), 4)
        for hook, topics in scores.items()
        if len(topics) >= _MIN_TOPICS
    }


def pilot(openings: list[dict], posts: list[dict], outcomes: list[dict]) -> dict:
    """The first twelve eligible owner takes. A changed cut starts a different comparison."""
    groups = defaultdict(list)
    for item in sorted(openings, key=lambda o: o.get("rendered_at") or ""):
        if not item.get("body_signature") or not item.get("candidate_id"):
            continue
        key = (item["candidate_id"], item["upload_id"], item["body_signature"])
        groups[key].append(item)
    measured = {
        (pair["first"]["candidate_id"], pair["first"]["upload_id"], pair["first"]["body_signature"])
        for pair in _fair(outcomes)
        if _contrast([pair["first"]["hook_id"], pair["second"]["hook_id"]])
    }
    linked = {(r["upload_id"], r["render_ref"]) for r in posts}
    videos = {}
    for key, group in groups.items():
        cid, upload_id, _ = key
        if cid not in videos and len(videos) == TARGET:
            continue
        options = list(dict.fromkeys(v["hook_id"] for v in group))
        posted = {v["hook_id"] for v in group if (upload_id, v["render_ref"]) in linked}
        # Keep the most advanced pair if the same topic has several takes.
        state = (
            "measured"
            if key in measured
            else "published"
            if _contrast(posted)
            else "paired"
            if _contrast(options)
            else "single"
        )
        stage = ["single", "paired", "published", "measured"].index(state)
        if cid in videos and videos[cid]["stage"] >= stage:
            continue
        videos[cid] = {
            "candidate_id": cid,
            "upload_id": upload_id,
            "title": group[0].get("title") or "Video",
            "hooks": options,
            "state": state,
            "stage": stage,
        }
    return {
        "target": TARGET,
        "videos": list(videos.values()),
        "paired": sum(v["stage"] >= 1 for v in videos.values()),
        "measured": sum(v["state"] == "measured" for v in videos.values()),
    }
