#!/usr/bin/env python3
"""Re-time a separately recorded voice track (e.g. ElevenLabs) to a generated clip's own lip timing.

Seedance re-voices a reference audio and shifts each line. This cuts the voice track into lines
(using Whisper word timings of the voice) and places each line where the same line starts in the
clip (Whisper word timings of the clip's own audio), then muxes it over the clip's picture.
Usage: retime_voice.py clip.mp4 voice.flac voice_words.json clip_words.json out.mp4 "line|line|..."
"""
import json, re, subprocess, sys

def words(path):
    d = json.load(open(path))
    out = []
    for seg in d["transcription"]:
        w = re.sub(r"[^a-z0-9']", "", seg["text"].lower())
        if w:
            out.append((w, seg["offsets"]["from"] / 1000, seg["offsets"]["to"] / 1000))
    return out

def find(ws, first, start_idx):
    for i in range(start_idx, len(ws)):
        if ws[i][0] == first:
            return i
    raise SystemExit(f"word {first!r} not found")

clip, voice, vw, cw, out, lines = sys.argv[1:7]
lines = [l.split() for l in lines.split("|")]
V, C = words(vw), words(cw)
vi = ci = 0
spans = []
for line in lines:
    first = re.sub(r"[^a-z0-9']", "", line[0].lower()); last = re.sub(r"[^a-z0-9']", "", line[-1].lower())
    vs = find(V, first, vi); ve = find(V, last, vs)
    cs = find(C, first, ci)
    spans.append((max(0, V[vs][1] - 0.04), V[ve][2] + 0.06, C[cs][1]))
    vi, ci = ve + 1, cs + 1
dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", clip],
                           capture_output=True, text=True).stdout)
import os, tempfile
tmp = tempfile.mkdtemp()
ff = ["ffmpeg", "-nostdin", "-v", "error", "-y"]
inputs, chains = [], []
for k, (a, b, at) in enumerate(spans):
    seg = os.path.join(tmp, f"l{k}.wav")
    subprocess.run(ff + ["-ss", f"{a:.3f}", "-to", f"{b:.3f}", "-i", voice, "-af",
                         f"afade=t=in:d=0.02,afade=t=out:st={max(0, b - a - 0.03):.3f}:d=0.03,adelay={int(at * 1000)}:all=1",
                         "-ar", "48000", "-ac", "1", seg], check=True)
    inputs += ["-i", seg]
    chains.append(f"[{k + 1}:a]")
fc = f"{''.join(chains)}amix=inputs={len(chains)}:normalize=0:duration=longest,apad=whole_dur={dur:.3f}[a]"
subprocess.run(ff + ["-i", clip] + inputs + ["-filter_complex", fc, "-map", "0:v", "-map", "[a]",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-t", f"{dur:.3f}", out], check=True)
for (a, b, at), l in zip(spans, lines):
    print(f"{' '.join(l):35s} voice {a:5.2f}-{b:5.2f}  placed at {at:5.2f}")
