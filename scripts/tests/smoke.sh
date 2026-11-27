#!/usr/bin/env bash
# End-to-end test of the edit tools on synthetic clips.
# Usage: scripts/tests/smoke.sh <empty work folder>
set -u
WORK=${1:?give an empty work folder}
HERE=$(cd "$(dirname "$0")/.." && pwd)
u() { python3 -I "$HERE/ugc.py" "$@"; }
D="$WORK/demo-001"
fails=0

expect() {  # expect <wanted exit> <label> <command...>
  local want=$1 label=$2; shift 2
  local out code
  out=$("$@" 2>&1); code=$?
  if [ "$code" = "$want" ]; then echo "ok    $label"; else
    echo "FAIL  $label (exit $code, wanted $want)"; echo "$out" | sed 's/^/      /'; fails=$((fails+1)); fi
  LAST="$out"
}

expect_any() {  # expect_any <label> <command...> : exit 0 or 1 both pass
  local label=$1; shift
  local out code
  out=$("$@" 2>&1); code=$?
  if [ "$code" = 0 ] || [ "$code" = 1 ]; then echo "ok    $label"; else
    echo "FAIL  $label (exit $code)"; echo "$out" | sed 's/^/      /'; fails=$((fails+1)); fi
  LAST="$out"
}

regen() {  # regen <segment> <seconds> <tone Hz>  : stand-in for a regenerated clip
  ffmpeg -v error -y -f lavfi -i "testsrc2=size=720x1280:rate=24:duration=${2}" \
    -f lavfi -i "sine=frequency=${3}:sample_rate=48000:duration=${2}" \
    -af "tremolo=f=3:d=0.4,volume=0.5" -vf "hue=h=90" \
    -c:v libx264 -preset veryfast -pix_fmt yuv420p -c:a aac -shortest "$D/clips/${1}.mp4"
}

rm -rf "$WORK"; mkdir -p "$WORK"
expect 0 "demo fixtures" u demo "$D"
expect 0 "draft render passes checks" u render "$D" --profile draft --check
expect 0 "second draft reuses every segment" u render "$D" --profile draft
echo "$LAST" | grep -q "(0 rendered, 3 from cache" || { echo "FAIL  cache not reused: $LAST"; fails=$((fails+1)); }

expect 2 "v1 refused without --first" u version "$D"
expect 0 "v1 made and passes" u version "$D" --first --note "First cut."
B="$D/versions/v1/demo-001.mp4"
expect 2 "fix refused when nothing changed" u fix "$D" --base "$B" --segment s2

cp "$D/clips/s3.mp4" "$WORK/s3.orig"
regen s2 3 880
expect 0 "fix s2 splices and passes" u fix "$D" --base "$B" --segment s2
python3 -I - "$B" "$D/versions/v1/demo-001-fix-s2.mp4" <<'EOF' || fails=$((fails+1))
import json, sys
a = json.load(open(sys.argv[1] + ".build.json"))
b = json.load(open(sys.argv[2] + ".build.json"))
bad = []
for x, y in zip(a["segments"], b["segments"]):
    same = x["sha256"] == y["sha256"]
    if (x["id"] == "s2") == same:
        bad.append(x["id"])
print(("FAIL  " if bad else "ok    ") + "only s2's video bytes changed" + (f" (wrong: {bad})" if bad else ""))
print(f"      full final render {a['elapsed_s']} s, fix {b['elapsed_s']} s")
sys.exit(1 if bad else 0)
EOF

regen s3 3 990
expect 2 "fix refused when another segment also changed" u fix "$D" --base "$B" --segment s2
cp "$WORK/s3.orig" "$D/clips/s3.mp4"
regen s2 2 880
expect 2 "fix refused on a length change" u fix "$D" --base "$B" --segment s2
expect 0 "fix allowed with --allow-retime" u fix "$D" --base "$B" --segment s2 --allow-retime --out "$WORK/retimed.mp4"
expect 2 "fix refused on an edited base" bash -c "cp '$B' '$WORK/edited.mp4' && cp '$B.build.json' '$WORK/edited.mp4.build.json' && printf x >> '$WORK/edited.mp4' && python3 -I '$HERE/ugc.py' fix '$D' --base '$WORK/edited.mp4' --segment s2"

expect 0 "v2 made with change notes" u version "$D"
grep -q "segment s2 changed" "$D/versions/v2/NOTES.md" || { echo "FAIL  v2 notes miss the s2 change"; fails=$((fails+1)); }
expect 0 "try run" u version "$D" --try

# A silent gap the checks must catch, then excuse.
mkdir -p "$WORK/batch"
for n in 1 2 3; do u demo "$WORK/batch/v$n" >/dev/null; done
python3 -I - "$WORK/batch/v3/video.json" <<'EOF'
import json, sys
p = sys.argv[1]; d = json.load(open(p))
d["id"] = "demo-003"; d.pop("music"); d.pop("roomtone")
json.dump(d, open(p, "w"), indent=2)
EOF
ffmpeg -v error -y -f lavfi -i "testsrc2=size=720x1280:rate=24:duration=3" -f lavfi -i "anullsrc=r=48000:cl=stereo" \
  -c:v libx264 -preset veryfast -pix_fmt yuv420p -c:a aac -t 3 "$WORK/batch/v3/clips/s2.mp4"
