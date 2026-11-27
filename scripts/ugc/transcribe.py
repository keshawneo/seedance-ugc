"""Word timings from Whisper (whisper.cpp, local, Metal GPU).

Whisper hears the clip and returns each token with a time. Tokens are joined
into words. When the scripted line is known, the script's own words are kept
(so "Acme" stays "Acme" even if Whisper hears "Acne") and only their timings
come from Whisper, matched word by word; script words Whisper missed get times
interpolated from their neighbours.
"""
from __future__ import annotations

import difflib
import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

from . import ff
from .manifest import Video

WHISPER_CLI = os.environ.get("UGC_WHISPER_CLI", "whisper-cli")
MODEL = Path(os.environ.get(
    "UGC_WHISPER_MODEL", str(Path.home() / "models/whisper/ggml-large-v3-turbo.bin")))
# whisper.cpp's preset name for token-level (DTW) timestamps; must match the model.
DTW = os.environ.get("UGC_WHISPER_DTW", "large.v3.turbo")


class TranscribeError(RuntimeError):
    pass


def _norm(w: str) -> str:
    return re.sub(r"[^\w']", "", w.lower())


def whisper_words(wav: Path, language: str = "en") -> list[dict]:
    if not MODEL.exists():
        raise TranscribeError(f"Whisper model not found at {MODEL} (set UGC_WHISPER_MODEL)")
    with tempfile.TemporaryDirectory() as tmp:
        base = Path(tmp) / "out"
        cmd = [WHISPER_CLI, "-m", str(MODEL), "-f", str(wav), "-l", language,
               "-ojf", "-of", str(base), "-np", "-bs", "5", "-mc", "0"]
        if DTW:
            cmd += ["-dtw", DTW]
        proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        if proc.returncode != 0:
            raise TranscribeError(f"whisper-cli failed: {proc.stderr.strip()[-1500:]}")
        data = json.loads(Path(f"{base}.json").read_text())
    return _words_from_tokens(data)


def _words_from_tokens(data: dict) -> list[dict]:
    words: list[dict] = []
    for seg in data.get("transcription", []):
        seg_end = seg["offsets"]["to"] / 1000
        for tok in seg.get("tokens", []):
            text = tok.get("text", "")
            if not text or text.startswith("[_") or text.startswith("<|"):
                continue
            t = tok.get("t_dtw", -1)
            start = (t / 100) if t is not None and t >= 0 else tok["offsets"]["from"] / 1000
            end = tok["offsets"]["to"] / 1000
            if text.startswith(" ") or not words:
                stripped = text.strip()
                if not stripped:
                    continue
                if not text.startswith(" ") and words and not re.match(r"\w", stripped):
                    words[-1]["w"] += stripped
                    continue
                words.append({"w": stripped, "start": start, "end": max(end, start), "seg_end": seg_end})
            else:
                words[-1]["w"] += text           # continuation of the same word
                words[-1]["end"] = max(words[-1]["end"], end)
    # A word ends where the next begins, or at its segment's end.
    for i, w in enumerate(words):
        nxt = words[i + 1]["start"] if i + 1 < len(words) else w["seg_end"]
        w["end"] = round(max(w["start"] + 0.05, min(max(w["end"], w["start"]), nxt)), 3)
        w["start"] = round(w["start"], 3)
        w.pop("seg_end", None)
    return [w for w in words if _norm(w["w"])]


