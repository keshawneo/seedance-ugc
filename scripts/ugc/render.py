"""Segment-by-segment render with a content-addressed cache, and the clip fix.

Each segment (one generated clip, plus its app overlay, captions overlay and
finish) is encoded on its own into a video-only MP4 and a voice WAV. The video
is joined with stream copy, so an unchanged segment is reused bit for bit.
Audio (voice, music, room tone, SFX, loudness) is always re-mixed, which is
cheap compared with video.
"""
from __future__ import annotations

import json
import shutil
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from . import audio, captions, ff, layout
from .manifest import ENGINE_VERSION, FPS, PROFILES, SAMPLE_RATE, Video


class FixRefused(RuntimeError):
    pass


# ---------------------------------------------------------------- segments

def segment_key(video: Video, seg: dict, profile: str) -> str:
    files = {"clip": ff.sha256(video.resolve(seg["clip"]))}
    if seg.get("overlay"):
        files["overlay"] = ff.sha256(video.resolve(seg["overlay"]["file"]))
    if seg.get("captions"):
        files["captions"] = ff.sha256(video.resolve(seg["captions"]))
    if seg.get("caption_words"):
        files["caption_layer"] = captions.layer_key(video, seg, segment_duration(video, seg))
    return ff.digest({
        "engine": ENGINE_VERSION, "profile": PROFILES[profile], "seg": seg,
        "finish": video.finish, "files": files,
    })[:16]


def segment_duration(video: Video, seg: dict) -> float:
    clip = video.resolve(seg["clip"])
    start = float(seg.get("in", 0))
    end = seg.get("out")
    end = float(end) if end is not None else ff.duration(clip)
    if end <= start:
        raise ValueError(f"segment {seg['id']}: out ({end}) must be after in ({start})")
    # Snap to whole frames so joined segments keep picture and sound aligned.
    frames = max(1, round((end - start) * FPS))
    return frames / FPS


def cache_dir(video: Video, profile: str) -> Path:
    return video.root / ".cache" / profile


def render_segment(video: Video, seg: dict, profile: str) -> dict:
    """Render one segment unless it is cached. Returns its record."""
    key = segment_key(video, seg, profile)
    cdir = cache_dir(video, profile)
    cdir.mkdir(parents=True, exist_ok=True)
    vid_out = cdir / f"{seg['id']}-{key}.mp4"
    wav_out = cdir / f"{seg['id']}-{key}.wav"
    dur = segment_duration(video, seg)
    reused = vid_out.exists() and wav_out.exists()
    if not reused:
        layer = None
        if seg.get("caption_words"):
            layer = captions.build_layer(video, seg, dur)
        elif seg.get("captions"):
            layer = video.resolve(seg["captions"])
        _encode_segment(video, seg, profile, dur, vid_out, wav_out, layer)
    return {
        "id": seg["id"], "key": key, "duration": dur, "reused": reused,
        "video": str(vid_out), "voice": str(wav_out), "sha256": ff.sha256(vid_out),
    }


