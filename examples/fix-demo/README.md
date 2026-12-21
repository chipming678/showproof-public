# Fix demo: showproof improves the video, then proves it

A deliberately bad short and the full loop: **check FAIL → fix → check PASS**.
Captured output from a real run is in `before.txt`, `fix-output.txt`, `after.txt`.

## The bad short (`bad-short.mp4`, made by `make-bad-short.sh`)

- 14s vertical, but 3s of dead air before anything happens
- 4s silent gap in the middle
- Audio at **-37 LUFS** (platforms want about -14)
- Captions only in a sidecar `bad-short.srt`, nothing burned in

## Before: FAIL

```
[PASS] video: bad-short.mp4
[FAIL] audio: integrated loudness -37.14 LUFS < min_lufs -16 (too quiet)
[FAIL] video-score: slopgone score 50/100 (needs work, speech profile) < min_score 75;
       failing checks: hook-delay, dead-air, longest-gap, loudness, captions
Verdict: FAIL (1/3 checks passed)
```

## Fix

```
$ showproof fix claim.json
Before: FAIL (1/3 checks passed)
  [FIXED] bad-short.mp4 -> bad-short.fixed.mp4, 14.0s -> 6.47s,
          slopgone score 50 -> 100
       captions from sidecar bad-short.srt burned into the safe zone
       claim pins width=720, height=1280; source already 720x1280, framing preserved, audio/dead-air fixes only
Verify the fixed work with: showproof check claim.fixed.json (the original claim still points at the original file, so it still FAILs -- that is the before receipt staying honest)
After: PASS (3/3 checks passed)
```

Dead air cut, loudness normalized, captions burned into the safe zone
(see `after-frame.png`). Original file untouched; fixed claim written to
`claim.fixed.json`.

## After: PASS

```
[PASS] video / audio / video-score
Verdict: PASS (3/3 checks passed)
```

## Run it yourself

Needs ffmpeg and showproof (the fix/score engine is vendored in;
a real slopgone install is optional):

```bash
./run-demo.sh
```

Generation is seeded, so the numbers above reproduce exactly.
The claim freshness gate is 7 days; `run-demo.sh` regenerates
the short first, so it never goes stale. It also clears the
previous fix outputs (`bad-short.fixed.mp4`, any numbered
`bad-short.fixed-N.mp4`, `claim.fixed.json`) before fixing:
`showproof fix` never overwrites an existing `.fixed` file — it
picks the first free numbered name — so without the cleanup a
fresh clone (which ships a tracked `bad-short.fixed.mp4` to view)
would write `bad-short.fixed-2.mp4`, then `-3`, and so on, instead
of the `bad-short.fixed.mp4` named above. Running
`showproof fix claim.json` by hand repeatedly still numbers its
outputs that way; that is the never-overwrite rule working, and
the numbered files are gitignored.

Honest limit: fix repairs measurable problems (dead air, loudness,
captions, framing). It cannot judge taste, like whether a sound effect
fits the moment. That still needs a human.

Honest label: this claim is a fix-loop demo, not a model claim.
It is task-only (no `claim` field) at proof strength 60/100
(moderate, under the `--min-strength 80` final gate), and
`showproof lint` warns on it (task-only, no audio `min_duration`,
missing video-template checks). The three checks are exactly the
measurable failures `fix` repairs; a real delivery claim should
start from `showproof init claim.json --template video` instead.