def align(script: str, heard: list[dict]) -> tuple[list[dict], dict]:
    """Keep the script's words; take timings from the matching heard words."""
    sw = script.split()
    a = [_norm(w) for w in sw]
    b = [_norm(w["w"]) for w in heard]
    times: list[tuple[float, float] | None] = [None] * len(sw)
    matched = 0
    diffs: list[dict] = []
    sm = difflib.SequenceMatcher(a=a, b=b, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag != "equal":
            heard_span = heard[j1:j2]
            diffs.append({
                "kind": {"replace": "misheard", "delete": "missing", "insert": "extra"}[tag],
                "script": " ".join(sw[i1:i2]),
                "heard": " ".join(h["w"] for h in heard_span),
                "script_index": i1,
                "start": heard_span[0]["start"] if heard_span else None,
                "end": heard_span[-1]["end"] if heard_span else None,
            })
        if tag == "equal" or (tag == "replace" and i2 - i1 == j2 - j1):
            for k in range(i2 - i1):
                h = heard[j1 + k]
                times[i1 + k] = (h["start"], h["end"])
                matched += tag == "equal"
        elif tag == "replace" and j2 > j1:
            # Different counts: spread the heard span over the script words.
            s, e = heard[j1]["start"], heard[j2 - 1]["end"]
            n = i2 - i1
            for k in range(n):
                times[i1 + k] = (s + (e - s) * k / n, s + (e - s) * (k + 1) / n)
    # Interpolate words Whisper did not hear.
    known = [i for i, t in enumerate(times) if t]
    if not known:
        raise TranscribeError("Whisper heard nothing that matches the script")
    for i in range(len(sw)):
        if times[i]:
            continue
        prev = max((k for k in known if k < i), default=None)
        nxt = min((k for k in known if k > i), default=None)
        if prev is None:
            s = max(0.0, times[nxt][0] - 0.25 * (nxt - i))
            times[i] = (s, s + 0.2)
        elif nxt is None:
            s = times[prev][1] + 0.05 * (i - prev)
            times[i] = (s, s + 0.2)
        else:
            gap_s, gap_e = times[prev][1], times[nxt][0]
            span = (gap_e - gap_s) / (nxt - prev)
            off = i - prev - 1
            times[i] = (gap_s + span * off, gap_s + span * (off + 1))
    words = [{"w": w, "start": round(t[0], 3), "end": round(max(t[1], t[0] + 0.05), 3)}
             for w, t in zip(sw, times)]
    # Missing words have no heard time; give them the time their caption uses.
    for d in diffs:
        if d["start"] is None and d["kind"] == "missing":
            d["start"], d["end"] = words[d["script_index"]]["start"], words[d["script_index"]]["end"]
        d.pop("script_index", None)
    stats = {"script_words": len(sw), "heard_words": len(heard), "exact_matches": matched,
             "match_ratio": round(matched / len(sw), 3) if sw else 0, "differences": diffs}
    return words, stats


def watch_map(terms) -> dict[str, set[str]]:
    """watch_terms as {term: accepted hearings}. A list means no accepted hearings;
    a dict maps each term to spellings Whisper may use for a correct pronunciation,
    e.g. {"Acme": ["acne"]}: "Acne" is then fine, anything else is flagged."""
    if isinstance(terms, dict):
        return {_norm(k): {_norm(v) for v in vs} | {_norm(k)} for k, vs in terms.items() if _norm(k)}
    return {_norm(t): {_norm(t)} for t in (terms or []) if _norm(t)}


def drop_accepted(diffs: list[dict], terms) -> list[dict]:
    """Remove differences where a watched term was heard as one of its accepted spellings."""
    wm = watch_map(terms)
    out = []
    for d in diffs:
        s = [_norm(w) for w in d["script"].split()]
        h = [_norm(w) for w in d["heard"].split()]
        if d["kind"] == "misheard" and len(s) == len(h) and s and all(
                a == b or (a in wm and b in wm[a]) for a, b in zip(s, h)):
            continue
        out.append(d)
    return out


def flag_terms(diffs: list[dict], terms) -> list[dict]:
    """Differences that touch a watched term (brand or product names), to listen to.
    Whisper mishearing a name often means the voice mispronounced it."""
    wanted = set(watch_map(terms))
    return [d for d in diffs if wanted & {_norm(w) for w in d["script"].split()}]


def transcribe_segment(video: Video, seg: dict, duration: float, script: str | None = None,
                       language: str = "en", watch_terms: list[str] | None = None) -> dict:
    clip = video.resolve(seg["clip"])
    if not ff.has_audio(clip):
        raise TranscribeError(f"segment {seg['id']}: clip has no audio")
    start = float(seg.get("in", 0))
    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "speech.wav"
        ff.run(["-ss", f"{start:.3f}", "-t", f"{duration:.3f}", "-i", clip,
                "-vn", "-ac", "1", "-ar", "16000", "-c:a", "pcm_s16le", wav])
        heard = whisper_words(wav, language)
    heard = [w for w in heard if w["start"] < duration]
    result = {"source": "whisper", "model": MODEL.name, "estimated": False,
              "heard": " ".join(w["w"] for w in heard)}
    if script:
        words, stats = align(script, heard)
        result.update({"aligned_to_script": True, "alignment": stats, "words": words})
        terms = watch_terms if watch_terms is not None else video.data.get("watch_terms", [])
        stats["differences"] = drop_accepted(stats["differences"], terms)
        flagged = flag_terms(stats["differences"], terms)
        if flagged:
            result["listen"] = flagged
        if stats["match_ratio"] < 0.6:
            result["warning"] = ("Under 60 % of the script matched what Whisper heard. "
                                 "The clip may not say the scripted line; check it.")
    else:
        result.update({"aligned_to_script": False,
                       "words": [{"w": w["w"], "start": w["start"], "end": w["end"]} for w in heard]})
    return result