def _encode_segment(video: Video, seg: dict, profile: str, dur: float,
                    vid_out: Path, wav_out: Path, cap: Path | None = None) -> None:
    p = PROFILES[profile]
    w, h = p["w"], p["h"]
    scale = w / 1080.0
    clip = video.resolve(seg["clip"])
    start = float(seg.get("in", 0))

    inputs = ["-i", str(clip)]
    chains = [
        f"[0:v]trim=start={start:.3f}:duration={dur:.3f},setpts=PTS-STARTPTS,fps={FPS},"
        f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},setsar=1[base]"
    ]
    last = "[base]"
    n = 1

    ov = seg.get("overlay")
    if ov:
        inputs += ["-i", str(video.resolve(ov["file"]))]
        o_in, o_start, o_dur = float(ov.get("in", 0)), float(ov["start"]), float(ov["dur"])
        if ov.get("mode", "pip") == "full":
            fit = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h}"
            pos = "0:0"
        else:
            x, y, pw, ph = layout.pip_box(video, seg, w, h)
            fit = f"scale={pw}:{ph}"
            pos = f"{x}:{y}"
        chains.append(
            f"[{n}:v]trim=start={o_in:.3f}:duration={o_dur:.3f},setpts=PTS-STARTPTS+{o_start:.3f}/TB,"
            f"fps={FPS},{fit},setsar=1[ov]"
        )
        chains.append(
            f"{last}[ov]overlay={pos}:eof_action=pass:"
            f"enable='between(t,{o_start:.3f},{o_start + o_dur:.3f})'[v{n}]"
        )
        last = f"[v{n}]"
        n += 1

    if cap:
        # A caption layer with alpha, timed from the segment's own start: built
        # from caption_words, or supplied as a file (ProRes 4444, QuickTime
        # Animation .mov or VP9 .webm).
        inputs += ["-i", str(cap)]
        chains.append(f"[{n}:v]setpts=PTS-STARTPTS,fps={FPS},scale={w}:{h},format=rgba[cap]")
        chains.append(f"{last}[cap]overlay=0:0:eof_action=pass[v{n}]")
        last = f"[v{n}]"
        n += 1

    fin = video.finish
    post = []
    if fin.get("blur"):
        post.append(f"gblur=sigma={float(fin['blur']) * max(scale, 0.5):.3f}")
    if fin.get("grain"):
        post.append(f"noise=alls={int(fin['grain'])}:allf=t")
    post.append("format=yuv420p")
    chains.append(f"{last}{','.join(post)}[vout]")

    # Unique temp names so parallel renders never collide.
    tmp_v = vid_out.with_suffix(".part.mp4")
    ff.run(inputs + [
        "-filter_complex", ";".join(chains), "-map", "[vout]", "-an",
        "-frames:v", str(round(dur * FPS)),
        "-c:v", "libx264", "-preset", p["preset"], "-crf", str(p["crf"]),
        "-g", str(FPS * 2), "-bf", "2", "-pix_fmt", "yuv420p", "-r", str(FPS),
        "-video_track_timescale", "15360", "-movflags", "+faststart", tmp_v,
    ])

    tmp_a = wav_out.with_suffix(".part.wav")
    if ff.has_audio(clip):
        af = (f"[0:a]atrim=start={start:.3f}:duration={dur:.3f},asetpts=PTS-STARTPTS,"
              f"aresample={SAMPLE_RATE},aformat=channel_layouts=stereo,apad,"
              f"atrim=0:{dur:.6f}[a]")
        ff.run(["-i", str(clip), "-filter_complex", af, "-map", "[a]",
                "-ar", str(SAMPLE_RATE), "-c:a", "pcm_s16le", tmp_a])
    else:
        ff.run(["-f", "lavfi", "-i", f"anullsrc=r={SAMPLE_RATE}:cl=stereo",
                "-t", f"{dur:.6f}", "-c:a", "pcm_s16le", tmp_a])
    tmp_v.replace(vid_out)
    tmp_a.replace(wav_out)


# ---------------------------------------------------------------- assembly

def _assemble(video: Video, records: list[dict], profile: str, out: Path) -> dict:
    work = out.parent / f".{out.stem}-work"
    if work.exists():
        shutil.rmtree(work)
    work.mkdir(parents=True)
    try:
        vlist = work / "video.txt"
        alist = work / "voice.txt"
        vlist.write_text("".join(f"file '{r['video']}'\n" for r in records))
        alist.write_text("".join(f"file '{r['voice']}'\n" for r in records))
        joined = work / "video.mp4"
        voice = work / "voice.wav"
        ff.run(["-f", "concat", "-safe", "0", "-i", vlist, "-c", "copy", joined])
        ff.run(["-f", "concat", "-safe", "0", "-i", alist, "-c", "copy", voice])
        total = sum(r["duration"] for r in records)
        mixed = work / "mix.wav"
        stats = audio.mix(video, voice, total, mixed, work)
        tmp_out = out.with_suffix(".part.mp4")
        ff.run(["-i", joined, "-i", mixed, "-map", "0:v", "-map", "1:a",
                "-c:v", "copy", "-c:a", "aac", "-b:a", "192k", "-ar", str(SAMPLE_RATE),
                "-t", f"{total:.3f}", "-movflags", "+faststart", tmp_out])
        tmp_out.replace(out)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    return {"total": total, "loudness_in": stats.get("input_i")}


def build_record_path(out: Path) -> Path:
    return out.with_name(out.name + ".build.json")


def _write_record(video: Video, profile: str, out: Path, records: list[dict],
                  extra: dict) -> dict:
    record = {
        "video_id": video.id, "profile": profile, "engine": ENGINE_VERSION,
        "manifest": str(video.path), "manifest_sha256": ff.sha256(video.path),
        "audio_config": audio.config_digest(video),
        "created": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "output_sha256": ff.sha256(out),
        "segments": [{k: r[k] for k in ("id", "key", "duration", "sha256", "video", "voice")}
                     for r in records],
        **extra,
    }
    build_record_path(out).write_text(json.dumps(record, indent=2) + "\n")
    return record


