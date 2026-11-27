"""Per-video progress file: what is happening now, and a timed event log.

progress.md sits next to video.json. A session picking a video up reads it
first. Render, fix and version commands log their own events.
"""
from __future__ import annotations

import re
from datetime import datetime
from pathlib import Path

HEADER = """# Progress: {vid}

Now: {now}
Next: {next}

## Log

"""

EVENT_RE = re.compile(r"^- (\d{4}-\d{2}-\d{2} \d{2}:\d{2}) (\w[\w-]*): (.*?)(?: \((\d+(?:\.\d+)?) s\))?$")


def path_for(video_root: Path) -> Path:
    return Path(video_root) / "progress.md"


def _ensure(video_root: Path, vid: str) -> Path:
    p = path_for(video_root)
    if not p.exists():
        p.write_text(HEADER.format(vid=vid, now="-", next="-"))
    return p


def log(video_root: Path, vid: str, event: str, text: str, seconds: float | None = None) -> None:
    p = _ensure(video_root, vid)
    stamp = datetime.now().strftime("%Y-%m-%d %H:%M")
    suffix = f" ({seconds:.1f} s)" if seconds is not None else ""
    with open(p, "a") as f:
        f.write(f"- {stamp} {event}: {text}{suffix}\n")


def set_field(video_root: Path, vid: str, field: str, value: str) -> None:
    p = _ensure(video_root, vid)
    lines = p.read_text().splitlines()
    for i, line in enumerate(lines):
        if line.startswith(f"{field}: "):
            lines[i] = f"{field}: {value}"
            break
    p.write_text("\n".join(lines) + "\n")


def read(video_root: Path) -> dict:
    p = path_for(video_root)
    if not p.exists():
        return {"now": None, "next": None, "events": []}
    text = p.read_text()
    now = re.search(r"^Now: (.*)$", text, re.M)
    nxt = re.search(r"^Next: (.*)$", text, re.M)
    events = []
    for line in text.splitlines():
        m = EVENT_RE.match(line)
        if m:
            events.append({"time": m.group(1), "event": m.group(2), "text": m.group(3),
                           "seconds": float(m.group(4)) if m.group(4) else None})
    return {"now": now.group(1) if now else None, "next": nxt.group(1) if nxt else None,
            "events": events}


def times(video_root: Path) -> dict[str, float]:
    """Seconds spent per event type, from events that recorded a duration."""
    totals: dict[str, float] = {}
    for e in read(video_root)["events"]:
        if e["seconds"] is not None:
            totals[e["event"]] = totals.get(e["event"], 0.0) + e["seconds"]
    return totals
