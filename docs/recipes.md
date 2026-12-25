# Majority recipes: proof for the work agents actually do

[← README](../README.md) · [Install](install.md) · **Recipes** · [Claim format](claim-format.md) · [Reference](reference.md) · [A/B results](ab-results.md) · [Benefit results 2026-12-22](benefit-results-2026-12-22.md) · [Benefit held-out results 2026-12-25](benefit-heldout-results-2026-12-25.md) · [Benefit results template](benefit-results-template.md) · [Scaffold](scaffold.md) · [Integrations](integrations.md) · [Completions](completions.md) · [Chain](chain.md) · [FAQ](faq.md) · [Architecture](architecture.md) · [Light mode](light-mode.md)

Most agent work is not websites or video. It is code changes,
documents and reports, research with citations, and everyday file
jobs. These recipes are the shortest claim shape that proves
each one, plus a visual recipe for UI, animation, and chart work
where "not blank" is nowhere near "looks right". Copy the
skeleton, replace every `REPLACE_ME`, set the
numeric bounds to the real artifact, then pre-check
(`showproof lint`, follow its `next:` to `showproof interrogate`)
and `showproof check --min-strength 80 --token-saver` (the
skill's default final gate; a skeleton filled honestly clears it). A recipe PASS proves the checks in it
— never more. Each recipe names what it does not prove and the
fake-done trap it exists to catch.

When a template fits, start from it instead of composing from
scratch: `showproof init claim.json --suggest` lets repo signals
pick (research/citation/source files suggest the document
template); fill the generated claim in place, then pre-check.
Run `showproof doctor` first only when tools are uncertain or
this is a first use in the environment. Pure-fill only: edit the generated
file's blanks and bounds and add checks it lacks — never
overwrite it with a hand-written claim or delete its checks
(only `OPT-IN` checks may go, as their names say). See
[scaffold.md](scaffold.md) for the routing rules.

`python3` in the claim examples below is the Python probed on
the machine running the check: POSIX usually `python3`, Windows
`python` or `py -3` (`python3` there is often a Microsoft Store
stub) — substitute the winner inside claim `command` strings
too, template-generated ones included. Claim paths keep forward
slashes on Windows; string commands there run via `cmd.exe`,
not PowerShell (see [claim-format.md](claim-format.md)).

## 1. Code bugfix / feature

Checks: `file` (distinctive implementation line, no `TODO`),
`command` (test suite with `min_tests_passed` at the suite's real
size and `max_tests_skipped: 0`), `command` (the entry point or
repro a user would run, asserting its output), opt-in `git` with
`test_guard` when claiming committed work.

```json
{
  "task": "REPLACE_ME the bug or feature, in one line",
  "claim": "REPLACE_ME bug fixed; suite passes; entry point runs",
  "max_age_seconds": 3600,
  "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
                 "manifest_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
                 "inputs": ["REPLACE_ME/tests/test_module.py"]},
  "checks": [
    {"type": "file", "path": "REPLACE_ME/src/module.py",
     "min_bytes": 500, "contains": "REPLACE_ME_DISTINCTIVE_LINE",
     "not_contains": "TODO"},
    {"type": "file", "path": "REPLACE_ME/tests/test_module.py",
     "min_bytes": 500,
     "contains": "REPLACE_ME_TEST_NAME_OR_ASSERTION",
     "not_contains": "TODO"},
    {"type": "command", "command": "python3 -m pytest tests/ -q",
     "expect_exit": 0, "min_tests_passed": 42,
     "max_tests_skipped": 0, "stdout_contains": "42 passed",
     "stdout_not_contains": ["FAILED", "Traceback"]},
    {"type": "command",
     "command": "REPLACE_ME_COMMAND_A_USER_WOULD_RUN",
     "expect_exit": 0,
     "stdout_contains": "REPLACE_ME_EXPECTED_OUTPUT"}
  ]
}
```

PASS proves: the code exists, the named tests really ran and
passed, and the entry point produces the claimed output.
It does not prove: the fix is the right design, untested paths
work, or performance/security properties nobody checked.
Fake-done trap: exit 0 with zero tests collected, all tests
skipped, tests weakened or deleted to go green, or a command that
echoes its own expected output. `min_tests_passed` at real size,
`max_tests_skipped: 0`, and `test_guard` on the git check catch
these; an echo earns no strength.

## 2. Document / report

Checks: `document` (extracted text has title + every required
section, `min_length`, `min_pages` for PDF/DOCX, placeholder
`not_contains`), `text` (final section present, so it is not
truncated), and the headline numbers pinned twice — once in the
document, once in the data file they came from — so drift FAILs.

```json
{
  "task": "REPLACE_ME the report, in one line",
  "claim": "REPLACE_ME report written with all sections; numbers agree",
  "max_age_seconds": 3600,
  "checks": [
    {"type": "document", "path": "REPLACE_ME/report.md",
     "title": "REPLACE_ME_TITLE",
     "sections": ["REPLACE_ME_SECTION_1",
                  "REPLACE_ME_FINAL_SECTION"],
     "contains": ["REPLACE_ME_FINDING_SENTENCE"],
     "not_contains": ["TODO", "TBD", "Lorem ipsum"],
     "min_length": 3000, "min_words": 800,
     "no_placeholders": true,
     "consistent_values": [
       {"label": "REPLACE_ME_HEADLINE_LABEL",
        "files": ["REPLACE_ME_SOURCE_DATA_FILE", "README.md"],
        "value": 0}]},
    {"type": "text", "path": "REPLACE_ME/report.md",
     "contains": "REPLACE_ME_HEADLINE_NUMBER_AS_WRITTEN"},
    {"type": "json", "path": "REPLACE_ME/data.json",
     "key": "REPLACE_ME_NUMBER_KEY",
     "equals": "REPLACE_ME_NUMBER_AS_TYPED_VALUE"},
    {"type": "command",
     "command": "REPLACE_ME_RECOUNT_COMMAND_FROM_SOURCE",
     "expect_exit": 0,
     "stdout_contains": "REPLACE_ME_RECOUNT_OUTPUT_LINE",
     "stderr_not_contains": ["Traceback", "mismatch"]}
  ]
}
```

Generate every data table and headline number from the source
data file with a script — never hand-type numbers into a report,
README, footer, or chart. Hand-typed copies drift: one rounding
rule, applied by the generator, everywhere (`224.7` in a table
vs `225` in the data is drift, even when the table is more
precise). Pin the agreement with `consistent_values` on the
`document` check so a later edit to one copy FAILs: `files`
names the source data plus README (a single-file entry —
README only — proves nothing against the source; lint warns),
and `value` is the figure derived from that source (the `0`
above is a blank to replace, never a real pin).

PASS proves: the deliverable exists at real length, every claimed
section is in the visible extracted text, no placeholder filler
survived, and the headline number matches its source data.
It does not prove: the writing is good, the analysis is correct,
or numbers nobody pinned.
Fake-done trap: a file that exists but is a stub, truncated
before the last section, padded with lorem ipsum, or carrying
last draft's numbers. Hidden text (white-on-white, hidden
sheets) does not count toward `contains`.

