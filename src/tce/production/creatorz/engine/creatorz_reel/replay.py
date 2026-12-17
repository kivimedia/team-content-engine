"""One edit clock for the result rewind, mistake replay, captions and voice."""

IDS = {"mistake-replay", "payoff-rewind"}
RESULT_END = 0.72
REWIND_END = 1.20
HOLD_S = 0.45
DEFAULT_MISTAKE_S = 0.65


def active(plan):
    return plan.get("id") in IDS and plan.get("state") == "ready"


def mistake_end(plan):
    return plan.get("mistake_length", DEFAULT_MISTAKE_S)


def hold_end(plan):
    return mistake_end(plan) + HOLD_S


def prefix_end(plan):
    if plan["id"] == "payoff-rewind":
        return REWIND_END
    return hold_end(plan) + mistake_end(plan)


def body_start(plan):
    return plan.get("setup_s", 0) if plan["id"] == "payoff-rewind" else plan["correction_s"]


def output_duration(plan):
    return prefix_end(plan) + plan["duration"] - body_start(plan)


def source_time(plan, t):
    """The sound and caption clock. None means no voice on this part of the prefix."""
    prefix = prefix_end(plan)
    if t >= prefix:
        return body_start(plan) + (t - prefix)
    if plan["id"] == "payoff-rewind":
        return None
    if t < mistake_end(plan):
        return plan["mistake_s"] + t
    if t < hold_end(plan):
        return None
    return plan["mistake_s"] + (t - hold_end(plan))


def result_time(plan, t):
    """Land on the marked result even by EOF. Reverse the picture once."""
    result = plan["result_s"]
    end = max(result, min(result + RESULT_END, plan["duration"] - 0.04))
    if t < RESULT_END:
        return min(end, result + t)
    setup = body_start(plan)
    # A creator may have filmed the payoff first. In that case rewind the
    # payoff into its own start, then cut directly to the marked setup.
    start = setup if setup < result else 0
    u = min(1, (t - RESULT_END) / (REWIND_END - RESULT_END))
    return start + (end - start) * (1 - u * u * (3 - 2 * u))


def segments(plan, duration):
    """Map each span of the final cut to the kept recording, without a second correction."""
    prefix = prefix_end(plan)
    boundaries = [prefix]
    if plan["id"] == "mistake-replay":
        boundaries = [mistake_end(plan), hold_end(plan), prefix]
    edges = [0, *(x for x in boundaries if x < duration), duration]
    for start, end in zip(edges, edges[1:]):
        yield start, end, source_time(plan, start)


def split_shots(plan, shots):
    """A caption phrase cannot straddle a cut from mistake to correction."""
    cuts = [body_start(plan)]
    if plan["id"] == "mistake-replay":
        cuts.extend([plan["mistake_s"], plan["mistake_s"] + mistake_end(plan)])
    out = []
    for shot in shots:
        a, b = shot["out_in"], shot["out_out"]
        edges = [a, *sorted(set(c for c in cuts if a < c < b)), b]
        for start, end in zip(edges, edges[1:]):
            words = [w for w in shot["owords"] if start <= w["s"] < end]
            out.append(dict(shot, out_in=start, out_out=end, owords=words))
    return out


def cues(plan):
    # Only locally bundled effects accompany the result and visual reverse.
    return [(0, "ding", -9), (RESULT_END, "whoosh", -5)] if plan["id"] == "payoff-rewind" else []


def events(plan, entries):
    """Keep sound cues, flashes and voice inserts on the same clock as their pictures."""
    offset = prefix_end(plan) - body_start(plan)
    return [(t + offset, *args) for t, *args in entries if t >= body_start(plan)]


def captions(plan, duration, cues):
    result = []
    for start, end, pos in segments(plan, duration):
        if pos is None:
            continue
        for a, b, text in cues:
            first, last = max(a, pos), min(b, pos + end - start)
            if last - first >= 0.001:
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
