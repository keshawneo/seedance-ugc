"""Thin wrappers around ffmpeg and ffprobe."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
from pathlib import Path

FFMPEG = os.environ.get("UGC_FFMPEG", "ffmpeg")
FFPROBE = os.environ.get("UGC_FFPROBE", "ffprobe")


class FFError(RuntimeError):
    pass


def run(args: list[str], capture: bool = False) -> str:
    """Run ffmpeg with the given arguments. Returns stderr when capture is set."""
    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-y"] + [str(a) for a in args]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-15:])
        raise FFError(f"ffmpeg failed ({proc.returncode}):\n{tail}")
    return proc.stderr if capture else ""


def analyse(args: list[str]) -> str:
    """Run an ffmpeg analysis pass (output to null) and return its stderr."""
    cmd = [FFMPEG, "-hide_banner", "-nostdin", "-nostats"] + [str(a) for a in args]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        tail = "\n".join(proc.stderr.strip().splitlines()[-15:])
        raise FFError(f"ffmpeg analysis failed ({proc.returncode}):\n{tail}")
    return proc.stderr


def probe(path: Path) -> dict:
    cmd = [FFPROBE, "-v", "error", "-print_format", "json", "-show_format", "-show_streams", str(path)]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if proc.returncode != 0:
        raise FFError(f"ffprobe failed on {path}: {proc.stderr.strip()}")
    return json.loads(proc.stdout)


def duration(path: Path) -> float:
    info = probe(path)
    return float(info["format"]["duration"])


def has_audio(path: Path) -> bool:
    return any(s.get("codec_type") == "audio" for s in probe(path)["streams"])


_hash_memo: dict[tuple, str] = {}


def sha256(path: Path) -> str:
    st = path.stat()
    key = (str(path.resolve()), st.st_size, st.st_mtime_ns)
    if key not in _hash_memo:
        h = hashlib.sha256()
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
        _hash_memo[key] = h.hexdigest()
    return _hash_memo[key]


def digest(obj) -> str:
    return hashlib.sha256(json.dumps(obj, sort_keys=True).encode()).hexdigest()
