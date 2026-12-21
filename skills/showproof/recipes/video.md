# showproof recipe: video

With core SKILL.md (hard rules apply).

## When NOT to auto-fix

Canonical rule: core SKILL.md "When NOT to auto-fix" (taste, the original — fixes write `<name>.fixed.mp4`, never overwrite
it — changed brief, irreversible/outward-facing). Video delta: pacing, grade, music, and SFX belonging are taste;
loudness, duration, and blank/frozen frames are measurable.

## Sound: restraint rule

A finale cue over an orbiting camera, nothing ending, reads forced. Rules for any SFX an agent adds or fixes:

- Every sound must be tied to a visible event: a hop lands, a coin
  spins past, confetti bursts. If you cannot point at the frame that caused the sound, cut the sound.
- No finale, charge-up, riser, or climax cue unless something actually
  climaxes or ends on screen. Camera movement alone is not an event; no whoosh for an orbit.
- Silence is allowed. Sparse, soft, event-tied sounds with quiet between them beat a constant bed. Do not force loudness to -14 LUFS
  if that makes every small sound loud; a sparse SFX track sitting a little under target is correct, not a defect.
- showproof can verify audio exists, is not silent, and sits in a loudness range. It cannot judge whether a sound belongs. That call
  stays with the maker and the user — never claim the receipt proves the sound design is good.

## Claim examples

Video task — rendered short is real, right size, not black:

```json
{
  "task": "Render the 60s vertical explainer",
  "claim": "Final 60s explainer is 1080x1920, captions burned in, audible narration, scores at least 85",
  "max_age_seconds": 3600,
  "checks": [
    {"type": "video", "path": "out/explainer.mp4", "min_duration": 55, "width": 1080, "height": 1920, "aspect_ratio": "9:16", "min_fps": 24, "not_static": true, "has_audio": true, "video_codec": "h264", "audio_codec": "aac"},
    {"type": "audio", "path": "out/explainer.mp4", "min_duration": 55, "not_silent": true, "min_lufs": -20, "max_lufs": -10, "max_true_peak_db": -1},
    {"type": "video-score", "path": "out/explainer.mp4", "min_score": 85, "captions_burned": true},
    {"type": "image", "path": "evidence/explainer-frame.png", "min_width": 1080, "min_height": 1920, "not_blank": true, "no_edge_clipping": true, "safe_margin_px": 24, "max_empty_band_ratio": 0.2},
    {"type": "command", "command": "ffprobe -v error -show_entries stream=codec_name,width,height -of default=noprint_wrappers=1 out/explainer.mp4", "expect_exit": 0, "stdout_contains": ["codec_name=h264", "width=1080", "height=1920"], "stderr_not_contains": ["Invalid data"]}
  ]
}
```

The video check extracts a frame into the evidence bundle. Look at that frame before reporting: right scene, captions visible,
nothing covered. Pin the platform spec when claimed: `aspect_ratio` (`"9:16"`), `min_fps`/`max_fps`,
`video_codec`/`audio_codec` allowlists, `has_audio` — duration and resolution alone miss low-fps slideshow exports and wrong
codecs. Size: `width`/`height` are exact displayed size (SAR + rotation, not coded pixels — a rotated phone clip claims the size
viewers see); `min_width`/`min_height`/`max_width`/`max_height` are floors/ceilings. Exact for a platform spec, floors for a
delivery minimum — not both for one axis. Keep `"not_static": true` so one frozen frame looped (grain, noise overlay over a
duplicated still, pulsing brightness, ticking corner timestamp, animating letterbox bars) FAILs: it compares edge
structure in the picture area; light/overlays are not motion.
Slow zoom/pan or slideshow counts; drop it only for a legitimately static card, and say so.

