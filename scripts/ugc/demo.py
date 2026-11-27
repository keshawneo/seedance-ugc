"""Synthetic test video: stand-in clips, app footage, captions layer, music, SFX.

Nothing here is real footage. It exists so the edit tools can be tested
before any Seedance or H3 clip exists.
"""
from __future__ import annotations

import json
from pathlib import Path

from . import ff


def make(root: Path, segments: int = 3, seconds: float = 3.0) -> Path:
    root = Path(root)
    for sub in ("clips", "app", "captions", "audio"):
        (root / sub).mkdir(parents=True, exist_ok=True)

    tones = [220, 330, 440, 550, 660, 770]
    segs = []
    for i in range(segments):
        sid = f"s{i + 1}"
        clip = root / "clips" / f"{sid}.mp4"
        # Stand-in for a generated clip: moving test pattern, a "voice" tone.
        ff.run([
            "-f", "lavfi", "-i", f"testsrc2=size=720x1280:rate=24:duration={seconds}",
            "-f", "lavfi", "-i", f"sine=frequency={tones[i % len(tones)]}:sample_rate=48000:duration={seconds}",
            "-af", "tremolo=f=3:d=0.4,volume=0.5",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-shortest", clip,
        ])
        seg = {"id": sid, "clip": f"clips/{sid}.mp4"}
        if i == 1:
            seg["overlay"] = {"file": "app/screen.mp4", "start": 0.5, "dur": 1.8, "mode": "pip"}
        if i == 0:
            seg["captions"] = "captions/s1.mov"
        if i == 1:
            seg["caption_words"] = "captions/s2.words.json"
        if i == 2:
            seg["caption_words"] = "captions/s3.srt"
        segs.append(seg)

    line = "Okay so I finally moved my savings and this actually pays me interest".split()
    step = (seconds - 0.4) / len(line)
    words = [{"w": w, "start": round(0.2 + k * step, 3), "end": round(0.2 + (k + 0.85) * step, 3)}
             for k, w in enumerate(line)]
    (root / "captions" / "s2.words.json").write_text(json.dumps({"words": words}, indent=2) + "\n")
    (root / "captions" / "s3.srt").write_text(
        "1\n00:00:00,150 --> 00:00:01,300\nNo fees, no minimums.\n\n"
        "2\n00:00:01,600 --> 00:00:02,800\nTook me two minutes.\n"
    )

    ff.run(["-f", "lavfi", "-i", "smptebars=size=886x1920:rate=30:duration=3",
            "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p", root / "app" / "screen.mp4"])
    # Caption layer with alpha: a white bar in the lower third, transparent elsewhere.
    # The format filter sits inside the source graph so the colour source itself
    # negotiates RGBA; converting afterwards would give an opaque layer.
    ff.run(["-f", "lavfi", "-i",
            f"color=c=black@0.0:size=1080x1920:rate=30:duration={seconds},format=rgba,"
            # replace=1 writes the box's alpha instead of blending into alpha 0.
            "drawbox=x=140:y=1300:w=800:h=110:color=white@0.9:t=fill:replace=1",
            "-c:v", "qtrle", "-pix_fmt", "argb", root / "captions" / "s1.mov"])
    ff.run(["-f", "lavfi", "-i", "sine=frequency=110:sample_rate=48000:duration=4",
            "-af", "volume=0.6", root / "audio" / "music.wav"])
    ff.run(["-f", "lavfi", "-i", "anoisesrc=color=pink:amplitude=0.05:sample_rate=48000:duration=4",
            root / "audio" / "roomtone.wav"])
    ff.run(["-f", "lavfi", "-i", "sine=frequency=1200:sample_rate=48000:duration=0.12",
            "-af", "afade=t=out:st=0.06:d=0.06", root / "audio" / "tap.wav"])

    manifest = {
        "id": "demo-001",
        "brand": "acme",
        "note": "Synthetic test video. Not real footage.",
        "segments": segs,
        "music": {"file": "audio/music.wav", "gain_db": -20, "duck": True},
        "roomtone": {"file": "audio/roomtone.wav", "gain_db": -38},
        "sfx": [{"file": "audio/tap.wav", "at": seconds + 0.6, "gain_db": -8}],
        "finish": {"blur": 0.4, "grain": 6},
        "loudness": {"target": -14, "tp": -1.0},
    }
    path = root / "video.json"
    path.write_text(json.dumps(manifest, indent=2) + "\n")
    return path