## 3. Research with citations

Checks: the document recipe, plus one `url` check per load-bearing
citation asserting the page answers and contains the quoted
phrase the report relies on. Pin the quote, not just the link:
a live link to a page that never said it is still a fake citation.

```json
{
  "task": "REPLACE_ME the research question, in one line",
  "claim": "REPLACE_ME research report; every citation is real",
  "max_age_seconds": 3600,
  "checks": [
    {"type": "document", "path": "REPLACE_ME/research.md",
     "title": "REPLACE_ME_TITLE",
     "sections": ["REPLACE_ME_FINDING_SECTION", "Sources"],
     "contains": ["REPLACE_ME_FINDING_SENTENCE"],
     "not_contains": ["TODO", "[citation needed]"],
     "min_length": 3000, "min_words": 800,
     "no_placeholders": true,
     "citations": {"min": 3, "quotes": [
       {"url": "https://REPLACE_ME_SOURCE_URL",
        "quote": "REPLACE_ME_QUOTED_PHRASE_FROM_SOURCE"},
       {"url": "https://REPLACE_ME_SECOND_SOURCE_URL",
        "quote": "REPLACE_ME_SECOND_QUOTED_PHRASE"}]}},
    {"type": "url", "url": "https://REPLACE_ME_SOURCE_URL",
     "expect_status": 200,
     "contains": "REPLACE_ME_QUOTED_PHRASE_FROM_SOURCE"},
    {"type": "url", "url": "https://REPLACE_ME_SECOND_SOURCE_URL",
     "expect_status": 200,
     "contains": "REPLACE_ME_SECOND_QUOTED_PHRASE"},
    {"type": "command",
     "command": "REPLACE_ME_CITATION_CHECK_COMMAND",
     "expect_exit": 0,
     "stdout_contains": "REPLACE_ME_CITATIONS_VERIFIED_LINE",
     "stderr_not_contains": ["Traceback", "dead link"]}
  ]
}
```

