"""Command line: ugc render | fix | version | check | batch | progress | demo."""
from __future__ import annotations

import argparse
import json
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from . import captions, checks, demo, dialogue, manifest, progress, render, transcribe, versions
from .ff import FFError


def _print(obj) -> None:
    print(json.dumps(obj, indent=2))


def cmd_render(a) -> int:
    v = manifest.load(a.video)
    res = render.render(v, a.profile, a.out, jobs=a.jobs)
    progress.log(v.root, v.id, "render",
                 f"{a.profile}, {len(res['rendered'])}/{res['segments']} segments rendered -> {res['out']}",
                 res["elapsed_s"])
    print(f"{res['out']}  ({len(res['rendered'])} rendered, {res['reused']} from cache, {res['elapsed_s']} s)")
    if a.check:
        rep = checks.run_all(Path(res["out"]), v.root, a.profile,
                             target=v.loudness["target"], tp=v.loudness["tp"])
        print(checks.format_report(rep))
        return 0 if rep["status"] == "pass" else 1
    return 0


def cmd_fix(a) -> int:
    v = manifest.load(a.video)
    try:
        res = render.fix(v, Path(a.base), a.segment, a.out, allow_retime=a.allow_retime)
    except render.FixRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    progress.log(v.root, v.id, "fix", f"segment {a.segment} spliced into {a.base} -> {res['out']}",
                 res["elapsed_s"])
    print(f"{res['out']}  (segment {a.segment} re-rendered and spliced, {res['elapsed_s']} s)")
    rep = checks.run_all(Path(res["out"]), v.root, res["record"]["profile"],
                         target=v.loudness["target"], tp=v.loudness["tp"])
    print(checks.format_report(rep))
    return 0 if rep["status"] == "pass" else 1


def cmd_version(a) -> int:
    v = manifest.load(a.video)
    try:
        res = versions.make_version(v, note=a.note or "", first=a.first, try_run=a.try_run, jobs=a.jobs)
    except versions.VersionRefused as e:
        print(f"refused: {e}", file=sys.stderr)
        return 2
    print(f"{res['dir']}  checks {res['checks'].upper()}, {res['elapsed_s']} s")
    for c in res["changes"]:
        print(f"  - {c}")
    return 0 if res["checks"] == "pass" else 1


def cmd_check(a) -> int:
    root = Path(a.root) if a.root else Path(a.file).parent
    rep = checks.run_all(Path(a.file), root, a.profile, target=a.target, tp=a.tp)
    if a.json:
        _print(rep)
    else:
        print(checks.format_report(rep))
    return 0 if rep["status"] == "pass" else 1


def cmd_batch(a) -> int:
    root = Path(a.root)
    found = sorted(root.glob("*/video.json"))
    if not found:
        print(f"no */video.json under {root}", file=sys.stderr)
        return 2
    t0 = time.monotonic()

    def one(path: Path):
        v = manifest.load(path)
        res = render.render(v, a.profile, None, jobs=a.segment_jobs)
        progress.log(v.root, v.id, "render",
                     f"{a.profile} (batch), {len(res['rendered'])}/{res['segments']} segments rendered",
                     res["elapsed_s"])
        rep = checks.run_all(Path(res["out"]), v.root, a.profile,
                             target=v.loudness["target"], tp=v.loudness["tp"])
        return v.id, res, rep

    failed = 0
    with ThreadPoolExecutor(max_workers=max(1, a.jobs)) as pool:
        futures = [pool.submit(one, p) for p in found]
        for fut in futures:
            try:
                vid, res, rep = fut.result()
                print(f"{rep['status'].upper():<5} {vid}  {len(res['rendered'])}/{res['segments']} rendered, "
                      f"{res['elapsed_s']} s  {res['out']}")
                failed += rep["status"] != "pass"
            except (FFError, manifest.ManifestError, ValueError) as e:
                failed += 1
                print(f"ERROR {e}")
    print(f"{len(found)} videos, {failed} not passing, {time.monotonic() - t0:.1f} s")
    return 0 if failed == 0 else 1


def cmd_progress(a) -> int:
    root = Path(a.video)
    if root.is_file():
        root = root.parent
    if a.action == "status":
        dirs = [root] if (root / "video.json").exists() else sorted(p.parent for p in root.glob("*/video.json"))
        for d in dirs:
            info = progress.read(d)
            last = info["events"][-1] if info["events"] else None
            tail = f"{last['time']} {last['event']}: {last['text']}" if last else "no events"
            print(f"{d.name}: now {info['now']}; next {info['next']}; last {tail}")
        return 0
    v = manifest.load(root)
    if a.action == "log":
        progress.log(v.root, v.id, a.event, a.text)
    elif a.action == "now":
        progress.set_field(v.root, v.id, "Now", a.text)
    elif a.action == "next":
        progress.set_field(v.root, v.id, "Next", a.text)
    elif a.action == "times":
        for k, s in sorted(progress.times(v.root).items()):
            print(f"{k:<10} {s:8.1f} s")
    return 0


