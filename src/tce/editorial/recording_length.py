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


def recording_details(candidate, packet):
    fields = {"video_length": recording_length(candidate, packet)}
    if news_rules.owner_policy(getattr(candidate, "workspace_id", None)):
        from tce.editorial import packets

        timing = packets.format_script_check(candidate, packet)
        fields.update(
            video_format=packets._script_length(candidate) or None,
            video_length_suggested=False,
            estimated_seconds=timing["seconds"],
            length_in_range=timing["in_range"],
        )
    else:
        from tce.editorial.lane_profile import has_lengths, planned_length

        if has_lengths(getattr(candidate, "workspace_id", None)):
            # 17-Dec: the length planned for this client's idea, or none at all (never the
            # "regular" every unplanned idea falls back to).
            planned = planned_length(candidate) or None
            fields = {"video_length": planned, "video_format": planned}
    return fields
