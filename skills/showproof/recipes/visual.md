# showproof recipe: visual / web / UI

With core SKILL.md (hard rules apply); `python3` = sticky Python (core).

## When NOT to auto-fix

Canonical rule: core SKILL.md "When NOT to auto-fix" (taste, the original, changed brief, irreversible/outward-facing).
Visual delta: palette, hierarchy, and subject scale are taste until a bound you pinned from the viewed render FAILs; then
fix the measurable defect, never flatten the design to pass.

## Visual work: look at it, then prove it

`not_blank` proves pixels exist, never that it looks right. **Proof is the floor, not the ceiling.** Design first, rich on purpose; prove the rich version. Never simplify the design just to pass a check — flattening palette, shrinking subject, deleting motion, dropping labels to silence a proxy greens the receipt, worsens the product. A bound firing on a viewed-clean render is a calibration question: keep the design, narrow the bound to the measured clean artifact, record the false positive, fix/report the calibration. Only a defect you can see gets designed away. Before building, write a one-paragraph ambition brief (palette rich, not default grey; typography hierarchy; depth; subject scale; motion) and design to it. Reserve a polish block after first PASS (roughly a third of the visual time); time tight → cut scope, not polish/proof.

UI/animation/chart: the viewing loop is mandatory (full bars + skeletons: `docs/recipes.md` §5):

1. Render at real size: screenshot the page, export the chart, extract animation frames (start/middle/end, each scene).
2. View full-size, critique vs the ambition brief (rich thing intended, or safe thing checks reward?), then defects:
   clipping (~4% safe margin), overlap, contrast, hierarchy, overflow.
3. Fix, re-render, view again until a fresh look finds nothing and the ambition is met.
4. Then `showproof check`: pin size, not-blank, `not_static`, numbers, a `baseline` of the approved look so regressions
   FAIL without you, and richness bounds as well as defect bounds, from the artifact you viewed — never unmet bounds:
   `min_color_diversity`/`min_stdev` (palette/tonal richness), `max_blank_region_ratio`/`max_empty_band_ratio` (or
   side-specific `max_empty_bottom_ratio` etc.; composition filled, not padded), `max_interior_empty_region_ratio`
   (framed empty panel in a filled frame), `no_edge_clipping`, `safe_margin_px`, `min_contrast_ratio`,
   `no_label_collisions`, `no_subtitle_intrusion` on image/screenshot; url screenshots also `viewports` (desktop
   + narrow), `require_text`, `no_console_errors`, `no_horizontal_overflow`, `no_clipped_elements`,
   `no_overlap`; bar charts `chart` against the data file. Richness bounds are floors just under the approved render,
   so a later flattening regression FAILs too (values: "Claim examples").
5. **Polish pass after PASS.** PASS is the midpoint: view screenshot/frames again vs the ambition brief, spend the
   reserved polish block (palette depth, type, spacing rhythm, subject scale, easing), re-render, re-view, re-run
   `showproof check` so the receipt covers the polished artifact, not the safe draft.
6. Attach the final screenshot/frame. Cannot view images here? Say so; never claim visual verification.

Bars: UI — one primary action, consistent spacing, narrow (~390px) shot too, no horizontal overflow; capture height fits content (full-page ends near footer, fold lands between sections — never a large empty bottom, never through a button; pin `max_empty_bottom_ratio` ~0.15–0.2 from the viewed shot). Animation — subject travels/transforms with easing, not stuck centre-frame while light changes; labels/captions inside margin, never over the subject; every frame works as a still; sound lands on visible events. Chart — title, labelled axes with units, named series, no 3D/truncated-axis chartjunk, colour survives greyscale, numbers pinned to data; 20x+ range declares scale (linear + value labels, or disclosed log), bars sorted unless order is the point, labels legible at final size. Green checks on an unlooked-at render is the visual fake-done.

Final polish pass: numbers formatted for humans (one format per number, grouped thousands, units + rounding; never hand-type printable numbers; `139,820 km`, never bare `139820` or duplicates!), no dead empty space/hollow panel (pin `max_interior_empty_region_ratio`; crop to contents), three text sizes max, labels checked at the densest frame, chart scale linear by default (disclosed log only for orders-of-magnitude range), tones are sound design, never narration. A screenshot is a real capture bound by `url`/`baseline` — a drawn representation never satisfies a screenshot claim; no browser, say so, ship no screenshot claim.

## Claim examples

Before/after task — picture changed, voiceover audible:

```json
{
  "task": "Fix the hero image and re-render the voiceover",
  "claim": "Hero visibly changed in margins; voiceover audible, broadcast loudness",
  "max_age_seconds": 3600,
  "checks": [
    {"type": "diff", "before": "evidence/hero-before.png", "after": "evidence/hero-after.png", "min_mean_diff": 5, "max_mean_diff": 80, "min_changed_fraction": 0.05, "max_changed_fraction": 0.9, "same_dimensions": true},
    {"type": "image", "path": "evidence/hero-after.png", "min_width": 1600, "min_height": 900, "not_blank": true, "no_edge_clipping": true, "safe_margin_px": 24, "max_empty_band_ratio": 0.2},
    {"type": "audio", "path": "out/voiceover.mp3", "min_duration": 55, "not_silent": true, "min_lufs": -20, "max_lufs": -10, "max_true_peak_db": -1},
    {"type": "command", "command": "ffprobe -v error -show_entries stream=codec_name -of default=noprint_wrappers=1 out/voiceover.mp3", "expect_exit": 0, "stdout_contains": ["codec_name=mp3"], "stderr_not_contains": ["Invalid data"]}
  ]
}
```

