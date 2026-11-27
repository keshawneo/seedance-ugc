"""Caption layers: word timings -> word-by-word cards -> a transparent video.

The cards are drawn by a small Swift program using CoreText (part of macOS),
because Homebrew's ffmpeg may lack libass and drawtext. Each distinct card is
drawn once as a PNG and held for its duration with ffmpeg's concat demuxer,
so a 10-second layer costs a few dozen images, not 300 frames.

Word timings come from a JSON file, an SRT file (for example Whisper output),
or `estimate()`, which spreads a known script line across the clip's speech.
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path

from . import ff, layout
from .manifest import FPS, Video

CAPTION_VERSION = "1"
HERE = Path(__file__).resolve().parent.parent          # scripts/
SWIFT_SRC = HERE / "captions" / "caption_render.swift"
BIN_DIR = HERE / ".build"

LAYER_W, LAYER_H = 1080, 1920

DEFAULT_STYLE = {
    "font": "",                # empty: the system font at `weight`
    "size": 76,
    "weight": "heavy",
    "color": "#FFFFFF",
    "highlight": "#FFE14D",    # neutral default; set the brand colour in the manifest
    "highlight_text": "#111111",
    "active_style": "color",   # "color": active word recoloured; "box": pill behind it
    "stroke": "#000000",
    "stroke_width": 7,
    "shadow": True,
    "y": 0.64,                 # block centre, from the top; clear of TikTok and Reels UI.
                               # Segments with a PiP overlay place captions above it instead.
    "max_width": 0.80,
    "line_spacing": 1.08,
    "uppercase": False,
    "box_padding": 14,
    "box_radius": 18,
}

PAGE = {"max_words": 3, "max_chars": 18, "gap": 0.6}


# ---------------------------------------------------------------- timings

def load_words(path: Path) -> dict:
    """Return {"words": [{"w", "start", "end"}], "estimated": bool}."""
    path = Path(path)
    if path.suffix.lower() == ".srt":
        return {"words": _srt_words(path.read_text()), "estimated": False}
    data = json.loads(path.read_text())
    words = data["words"] if isinstance(data, dict) else data
    out = []
    for w in words:
        text = str(w.get("w", w.get("word", ""))).strip()
        if text:
            out.append({"w": text, "start": float(w["start"]), "end": float(w["end"])})
    out.sort(key=lambda w: w["start"])
    return {"words": out, "estimated": bool(isinstance(data, dict) and data.get("estimated"))}


_TS = r"(\d+):(\d{2}):(\d{2})[,.](\d{3})"


def _secs(h, m, s, ms) -> float:
    return int(h) * 3600 + int(m) * 60 + int(s) + int(ms) / 1000


def _srt_words(text: str) -> list[dict]:
    words = []
    for block in re.split(r"\n\s*\n", text.strip()):
        m = re.search(_TS + r"\s*-->\s*" + _TS, block)
        if not m:
            continue
        start, end = _secs(*m.groups()[:4]), _secs(*m.groups()[4:])
        body = block[m.end():].strip()
        body = re.sub(r"<[^>]+>", "", body).replace("\n", " ")
        toks = body.split()
        words += _spread(toks, [(start, end)])
    return words


def _spread(tokens: list[str], spans: list[tuple[float, float]]) -> list[dict]:
    """Spread tokens over speech spans in proportion to their length."""
    if not tokens or not spans:
        return []
    weights = [len(t) + 2 for t in tokens]
    total_w = float(sum(weights))
    total_t = sum(e - s for s, e in spans)

    def at(frac: float) -> float:
        t = frac * total_t
        for s, e in spans:
            if t <= (e - s) + 1e-9:
                return s + t
            t -= (e - s)
        return spans[-1][1]

    out, acc = [], 0.0
    for tok, w in zip(tokens, weights):
        out.append({"w": tok, "start": round(at(acc / total_w), 3),
                    "end": round(at((acc + w) / total_w), 3)})
        acc += w
    return out


def estimate(video: Video, seg: dict, text: str, duration: float) -> dict:
    """Estimate word timings for a known line from the clip's speech."""
    clip = video.resolve(seg["clip"])
    start = float(seg.get("in", 0))
    spans = [(0.0, duration)]
    if ff.has_audio(clip):
        err = ff.analyse(["-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", clip, "-map", "0:a:0",
                          "-af", "silencedetect=noise=-35dB:d=0.25", "-f", "null", "-"])
        silences = []
        for m in re.finditer(r"silence_start:\s*(-?[\d.]+)(?:.*?\n.*?silence_end:\s*(-?[\d.]+))?", err, re.S):
            s = max(0.0, float(m.group(1)))
            e = float(m.group(2)) if m.group(2) else duration
            silences.append((s, min(e, duration)))
        voiced, cur = [], 0.0
        for s, e in silences:
            if s - cur > 0.05:
                voiced.append((cur, s))
            cur = max(cur, e)
        if duration - cur > 0.05:
            voiced.append((cur, duration))
        if voiced:
            spans = voiced
    words = _spread(text.split(), spans)
    return {"estimated": True,
            "note": "Spread across detected speech by word length. Replace with real timings (Whisper) before final.",
            "words": words}


