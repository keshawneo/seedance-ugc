# Workflow in detail

## Folder layout per video

```
renders/<video>/
  refs/            candidate faces, character sheet, room plates, phone prop
  refs/take/       the same images resized to the output size for the take
  jobs.log.jsonl   every job with its prompt ID, draft task ID and status
  <video>_take_v1.mp4
```

Keep renders outside the code folder.

## Steps

1. **Faces.** Write three or four candidates as `kind: image` jobs on `seedream 5.5`, 9:16 (`(1.5K) 1152x2048 (9:16)`). Show them and let the person pick. Record the pick and why.
2. **Character sheet.** Pass the chosen face as `refs` and ask for one view per image: three-quarter, profile, talking, full body. Keep the identity sentence and the skin sentence identical in every prompt.
3. **Plates and props.** A room with nobody in it only for set dressing; for wide shots, a still with the person already in the room. A phone lying on grey with a flat chroma green screen.
4. **Resize** every reference to the output size (for example `sips -z 1920 1080`).
5. **Take.** One `kind: ref` job on `Seedance 2.5 Draft` with all references in order, 480p, the full duration. Fix the seed in the job file.
6. **Review.** Contact sheet (`ffmpeg -i take.mp4 -vf "fps=2,scale=160:-1,tile=13x2" -frames:v 1 sheet.jpg`), Whisper against the script (`ugc transcribe`), loudness and pause counts. Look for: shots in order, the green screen flat, the face holding, nothing copied from a reference background, no extra words.
7. **Fix with one variable at a time.** Change the prompt for the one problem, rerun the draft, compare.
8. **Final.** Draft to Final at 1080p from the logged draft task ID, then `ugc render` with captions and the app composite.

## Keeping a direction log

Write down every approval, rejection and direction the moment it is given, with what was shown, what was said and the rule it creates. Read the log before writing any prompt. Most of the rules in `prompting.md` came from doing this.

## Costs seen in November 2026 (comfy.org credits, 211 credits = $1)

- Seedream 5.5 still: about 6 credits.
- Seedance 2.5 Draft, 480p: about 156 credits per 5 s (about $2 for 13 s).
- Seedance 2.5, 1080p: about 865 credits per 5 s.
- ElevenLabs v4 text to speech through Comfy: a few cents per script.

Prices change; check the node's price badge.
