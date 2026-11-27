"""Video manifests (video.json) and render profiles."""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

# Bump when the segment or audio filter chains change, so caches are rebuilt.
ENGINE_VERSION = "2"

FPS = 30
SAMPLE_RATE = 48000

PROFILES = {
    # Fast preview for review rounds: half size, lighter encode.
    "draft": {"w": 540, "h": 960, "crf": 28, "preset": "veryfast"},
    # Deliverable.
    "final": {"w": 1080, "h": 1920, "crf": 18, "preset": "medium"},
}

DEFAULT_FINISH = {"blur": 0.4, "grain": 6}
DEFAULT_LOUDNESS = {"target": -14.0, "tp": -1.0}


class ManifestError(ValueError):
    pass


@dataclass
class Video:
    path: Path          # the video.json file
    data: dict

    @property
    def root(self) -> Path:
        return self.path.parent

    @property
    def id(self) -> str:
        return self.data["id"]

    def resolve(self, rel: str) -> Path:
        p = Path(rel)
        return p if p.is_absolute() else (self.root / p)

    @property
    def segments(self) -> list[dict]:
        return self.data["segments"]

    def segment(self, seg_id: str) -> dict:
        for s in self.segments:
            if s["id"] == seg_id:
                return s
        raise ManifestError(f"no segment '{seg_id}' in {self.path}")

    @property
    def finish(self) -> dict:
        return {**DEFAULT_FINISH, **self.data.get("finish", {})}

    @property
    def loudness(self) -> dict:
        return {**DEFAULT_LOUDNESS, **self.data.get("loudness", {})}


def load(path: Path) -> Video:
    path = Path(path)
    if path.is_dir():
        path = path / "video.json"
    try:
        data = json.loads(path.read_text())
    except FileNotFoundError:
        raise ManifestError(f"manifest not found: {path}")
    except json.JSONDecodeError as e:
        raise ManifestError(f"{path} is not valid JSON: {e}")
    video = Video(path=path, data=data)
    validate(video)
    return video


def validate(video: Video) -> None:
    d = video.data
    if not isinstance(d.get("id"), str) or not d["id"]:
        raise ManifestError("manifest needs a string 'id'")
    segs = d.get("segments")
    if not isinstance(segs, list) or not segs:
        raise ManifestError("manifest needs a non-empty 'segments' list")
    seen = set()
    for s in segs:
        sid = s.get("id")
        if not sid or sid in seen:
            raise ManifestError(f"segment ids must be unique and non-empty (got {sid!r})")
        seen.add(sid)
        if "clip" not in s:
            raise ManifestError(f"segment {sid} needs a 'clip'")
        for key in ("clip",):
            if not video.resolve(s[key]).exists():
                raise ManifestError(f"segment {sid}: file not found: {s[key]}")
        ov = s.get("overlay")
        if ov:
            if ov.get("mode", "pip") not in ("pip", "full"):
                raise ManifestError(f"segment {sid}: overlay mode must be 'pip' or 'full'")
            if not video.resolve(ov["file"]).exists():
                raise ManifestError(f"segment {sid}: overlay file not found: {ov['file']}")
            for k in ("start", "dur"):
                if not isinstance(ov.get(k), (int, float)):
                    raise ManifestError(f"segment {sid}: overlay needs numeric '{k}'")
        cap = s.get("captions")
        if cap and not video.resolve(cap).exists():
            raise ManifestError(f"segment {sid}: captions file not found: {cap}")
        words = s.get("caption_words")
        if words:
            if cap:
                raise ManifestError(f"segment {sid}: use either 'captions' (a layer file) or 'caption_words', not both")
            if not video.resolve(words).exists():
                raise ManifestError(f"segment {sid}: caption_words file not found: {words}")
            if Path(words).suffix.lower() not in (".json", ".srt"):
                raise ManifestError(f"segment {sid}: caption_words must be .json or .srt")
    music = d.get("music")
    if music and not video.resolve(music["file"]).exists():
        raise ManifestError(f"music file not found: {music['file']}")
    room = d.get("roomtone")
    if room and not video.resolve(room["file"]).exists():
        raise ManifestError(f"roomtone file not found: {room['file']}")
    for cue in d.get("sfx", []):
        if not video.resolve(cue["file"]).exists():
            raise ManifestError(f"sfx file not found: {cue['file']}")
        if not isinstance(cue.get("at"), (int, float)):
            raise ManifestError(f"sfx cue {cue['file']} needs a numeric 'at'")
