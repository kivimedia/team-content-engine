"""The planned recording length shared by Ready and Continue cards."""

from tce.editorial import news_rules


def recording_length(candidate, packet) -> str:
    # Match the weekly planner. A packet's format indicates the editorial
    # shape of its story. Neither that nor the number of cues defines length.
    if getattr(packet, "candidate_id", None) not in (None, getattr(candidate, "id", None)):
        return "regular"
    gates = getattr(candidate, "gates", None)
    length = gates.get("_video_format") if isinstance(gates, dict) else None
    if length in ("short", "medium") and news_rules.owner_policy(getattr(candidate, "workspace_id", None)):
        return length
    return "regular"
