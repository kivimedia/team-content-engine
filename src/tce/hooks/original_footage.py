"""Cut silent or ambient footage on the creator's timeline and keep its optional source audio."""

from pathlib import Path

from tce.production import media


async def render(src: Path, out: Path, keep: list[list[float]], has_audio: bool):
    ff = media.ffmpeg_path()
    if not ff:
        raise media.StepUnavailableError("FFmpeg is needed to edit this footage.")
    branches = []
    order = []
    for index, (start, end) in enumerate(keep):
        span = f"start={start:.6f}:end={end:.6f}"
        branches.append(f"[0:v]trim={span},setpts=PTS-STARTPTS[v{index}]")
        order.append(f"[v{index}]")
        if has_audio:
            branches.append(f"[0:a]atrim={span},asetpts=PTS-STARTPTS[a{index}]")
            order.append(f"[a{index}]")
    outputs = "[vc][a]" if has_audio else "[vc]"
    branches.append("".join(order) + f"concat=n={len(keep)}:v=1:a={int(has_audio)}{outputs}")
    branches.append("[vc]fps=30,setsar=1[v]")
    audio = ["-map", "[a]", "-c:a", "aac"] if has_audio else ["-an"]
    await media._ffmpeg(
        ff,
        [
            "-hide_banner",
            "-loglevel",
            "error",
            "-y",
            "-i",
            str(src.resolve()),
            "-filter_complex",
            ";".join(branches),
            "-map",
            "[v]",
            *audio,
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-pix_fmt",
            "yuv420p",
            "-movflags",
            "+faststart",
            str(out.resolve()),
        ],
        cwd=out.parent,
    )
