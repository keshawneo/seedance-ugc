"""One command for a new version: final render, checks, snapshot, notes, log.

versions/vN/ is never overwritten and a number is never reused (ledger.json
keeps every number handed out, including failed attempts).
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

from . import checks, ff, progress
from .manifest import Video
from .render import build_record_path, render


class VersionRefused(RuntimeError):
    pass


def _ledger_path(video: Video) -> Path:
    return video.root / "versions" / "ledger.json"


def _ledger(video: Video) -> dict:
    p = _ledger_path(video)
    return json.loads(p.read_text()) if p.exists() else {"used": []}


def _previous(video: Video) -> Path | None:
    vdir = video.root / "versions"
    nums = sorted(int(d.name[1:]) for d in vdir.glob("v*") if d.is_dir() and d.name[1:].isdigit())
    return vdir / f"v{nums[-1]}" if nums else None


def _changed(prev_rec: dict | None, rec: dict) -> list[str]:
    if not prev_rec:
        return ["first version"]
    old = {s["id"]: s["key"] for s in prev_rec["segments"]}
    notes = []
    for s in rec["segments"]:
        if s["id"] not in old:
            notes.append(f"segment {s['id']} added")
        elif old[s["id"]] != s["key"]:
            notes.append(f"segment {s['id']} changed")
    for sid in old:
        if sid not in {s["id"] for s in rec["segments"]}:
            notes.append(f"segment {sid} removed")
    if prev_rec.get("audio_config") != rec.get("audio_config"):
        notes.append("music, room tone, SFX or loudness changed")
    return notes or ["no segment or audio change (re-render only)"]


def make_version(video: Video, note: str = "", first: bool = False, try_run: bool = False,
                 jobs: int = 4) -> dict:
    prev = _previous(video)
    if prev is None and not first and not try_run:
        raise VersionRefused("no earlier version exists; pass --first to make v1")
    if prev is not None and first:
        raise VersionRefused(f"--first given but {prev.name} already exists")

    if try_run:
        dest = video.root / "out" / "version-try"
        if dest.exists():
            shutil.rmtree(dest)
        number = None
    else:
        ledger = _ledger(video)
        number = max(ledger["used"], default=0) + 1
        dest = video.root / "versions" / f"v{number}"
        if dest.exists():
            raise VersionRefused(f"{dest} already exists; versions are never overwritten")
        ledger["used"].append(number)
        _ledger_path(video).parent.mkdir(parents=True, exist_ok=True)
        _ledger_path(video).write_text(json.dumps(ledger, indent=2) + "\n")
    dest.mkdir(parents=True)

    out = dest / f"{video.id}.mp4"
    result = render(video, "final", out, jobs=jobs)
    rec = result["record"]

    shutil.copy2(video.path, dest / "video.json")
    report = checks.run_all(out, video.root, "final", **{
        "target": video.loudness["target"], "tp": video.loudness["tp"]})
    (dest / "checks.json").write_text(json.dumps(report, indent=2) + "\n")

    inputs = {}
    for seg in video.segments:
        inputs[seg["clip"]] = ff.sha256(video.resolve(seg["clip"]))
        if seg.get("overlay"):
            inputs[seg["overlay"]["file"]] = ff.sha256(video.resolve(seg["overlay"]["file"]))
        for key in ("captions", "caption_words"):
            if seg.get(key):
                inputs[seg[key]] = ff.sha256(video.resolve(seg[key]))
    for key in ("music", "roomtone"):
        if video.data.get(key):
            f = video.data[key]["file"]
            inputs[f] = ff.sha256(video.resolve(f))
    for cue in video.data.get("sfx", []):
        inputs[cue["file"]] = ff.sha256(video.resolve(cue["file"]))
    (dest / "inputs.json").write_text(json.dumps(inputs, indent=2, sort_keys=True) + "\n")

    prev_rec = None
    if prev is not None:
        prev_files = list(prev.glob("*.mp4.build.json"))
        if prev_files:
            prev_rec = json.loads(prev_files[0].read_text())
    changes = _changed(prev_rec, rec)

    name = dest.name if number else "version-try"
    notes = [
        f"# {video.id} {name}",
        "",
        f"Made {datetime.now().strftime('%Y-%m-%d %H:%M')}. Checks: {report['status'].upper()}.",
        "",
    ]
    if note:
        notes += [note, ""]
    notes += [f"Changes against {prev.name if prev else 'nothing'}:", ""]
    notes += [f"- {c}" for c in changes]
    notes += ["", f"Rendered {len(result['rendered'])} of {result['segments']} segments "
                  f"in {result['elapsed_s']} s; the rest came from the cache."]
    failing = [c for c in report["checks"] if c["status"] != "pass"]
    if failing:
        notes += ["", "Open check findings:", ""]
        for c in failing:
            for f in c.get("findings", []) or [c["status"]]:
                notes.append(f"- {c['check']}: {f}")
    (dest / "NOTES.md").write_text("\n".join(notes) + "\n")

    if not try_run:
        progress.log(video.root, video.id, "version",
                     f"{name}, checks {report['status']}, {len(result['rendered'])}/{result['segments']} segments rendered",
                     result["elapsed_s"])
    return {"dir": str(dest), "out": str(out), "checks": report["status"],
            "changes": changes, "elapsed_s": result["elapsed_s"],
            "record": str(build_record_path(out))}