# ---------------------------------------------------------------- cards

def pages(words: list[dict], cfg: dict | None = None) -> list[list[dict]]:
    cfg = {**PAGE, **(cfg or {})}
    out: list[list[dict]] = []
    cur: list[dict] = []
    for w in words:
        chars = sum(len(x["w"]) + 1 for x in cur) + len(w["w"])
        gap = (w["start"] - cur[-1]["end"]) if cur else 0
        if cur and (len(cur) >= cfg["max_words"] or chars > cfg["max_chars"] or gap > cfg["gap"]):
            out.append(cur)
            cur = []
        cur.append(w)
        if re.search(r"[.!?]$", w["w"]):
            out.append(cur)
            cur = []
    if cur:
        out.append(cur)
    return out


def timeline(words: list[dict], duration: float, cfg: dict | None = None) -> list[dict]:
    """Return [{"words", "active", "start", "end"}] covering 0..duration in whole frames.
    Blank stretches have words = []."""
    events = []
    pgs = pages(words, cfg)
    for pi, page in enumerate(pgs):
        next_page_start = pgs[pi + 1][0]["start"] if pi + 1 < len(pgs) else duration
        texts = [w["w"] for w in page]
        for i, w in enumerate(page):
            start = w["start"]
            if i + 1 < len(page):
                end = page[i + 1]["start"]
            else:
                # Hold the last word briefly, but never into the next page.
                end = min(max(w["end"], start + 0.25) + 0.15, next_page_start)
            events.append({"words": texts, "active": i, "start": start, "end": end})

    # Quantise to frames and fill gaps with blank cards.
    total = max(1, round(duration * FPS))
    out, cursor = [], 0
    for ev in events:
        s = min(total, max(cursor, round(ev["start"] * FPS)))
        e = min(total, max(s, round(ev["end"] * FPS)))
        if s > cursor:
            out.append({"words": [], "active": None, "f0": cursor, "f1": s})
        if e > s:
            out.append({"words": ev["words"], "active": ev["active"], "f0": s, "f1": e})
        cursor = max(cursor, e)
    if cursor < total:
        out.append({"words": [], "active": None, "f0": cursor, "f1": total})
    return out


# ---------------------------------------------------------------- render