PASS proves: the report is complete and placeholder-free, and
each checked source is reachable and really contains the quoted
words. It does not prove: the source is trustworthy, the quote
supports the report's conclusion, or citations you did not check.
Fake-done trap: invented citations, dead links, real links
whose pages never contained the claim, and citations parked
where readers never see them — unused reference definitions,
comments, and hidden elements do not count toward `min`, and
one source spelled several ways (http/https, `www.`, tracking
parameters) is still one source. Cite in the body, quote the
sentence carrying each headline number, and bind the numbers
with `consistent_values`/`table_data`. Checking the quoted
phrase on the live page catches all three; judging whether the
source deserves trust stays with the reader.

## 4. Everyday file / automation job

Convert, rename, extract, merge, download, batch-process: the
proof is outputs, not the script. Checks: `command` (the job,
asserting its reported count), `file`/`archive`/`data` on the
outputs (real size, expected members/rows, nothing secret
inside), an independent recount `command` that does not trust
the job's own summary, and `max_age_seconds` so yesterday's
outputs cannot pass as today's run.

```json
{
  "task": "REPLACE_ME the batch job, in one line",
  "claim": "REPLACE_ME batch job converted every input file",
  "max_age_seconds": 3600,
  "checks": [
    {"type": "command", "command": "REPLACE_ME_JOB_COMMAND",
     "expect_exit": 0,
     "stdout_contains": "REPLACE_ME_EXPECTED_COUNT_LINE"},
    {"type": "archive", "path": "REPLACE_ME/output.zip",
     "contains": ["REPLACE_ME_EXPECTED_MEMBER",
                  "REPLACE_ME_SECOND_EXPECTED_MEMBER"],
     "not_contains": ["*.env", "*.pem"], "min_members": 128},
    {"type": "json", "path": "REPLACE_ME/summary.json",
     "key": "REPLACE_ME_COUNT_KEY", "equals": 128},
    {"type": "file", "path": "REPLACE_ME/summary.json",
     "min_bytes": 2000,
     "contains": ["REPLACE_ME_COUNT_AS_WRITTEN",
                  "REPLACE_ME_SECOND_SUMMARY_LINE"]},
    {"type": "command",
     "command": "python3 -c \"import zipfile; n=len(zipfile.ZipFile('REPLACE_ME/output.zip').namelist()); assert n == 128, n; print(n, 'members recount ok')\"",
     "expect_exit": 0,
     "stdout_contains": "members recount ok",
     "stderr_not_contains": ["Traceback", "mismatch"]}
  ]
}
```

PASS proves: the job ran now, produced fresh outputs of the
claimed count and shape, and an independent recount agrees.
It does not prove: every output's contents are correct beyond
the members/rows/needles pinned, or that inputs were the right
ones. Fake-done trap: the script "ran" but wrote nothing, wrote
to the wrong folder, processed half the batch, or left stale
outputs from a previous run that look like success. Freshness
plus a recount catches all four.

