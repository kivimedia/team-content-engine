"""Stage 4: voice on top, the bed ducked under it, every sound cue (whoosh, tick, ding, flash, riser) from
events.json, any spoken line added in the edit (a "voice" moment: the interviewer's question, T-29310) mixed into the
voice before its chain so the bed ducks under it too, two-pass loudnorm to -14 LUFS with a -1.5 dBTP ceiling; then mux with overlay.mp4 -> the reel."""
import json
import math
import os
import re
import subprocess

from . import replay

SFX_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'sfx')


def final_cmd(overlay, mix_wav, out, late_ms=0):
    """The last step: the finished picture and the finished sound into one file. `late_ms` (19-Nov): a recording with
    few pictures a second shows lips that trail the sound, so the plan may ask for the whole sound to play a moment
    later (TCE sets it from the recording itself). Cap the mux at the measured picture duration.
    With reordered H.264 frames, -shortest can discard the last pictures when AAC ends first."""
    cap = []
    if os.path.isfile(overlay):
        raw = subprocess.check_output(
            ['ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_entries', 'stream=duration',
             '-of', 'csv=p=0', str(overlay)], text=True, timeout=20,
        ).strip()
        if not raw or raw == 'N/A' or not math.isfinite(float(raw)) or float(raw) <= 0:
            raise ValueError("The finished video does not have a measurable duration.")
        cap = ['-t', raw]
    late = int(late_ms or 0)
    delay = ['-af', f'adelay={late}:all=1'] if late > 0 else []
    return ['ffmpeg', '-v', 'error', '-y', '-i', overlay, '-i', mix_wav, '-map', '0:v', '-map', '1:a', '-c:v', 'copy', *delay,
            '-c:a', 'aac', '-b:a', '256k', '-movflags', '+faststart', *cap, out]


def run(plan):
    work = plan['work']
    ev = json.load(open(os.path.join(work, 'events.json'), encoding='utf8'))
    dur = json.load(open(os.path.join(work, 'edit.json'), encoding='utf8'))['duration']
    hands_first = (ev.get("studio_opening") or {}).get("id") == "hands-sound-first" and ev["studio_opening"]["state"] == "applied"
    names = sorted({n for _, n, _ in ev['sfx']})
    for n in names:
        if not os.path.exists(os.path.join(SFX_DIR, f'{n}.mp3')):
            raise FileNotFoundError(f'sound "{n}" has no file {SFX_DIR}/{n}.mp3')
    inputs = ['-i', os.path.join(work, 'voice.wav')]
    bed = plan.get('bed')
    if bed:
        inputs += ['-stream_loop', '-1', '-i', bed]
    first_sfx = inputs.count('-i')          # count inputs, not args: -stream_loop adds two
    inputs += sum([['-i', os.path.join(SFX_DIR, f'{n}.mp3')] for n in names], [])
    idx = {n: first_sfx + k for k, n in enumerate(names)}
    voices = ev.get('voices') or []
    first_voice = inputs.count('-i')
    for _t, path, _g in voices:
        if not os.path.exists(path):
            raise FileNotFoundError(f'voice line has no file {path}')
        inputs += ['-i', path]
    receipt = ev.get("studio_opening") or {}
    opening = plan.get("studio_opening") or {}
    parts = []
    voice = "[0:a]"
    if replay.active(opening) and receipt.get("id") == opening["id"] and receipt.get("state") == "applied":
        source_duration = dur
        dur = replay.output_duration(opening)
        parts.append(replay.audio_filter(opening, dur, [(0, source_duration)], voice))
        voice = "[replayvoice]"
    if voices:
        labs = ''
        for k, (t, _path, g) in enumerate(voices):
            ms = max(0, int(t * 1000))
            parts.append(f"[{first_voice + k}:a]aformat=channel_layouts=mono,aresample=48000,adelay={ms}|{ms},volume={g}dB[q{k}]")
            labs += f'[q{k}]'
        parts.append(f"{voice}aformat=channel_layouts=mono,aresample=48000[vmain]")
        parts.append(f"[vmain]{labs}amix=inputs={len(voices) + 1}:normalize=0:duration=first[withq]")
        voice = "[withq]"
    parts.append(f"{voice}highpass=f=85,acompressor=threshold=-20dB:ratio=3:attack=8:release=120:makeup=3,"
             "equalizer=f=3200:t=q:w=1.2:g=2,aresample=48000,asplit=2[vo][vkey]")
    mixin = ['[vo]']
    if bed:
        parts.append(f"[1:a]aresample=48000,atrim=0:{dur},asetpts=PTS-STARTPTS,volume={plan.get('bed_gain_db', -15)}dB,"
                     f"afade=t=out:st={max(0.0, dur - 0.15):.2f}:d=0.15[bedraw]")
        quiet_intro = ",volume=0:enable='lt(t,1.25)'" if hands_first else ""
        parts.append('[bedraw][vkey]sidechaincompress=threshold=0.03:ratio=6:attack=15:release=250'+quiet_intro+'[bed]')
        mixin.append('[bed]')
    else:
        parts.append('[vkey]anullsink')
    counts = {n: sum(1 for _, m, _ in ev['sfx'] if m == n) for n in names}
    for n in names:
        labs = ''.join(f'[{n}{k}]' for k in range(counts[n]))
        parts.append(f"[{idx[n]}:a]aresample=48000,asplit={counts[n]}{labs}" if counts[n] > 1 else f"[{idx[n]}:a]aresample=48000[{n}0]")
    seen = {n: 0 for n in names}
    for j, (t, n, g) in enumerate(ev['sfx']):
        k = seen[n]
        seen[n] += 1
        ms = max(0, int((t - (0.05 if n == 'whoosh' else 0.0)) * 1000))
        parts.append(f"[{n}{k}]adelay={ms}|{ms},volume={g - 4}dB[s{j}]")
        mixin.append(f'[s{j}]')
    parts.append(f"{''.join(mixin)}amix=inputs={len(mixin)}:normalize=0:duration=first,atrim=0:{dur}[mixraw]")
    base = ';\n'.join(parts)

    def go(tail, out):
        fs = os.path.join(work, 'mix.filter')
        open(fs, 'w').write(base + f';\n[mixraw]{tail}[mout]')
        r = subprocess.run(['ffmpeg', '-v', 'info', '-y'] + inputs + ['-filter_complex_script', fs, '-map', '[mout]'] + out,
                           capture_output=True, text=True)
        if r.returncode:
            raise RuntimeError(r.stderr[-1500:])
        return r
    r = go('loudnorm=I=-14:TP=-1.5:LRA=9:print_format=json', ['-f', 'null', '-'])
    m = json.loads(re.findall(r'\{[^{}]*"input_i"[^{}]*\}', r.stderr)[-1])
    go(f"loudnorm=I=-14:TP=-1.5:LRA=9:measured_I={m['input_i']}:measured_TP={m['input_tp']}:measured_LRA={m['input_lra']}:"
       f"measured_thresh={m['input_thresh']}:offset={m['target_offset']}:linear=true,alimiter=limit=0.84:level=false,aresample=48000",
       ['-c:a', 'pcm_s16le', os.path.join(work, 'mix.wav')])
    out = plan['out']
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    subprocess.run(final_cmd(os.path.join(work, 'overlay.mp4'), os.path.join(work, 'mix.wav'), out, plan.get('sound_delay_ms')), check=True)
    print(f"mix: {len(ev['sfx'])} cues, {len(voices)} voice lines, bed {'on' if bed else 'off'} -> {out}")
    return out
