# Prompting Seedance 2.5 for phone-real UGC

Lessons from a run of test videos in November 2026, each checked with Whisper and frame sheets. Treat them as tested starting points, not guarantees.

## Structure of a multi-shot prompt

1. A format line: duration, 9:16, "realistic smartphone UGC", the number of shots, "a hard jump cut between every shot".
2. References, numbered in upload order, each with one job: "Image 1 is her face. Image 2 is her three-quarter view. Image 3 is her talking expression. Image 4 is the room. Image 5 is the phone."
3. Identity lock in plain words: hair, clothes, age, and a skin sentence (below).
4. The green-screen rule for the phone.
5. A VOICE block and a SOUND block.
6. One block per shot: `SHOT n [start s to end s] Hard cut. framing / one action / delivery cue: "exact words"`.
7. Additional notes: camera behaviour, light sources, colour, then a few short exclusions such as "No subtitles. No BGM. No sound effects."

## What worked

- **Multi-shot in one generation.** Nine shots in 13 s came out in order, with the face, clothes, room and voice held across every cut.
- **References over text.** A character sheet plus a room plate plus a phone prop beat text-only prompts. Text-only gave a different person every time.
- **Separate sheet images.** Front, three-quarter, profile, talking and full body as separate files on a plain light wall. Grids can be read as several people or a sequence of shots.
- **Skin.** Ask the sheet and the video to match the hero still's own texture: "real skin with subtle natural texture, fine visible pores, very slight natural variation in tone, a light natural flush, healthy and rested, not airbrushed, not glossy, nothing added." A list of flaw words overdoes it; a list of "no blemishes" words airbrushes it.
- **Credible people.** For a money brand, warm, open smiles and rested, put-together people tested better than "authentic" flaws.
- **Light from the room.** Name the sources and the time ("around 4:30 pm, daylight from a window on her left, a warm ceiling fixture, no direct sunbeams"). "Late afternoon" invites golden-hour sunbeams. Keep cinematic words out: cinematic, golden hour, bokeh, film grain, rim light, volumetric, moody.
- **Green screens.** "The phone screen is a single flat matte chroma green rectangle for the whole shot, with no icons, text, reflections or glare; her fingers stay off the screen corners. No green appears anywhere else." Keep green clothing and props away from the phone.
- **Voice.** A full VOICE block (age, accent, pitch, offhand delivery, pace changes inside lines, different line endings, audible breaths) and a SOUND block (built-in phone mic, short room reflection, closer or further with camera distance, voiceover lines in the same room). Seedance's native voice and lip sync beat an outside voice laid over the picture.

## What went wrong, and the fix

- **A quoted word inside a delivery cue gets spoken.** "slowing on 'pay'" produced an extra "Pay". Describe emphasis without quotes ("slowing on the last verb").
- **Empty room plates become shots.** An empty-armchair plate appeared as its own shot with nobody in it. Give a still with the person already in the room.
- **Character-sheet backgrounds leak.** State that the sheet's grey wall is never a location, and name the place in every shot.
- **The propped-phone shot.** If the camera is a phone propped on a mug, say "no phone is visible in this shot", or the model shows a phone facing the viewer.
- **Lines run together.** Give each line its own short time slot and a written silence after it, and put a small body action (a breath, a glance down) between lines, outside the quotes.
- **Outside voices drift.** An ElevenLabs line given as reference audio was re-voiced by Seedance and shifted 0.3 to 1.2 s per line. `scripts/tools/retime_voice.py` can re-place the lines, but lip sync inside each line still follows Seedance's own read.
- **Skits.** One person playing two characters works when each character has a fixed side of the frame, a costume reference image, and a described voice, and the two never share a shot.

## Settings

- Draft first: "Seedance 2.5 Draft", 480p, then Draft to Final at 1080p only for takes worth keeping. Drafts expire after 7 days.
- Seedance 2.5 Flash has no draft mode and tops out at 720p; it took reference audio but did not keep it.
- Reference images at or below the output resolution.
- The seed decides only whether the node re-runs; results vary regardless.