## 5. Visual work: UI, animation, chart

A PASS on `not_blank` proves pixels exist. It does not prove the
thing looks right: labels clip at canvas edges, text overflows
its box, contrast washes out, the subject sits stuck in the
centre, and every numeric check still passes. Visual quality is
judged by looking, so looking is part of the workflow, not an
optional extra.

**Proof is the floor, not the ceiling.** The checks define the
minimum shippable artifact; they must never define the design.
A builder who designs to the checks produces the safe, plain
thing the proxies reward — flat palette, small subject, minimal
motion, sparse labels — and a green receipt for a worse
product. Design first, rich on purpose, then prove the rich
version. Beauty and proof are not a trade: the receipt covers
correctness, the viewing loop covers ambition, and both are
required before "done".

### Ambition brief (before building)

Write one paragraph before any visual build, and design to it:

- **Palette:** dominant, supporting, and accent colours chosen
  for the subject, with enough tonal range that the frame has
  depth — not default grey, not one flat fill.
- **Typography:** display, body, and caption roles with real
  hierarchy (size, weight, spacing), numbers tabular where
  they align.
- **Depth:** layering, shadow, texture, background interest —
  foreground subject separated from its backdrop by value,
  colour, or focus, never floating on a void.
- **Subject scale:** the focal subject large enough to command
  the frame; supporting elements visibly subordinate. A tiny
  subject in a big empty canvas is a design defect even when
  every bound passes.
- **Motion:** easing curves, travel paths, beats and holds
  planned per scene; movement with intent, not constant-speed
  sliding or a stuck centre subject with changing light.

Budget for beauty explicitly. Reserve a polish block after
the first PASS — roughly a third of the total visual time —
and protect it: proof work expands to fill the schedule if
polish is whatever time remains. If time is genuinely tight,
cut scope (fewer scenes, fewer features), not polish and not
proof; a smaller beautiful proven thing beats a larger plain
one and a larger unproven one.

### The screenshot-viewing loop (mandatory)

1. Render the real artifact at the real size: screenshot the
   page/app, export the chart, extract frames from the animation
   (start, middle, end — plus every scene change).
2. **View the image yourself**, full size, not a thumbnail.
   First compare the screenshot against the ambition brief:
   does it look like the rich thing you intended — palette,
   typography, depth, subject scale, motion — or the safe
   thing the checks reward? A render that is merely
   defect-free but plainer than the brief is not finished;
   it is the ceiling failure this recipe exists to prevent.
   Then critique it like a reviewer who did not build it:
   - Clipping: any label, title, or element touching or cut by
     an edge? Keep everything inside a safe margin (about 4% of
     the smaller dimension) unless bleeding off-edge is the
     deliberate design.
   - Overlap: text over text, labels over the subject, captions
     covering faces or the thing being explained.
   - Contrast: text readable against its actual background at
     final size; thin/light type on busy or similar-value
     backgrounds fails the eye even when it passes a meter.
   - Spacing and hierarchy: one clear focal point, consistent
     gaps, aligned edges, nothing accidentally touching. If
     everything shouts, nothing reads.
   - Overflow: long words, big numbers, and translated strings
     still fit their boxes; scrollbars and cut-off rows are
     defects, not details.
3. Fix what you saw, re-render, view again. Repeat until a fresh
   look finds nothing to fix and the ambition brief is met.
   One look is a glance; the loop is the QA.
4. Only then run `showproof check`. The claim pins the
   measurable side (size, not-blank, motion, numbers, baseline
   diff) so a later regression FAILs without you; your eyes
   covered the side no check can measure.
