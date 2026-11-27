"""Shared frame geometry, so the app overlay and captions never collide."""
from __future__ import annotations

from . import ff
from .manifest import Video

PIP_WIDTH = 0.40        # fraction of frame width
PIP_BOTTOM = 0.22       # gap under the PiP, fraction of frame height (clears platform UI)
PIP_MARGIN = 48 / 1080  # right margin, fraction of frame width
CAPTION_TOP_LIMIT = 0.12  # never place captions above this (platform UI at the top)


def pip_box(video: Video, seg: dict, w: int, h: int) -> tuple[int, int, int, int]:
    """(x, y, width, height) of the picture-in-picture overlay in a w×h frame."""
    ov = seg["overlay"]
    info = ff.probe(video.resolve(ov["file"]))
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    pw = int(w * float(ov.get("width", PIP_WIDTH))) // 2 * 2
    ph = int(round(pw * v["height"] / v["width"])) // 2 * 2
    x = w - pw - int(round(w * PIP_MARGIN))
    y = h - ph - int(round(h * PIP_BOTTOM))
    return x, max(0, y), pw, ph


def caption_y_above_pip(video: Video, seg: dict, size: float) -> float:
    """Caption block centre (fraction from the top) just above the PiP."""
    _, y, _, _ = pip_box(video, seg, 1080, 1920)
    gap = size * 1.1  # about one line of clearance at 1080×1920
    return max(CAPTION_TOP_LIMIT, (y - gap) / 1920)