def render(video: Video, profile: str = "draft", out: Path | None = None,
           jobs: int = 4) -> dict:
    """Render the whole video. Cached segments are reused."""
    if profile not in PROFILES:
        raise ValueError(f"unknown profile {profile!r}; use one of {sorted(PROFILES)}")
    out = Path(out) if out else video.root / "out" / f"{profile}.mp4"
    out.parent.mkdir(parents=True, exist_ok=True)
    t0 = time.monotonic()
    with ThreadPoolExecutor(max_workers=max(1, jobs)) as pool:
        records = list(pool.map(lambda s: render_segment(video, s, profile), video.segments))
    info = _assemble(video, records, profile, out)
    rendered = [r["id"] for r in records if not r["reused"]]
    elapsed = round(time.monotonic() - t0, 2)
    record = _write_record(video, profile, out, records,
                           {"rendered": rendered, "elapsed_s": elapsed, **info})
    return {"out": str(out), "rendered": rendered, "reused": len(records) - len(rendered),
            "segments": len(records), "elapsed_s": elapsed, "record": record}


# ---------------------------------------------------------------- clip fix

def fix(video: Video, base: Path, seg_id: str, out: Path | None = None,
        allow_retime: bool = False) -> dict:
    """Re-render one segment and splice it into a reviewed cut.

    Refuses when any other segment, or the audio config, differs from what
    built the base cut, so a fix can never change more than it says.
    """
    base = Path(base)
    rec_path = build_record_path(base)
    if not rec_path.exists():
        raise FixRefused(f"no build record next to {base} ({rec_path.name}); render it with this tool first")
    base_rec = json.loads(rec_path.read_text())
    if ff.sha256(base) != base_rec["output_sha256"]:
        raise FixRefused(f"{base} changed after it was rendered; its build record no longer describes it")
    profile = base_rec["profile"]
    video.segment(seg_id)  # raises if missing

    base_ids = [s["id"] for s in base_rec["segments"]]
    cur_ids = [s["id"] for s in video.segments]
    if base_ids != cur_ids:
        raise FixRefused(f"segment list changed since the base cut ({base_ids} -> {cur_ids}); do a full render")
    if base_rec["audio_config"] != audio.config_digest(video):
        raise FixRefused("music, room tone, SFX or loudness settings changed since the base cut; do a full render")

    base_by_id = {s["id"]: s for s in base_rec["segments"]}
    for seg in video.segments:
        if seg["id"] == seg_id:
            continue
        key = segment_key(video, seg, profile)
        old = base_by_id[seg["id"]]
        if key != old["key"]:
            raise FixRefused(f"segment {seg['id']} also changed since the base cut; the fix spills past {seg_id}")
        if not Path(old["video"]).exists() or ff.sha256(Path(old["video"])) != old["sha256"]:
            raise FixRefused(f"cached render for segment {seg['id']} is missing or altered; do a full render")

    target = video.segment(seg_id)
    new_key = segment_key(video, target, profile)
    if new_key == base_by_id[seg_id]["key"]:
        raise FixRefused(f"segment {seg_id} is unchanged since the base cut; nothing to fix")

    t0 = time.monotonic()
    new_rec = render_segment(video, target, profile)
    old_dur = base_by_id[seg_id]["duration"]
    if abs(new_rec["duration"] - old_dur) > (0.5 / FPS) and not allow_retime:
        raise FixRefused(
            f"segment {seg_id} changed length ({old_dur:.3f}s -> {new_rec['duration']:.3f}s), "
            "which moves every later SFX cue; pass --allow-retime after checking the cue times"
        )

    records = []
    for seg in video.segments:
        if seg["id"] == seg_id:
            records.append(new_rec)
        else:
            old = base_by_id[seg["id"]]
            records.append({**old, "reused": True})

    out = Path(out) if out else base.with_name(f"{base.stem}-fix-{seg_id}.mp4")
    if out.resolve() == base.resolve():
        raise FixRefused("the fix must not overwrite the reviewed cut; choose another --out")
    info = _assemble(video, records, profile, out)
    elapsed = round(time.monotonic() - t0, 2)
    record = _write_record(video, profile, out, records, {
        "rendered": [seg_id], "elapsed_s": elapsed, "fixed_from": str(base),
        "fixed_segment": seg_id, **info,
    })
    return {"out": str(out), "segment": seg_id, "elapsed_s": elapsed, "record": record}
