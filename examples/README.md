# Example claims

Done isn't done until there's a receipt. These are four real claims,
paths relative to this folder, each proving a different kind of work:

- `01-code-task.claim.json` — proof strength **91/100**. File content
  (exact implementation lines), unit-test command asserting its own
  output, a second command executing `add(20, 22)` on new inputs, and
  the test's exact assertion, against `code-task/`. Self-contained.
- `02-video-task.claim.json` — proof strength **98/100**. Video
  (exact 1080x1920, 4–6s, audio, non-blank frame), the render pinned
  by sha256, an audio check (audible, −20…−10 LUFS), the extracted
  frame as a full-size image check, and an independent ffprobe command,
  against the tracked fixture in `video-task/` (`final.mp4` +
  `frame.png`, ~340KB total). Self-contained: it passes in a fresh
  clone with only ffmpeg/ffprobe installed.
- `03-web-task.claim.json` — proof strength **90/100**. Page source
  pinned by sha256 (so the screenshot provably matches this version),
  heading/title text, both status values, a real 1280x800 screenshot
  of the rendered page (`web-task/landing.png`, captured headlessly
  from this exact `index.html`), and a command that serves the folder
  over HTTP on an OS-assigned free port and asserts the hero and CTA
  in the response. Self-contained; no fixed port, no `curl`.
- `04-composed-task.claim.json` — proof strength **91/100** composed
  (the shared suite alone is also 91/100). Claim composition: includes
  the shared suite in `shared/base.claim.json` — artifact pinned by
  sha256, manifest values, metrics table shape, and a verifier command
  that recomputes the totals from the fixture files, all resolved
  relative to the suite — and adds its own README and include
  declaration checks. Self-contained.

All four carry a top-level freshness limit (`max_age_seconds:
604800`, seven days): evidence older than that FAILs as stale instead
of passing as new proof. The window is wide because these are repo
fixtures — a fresh checkout starts the clock — so tighten it to hours
for real agent work, and expect these examples to fail freshness in a
checkout left untouched for over a week. That failure is the feature.

## Run them

From the repo root, after `python3 -m pip install .` (in your venv):

```bash
showproof check examples/01-code-task.claim.json
showproof check examples/02-video-task.claim.json --bundle examples/bundle-demo
showproof check examples/03-web-task.claim.json
showproof check examples/04-composed-task.claim.json
showproof verify-dir examples
```

`verify-dir` runs every top-level `*claim*` file in the directory
given — here, exactly the four claims above — and all must PASS for
exit 0. It is not recursive: claims nested in subfolders (`demo/`,
`fix-demo/`, `shared/`, `screenshot-smoke/`, `self-proof/`, and the
local-only test-video scraps in `junks/`) are not run by
`verify-dir examples`, in a fresh clone or otherwise. Run those
individually with `showproof check <path>`; the junks in particular
are not shipped (gitignored except their index README, pruned from
the sdist) and carry a 1-day freshness limit, so they are expected
to FAIL as stale if re-checked later — see `junks/README.md`.

Verified 2026-12-19 against the real engine (demo fake 0/5 FAIL / real 5/5 PASS, fix-demo FAIL -> fix -> PASS with the documented numbers, screenshot-smoke pass PASS / blank FAIL): code 4/4 (proof
strength 91/100), video 5/5 (98/100), web 6/6 (90/100), composed
9/9 (91/100; shared suite alone 6/6, 91/100), exit 0 each,
`verify-dir` exit 0. `showproof lint` is clean only on the video
claim (and on both demo claims, 98/100); it warns once on the code
claim (`min_tests_passed: 1` is the suite's real size, and lint
cannot know that), four times on the web claim (`equals: true` is
a stub value on its own, pinned here beside `status: "ok"`; the
path-only screenshot is unbound — the source hash and serve
command beside it are the binding; and it carries no
edge-clipping or empty-band bound), and once on the composed
claim and `shared/base.claim.json` (the metrics table's
`min_rows` is under 10, so a header plus one fabricated row would
satisfy its shape assertions) — those warnings are the honest
price of tiny fixtures, noted rather than silenced. The nested
demos carry their own lint labels in their READMEs: fix-demo
(60/100, task-only), screenshot-smoke (weak by design), and
self-proof (90/100, fresh receipt 2026-12-21, 8490 passed).

## Evidence artifacts

- `bundle-demo/` — generated, not shipped: running the video claim
  with `--bundle examples/bundle-demo` above creates the HTML
  evidence bundle:
  `index.html` receipt page, `receipt.json`, `receipt.md`, the render
  copy under `evidence/`, and per-check extracted frames under
  `check-<index>/`. Open the HTML to see what a receipt looks like.
- `visual-smoke/` — visual-check fixtures and captured outputs:
  blank image, contact sheet, frame extraction, image diff,
  PASS/FAIL stamps, and `evidence.json` (a capture-time snapshot,
  not a live receipt — see its README). These exercise the visual
  layer; they are not claims and `verify-dir` ignores them.
- `screenshot-smoke/` — two deliberately weak single-check claims
  (real screenshot PASS, blank FAIL); smoke fixtures, not model
  claims — see its README.
- `agent-hooks/` — stop-hook pack that blocks an agent finishing
  without a fresh PASS receipt, and rejects a typed PASS/DONE
  no matching receipt backs; see its README.

## Verify -> fix loop (video)

A failing video claim is not the end: `showproof fix <claim>` repairs
what slopgone can measure — dead air, loudness to −14 LUFS, captions
in the safe zone, 1080x1920 reframe — writes `<name>.fixed.mp4` plus
a rewritten claim, and rechecks. Write video claims fix-friendly:
loudness as a range (−16…−12), duration as a range (dead-air cuts
shorten the file), captions either as a file or `captions_burned`,
and no sha256 pin on a file you expect fix to rewrite (example 02
pins its render because it proves a finished artifact, not a fix
target). Taste — SFX choice, timing feel — stays human judgment.

## Write your own

Copy a claim, change `task`/`claim`, and swap in checks that would
FAIL if your work were broken, missing, or fake. Full field reference:
[../docs/claim-format.md](../docs/claim-format.md). Remember a claim
file is code — `command` checks run in your shell — so only verify
claims you wrote or have read.