5. **Polish pass after PASS.** PASS is the midpoint. Spend the
   reserved polish block: deepen the palette, sharpen type
   hierarchy, fix spacing rhythm, grow the subject, ease the
   motion, balance hollow panels. Then re-render, re-view
   against the brief, and re-run `showproof check` so the
   receipt covers the polished artifact. Shipping the first
   PASS without the polish pass is shipping the floor.
   Attach the final screenshot/frame as evidence when
   reporting.

**Never simplify the design just to pass a check.** When a
bound fires, decide which of two things happened. A defect
you can see in the render — clipped label, washed contrast,
colliding text — gets fixed in the design. A proxy false
positive — the bound fires on a render you viewed full-size
and judged clean, e.g. a label-collision detector reading a
rich title or dense-but-separated labels as merged — gets
handled as calibration: keep the design, narrow the bound to
the measured clean artifact (or drop that one bound from that
one check, keeping the rest), record the false positive and
the viewed evidence in the report, and fix or report the
check calibration so the next builder does not flatten a good
design to silence it. Deleting colour, motion, labels, or
subject scale to turn a proxy green is the one move that is
never correct: it trades the product for the receipt.

Skipping the loop because the checks pass is the visual
fake-done. If you cannot view images in your environment, say
so in the report — do not claim the visual was verified.

### Quality bars

**UI / page.** Hierarchy first: one primary action or headline,
secondary content visibly quieter. Rich, deliberate palette and
typography from the ambition brief — a page that is only
correct is not finished. Consistent spacing scale, aligned
grid, generous empty space over cramming, and no hollow panel:
a fact panel, card, or sidebar that is mostly empty beside a
crowded neighbour gets balanced — meaningful content
redistributed into it, the panel resized to fit its content,
or the layout rebalanced. Filler to occupy a void is as bad
as the void. Responsive: screenshot at a narrow viewport too
(about 390px wide) and view it — no horizontal overflow, no
overlapping controls, tap targets not touching. Every state a
user can reach (empty, loading, error, long content) renders
without breaking layout.

**Animation / video.** The subject is large enough to command
the frame and travels or transforms; a small figure stuck
centre-frame with only background/light changing is not motion
and not composition. Ease movement (accelerate/decelerate,
overshoot/settle where the style wants it) instead of
constant-speed sliding, layer foreground/background depth, and
hold each beat long enough to read.
Labels and captions stay inside the safe margin and never cover
the subject or faces. Every sampled frame should work as a
still: clear subject, readable text, nothing mid-clip through
an edge. Sound events land on the visible events they belong
to; silence is allowed, forced noise is not.

**Chart.** Title says what the chart shows, axes are labelled
with units, every series is named (legend or direct labels),
and values a reader needs are readable without guessing.
Rich colour is welcome — per-bar palette, gradient fills —
the chart proof auto-detects colour clusters, so beauty
never has to flatten to one plain colour to measure. Keep
colour meaningful (one hue family or a deliberate palette,
greyscale-safe) and leave margins: title above the tallest
bar, axis labels clear of ticks, value labels with headroom
and thousands separators (`139,820`). No chartjunk: no 3D,
no truncated
axis that exaggerates differences (linear bar charts start at
zero). When values span 20x or more, declare the scale in the
claim: linear only with value labels on the tiny bars, or a
log scale disclosed on the chart itself (`scale_label`) with
value labels for exact reading — undisclosed log FAILs. Sort
bars descending unless category/time order is the point, and
keep labels legible at final size (`min_bar_px`,
`min_label_px`). Colour carries meaning consistently,
survives greyscale, and text contrasts with its background.
The numbers in the chart match the data file — pin them, do
not eyeball them.

Where the claim format offers visual bounds beyond size and
not-blank (edge-margin, contrast, overflow, label or
content-fraction style fields), set them from the artifact you
actually viewed; they turn one good look into a regression
gate. Never set a bound you have not seen the artifact meet.