def cmd_words(a) -> int:
    v = manifest.load(a.video)
    seg = v.segment(a.segment)
    dur = render.segment_duration(v, seg)
    data = captions.estimate(v, seg, dialogue.spoken_text(a.text), dur)
    rel = a.out or f"captions/{seg['id']}.words.json"
    out = v.resolve(rel)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(data, indent=2) + "\n")
    print(f"{out}  ({len(data['words'])} words, estimated)")
    if a.set:
        seg.pop("captions", None)
        seg["caption_words"] = rel
        v.path.write_text(json.dumps(v.data, indent=2) + "\n")
        print(f"set {seg['id']}.caption_words in {v.path.name}")
    return 0


def cmd_transcribe(a) -> int:
    v = manifest.load(a.video)
    if not a.all and not a.segment:
        print("give --segment or --all", file=sys.stderr)
        return 2
    segs = v.segments if a.all else [v.segment(a.segment)]
    changed = False
    status = 0
    for seg in segs:
        script = a.text if (a.text and not a.all) else seg.get("line")
        script = dialogue.spoken_text(script) if script else None
        dur = render.segment_duration(v, seg)
        try:
            data = transcribe.transcribe_segment(v, seg, dur, script=script, language=a.language)
        except transcribe.TranscribeError as e:
            print(f"{seg['id']}: {e}", file=sys.stderr)
            status = 1
            continue
        rel = f"captions/{seg['id']}.words.json"
        out = v.resolve(rel)
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(json.dumps(data, indent=2) + "\n")
        note = ""
        if data.get("aligned_to_script"):
            st = data["alignment"]
            note = f", {st['exact_matches']}/{st['script_words']} script words matched"
        print(f"{seg['id']}: {len(data['words'])} words{note} -> {rel}")
        print(f"     heard: {data['heard']}")
        for d in data.get("alignment", {}).get("differences", []):
            at = f"{d['start']:.2f}s" if d.get("start") is not None else "?"
            print(f"     {d['kind']:<8} at {at}: script \"{d['script']}\" / heard \"{d['heard']}\"")
        for d in data.get("listen", []):
            print(f"     LISTEN   at {d['start']:.2f}s: \"{d['script']}\" came out as \"{d['heard']}\" "
                  "(watched term; check the pronunciation)")
        diffs = data.get("alignment", {}).get("differences", [])
        if diffs:
            # The dialogue lock means the clip says the script exactly. Any difference is
            # a review item: an ad-lib, a dropped word, a paraphrase, or Whisper mishearing.
            print(f"     review: {len(diffs)} difference(s) from the script; watch those moments")
            status = 1
        if data.get("warning"):
            print(f"     warning: {data['warning']}")
            status = 1
        if a.set:
            seg.pop("captions", None)
            seg["caption_words"] = rel
            changed = True
    if changed:
        v.path.write_text(json.dumps(v.data, indent=2) + "\n")
        print(f"set caption_words in {v.path.name}")
    progress.log(v.root, v.id, "transcribe", f"{len(segs)} segment(s) with {transcribe.MODEL.name}")
    return status


def cmd_dialogue(a) -> int:
    if a.text:
        items = [("line", a.text, a.seconds)]
    else:
        if not a.video:
            print("give a video or --text", file=sys.stderr)
            return 2
        v = manifest.load(a.video)
        items = []
        for seg in v.segments:
            if not seg.get("line"):
                continue
            secs = seg.get("plan_seconds")
            if secs is None:
                secs = render.segment_duration(v, seg)
            items.append((seg["id"], seg["line"], a.seconds or secs))
        if not items:
            print("no segment has a 'line'", file=sys.stderr)
            return 2
    warned = 0
    for sid, line, secs in items:
        r = dialogue.check(line, secs, a.seconds_per_word)
        fill = f", fills {int(r['fill'] * 100)} %" if r["fill"] is not None else ""
        print(f"{r['status'].upper():<4} {sid}: {r['words']} words, {len(r['beats'])} beats, "
              f"about {r['estimated_seconds']} s{fill}")
        for f in r["findings"]:
            print(f"     - {f}")
        warned += r["status"] != "ok"
    return 1 if warned else 0


def cmd_captions(a) -> int:
    v = manifest.load(a.video)
    seg = v.segment(a.segment)
    if not seg.get("caption_words"):
        print(f"segment {seg['id']} has no caption_words", file=sys.stderr)
        return 2
    dur = render.segment_duration(v, seg)
    layer = captions.build_layer(v, seg, dur)
    print(layer)
    if a.still is not None:
        out = Path(a.out) if a.out else v.root / "out" / f"captions-{seg['id']}-{a.still:.2f}.png"
        out.parent.mkdir(parents=True, exist_ok=True)
        captions.still(v, seg, dur, a.still, out)
        print(out)
    return 0


