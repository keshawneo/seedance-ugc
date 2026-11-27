"""Audio pass: voice + music (ducked) + room tone + SFX, then two-pass loudness."""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import ff
from .manifest import SAMPLE_RATE, Video


def config_digest(video: Video) -> str:
    """Hash of everything the audio pass reads besides the voice track."""
    d = video.data
    files = []
    for key in ("music", "roomtone"):
        if d.get(key):
            files.append(ff.sha256(video.resolve(d[key]["file"])))
    for cue in d.get("sfx", []):
        files.append(ff.sha256(video.resolve(cue["file"])))
    return ff.digest({
        "music": d.get("music"), "roomtone": d.get("roomtone"),
        "sfx": d.get("sfx", []), "loudness": video.loudness, "files": files,
    })


def mix(video: Video, voice: Path, total: float, out: Path, work: Path) -> dict:
    """Write the final mix to `out` (48 kHz stereo WAV). Returns loudness stats."""
    d = video.data
    inputs: list[str] = ["-i", str(voice)]
    chains: list[str] = []
    labels: list[str] = []
    n = 1

    music = d.get("music")
    voice_label = "[0:a]"
    if music:
        inputs += ["-stream_loop", "-1", "-i", str(video.resolve(music["file"]))]
        gain = music.get("gain_db", -18)
        chains.append(
            f"[{n}:a]atrim=0:{total:.3f},asetpts=PTS-STARTPTS,aresample={SAMPLE_RATE},"
            f"aformat=channel_layouts=stereo,volume={gain}dB[mus]"
        )
        if music.get("duck", True):
            chains.append("[0:a]asplit=2[vox][key]")
            voice_label = "[vox]"
            # Dip the music while someone speaks, release in the gaps.
            chains.append(
                "[mus][key]sidechaincompress=threshold=0.02:ratio=8:attack=20:release=350[mduck]"
            )
            labels.append("[mduck]")
        else:
            labels.append("[mus]")
        n += 1

    room = d.get("roomtone")
    if room:
        inputs += ["-stream_loop", "-1", "-i", str(video.resolve(room["file"]))]
        gain = room.get("gain_db", -40)
        chains.append(
            f"[{n}:a]atrim=0:{total:.3f},asetpts=PTS-STARTPTS,aresample={SAMPLE_RATE},"
            f"aformat=channel_layouts=stereo,volume={gain}dB[room]"
        )
        labels.append("[room]")
        n += 1

    for i, cue in enumerate(d.get("sfx", [])):
        inputs += ["-i", str(video.resolve(cue["file"]))]
        ms = int(round(float(cue["at"]) * 1000))
        gain = cue.get("gain_db", -6)
        chains.append(
            f"[{n}:a]aresample={SAMPLE_RATE},aformat=channel_layouts=stereo,"
            f"adelay={ms}|{ms},volume={gain}dB[sfx{i}]"
        )
        labels.append(f"[sfx{i}]")
        n += 1

    all_labels = [voice_label] + labels
    if len(all_labels) == 1:
        chains.append(f"{voice_label}anull[raw]")
    else:
        chains.append(
            "".join(all_labels)
            + f"amix=inputs={len(all_labels)}:duration=first:dropout_transition=0:normalize=0[raw]"
        )

    raw = work / "mix_raw.wav"
    ff.run(inputs + ["-filter_complex", ";".join(chains), "-map", "[raw]",
                     "-t", f"{total:.3f}", "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", raw])

    target = video.loudness["target"]
    tp = video.loudness["tp"]
    measure = ff.analyse(["-i", raw, "-af",
                          f"loudnorm=I={target}:TP={tp}:LRA=11:print_format=json", "-f", "null", "-"])
    stats = _loudnorm_json(measure)
    af = (
        f"loudnorm=I={target}:TP={tp}:LRA=11:linear=true:"
        f"measured_I={stats['input_i']}:measured_TP={stats['input_tp']}:"
        f"measured_LRA={stats['input_lra']}:measured_thresh={stats['input_thresh']}:"
        f"offset={stats['target_offset']},aresample={SAMPLE_RATE}"
    )
    ff.run(["-i", raw, "-af", af, "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", out])
    return stats


def _loudnorm_json(stderr: str) -> dict:
    m = re.search(r"\{[^{}]*\"input_i\"[^{}]*\}", stderr, re.S)
    if not m:
        raise ff.FFError("could not read loudnorm measurement")
    return json.loads(m.group(0))