Pin **richness bounds** alongside defect bounds, so the claim
also fails if a later edit flattens the design:
`min_color_diversity` (effective colours — the palette stays
rich), `min_stdev` (tonal range — the frame keeps depth),
`max_blank_region_ratio` and `max_empty_band_ratio` /
side-specific empty-band caps (composition stays filled and
balanced, subject scale preserved), plus `min_contrast_ratio`
and the clipping/collision gates. Set each richness floor
just under the approved render's measured evidence — close
enough that flattening FAILs, loose enough that honest
iteration passes. A claim with only defect bounds proves the
artifact is not broken; richness bounds prove it did not get
plainer.

### Real capture, not a representation

A screenshot must be a capture of the real rendered artifact.
A drawn mock, PIL/Pillow re-creation, or stock image that
*resembles* the UI is not a screenshot, however faithful: it
proves the mock, not the page, and it hides exactly the layout
bugs a screenshot exists to catch. Bind the claim to the page:
prefer a `screenshot` check with `url` capture (plus
`viewports`, `require_text`, and the `no_*` gates), or a
`path` capture diffed against a `baseline` taken from the real
page. A path-only screenshot with no baseline is unbound — lint
warns and visual credit caps, because a different page's image
passes it. If no browser can run in your environment, say so
plainly and ship no screenshot claim at all; a labelled
representation may illustrate a report, but it never satisfies
a screenshot check or a "layout verified" claim.

### Final polish pass (after PASS, before claiming done)

The polish block reserved in the budget, spent after the
first PASS and followed by a re-render, re-view, and re-check.
One last fresh-look pass over the finished artifact, hunting
both the defects that survive every numeric check and the
plainness that survives every defect check:

- **Ambition check.** Screenshot beside the ambition brief:
  palette, typography, depth, subject scale, motion. Anything
  that drifted safe/plain during defect-fixing gets restored
  now, while the receipt still has to be re-earned.
- **Numbers formatted for humans.** One format per number,
  everywhere it is displayed: grouped thousands, units, one
  rounding rule (`139,820 km`, `4,495 million km`). The same
  value written twice in two formats
  (`139820 km (139,820 km)`) reads as a bug, and a raw
  ungrouped value in a headline or footer reads as a data
  dump. Raw values live in the data file; displays are for
  people. Delete the duplicate, format the survivor.
- **No dead space, no hollow panel.** A screenshot or frame
  with a large empty bottom (or side) means the
  viewport/canvas is taller than the content: crop the
  capture to the content or fill the space deliberately;
  `max_blank_region_ratio` and the empty-band caps pin it.
  Inside the layout, a mostly-empty fact panel or card beside
  crowded content is the same defect at smaller scale:
  redistribute meaningful content into it, resize it to its
  content, or rebalance the layout. Never filler.
- **Typography hierarchy.** At most three text sizes doing
  clear jobs (headline, body, caption); weight and size agree
  on what matters; line length readable; numbers tabular where
  they align in columns. If everything is bold, nothing is.
- **Spacing rhythm.** One spacing scale, repeated; aligned
  left edges; gaps between groups larger than gaps inside a
  group. Random near-miss gaps are the amateur tell.
- **Label collisions.** In dense scenes (inner orbits, crowded
  charts, maps) labels will collide at some frame. Design for
  the densest moment: stagger label sides, use leader lines,
  shrink or drop secondary labels when subjects are close, and
  check the worst frame, not the average one. A label covering
  its subject or another label is a defect even inside margins.
- **Chart scale choice.** Linear by default: bar lengths must
  stay comparable. Log scale only when the range spans orders
  of magnitude and small values would vanish — then say
  "logarithmic scale" on the chart itself, label every value,
  and never use log on a bar chart without that disclosure
  (readers compare bar lengths). Either way the `chart` proof
  measures bars against the data file.
- **Richness, not just cleanliness.** A clean-but-plain frame
  is not finished: deliberate palette scheme (analogous/
  complementary/triadic, not random saturated hues), subject
  large enough to read, mass balanced centre/thirds, at least
  background/panel/subject/accent layers, gradient or texture
  where the style allows. Pin `min_palette_hues`,
  `min_palette_harmony`, `min_subject_coverage`,
  `min_composition_balance`, `min_hierarchy_layers`,
  `min_gradient_texture` from the viewed artifact (suggested
  rich 2.5/0.4/0.03/0.6/4/0.02). Bounds are the floor; design
  above them, then polish once more after proof passes.