expect 1 "batch flags the silent clip" u batch "$WORK/batch" --jobs 3
echo "$LAST" | sed 's/^/      /'
echo '[{"check":"silence","start":2.9,"end":6.1,"reason":"test: intentional pause"}]' > "$WORK/batch/v3/qa-exceptions.json"
expect 0 "batch passes once the gap is a reviewed exception" u batch "$WORK/batch" --jobs 3

# Captions: JSON and SRT word timings, the estimate, and a caption-only fix.
C="$WORK/cap"
u demo "$C" >/dev/null
expect 0 "caption layer from JSON words" u captions "$C" --segment s2 --still 1.0 --out "$WORK/cap-s2.png"
expect 0 "caption layer from SRT" u captions "$C" --segment s3 --still 2.0 --out "$WORK/cap-s3.png"
python3 -I - "$WORK/cap-s2.png" <<'EOF' || fails=$((fails+1))
import subprocess, sys
# The still is captions over mid-grey; a blank layer would leave it uniform.
raw = subprocess.run(["ffmpeg", "-v", "error", "-i", sys.argv[1], "-vf", "format=gray",
                      "-f", "rawvideo", "-"], stdout=subprocess.PIPE).stdout
lo, hi = min(raw), max(raw)
ok = hi > 200 and lo < 40
print(("ok    " if ok else "FAIL  ") + f"caption still has white text and dark outline (grey {lo} to {hi})")
sys.exit(0 if ok else 1)
EOF
# A clip with 0.6 s of silence before the line: estimated words must start after it.
ffmpeg -v error -y -f lavfi -i "testsrc2=size=720x1280:rate=24:duration=3" \
  -f lavfi -i "aevalsrc='if(gt(t,0.6)*lt(t,2.6),0.4*sin(2*PI*300*t),0)':s=48000:d=3" \
  -c:v libx264 -preset veryfast -pix_fmt yuv420p -c:a aac -t 3 "$C/clips/s1.mp4"
expect 0 "estimate word timings" u words "$C" --segment s1 --text "This one actually pays me interest" --set
python3 -I - "$C/captions/s1.words.json" "$C/video.json" <<'EOF' || fails=$((fails+1))
import json, sys
d = json.load(open(sys.argv[1])); m = json.load(open(sys.argv[2]))
w = d["words"]; s1 = m["segments"][0]
ok = (d["estimated"] and len(w) == 6 and 0.5 < w[0]["start"] < 0.8 and 2.4 < w[-1]["end"] < 2.8
      and s1.get("caption_words") == "captions/s1.words.json" and "captions" not in s1)
print(("ok    " if ok else "FAIL  ") + f"estimate follows the speech ({w[0]['start']} to {w[-1]['end']} s) and is set on s1")
sys.exit(0 if ok else 1)
EOF
expect 0 "render with three caption sources" u render "$C" --profile draft --check
sed -i '' 's/Took me two minutes./Took me five minutes./' "$C/captions/s3.srt"
expect 0 "caption-only fix on s3" u fix "$C" --base "$C/out/draft.mp4" --segment s3
python3 -I - "$C/out/draft.mp4" "$C/out/draft-fix-s3.mp4" <<'EOF' || fails=$((fails+1))
import json, sys
a = json.load(open(sys.argv[1] + ".build.json")); b = json.load(open(sys.argv[2] + ".build.json"))
changed = [x["id"] for x, y in zip(a["segments"], b["segments"]) if x["sha256"] != y["sha256"]]
print(("ok    " if changed == ["s3"] else "FAIL  ") + f"caption edit changed only {changed}")
sys.exit(0 if changed == ["s3"] else 1)
EOF
python3 -I - "$C/video.json" <<'EOF'
import json, sys
p = sys.argv[1]; d = json.load(open(p)); d["segments"][1]["captions"] = "captions/s1.mov"
json.dump(d, open(p, "w"), indent=2)
EOF
expect 2 "manifest refuses captions and caption_words together" u render "$C"

# Whisper: real (synthetic) speech from macOS `say`, matched to the script.
MODEL=${UGC_WHISPER_MODEL:-$HOME/models/whisper/ggml-large-v3-turbo.bin}
if command -v whisper-cli >/dev/null && [ -f "$MODEL" ] && command -v say >/dev/null; then
  T="$WORK/whisper"
  u demo "$T" >/dev/null
  say -o "$WORK/line.aiff" "Okay, so I finally moved my savings to Acme, and it actually pays me interest."
  ffmpeg -v error -y -f lavfi -i "testsrc2=size=720x1280:rate=24" -f lavfi -t 0.5 -i anullsrc=r=48000:cl=stereo -i "$WORK/line.aiff" \
    -filter_complex "[2:a]aresample=48000,aformat=channel_layouts=stereo[sp];[1:a][sp]concat=n=2:v=0:a=1,apad=pad_dur=0.4[a]" \
    -map 0:v -map "[a]" -shortest -c:v libx264 -preset veryfast -pix_fmt yuv420p -c:a aac "$T/clips/s2.mp4"
  python3 -I - "$T/video.json" <<'EOF'