def _binary() -> Path:
    """Compile the Swift renderer once per source version."""
    src_hash = hashlib.sha256(SWIFT_SRC.read_bytes()).hexdigest()[:12]
    binary = BIN_DIR / f"caption-render-{src_hash}"
    if not binary.exists():
        BIN_DIR.mkdir(parents=True, exist_ok=True)
        proc = subprocess.run(["swiftc", "-O", str(SWIFT_SRC), "-o", str(binary)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if proc.returncode != 0:
            raise ff.FFError(f"swiftc failed:\n{proc.stderr[-2000:]}")
    return binary


def style_for(video: Video, seg: dict | None = None) -> dict:
    """The caption style for a segment. On segments with a picture-in-picture
    app overlay, captions sit just above the overlay unless the segment sets y."""
    st = {**DEFAULT_STYLE, **video.data.get("caption_style", {})}
    if seg is not None:
        st.update(seg.get("caption_style", {}))
        ov = seg.get("overlay")
        if ov and ov.get("mode", "pip") == "pip" and "y" not in seg.get("caption_style", {}):
            st["y"] = round(layout.caption_y_above_pip(video, seg, st["size"]), 4)
    return st


def layer_key(video: Video, seg: dict, duration: float) -> str:
    return ff.digest({
        "v": CAPTION_VERSION, "words": ff.sha256(video.resolve(seg["caption_words"])),
        "style": style_for(video, seg), "page": {**PAGE, **video.data.get("caption_pages", {})},
        "duration": round(duration * FPS), "swift": hashlib.sha256(SWIFT_SRC.read_bytes()).hexdigest(),
    })[:16]


def build_layer(video: Video, seg: dict, duration: float) -> Path:
    """Render (or reuse) the caption layer for a segment. Returns the .mov path."""
    key = layer_key(video, seg, duration)
    cdir = video.root / ".cache" / "captions"
    cdir.mkdir(parents=True, exist_ok=True)
    out = cdir / f"{seg['id']}-{key}.mov"
    if out.exists():
        return out
    words = load_words(video.resolve(seg["caption_words"]))["words"]
    tl = timeline(words, duration, video.data.get("caption_pages"))
    with tempfile.TemporaryDirectory(dir=cdir) as tmp:
        tmp = Path(tmp)
        uniq: dict[tuple, str] = {}
        cards = []
        for ev in tl:
            k = (tuple(ev["words"]), ev["active"])
            if k not in uniq:
                uniq[k] = str(tmp / f"card{len(uniq):04d}.png")
                cards.append({"out": uniq[k], "words": list(ev["words"]), "active": ev["active"]})
            ev["png"] = uniq[k]
        spec = {"width": LAYER_W, "height": LAYER_H, "style": style_for(video, seg), "cards": cards}
        spec_path = tmp / "spec.json"
        spec_path.write_text(json.dumps(spec))
        proc = subprocess.run([str(_binary()), str(spec_path)],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if proc.returncode != 0:
            raise ff.FFError(f"caption renderer failed: {proc.stderr.strip()}")
        lines = []
        for ev in tl:
            lines.append(f"file '{ev['png']}'\nduration {(ev['f1'] - ev['f0']) / FPS:.6f}\n")
        lines.append(f"file '{tl[-1]['png']}'\n")   # concat demuxer needs the last file twice
        lst = tmp / "cards.txt"
        lst.write_text("".join(lines))
        part = out.with_suffix(".part.mov")
        ff.run(["-f", "concat", "-safe", "0", "-i", lst,
                "-vf", f"fps={FPS},format=argb", "-frames:v", str(round(duration * FPS)),
                "-c:v", "qtrle", "-pix_fmt", "argb", part])
        part.replace(out)
    return out


def still(video: Video, seg: dict, duration: float, at: float, out: Path) -> Path:
    """One frame of the caption layer over a mid-grey, for a quick look."""
    layer = build_layer(video, seg, duration)
    ff.run(["-f", "lavfi", "-i", f"color=c=0x777777:size={LAYER_W}x{LAYER_H}",
            "-ss", f"{at:.3f}", "-i", layer,
            "-filter_complex", "[0:v][1:v]overlay=0:0:shortest=1", "-frames:v", "1", out])
    return out
