# Edit tools (`ugc`)

FFmpeg tools for stages 7 to 9 of the pipeline: assemble, fix, version, check and log. They take clips from any engine (Seedance through ComfyUI, MiniMax H3, or anything else) as files, so they work before generation is wired in. Python 3.9 standard library and ffmpeg only.

They render with FFmpeg alone, with no browser or Remotion in the loop.

Run everything as:

```bash
python3 -I scripts/ugc.py <command> ...
```

## Commands

| Command | What it does |
|---|---|
| `render <video> [--profile draft\|final] [--check] [--jobs N]` | Renders segment by segment. Each segment is cached by a hash of its inputs and settings, so an unchanged segment is reused bit for bit and only changed ones are re-encoded. `draft` is 540×960 at a light encode for review rounds; `final` is 1080×1920. Output: `out/<profile>.mp4` plus a `.build.json` record. |
| `fix <video> --base <reviewed.mp4> --segment <id>` | The clip fix. Re-renders one segment (a regenerated clip, a new app overlay) and splices it into the reviewed cut. Every other segment keeps its exact bytes. Refuses if another segment, the music, SFX or loudness settings changed, if the base file was edited, or if the segment's length changed (later SFX cues would move) unless `--allow-retime`. Never overwrites the base. Runs every check afterwards. |
| `version <video> [--first] [--note ...] [--try]` | One command for a new version: final render into `versions/vN/`, manifest snapshot, input hashes, every check, and `NOTES.md` listing which segments changed against the last version. A version folder is never overwritten and a number is never reused (`versions/ledger.json`). `--first` is required for v1. `--try` writes to `out/version-try/`. |
| `check <file> [--profile ...]` | Format (size, 30 fps, yuv420p, audio present), loudness (−14 LUFS ±1, true peak −1 dBFS), black frames, frozen picture, and silence gaps over 0.6 s. Any finding fails unless it is listed in the video's `qa-exceptions.json` with a reason. |
| `batch <folder> [--jobs N]` | Renders and checks every `*/video.json` under a folder, several videos at a time. |
| `progress status\|times\|log\|now\|next <video>` | `progress.md` next to each `video.json`: what is happening now, what is next, and a timed event log. Render, fix and version log their own events; `times` shows where the time went. |
| `captions <video> --segment <id> [--still <s>]` | Builds a segment's caption layer from its `caption_words` (also done automatically during render), and optionally writes one frame over grey for a quick look. |
| `transcribe <video> --segment <id> [--text "..."] [--set]`, or `--all` | Word timings from Whisper, run locally. With the scripted line (`--text`, or the segment's `line` field with `--all`), the script's words and spelling are kept and only their timings come from Whisper, so brand names stay right. Warns and exits 1 when under 60 % of the script matches what was heard, which usually means the clip doesn't say the line. Writes `captions/<id>.words.json`; `--set` points `caption_words` at it. |
| `dialogue <video>` or `dialogue --text "..." --seconds 8` | Pacing check for scripted lines before generation: flags a line that won't fit its take, a crowded take (speech over 70 %: split the generation), a run of more than 12 words with no pause, and a long line with no body beat. Uses `plan_seconds` on the segment, or the clip's length. `--seconds-per-word` sets the delivery speed (default 0.4; the direction log's fast pace is 0.33). Exits 1 on any warning. |
| `words <video> --segment <id> --text "..." [--set]` | Estimates word timings for a scripted line by spreading it across the clip's detected speech, in proportion to word length. Marked `estimated`. Good enough for drafts; replace with real timings (Whisper) before a final. `--set` points the segment's `caption_words` at the result. |
| `demo <folder>` | Writes a synthetic test video (test patterns and tones, not real footage). |

## A video folder

```
<batch>/<video-id>/
  video.json            the manifest (below)
  qa-exceptions.json    reviewed exceptions to the checks (optional)
  progress.md           written by the tools
  clips/ app/ captions/ audio/
  out/                  draft and final renders
  versions/vN/          versions, never overwritten
  .cache/<profile>/     rendered segments
```

Keep real batches outside the code folder.

## `video.json`

```json
{
  "id": "acme-0001",
  "brand": "acme",
  "segments": [
    {"id": "s1", "clip": "clips/s1.mp4", "in": 0, "out": null,
     "captions": "captions/s1.mov"},
    {"id": "s2", "clip": "clips/s2.mp4",
     "overlay": {"file": "app/send-money.mp4", "start": 0.5, "dur": 1.8,
                 "mode": "pip", "width": 0.46, "in": 0}}
  ],
  "music":    {"file": "audio/bed.wav", "gain_db": -18, "duck": true},
  "roomtone": {"file": "audio/room.wav", "gain_db": -40},
  "sfx":      [{"file": "audio/tap.wav", "at": 3.6, "gain_db": -6}],
  "finish":   {"blur": 0.4, "grain": 6},
  "loudness": {"target": -14, "tp": -1.0}
}
```

- A segment is one generated clip, trimmed with `in` and `out` (seconds; `out: null` means the clip's end) and snapped to whole frames.
- `overlay` is the real app screen recording, as picture-in-picture (`pip`) or full screen (`full`), timed from the segment's start. Its audio is not used; the clip's voice carries on under it.
- `line` (optional) is the scripted spoken line, with body beats in square brackets: `"Okay. [sniffs] So I moved my savings."`. Beats direct the performance and are left out of captions and Whisper matching. `transcribe --all` matches Whisper's timings to it, lists every misheard, missing or extra word with its time, and exits 1 if there is any difference. `plan_seconds` (optional) is the planned take length for `dialogue`.
- `watch_terms` (top level, optional) lists names to listen for. As a list (`["Acme"]`), any other hearing is flagged. As a map (`{"Acme": ["acne"]}`), the listed hearings count as correct and anything else gets a LISTEN line, which often means a mispronunciation.
- `caption_words` gives word timings for the segment's line, as `.json` (`{"words": [{"w": "Okay", "start": 0.2, "end": 0.45}]}`, times from the segment's start) or `.srt` (for example from Whisper; words inside a cue are spread by length). The tools build a word-by-word caption layer from it.
- `captions` is the alternative: a ready-made transparent layer (ProRes 4444 or QuickTime Animation `.mov`, or VP9 `.webm`). A segment uses one or the other.
- `caption_style` (top level, or per segment) sets the look. Defaults: system font, heavy, 76 px at 1080×1920, white with a 7 px black outline and a soft shadow, the spoken word in `highlight` (a neutral yellow by default), centred at 64 % of the height, 80 % max width. `"active_style": "box"` puts a rounded pill behind the spoken word instead. On a segment with a picture-in-picture app overlay, captions move just above the overlay. `caption_pages` sets how words group (default up to 3 words or 18 characters, a new group after a 0.6 s pause or at a full stop).
- `music` loops to the video's length and dips under speech (sidechain ducking). `roomtone` is a quiet bed that keeps cuts from going dead. `sfx` cues are in seconds from the video's start.
- `finish` is the phone-footage pass: a slight blur, then temporal grain. Set its strength from real clips.
- Loudness is measured and normalised in two passes.

## Speed, measured on synthetic clips

On three 3-second segments (Apple Silicon Mac): a full final render took 5.6 s and a one-segment fix 2.6 s; a draft took about 1.1 s, and an unchanged re-render 0.6 s. Gains grow with the number of segments, since a fix's cost stays close to one segment plus the audio mix. These figures are from test patterns, not real clips.

## Tests

```bash
bash scripts/tests/smoke.sh <empty scratch folder>
```

Covers the cache, every fix refusal, splicing (only the fixed segment's bytes change), versions and the ledger, checks with and without a reviewed exception, batch, progress, and captions (JSON and SRT timings, the estimate, a caption-only fix, and refusing a segment with both caption sources). It also runs Whisper on `say` speech when the model is present (skipped otherwise). It also covers the dialogue pacing check and the ad-lib, paraphrase and watched-term reports. 

## Whisper

`transcribe` runs whisper.cpp 1.9.5 (Homebrew formula `whisper.cpp`) with the `large-v3-turbo` model at `~/models/whisper/ggml-large-v3-turbo.bin` by default (1.6 GB, from Hugging Face). It uses token-level timestamps (`-dtw large.v3.turbo`) and joins tokens into words. Override with `UGC_WHISPER_MODEL`, `UGC_WHISPER_DTW` and `UGC_WHISPER_CLI`. Everything runs locally; no audio leaves the machine.

Tested on 8 seconds of macOS `say` speech: 0.77 s per clip. Whisper misheard the brand name; matched to the script, the caption kept the script's spelling with Whisper's timing, and 14 of 15 words matched exactly. That is synthetic speech. Seedance's generated voices may transcribe better or worse.

## How captions are drawn

Homebrew's ffmpeg build may have no libass and no drawtext, so it cannot draw text. `captions/caption_render.swift` draws caption cards with CoreText, which is part of macOS, so nothing is installed. It is compiled on first use into `scripts/.build/` (about 2 s) and recompiled when its source changes. Each distinct card (a group of words with one word lit) is drawn once as a transparent PNG, and ffmpeg holds each card for its duration to make the layer. Layers are cached by their words, style and length, so a caption edit re-renders only that segment and works with `fix`.

## Gaps

- **Caption typeface.** The default is the macOS system font; set `caption_style.font` to any installed font.
- **Engine adapters.** `comfy_run.py` queues generations on ComfyUI; the edit tools start from the clip files it downloads.
- **Face drift and lip-sync checks.** Not built. The checks here are technical (format, loudness, black, freeze, silence).
- **Engine licences.** Check each video model's licence for your market before publishing. The clip record does not yet store which engine made a clip.
