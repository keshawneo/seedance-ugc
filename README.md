# seedance-ugc

A Claude Code skill for making realistic, fast-cut, AI-generated UGC-style vertical videos with Seedance 2.5 through ComfyUI's partner nodes: invented character sheets, multi-shot takes with green-screen phones for compositing real app screens, and local FFmpeg tools for captions, checks and versioned edits.

## Install

Clone into your skills folder:

```bash
git clone https://github.com/keshawneo/seedance-ugc ~/.claude/skills/seedance-ugc
```

Then ask Claude Code for a UGC video; the skill loads from `SKILL.md`.

## What's inside

- `SKILL.md`: the workflow and the rules.
- `references/prompting.md`: prompt structure and the lessons from test runs (what worked, what broke, and the fixes).
- `references/workflow.md`: folder layout, step-by-step order, costs.
- `scripts/comfy_run.py`: queues jobs on a local ComfyUI (Seedream, Seedance 2.5, MiniMax H3, ElevenLabs partner nodes) and downloads results. Standard library only.
- `scripts/ugc.py` and `scripts/ugc/`: FFmpeg edit tools (cached segment renders, fixes, versions, checks, word-by-word captions, Whisper alignment, dialogue pacing). See `scripts/README.md`.
- `scripts/tools/retime_voice.py`: places a separate voice track line by line onto a clip's speech timing.
- `scripts/tests/smoke.sh`: runs the edit tools on synthetic clips.
- `examples/jobs.example.json`: a three-shot example job file.

## Requirements

ComfyUI 0.46+ signed in to comfy.org credits (partner nodes are paid per run), Python 3.9+, ffmpeg, whisper.cpp with the large-v3-turbo model, and macOS for the caption renderer and Keychain key storage. The API key is read from `COMFY_API_KEY` or the Keychain and is never written to disk.

## Use responsibly

Invent every person; never generate from a real person's photo. Label paid and AI-generated content as your market requires, and never present an AI person as a real customer giving a testimonial. Check each model's licence before publishing its output.

## Licence

MIT. See `LICENSE`.