`video-score` adds a quality gate via slopgone (dead air, captions, loudness, hook, frozen frames, stream coverage): score ≥ `min_score` (85 = post-ready), score + per-check detail in the evidence. `captions_burned: true` only when captions are already in the picture (credited as declared, not measured; receipt records the captions source); without it the default subtitle track is measured, and no captions at all fails, caps at 84 — never declare burned captions to cover a missing or stub subtitle track. Fakes cap below post-ready (fix the work, never argue the cap): missing audio track (speech, outright), HDR (post-ready is SDR bt709), materially black picture, container/extension lie, letterboxed/pillarboxed picture in a vertical canvas, corrupt frames hidden by error concealment, still+flicker/noise patch, stream-coverage gaps (short/late streams, truncated decode, edit-list presentation past container span, head/tail picture absence beyond 0.75s/3%), frozen padding >1s/15%, declared speech not varying like speech (caps 64), test-pattern picture, antiphase stereo (caps 64), dead stereo channel, invisible ASS cues (no caption credit). Inaudible audio (ultrasonic/infrasonic/DC-only metering loud) fails speech/loudness, caps 64; out-of-band padding cannot fake loudness. Frame rate is judged on measured picture-change rate: duplicated frames/VFR bursts fail/warn like honest rates, `min_fps` fails extreme duplication. Interlaced-in-progressive, SAR past 2.5x, wrong colour-range tag warn. Exhaustive legs/caps: `docs/claim-format.md`.

`sound-sync` warns only (never caps/fails) when sound events match picture events shifted by a clear lag; quiet/continuous
work skips it. Fourteen visual-quality/beauty legs also warn
only (never cap/fail): `edge-clipping`, `contrast`, `subject-travel` (stuck centre-frame/too small),
`motion-smoothness` (jump-and-hold judder), `scene-variety` (12s+ one palette, structure barely changes),
`label-collision`, `subtitle-safe-zone` (label touching the subtitle band), `aesthetic-richness`, `palette-richness`,
`subject-scale`, `composition-thirds` (centre-locked), `easing` (teleport acceleration), `depth-layers` (flat
backdrop, no parallax), `title-reveal` (no title detail in first 4s). Proof is the floor, not the ceiling: fix beauty
warnings by making the frame richer, not shrinking the claim. Read warnings, look at the frame: a PASS with an edge-clipping
warning is not polished. Pin delivery floors on the paired `video` check (`min_width`/`min_height`/`min_fps`, e.g.
720x1280 at 24fps): the score does not gate resolution/fps.

`profile` is exactly `"speech"` (default) or `"sfx"`. Under `"sfx"`: continuous bed with <5% silence caps below post-ready (restrained SFX breathes), at 64 if its envelope is also flat. Keep `min_score` at 65+ (85 post-ready): below 65 capped fakes pass, strength deducts, lint warns. Late-starting stream counts as silence/black until it starts. Multi-track: legs judge the disposition-default track (evidence records which); `audio_stream` on `video-score`/`audio` judges a specific track — `fix` loudnorms/cuts that track, preserves the default flag. SFX-only work (silence by design): `"profile": "sfx"` (speech fails intentional silence as dead air) + an `audio` check bounding silence/event density (lint warns without). Do not combine `sfx` with `captions_burned: true`; that is a claim error. Engine is vendored (no separate slopgone install; real one preferred for speech when present, `sfx` always vendored); scoring errors FAIL loudly — never claim post-ready without the score.

Audio/SFX bounds (also voiceover claims): `audio` fails silent renders (see `recipes/visual.md`); taste proxies bound the measurable side of "forced": `max_events_per_second`, `min_silence_ratio`/`max_silence_ratio`, `max_end_spike_db`, `max_tail_slope_db_per_second`, `min_motion_correlation` (sound tracks visible motion). Measurement: taste windows decode at 32kHz (bells/crickets/glass above 8kHz count as sound/onsets); onset bands cover first eight channels; finale/charge-up behind an audible outro (staircase-decay included) still spikes/slopes; slow-attack swell cut abruptly counts via offset; clipping is level-independent (decoy peak/dither cannot hide it); ancillary payload caps at 64MiB; 64 channels measured (past that, unmeasurable); true peak oversampled ≥4x. They bound density/shape, never whether a sound belongs.