def cmd_demo(a) -> int:
    path = demo.make(Path(a.dir), segments=a.segments)
    print(path)
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ugc", description="UGC pipeline edit tools (FFmpeg).")
    sub = p.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("render", help="render a video (cached segments are reused)")
    r.add_argument("video", help="video.json or its folder")
    r.add_argument("--profile", choices=sorted(manifest.PROFILES), default="draft")
    r.add_argument("--out")
    r.add_argument("--jobs", type=int, default=4, help="segments rendered in parallel")
    r.add_argument("--check", action="store_true", help="run every check on the result")
    r.set_defaults(fn=cmd_render)

    f = sub.add_parser("fix", help="re-render one segment and splice it into a reviewed cut")
    f.add_argument("video")
    f.add_argument("--base", required=True, help="the reviewed render (must have its .build.json)")
    f.add_argument("--segment", required=True)
    f.add_argument("--out")
    f.add_argument("--allow-retime", action="store_true",
                   help="accept a length change (later SFX cues move with it)")
    f.set_defaults(fn=cmd_fix)

    v = sub.add_parser("version", help="final render into versions/vN with checks and notes")
    v.add_argument("video")
    v.add_argument("--note")
    v.add_argument("--first", action="store_true", help="required for v1")
    v.add_argument("--try", dest="try_run", action="store_true", help="write to out/version-try instead")
    v.add_argument("--jobs", type=int, default=4)
    v.set_defaults(fn=cmd_version)

    c = sub.add_parser("check", help="run the output checks on a file")
    c.add_argument("file")
    c.add_argument("--root", help="folder holding qa-exceptions.json (default: the file's folder)")
    c.add_argument("--profile", choices=sorted(manifest.PROFILES))
    c.add_argument("--target", type=float, default=-14.0)
    c.add_argument("--tp", type=float, default=-1.0)
    c.add_argument("--json", action="store_true")
    c.set_defaults(fn=cmd_check)

    b = sub.add_parser("batch", help="render and check every */video.json under a folder")
    b.add_argument("root")
    b.add_argument("--profile", choices=sorted(manifest.PROFILES), default="draft")
    b.add_argument("--jobs", type=int, default=3, help="videos in parallel")
    b.add_argument("--segment-jobs", type=int, default=2, help="segments in parallel per video")
    b.set_defaults(fn=cmd_batch)

    g = sub.add_parser("progress", help="progress file: status | times | log | now | next")
    g.add_argument("action", choices=["status", "times", "log", "now", "next"])
    g.add_argument("video", help="video folder, video.json, or (for status) a batch folder")
    g.add_argument("event", nargs="?", default="note")
    g.add_argument("text", nargs="?", default="")
    g.set_defaults(fn=cmd_progress)

    w = sub.add_parser("words", help="estimate word timings for a known line from a clip's speech")
    w.add_argument("video")
    w.add_argument("--segment", required=True)
    w.add_argument("--text", required=True, help="the spoken line, as scripted")
    w.add_argument("--out", help="path relative to the video folder (default captions/<id>.words.json)")
    w.add_argument("--set", action="store_true", help="point the segment's caption_words at the result")
    w.set_defaults(fn=cmd_words)

    t = sub.add_parser("transcribe", help="word timings from Whisper (local), matched to the script when known")
    t.add_argument("video")
    t.add_argument("--segment")
    t.add_argument("--all", action="store_true", help="every segment; uses each segment's 'line' as the script")
    t.add_argument("--text", help="the scripted line for --segment (else the segment's 'line')")
    t.add_argument("--language", default="en")
    t.add_argument("--set", action="store_true", help="point caption_words at the results")
    t.set_defaults(fn=cmd_transcribe)

    dl = sub.add_parser("dialogue", help="pacing check for scripted lines (crowding, long runs, body beats)")
    dl.add_argument("video", nargs="?", help="video.json or folder; checks every segment with a 'line'")
    dl.add_argument("--text", help="check one line instead")
    dl.add_argument("--seconds", type=float, help="planned take length (default: plan_seconds or the clip)")
    dl.add_argument("--seconds-per-word", type=float, default=dialogue.SECONDS_PER_WORD,
                    help="delivery speed (default 0.4; the direction log's fast pace is 0.33)")
    dl.set_defaults(fn=cmd_dialogue)

    cp = sub.add_parser("captions", help="build a segment's caption layer, optionally with a still")
    cp.add_argument("video")
    cp.add_argument("--segment", required=True)
    cp.add_argument("--still", type=float, help="also write one frame at this time (seconds)")
    cp.add_argument("--out")
    cp.set_defaults(fn=cmd_captions)

    d = sub.add_parser("demo", help="write a synthetic test video")
    d.add_argument("dir")
    d.add_argument("--segments", type=int, default=3)
    d.set_defaults(fn=cmd_demo)

    a = p.parse_args(argv)
    if a.cmd == "progress" and a.action in ("now", "next") and not a.text:
        a.text = a.event
    try:
        return a.fn(a)
    except (FFError, manifest.ManifestError, ValueError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
