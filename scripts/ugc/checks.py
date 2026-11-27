"""Output checks. Each returns pass, fail or error; any finding not listed as a
reviewed exception fails the check, so problems stop the build instead of
scrolling past."""
from __future__ import annotations

import json
import re
from pathlib import Path

from . import ff
from .manifest import FPS, PROFILES

LOUDNESS_TOLERANCE = 1.0   # LU either side of the target
TP_TOLERANCE = 0.3         # dB over the true-peak ceiling


def load_exceptions(video_root: Path) -> list[dict]:
    path = video_root / "qa-exceptions.json"
    if not path.exists():
        return []
    data = json.loads(path.read_text())
    for e in data:
        if not e.get("reason"):
            raise ValueError(f"{path}: every exception needs a 'reason'")
    return data


def _excused(check: str, start: float, end: float, exceptions: list[dict]) -> dict | None:
    for e in exceptions:
        if e.get("check") != check:
            continue
        if float(e.get("start", 0)) <= start + 0.05 and end - 0.05 <= float(e.get("end", 1e9)):
            return e
    return None


def _intervals(stderr: str, start_key: str, end_key: str) -> list[tuple[float, float]]:
    starts = [float(x) for x in re.findall(rf"{start_key}:\s*(-?[\d.]+)", stderr)]
    ends = [float(x) for x in re.findall(rf"{end_key}:\s*(-?[\d.]+)", stderr)]
    pairs = []
    for i, s in enumerate(starts):
        e = ends[i] if i < len(ends) else None
        pairs.append((s, e))
    return pairs


def check_format(path: Path, profile: str | None) -> dict:
    info = ff.probe(path)
    v = next((s for s in info["streams"] if s["codec_type"] == "video"), None)
    a = next((s for s in info["streams"] if s["codec_type"] == "audio"), None)
    findings = []
    if v is None:
        findings.append("no video stream")
    else:
        num, den = (int(x) for x in v["r_frame_rate"].split("/"))
        fps = num / den if den else 0
        if abs(fps - FPS) > 0.01:
            findings.append(f"frame rate {fps:.3f}, expected {FPS}")
        if profile:
            p = PROFILES[profile]
            if (v["width"], v["height"]) != (p["w"], p["h"]):
                findings.append(f"size {v['width']}x{v['height']}, expected {p['w']}x{p['h']}")
        if v.get("pix_fmt") != "yuv420p":
            findings.append(f"pixel format {v.get('pix_fmt')}, expected yuv420p")
    if a is None:
        findings.append("no audio stream")
    dur = float(info["format"]["duration"])
    if dur <= 0.5:
        findings.append(f"duration {dur:.2f}s is too short")
    return {"check": "format", "status": "fail" if findings else "pass",
            "findings": findings, "duration": round(dur, 3)}


def check_loudness(path: Path, target: float, tp: float) -> dict:
    err = ff.analyse(["-i", path, "-map", "0:a:0", "-af", "ebur128=peak=true", "-f", "null", "-"])
    summary = err[err.rfind("Summary:"):] if "Summary:" in err else err
    i_m = re.search(r"I:\s*(-?[\d.]+|-inf)\s*LUFS", summary)
    p_m = re.search(r"Peak:\s*(-?[\d.]+|-inf)\s*dBFS", summary)
    if not i_m:
        return {"check": "loudness", "status": "error", "findings": ["could not read loudness"]}
    integrated = float(i_m.group(1)) if i_m.group(1) != "-inf" else float("-inf")
    peak = float(p_m.group(1)) if p_m and p_m.group(1) != "-inf" else None
    findings = []
    if abs(integrated - target) > LOUDNESS_TOLERANCE:
        findings.append(f"integrated {integrated} LUFS, target {target} ±{LOUDNESS_TOLERANCE}")
    if peak is not None and peak > tp + TP_TOLERANCE:
        findings.append(f"true peak {peak} dBFS, ceiling {tp}")
    return {"check": "loudness", "status": "fail" if findings else "pass",
            "findings": findings, "integrated_lufs": integrated, "true_peak_dbfs": peak}


def _interval_check(name: str, args: list[str], start_key: str, end_key: str,
                    duration: float, exceptions: list[dict], label: str) -> dict:
    err = ff.analyse(args)
    findings, excused = [], []
    for s, e in _intervals(err, start_key, end_key):
        e = duration if e is None else e
        exc = _excused(name, s, e, exceptions)
        item = f"{label} {s:.2f}s to {e:.2f}s"
        if exc:
            excused.append(f"{item} (excused: {exc['reason']})")
        else:
            findings.append(item)
    return {"check": name, "status": "fail" if findings else "pass",
            "findings": findings, "excused": excused}


def run_all(path: Path, video_root: Path | None = None, profile: str | None = None,
            target: float = -14.0, tp: float = -1.0) -> dict:
    path = Path(path)
    root = Path(video_root) if video_root else path.parent
    exceptions = load_exceptions(root)
    results = []
    fmt = check_format(path, profile)
    results.append(fmt)
    duration = fmt.get("duration", 0)
    results.append(check_loudness(path, target, tp))
    results.append(_interval_check(
        "black", ["-i", path, "-map", "0:v:0", "-vf", "blackdetect=d=0.1:pix_th=0.10", "-f", "null", "-"],
        "black_start", "black_end", duration, exceptions, "black frames"))
    results.append(_interval_check(
        "freeze", ["-i", path, "-map", "0:v:0", "-vf", "freezedetect=n=0.001:d=1.0", "-f", "null", "-"],
        "freeze_start", "freeze_end", duration, exceptions, "frozen picture"))
    results.append(_interval_check(
        "silence", ["-i", path, "-map", "0:a:0", "-af", "silencedetect=noise=-50dB:d=0.6", "-f", "null", "-"],
        "silence_start", "silence_end", duration, exceptions, "silence"))
    statuses = {r["status"] for r in results}
    overall = "fail" if "fail" in statuses else ("error" if "error" in statuses else "pass")
    return {"file": str(path), "status": overall, "checks": results}


def format_report(report: dict) -> str:
    lines = [f"{report['status'].upper()}  {report['file']}"]
    for r in report["checks"]:
        lines.append(f"  {r['status']:<5} {r['check']}")
        for f in r.get("findings", []):
            lines.append(f"        - {f}")
        for f in r.get("excused", []):
            lines.append(f"        ~ {f}")
    return "\n".join(lines)