`diff` direction: `min_mean_diff` alone proves they changed (above); `max_mean_diff` alone proves they match (regression).
Both = changed within a bound — never a vacuous bound like `max_mean_diff: 255`. Add `max_changed_fraction`
(share of pixels allowed to differ visibly; also works on a screenshot `baseline`) when a small region changing completely
must FAIL though it barely moves the mean, `min_changed_fraction` to prove a real change, not a global tint shift. `audio` fails
silent renders: no stream, or AC peak (DC removed) ≤ -60 dB — pure DC (AAC-encoded included) and out-of-band-only energy are
not sound, ultrasonic padding cannot prove `min_lufs`; duration bounds use decoded duration, so truncation cannot pass on its
header. Loudness claimed → LUFS bounds (feeds sit near -14) plus `max_true_peak_db: -1`; add `max_dc_offset`,
`max_clipped_ratio`, `audio_codec`/`channels`/`sample_rate` pins, or `audio_stream` when claimed. SFX restraint/taste
proxies and their measurement limits: `recipes/video.md`. They bound density and shape; they still cannot judge whether a sound belongs.

Web task:

```json
{
  "task": "Build the landing page",
  "claim": "Landing page serves locally, pricing, desktop+mobile",
  "max_age_seconds": 3600,
  "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK", "manifest_sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb", "inputs": ["tests/test_landing.py"]},
  "checks": [
    {"type": "file", "path": "dist/index.html", "min_bytes": 2000, "contains": ["Pricing plans for every team", "Start your free trial"], "not_contains": ["TODO", "Lorem ipsum"]},
    {"type": "url", "url": "http://localhost:8000/", "expect_status": 200, "contains": ["Pricing plans for every team", "Start your free trial"]},
    {"type": "screenshot", "url": "http://localhost:8000/", "path": "evidence/landing.png", "viewports": [{"name": "desktop", "width": 1280, "height": 800}, {"name": "mobile", "width": 390, "height": 844}], "require_text": ["Pricing plans for every team"], "no_console_errors": true, "no_horizontal_overflow": true, "no_clipped_elements": true, "no_overlap": true, "not_blank": true, "min_width": 390, "no_edge_clipping": true, "max_empty_band_ratio": 0.2},
    {"type": "command", "command": "python3 -m pytest tests/ -q", "expect_exit": 0, "min_tests_passed": 42, "max_tests_skipped": 0, "stdout_contains": ["42 passed"], "stdout_not_contains": ["FAILED", "Traceback"]}
  ]
}
```

Claim layout quality/richness, not just not-blank (image/screenshot/video): `no_edge_clipping: true`, `safe_margin_px: 16`, `min_contrast_ratio: 4.5`, `min_color_diversity`/`min_stdev` floors just under the approved render, `max_blank_region_ratio: 0.9`, `max_empty_band_ratio: 0.2`, `no_label_collisions: true`, aesthetic floors (`min_palette_hues: 2.5`, `min_palette_harmony: 0.4`, `min_subject_coverage: 0.03`, `min_composition_balance: 0.6`, `min_hierarchy_layers: 4`, `min_gradient_texture: 0.02`) — fails clipped labels, pale text, mostly-empty canvases, plain/garish palettes, tiny subjects, flat hierarchy, later flattening. Screenshots record `visual_qa` warnings even without bounds — read them: visible defect = fix; viewed-clean = calibration false positive to record, never simplify. Still not taste: view the bundle image vs the ambition brief.

Screenshot it with your browser tooling, save it, let the screenshot check prove size/not-blank — or let showproof
capture via headless Chromium (single check; wrap in `{"task": ..., "claim": ..., "checks": [...]}`):

```json
{"type": "screenshot", "url": "http://localhost:8000/",
 "viewport_width": 1440, "viewport_height": 900,
 "min_width": 1440, "not_blank": true,
 "require_text": ["Pricing plans for every team"],
 "no_console_errors": true, "no_horizontal_overflow": true,
 "no_clipped_elements": true, "no_overlap": true,
 "no_edge_clipping": true, "safe_margin_px": 16,
 "max_empty_band_ratio": 0.2}
```

`path` + `url` captures to that path (must be `.png`-named; destination naming the claim/baseline/browser refused). No `wait_for`, full-page, dark-mode, or device-scale capture — viewport-only, light scheme, screen CSS, scale 1; claiming such a field is an error. `wait_ms` is real but different: a settle delay, not a wait-for-element. No Chromium → FAILS clearly; screenshot yourself, use `path` — but a path-only screenshot with no `baseline` is not bound to the claimed page (another page's shot or a drawn representation passes pixels; lint warns, credit caps, provenance warning recorded), so prefer `url` capture or a baseline. Blank = FAIL; test patterns (noise, SMPTE bars, checkerboards) FAIL `not_blank`. Styled error page is not proof: `expect_status` probes before capture (default final 2xx); `baseline` + `max_mean_diff`/`max_changed_fraction` proves known-good (login redirects, wrong page, small modal the mean cannot see). Captures/baselines cap at 64MiB — shrink the viewport for a larger page. No OCR: there is no `contains_text`; prove wording with the `url` check, view the evidence yourself.

UI screenshots (desktop+mobile, web example above): deterministic DOM probe via CDP (console errors, visible text, overflow, clipped text, overlapping controls; no OCR, no LLM). `viewports` entries are exactly `{"name", "width", "height"}`; `require_text` is rendered visible text (DOM), not OCR; add `"baseline": "evidence/landing-baseline.png", "max_changed_fraction": 0.02` to pin the approved look. Pixels alone do not prove a UI: clipped label, console error, mobile overflow all screenshot "not blank" — always pair viewports + require_text + the no_* gates, view bundle images yourself for taste.
