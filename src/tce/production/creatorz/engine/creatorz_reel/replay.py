"""The marked mistake, held frame, replay and correction on the kept edit clock."""

MISTAKE_END = 0.65
HOLD_END = 1.10
REPLAY_END = 1.70


def source_time(plan, t):
    """None denotes the silent freeze. The video holds the last mistake frame there."""
    if t < MISTAKE_END:
        return plan["mistake_s"] + t
    if t < HOLD_END:
        return None
    if t < REPLAY_END:
        return plan["mistake_s"] + t - HOLD_END
    return plan["correction_s"] + t - REPLAY_END


def segments(plan, duration):
    """Return output spans and the corresponding starting time in the kept recording."""
    opening_end = min(plan["end_s"], duration)
    edges = sorted(
        {
            0,
            duration,
            opening_end,
            *(x for x in (MISTAKE_END, HOLD_END, REPLAY_END) if x < opening_end),
        }
    )
    for start, end in zip(edges, edges[1:]):
        yield start, end, source_time(plan, start) if start < opening_end else start


def captions(plan, duration, cues):
    result = []
    for start, end, pos in segments(plan, duration):
        if pos is None:
            continue
        for a, b, text in cues:
            first, last = max(a, pos), min(b, pos + end - start)
            if first < last:
                result.append((round(start + first - pos, 3), round(start + last - pos, 3), text))
    return result


def audio_filter(plan, duration, keep, input_label):
    """Read marked audio from real kept ranges. Preserve silence on a held/ended frame."""
    parts = []
    for start, end, pos in segments(plan, duration):
        remaining = end - start
        if pos is not None:
            for raw_start, raw_end in keep:
                length = raw_end - raw_start
                if pos < length:
                    span = min(remaining, length - pos)
                    parts.append((raw_start + pos, span))
                    remaining -= span
                    if remaining < 0.000001:
                        break
                pos = max(0, pos - length)
        if remaining > 0.000001:
            parts.append((None, remaining))

    filters = []
    for index, (start, span) in enumerate(parts):
        stop = (start or 0) + span
        mute = ",volume=0" if start is None else ""
        filters.append(
            f"{input_label}atrim=start={start or 0:.8f}:end={stop:.8f},asetpts=PTS-STARTPTS"
            f"{mute},apad=whole_dur={span:.8f},atrim=duration={span:.8f}[replay{index}]"
        )
    labels = "".join(f"[replay{i}]" for i in range(len(parts)))
    filters.append(f"{labels}concat=n={len(parts)}:v=0:a=1[replayvoice]")
    return ";".join(filters)