import json, sys
p = sys.argv[1]; d = json.load(open(p)); d["watch_terms"] = ["Acme"]; json.dump(d, open(p, "w"), indent=2)
EOF
  # Exit 1 means Whisper heard "Acme" differently (a review item); exit 0 means every word matched. Both are fine here.
  expect_any "whisper timings matched to the script (beats in brackets ignored)" u transcribe "$T" --segment s2 --set \
    --text "Okay, [sniffs] so I finally moved my savings to Acme, and it actually pays me interest."
  echo "$LAST" | sed 's/^/      /'
  python3 -I - "$T/captions/s2.words.json" <<'EOF' || fails=$((fails+1))
import json, sys
d = json.load(open(sys.argv[1])); w = d["words"]
starts = [x["start"] for x in w]
ok = (d["source"] == "whisper" and d["aligned_to_script"] and len(w) == 15
      and any(x["w"].startswith("Acme") for x in w)       # the script's spelling is kept
      and 0.35 < w[0]["start"] < 1.0                       # first word after the 0.5 s of silence
      and starts == sorted(starts) and d["alignment"]["match_ratio"] >= 0.8
      and not any(x["w"].startswith("[") or x["w"] == "sniffs]" for x in w)   # beats are not captioned
      and all(x["kind"] == "misheard" for x in d["alignment"]["differences"])
      and (not d["alignment"]["differences"] or any("Acme" in x["script"] for x in d.get("listen", []))))
print(("ok    " if ok else "FAIL  ") + f"whisper words in order, script spelling kept, first word at {w[0]['start']} s, "
      f"match {d['alignment']['match_ratio']}")
sys.exit(0 if ok else 1)
EOF
  expect 1 "whisper warns when the clip does not say the script" u transcribe "$T" --segment s2 \
    --text "Completely different words that nobody in this clip ever said out loud today"
  # An accepted hearing of a watched term is not a difference.
  python3 -I - "$T/video.json" <<'EOF'
import json, sys
p = sys.argv[1]; d = json.load(open(p)); d["watch_terms"] = {"Acme": ["acne", "acmee"]}; json.dump(d, open(p, "w"), indent=2)
EOF
  expect 0 "accepted hearing of a watched term passes" u transcribe "$T" --segment s2 \
    --text "Okay, so I finally moved my savings to Acme, and it actually pays me interest."
  # An ad-lib and a paraphrase must be caught.
  say -o "$WORK/adlib.aiff" "Okay, so I finally moved my savings, and it really pays me interest, you know."
  ffmpeg -v error -y -f lavfi -i "testsrc2=size=720x1280:rate=24" -f lavfi -t 0.5 -i anullsrc=r=48000:cl=stereo -i "$WORK/adlib.aiff" \
    -filter_complex "[2:a]aresample=48000,aformat=channel_layouts=stereo[sp];[1:a][sp]concat=n=2:v=0:a=1,apad=pad_dur=0.4[a]" \
    -map 0:v -map "[a]" -shortest -c:v libx264 -preset veryfast -pix_fmt yuv420p -c:a aac "$T/clips/s3.mp4"
  expect 1 "whisper flags an ad-lib and a paraphrase" u transcribe "$T" --segment s3 \
    --text "Okay, so I finally moved my savings, and it actually pays me interest."
  echo "$LAST" | grep -q 'extra .*you know' && echo "$LAST" | grep -q 'misheard .*"actually" / heard "really"' \
    && echo "ok    ad-lib and paraphrase both named with their times" \
    || { echo "FAIL  ad-lib or paraphrase not reported"; echo "$LAST" | sed 's/^/      /'; fails=$((fails+1)); }
  expect 0 "render with whisper captions" u render "$T" --profile draft --check
else
  echo "skip  whisper cases (whisper-cli, the model or say is missing)"
fi

# Dialogue pacing.
expect 1 "pacing flags a crowded teleprompter line" u dialogue --seconds 8 \
  --text "Okay so I finally moved all of my savings over to Acme last month and honestly it actually pays me real interest every single month now"
echo "$LAST" | grep -q "won't fit" && echo "$LAST" | grep -q "no pause" && echo "$LAST" | grep -q "no body beat" \
  && echo "ok    pacing names the overfill, the long run and the missing beat" \
  || { echo "FAIL  pacing findings incomplete"; echo "$LAST" | sed 's/^/      /'; fails=$((fails+1)); }
expect 0 "pacing passes a short line with a beat and room" u dialogue --seconds 8 --text "Okay. [sniffs] So... I moved my savings to Acme."

expect 0 "progress status" u progress status "$WORK/batch"
expect 0 "progress times" u progress times "$D"
echo "$LAST" | sed 's/^/      /'

echo
if [ "$fails" = 0 ]; then echo "ALL PASSED"; else echo "$fails FAILED"; fi
exit $fails