- **Narration honesty.** Tones, pads, and chimes are not
  narration. If there is no voice, claim sound design, not
  voiceover: use the `sfx` profile, name it tones/music in the
  report, and never let a speech-profile check or a caption
  claim imply words nobody spoke. Real narration gets the
  speech profile and honest captions.

### Claim skeletons

UI/page — serving, right content, screenshot at two viewports:

```json
{
  "task": "REPLACE_ME the page, in one line",
  "claim": "REPLACE_ME page built, serving, layout verified by eye",
  "max_age_seconds": 3600,
  "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
                 "manifest_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
                 "inputs": ["tests/test_ui.py"]},
  "checks": [
    {"type": "file", "path": "REPLACE_ME/index.html",
     "min_bytes": 2000, "contains": "REPLACE_ME_HEADLINE",
     "not_contains": ["TODO", "Lorem ipsum"]},
    {"type": "url", "url": "http://localhost:8000/",
     "expect_status": 200, "contains": "REPLACE_ME_HEADLINE"},
    {"type": "screenshot", "url": "http://localhost:8000/",
     "viewports": [{"name": "desktop", "width": 1440, "height": 900},
                   {"name": "mobile", "width": 390, "height": 844}],
     "require_text": ["REPLACE_ME_HEADLINE"],
     "no_console_errors": true, "no_horizontal_overflow": true,
     "no_clipped_elements": true, "no_overlap": true,
     "not_blank": true, "no_edge_clipping": true,
     "safe_margin_px": 16, "min_contrast_ratio": 4.5,
     "min_color_diversity": 1.8, "min_stdev": 12,
     "max_blank_region_ratio": 0.85,
     "max_empty_band_ratio": 0.2,
     "no_label_collisions": true, "min_width": 390,
     "min_palette_hues": 2.5, "min_palette_harmony": 0.4,
     "min_subject_coverage": 0.03,
     "min_composition_balance": 0.6,
     "min_hierarchy_layers": 4, "min_gradient_texture": 0.02},
    {"type": "command", "command": "python3 -m pytest tests/ -q",
     "expect_exit": 0, "min_tests_passed": 42,
     "max_tests_skipped": 0, "stdout_contains": "42 passed",
     "stdout_not_contains": ["FAILED", "Traceback"]}
  ]
}
```

Animation/video — real motion, right shape, scored, sound bound:

```json
{
  "task": "REPLACE_ME the animation, in one line",
  "claim": "REPLACE_ME animation rendered, subject travels, labels inside margin",
  "max_age_seconds": 3600,
  "checks": [
    {"type": "video", "path": "out/REPLACE_ME.mp4",
     "min_duration": 8, "width": 1080, "height": 1920,
     "min_fps": 24, "not_static": true, "has_audio": true},
    {"type": "video-score", "path": "out/REPLACE_ME.mp4",
     "min_score": 85, "profile": "sfx",
     "min_palette_hues": 2.5, "min_palette_harmony": 0.4,
     "min_subject_coverage": 0.03,
     "min_composition_balance": 0.6,
     "min_hierarchy_layers": 4, "min_gradient_texture": 0.02},
    {"type": "image", "path": "out/REPLACE_ME-frame.png",
     "min_width": 1080, "min_height": 1920, "not_blank": true,
     "no_edge_clipping": true, "safe_margin_px": 24,
     "min_contrast_ratio": 4.5, "min_color_diversity": 1.8,
     "min_stdev": 12, "max_blank_region_ratio": 0.85,
     "max_empty_band_ratio": 0.2,
     "no_label_collisions": true, "no_subtitle_intrusion": true},
    {"type": "audio", "path": "out/REPLACE_ME.mp4",
     "min_duration": 8, "not_silent": true,
     "min_lufs": -24, "max_lufs": -10, "max_true_peak_db": -1,
     "max_events_per_second": 4, "min_silence_ratio": 0.1},
    {"type": "command",
     "command": "ffprobe -v error -show_entries stream=codec_name,width,height -of default=noprint_wrappers=1 out/REPLACE_ME.mp4",
     "expect_exit": 0,
     "stdout_contains": ["codec_name=h264", "width=1080",
                         "height=1920"],
     "stderr_not_contains": ["Invalid data"]}
  ]
}
```

