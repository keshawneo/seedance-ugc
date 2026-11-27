"""Dialogue pacing check for a scripted line before it goes to the video model.

Practitioner notes (27 November 2026) found that delivery improves when long
lines are broken into short ones with deliberate pauses, when body actions sit
between lines as punctuation, and when a generation is not crammed: two takes
with room to react beat one full one. This turns those into checks.

Script format: spoken words as written, punctuation meant, and body beats in
square brackets, e.g.  "Okay. [sniffs] So I finally moved my savings."
Bracketed beats direct the performance; they are not spoken, so captions and
Whisper matching ignore them.
"""
from __future__ import annotations

import re

SECONDS_PER_WORD = 0.4      # fast UGC delivery (practitioner rule of thumb)
PAUSE_SECONDS = 0.3         # a comma, full stop, question mark, dash or ellipsis
BEAT_SECONDS = 0.6          # a bracketed body beat
CROWDED = 0.70              # speech filling more than this share of a take is crowded
LONG_CLAUSE = 12            # words between pauses before a line reads like a teleprompter
BEATLESS_WORDS = 18         # a line this long with no body beat gets a nudge

BEAT_RE = re.compile(r"\[[^\]]*\]")


def spoken_text(line: str) -> str:
    """The words actually said: bracketed beats removed."""
    return re.sub(r"\s+", " ", BEAT_RE.sub(" ", line)).strip()


def beats(line: str) -> list[str]:
    return [b.strip("[] ") for b in BEAT_RE.findall(line)]


def check(line: str, seconds: float | None, seconds_per_word: float = SECONDS_PER_WORD) -> dict:
    spoken = spoken_text(line)
    words = spoken.split()
    # An ellipsis or a run like "?!" is one pause, not several.
    pauses = len(re.findall(r"(?:\.\.\.|…|[,.;:?!—–])+", spoken))
    n_beats = len(beats(line))
    est = round(len(words) * seconds_per_word + pauses * PAUSE_SECONDS + n_beats * BEAT_SECONDS, 2)
    clauses = [c.split() for c in re.split(r"[,.;:?!—–…]+", spoken) if c.strip()]
    longest = max((len(c) for c in clauses), default=0)

    findings = []
    fill = round(est / seconds, 2) if seconds else None
    if seconds and fill > 1.0:
        findings.append(f"won't fit: about {est} s of delivery in a {seconds} s take; cut words or split it")
    elif seconds and fill > CROWDED:
        findings.append(f"crowded: delivery fills {int(fill * 100)} % of the take; split it into two "
                        "generations so the character has room to react")
    if longest > LONG_CLAUSE:
        findings.append(f"a {longest}-word run with no pause; break it into shorter lines with punctuation")
    if len(words) >= BEATLESS_WORDS and n_beats == 0:
        findings.append("no body beat; put an action between sentences, e.g. [sniffs], [small laugh], "
                        "[lifts a finger, 'one sec']")
    return {"spoken": spoken, "words": len(words), "pauses": pauses, "beats": beats(line),
            "estimated_seconds": est, "seconds": seconds, "fill": fill, "longest_run": longest,
            "status": "warn" if findings else "ok", "findings": findings}