The `image` check pins a frame extracted from the densest
moment: richness floors (`min_color_diversity`, `min_stdev`,
blank/empty-band caps) prove the approved palette, depth, and
subject scale survive; collision/subtitle gates prove the
rich frame stayed legible. Set every floor from the viewed
frame's measured evidence, just under it.

For narrated work drop `profile: "sfx"`, keep the default speech
profile, and pin captions honestly (subtitle track measured, or
`captions_burned: true` only when they are in the picture).

Chart — sized, not blank, numbers pinned to source data:

```json
{
  "task": "REPLACE_ME the chart, in one line",
  "claim": "REPLACE_ME chart exported, labelled, numbers match data",
  "max_age_seconds": 3600,
  "checks": [
    {"type": "image", "path": "out/REPLACE_ME-chart.png",
     "min_width": 1200, "min_height": 675, "not_blank": true,
     "no_edge_clipping": true, "safe_margin_px": 16,
     "min_contrast_ratio": 4.5, "min_color_diversity": 1.5,
     "max_blank_region_ratio": 0.9,
     "max_empty_band_ratio": 0.2, "no_label_collisions": true,
     "chart": {"kind": "bar", "data": "data/REPLACE_ME.csv",
               "label_column": "REPLACE_ME_LABEL_COLUMN",
               "value_column": "REPLACE_ME_VALUE_COLUMN",
               "spec": "src/REPLACE_ME_chart.py",
               "title": "REPLACE_ME_CHART_TITLE",
               "y_label": "REPLACE_ME_AXIS_LABEL_WITH_UNITS"}},
    {"type": "data", "path": "data/REPLACE_ME.csv",
     "min_rows": 24,
     "columns": ["REPLACE_ME_LABEL_COLUMN",
                 "REPLACE_ME_VALUE_COLUMN"],
     "no_nulls_in": ["REPLACE_ME_LABEL_COLUMN",
                     "REPLACE_ME_VALUE_COLUMN"]},
    {"type": "json", "path": "data/REPLACE_ME.json",
     "key": "REPLACE_ME_HEADLINE_KEY",
     "equals": "REPLACE_ME_HEADLINE_VALUE_AS_TYPED"},
    {"type": "command",
     "command": "REPLACE_ME_RECOUNT_COMMAND_FROM_DATA",
     "expect_exit": 0,
     "stdout_contains": "REPLACE_ME_RECOUNT_OUTPUT_LINE",
     "stderr_not_contains": ["Traceback", "mismatch"]}
  ]
}
```

PASS proves: the artifact renders at the claimed size, is not
blank/static/silent, carries the pinned content and numbers,
meets the pinned richness floors, and (with a `baseline`)
still looks like the known-good image.
It does not prove: it is beautiful, the hierarchy works, or
nothing clips — that is what the ambition brief, the viewing
loop, and the post-PASS polish pass are for, and no receipt
substitutes for them. Proof is the floor, not the ceiling.
Fake-done trap: green checks on a clipped, washed-out,
centre-stuck render nobody looked at — or its polished cousin,
a defect-free but plain render flattened to please the
proxies — or a drawn representation standing in for a
screenshot, hand-typed table numbers drifting from their
data, duplicate or raw unformatted number formats, dead empty
space and hollow panels, colliding labels, an undisclosed log
scale, and tones claimed as narration. The ambition brief,
the loop, the polish pass after PASS, generated tables, and a
baseline-bound real capture catch these; `not_blank` alone
never will.
