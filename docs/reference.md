# Reference: edge details

[← README](../README.md) · [Install](install.md) · [Recipes](recipes.md) · [Claim format](claim-format.md) · **Reference** · [A/B results](ab-results.md) · [Benefit results 2026-12-22](benefit-results-2026-12-22.md) · [Benefit held-out results 2026-12-25](benefit-heldout-results-2026-12-25.md) · [Benefit results template](benefit-results-template.md) · [Scaffold](scaffold.md) · [Integrations](integrations.md) · [Completions](completions.md) · [Chain](chain.md) · [FAQ](faq.md) · [Architecture](architecture.md) · [Light mode](light-mode.md)

The README keeps the simple idea and the common path. This page
holds the edge details that used to live there: doctor preflight,
screenshot/archive corners, lint/interrogate depth, proof-strength
anti-padding rules, the strength gate, safe mode, fix-loop caps,
parallel/watch internals, and badge/history auditing. Nothing here
is required reading to use showproof; it is here so the exact
behaviour is written down somewhere linkable.


## Doctor and claim preflight

Check your machine is ready (core = Python; the rest unlock check
types — ffmpeg/ffprobe for video/audio, Chromium for screenshot-url,
git for git checks, pdftotext/pdfinfo (Poppler) for PDF document
checks; the video-score/fix engine is vendored in, a real
slopgone install is optional and preferred when present).
Doctor probes capability, not just banners: ffmpeg must list the
filters the checks use (loudnorm, afftfilt, …) and ffprobe the
common demuxers, so an old/minimal build is reported broken, not
ready; rows that only got a version probe say so. The ffmpeg row
also names fix-only gaps (no libx264/aac/libopus/libvorbis/
libmp3lame/flac encoder, no ass filter for caption burn — an
LGPL build passes every check and then fails `showproof fix`)
as fix limits in its detail. Probes run
without credential-named environment variables, and a banner
echoing such a value is scrubbed from the report (before any
truncation, so no secret prefix survives the cut). Doctor writes
nothing, so it does not prove the temp directory or disk is
writable; only Chromium has an env override
(`SHOWPROOF_CHROMIUM`/`CHROME_PATH`), the other tools come from
`PATH`:

```bash
showproof doctor            # ok/missing/broken + install hints, exit 0 if core ok
showproof doctor --strict   # exit 1 if any optional tool is missing/broken too
showproof doctor --json     # machine-readable
showproof doctor --claim claim.json
                            # preflight one claim: only the tools its checks
                            # need (required vs degraded); exit 1 if a needed
                            # tool blocks, 2 if the claim does not load
```

`doctor --claim PATH` loads the claim (includes merged) and reports
only the tools its checks actually need: *required* when a check
cannot PASS without the tool (ffmpeg for the image/screenshot/diff
blank/decode gate, ffprobe for dimensions of image formats without
a parsed header (AVIF/HEIF/TGA/PPM/JXL/...), ffmpeg/ffprobe
for video/audio/video-score — whose slopgone row is the vendored
engine, no separate install needed — Chromium for a screenshot
`url` with no claim-supplied `chromium_path`, git for a git check),
*degraded* when a fallback proves
less (a PDF without pdftotext falls back to the minimal parser,
which also counts pages when pdfinfo is missing — but a
present-but-broken pdftotext still blocks, because its rejection of
a PDF is final). Irrelevant missing tools neither print nor fail, so
a file-only claim reads ready on a box without Chromium, and a video
claim reads not-ready before its FAIL looks like the work is not
done. Degraded-missing still exits 0, named; `--strict` with
`--claim` fails on degraded needs too, still ignoring irrelevant
tools. Preflight runs no check, executes no claim command, fetches
no URL, probes no claim-supplied `chromium_path`, and writes no
history — command checks and a claim-supplied browser are named
*not probed*, never verified. `--json` adds a `claim` object
(required/degraded/blocking/ready/notes) and a `needed` tag per
tool; plain `doctor` output is unchanged.

## `include` details

Include paths resolve relative to the including file, and each
included check's relative paths resolve relative to the file that
declared it — a suite in `shared/` keeps working wherever it is
included from. Included checks are labelled with their suite in the
verdict (`[base.claim] artifact exists`). Includes nest; cycles are an
error naming the chain; including the same file twice merges it once.
A claim may consist of includes alone. See
`examples/04-composed-task.claim.json`.

## Locked provided inputs

A `sha256` pin in the claim proves an input matches a hash — but
the worker writes the claim after the work, so an overwritten
seed can be pinned as-is. `lock-inputs` takes the hash *before*
the work and stores it outside the worker's usual write area:

```bash
# before the work, from the project root
showproof lock-inputs data/orders.csv data/payments.json
# prints the manifest path + sha256 and the claim snippet:
#   {"input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
#                   "manifest_sha256": "<64 hex>",
#                   "inputs": ["data/orders.csv", "data/payments.json"]}}
export SHOWPROOF_INPUT_LOCK=<printed manifest path>
export SHOWPROOF_INPUT_LOCK_SHA256=<printed manifest sha256>
showproof check claim.json --min-strength 80
showproof lock-inputs --verify   # re-check inputs, no claim needed
```

The manifest defaults to `$SHOWPROOF_INPUT_LOCK` or the per-user
state directory (`$XDG_STATE_HOME/showproof/input-locks/`, keyed
by project path) — outside the project by construction. It is
written read-only and refuses to be overwritten: re-locking
after an edit is how tampering gets laundered, so it needs an
explicit `--force` (which changes the manifest digest, so an old
claim pin then FAILs). Flags: `--manifest PATH` chooses the
manifest location (another user's directory or a read-only mount
is the strong form; inside the project warns), `--base DIR` sets
the project root inputs resolve against, `--verify` re-checks
the manifest's inputs without a claim (exit 1 on any change),
`--strict-identity` also pins each input's dev+inode so an
identical-bytes replacement FAILs (same machine only — a fresh
checkout will not match), `--read-only`/`--unlock` are the
runner form below, `--json` prints the manifest
path/digest, claim snippet, and env pair machine-readably.

The claim's top-level `input_lock` names the manifest by
`manifest_env` (only `SHOWPROOF_INPUT_LOCK` or a
`SHOWPROOF_INPUT_LOCK_<SUFFIX>` variable may be named -- a claim
may not point the verifier at arbitrary environment variables,
and the named variable is never echoed into receipts) or by
`manifest` path, pins `manifest_sha256` (required — editing the
manifest to match tampered inputs breaks it), and lists the
locked `inputs` (paths only; hashes live in the manifest, and
the list must match the manifest exactly, so it cannot shrink
after locking). A file check's `sha256` pin on a locked input
must agree with the locked hash. Root claim only: an included
suite's `input_lock` is a claim error, never silently dropped.

`check` (and verify-dir/watch/fix/badge/MCP, everything that
runs checks) verifies the lock *before* any check runs — a
tampered seed FAILs without executing command checks against it
— and again after, so a check that mutates its own input
mid-run FAILs the run. Edited, replaced, deleted, missing,
symlink-swapped (file or any directory component inside the
project), or non-regular locked inputs all FAIL; so do a
missing/unreadable/edited manifest and a named-but-unset
`manifest_env` variable. A lock that cannot be read is a FAIL,
never a skip. One `input-lock` result is appended to the
receipt; no lock configured appends nothing.

Reviewer/CI form: setting `SHOWPROOF_INPUT_LOCK` in the
environment enforces that manifest even when the claim has no
`input_lock` at all, and outranks the claim's manifest
reference; `SHOWPROOF_INPUT_LOCK_SHA256` pins the digest from
outside (disagreeing with the claim's pin FAILs rather than
picking the friendlier one). The claim cannot vote the lock
away. Set **both** variables in the checker process itself:
removing them before `check` removes an environment-only lock
entirely (nothing in the claim mentions it), while with the
claim snippet present a missing manifest variable FAILs
instead. Hold the digest where the worker cannot rewrite it
(a CI variable the job cannot change, a reviewer note) and
compare it against the receipt before trusting a PASS -- a
digest stored only beside the claim, editable by the same
worker, proves nothing beyond consistency. The lock is also
re-verified after report writers run and at the end of
verify-dir, so a writer or a later claim mutating a locked
input flips the verdict instead of riding under a PASS.

Runner-enforced form (`--read-only`, for an eval/CI runner that
locks inputs and visible tests *before* the agent starts):

```bash
showproof lock-inputs --read-only data/orders.csv tests/test_x.py
showproof lock-inputs --verify   # FAILs on any tamper below
showproof lock-inputs --unlock   # verify, then restore modes
```

The runner also chmods each locked file and every containing
directory below the project root read-only (the root itself is
never locked -- deliverables must stay writable), implies
`--strict-identity` with the identity taken after the chmod,
and records original modes plus each locked directory's entry
list in the manifest. Verification (so `check`/`prove` too)
then FAILs on a file or directory made writable again and on
entries added to or removed from a locked directory -- a
planted `tests/conftest.py` is test tampering, not a new test;
write new tests outside the locked tree. A failed lock restores
the original modes, and `--unlock` restores them even after a
tamper (exit 1, failures printed) so the tree can be cleaned
up; the manifest stays as evidence. The eval harnesses use
this via `evals/runner_lock.py`: manifest outside the workspace
with the digest held by the runner, file blocks into the
locked tree refused, lock re-verified after every turn, and a
lock failure forces the run incorrect whatever the scorer
says. Read-only mode stops naive writes; a same-user worker
can still chmod back, but chmod-edit-restore-chmod-back moves
ctime, so the identity pin FAILs it -- detection, not a
sandbox, unless the manifest/digest is held outside the
worker's write reach or the worker is another user.

Trust boundary, honestly: this is a receipt, not a sandbox. A
worker running as the same user with write access to both the
manifest directory and the claim can re-lock (`--force`),
re-pin, and pass — read-only mode and the outside-project
default make that visible (changed digest, claim diff), not
impossible. A mutate-and-restore that returns the exact bytes
before the after-checks verification is likewise invisible to
a content hash (`--strict-identity` catches a replacement
file, not an in-place restore); if transient mutation matters,
the inputs need filesystem-level protection, not a receipt.
The lock is a real boundary only when the manifest
or its digest is held where the worker cannot write. What it
always catches: accidental overwrites, tools quietly rewriting
their input, mid-run mutation, and any input edit when the
manifest was not also rewritten. Locking refuses symlinks,
directories, missing files, and duplicate inputs; lock the real
target path if a symlink is intended.

## Screenshot checks

Prove a page actually rendered, not just that HTML exists:

```json
{"type": "screenshot", "path": "evidence/landing.png",
 "baseline": "evidence/landing-baseline.png",
 "max_changed_fraction": 0.02,
 "min_width": 800, "min_height": 600, "not_blank": true,
 "no_edge_clipping": true, "safe_margin_px": 16,
 "max_empty_band_ratio": 0.2}
```

Or let showproof take it, when headless Chromium/Chrome is available
(PATH, `$SHOWPROOF_CHROMIUM`, common install paths, Playwright cache):

```json
{"type": "screenshot", "url": "http://localhost:3000/",
 "viewport_width": 1440, "viewport_height": 900,
 "min_width": 1440, "not_blank": true,
 "require_text": ["Pricing plans for every team"],
 "no_console_errors": true, "no_horizontal_overflow": true,
 "no_clipped_elements": true, "no_overlap": true,
 "no_edge_clipping": true, "safe_margin_px": 16,
 "max_empty_band_ratio": 0.2}
```

`path` + `url` together captures to that path, which must be
`.png`-named (Chromium writes PNG; capturing over the claim, a
baseline, or any non-`.png` name is refused before anything is
overwritten); `url` alone captures into the evidence bundle. The image is copied into the bundle either way. A
blank or flat screenshot FAILS (`not_blank` defaults to true). If no
browser is found, a `url` screenshot FAILS with an error naming what was
searched — take the screenshot yourself and use `path` instead; file
screenshots never need a browser. The URL's HTTP status is probed
before capture: a non-2xx final status FAILS (a styled 404 or login
redirect is not proof of the claimed page) unless `expect_status`
claims that status itself; `baseline` + `max_mean_diff` (and
`max_changed_fraction`, the share of pixels allowed to differ
visibly — catches a small modal a mean diff cannot see) additionally
proves the shot still looks like a known-good image. There is no OCR: `contains_text` is
rejected. Prove exact wording with a `url`/`text` check, and view the
screenshot in the bundle yourself.

## Archive and response-header checks

A shipped package and a deployed page's headers are claims too:

```json
{"type": "archive", "path": "dist/release.zip",
 "contains": ["dist/*.whl", "README.md"],
 "not_contains": ["*.env", "*.pem"], "min_members": 2}
```

```json
{"type": "url", "url": "http://localhost:8000/", "expect_status": 200,
 "contains": "Pricing plans for every team",
 "expect_headers": {"X-Frame-Options": "DENY",
                    "Content-Type": "text/html; charset=utf-8"},
 "not_expect_headers": ["X-Powered-By"]}
```

Archive `contains`/`not_contains` are member-path globs (`contains`
proves a file member; a bare directory name matches files under it,
`dist/` claims the directory); nothing is extracted,
unsafe/duplicate/nested members and prepended/trailing/orphan zip
structure or appended tar data FAIL, and the member list is the
receipt. `expect_headers` values are exact strings on the final
response after redirects (names case-insensitive, values
case-sensitive — quote numbers: `"Content-Length": "1234"`).
Full fields: [claim-format.md](claim-format.md).

## Explain, lint, interrogate

`explain` reads a claim and tells you, check by check, what will be
verified and how each check could fail. It runs nothing, so it is safe
to use on a claim someone else sent you.

`lint` looks for proof that is too weak. It flags checks that would
still pass if the work were fake. Examples: a visual task with no
visual evidence, a command that only echoes text (`echo done` proves
nothing), a `contains` needle that is too short to mean anything, no
freshness limit (`max_age_seconds`), a file check that only proves the
file exists, leftover `REPLACE_ME` placeholders, dangerous commands
(`rm -rf`, `curl | sh`), and a `chromium_path` supplied by the claim
itself.

Both commands take `--json`. Both hide secrets in their output:
labelled credentials (URL `?api_key=...`, `Bearer ...`, `API_KEY=...`),
known-token-shaped secrets and PII shapes (SSN/card/email/IBAN). That
includes adjacent/glued, encoded, and partial forms, with
split or respelled spellings included, so
the output is safe to paste into an issue. Receipts and reports also
cut every recorded string (check name, detail, evidence
path/command/url/needle, task) at 4096 chars, with a
`[truncated, N chars total, sha256:…]` marker. The claim itself is
still judged in full, and its hash covers the real claim. Only the
printed copy is cut. That also applies to old or forged receipts
re-emitted by `compare`, `log`, and trend.

Lint judges the claim, not the work. A lint-clean claim can still FAIL
`check`, and a warned claim can still PASS. Leftover `REPLACE_ME`
placeholders are lint *errors*, because the claim cannot prove
anything yet. They still exit 1. Lint runs nothing, so it is advice,
not a verdict. `check` decides.

`interrogate` goes further. It copies the claim folder into a temp
sandbox. Your originals are never changed. First it requires a
baseline PASS in the sandbox. Then it attacks each evidence file:
remove it, empty it, swap in same-size filler, make its timestamp
stale, or flip a number in it. After each attack it re-runs only the
checks that use that file. If a check still PASSes after its evidence
was destroyed, that is a false-PASS risk, and `interrogate` exits 1.
It also checks for fake test runners (echo/true commands, self-printed
summaries, `expect_runner: custom`), weak-bound lint warnings, and,
with `--receipt`, a stale or forged receipt (claim hash and
freshness). `--json` gives the machine-readable report. `--receipt
FILE` adds the receipt check. `--no-commands` blocks command
execution, so a baseline with command checks cannot PASS.
`--max-attacks N` caps how many mutated check-runs it does. There is
no LLM judge. Every risk it reports comes from a mutated re-run or a
named static pattern.

## Prove: one command, tool owns the verdict

`showproof prove claim.json` runs the full route in order --
lint, then interrogate, then check -- short-circuiting at the
first failing stage, and writes the receipt itself. The gate
defaults to `--min-strength 80` (a lower gate is the operator's
explicit choice, recorded in the receipt, never lowered by the
tool). Lint warnings are advice and do not block; lint errors
or strength under the gate stop the route before interrogate,
interrogate risks or a baseline FAIL stop it before check
(warn-cap only proceeds, cap recorded), and the check stage
applies the gate like `check --min-strength`.

The receipt lands at `.showproof/receipt.json` beside the claim
(`--receipt-out FILE` to move it, `--bundle DIR` for the HTML
bundle too) on PASS and on stage FAIL alike: prove owns that
path, invalidates every hook-candidate receipt before
anything else runs (even an exit-2 usage/claim error leaves no
stale PASS), writes atomically without following planted
symlinks, and a FAIL receipt replaces a stale PASS, so no
earlier verdict
can be quoted for the current claim. The receipt carries a
`route` record (`command: prove`, gate, per-stage
status/counts); a plain `check` receipt has none. Stdout is
compact by default (stage lines + one-line verdict, full
receipt in the file); `--json` prints the full receipt,
`--full` the terminal verdict. Failure output carries no done
wording. Exit codes: 0 every stage PASS and gate cleared, 1 a
stage FAILed (FAIL receipt written), 2 usage/claim/tool error
(no verdict). `--no-commands`, `--jobs`, `--max-age-seconds`,
`--max-attacks`, `--junit`, `--sarif`, and `--github-summary`
mirror `check`/`interrogate` (the GitHub Action runs prove by
default at gate 80).

A typed PASS/DONE in an agent's message is not a verdict. The
stop-hook pack (`examples/agent-hooks/`) rejects it unless a
matching fresh receipt backs it -- every typed count,
strength, and `claim_hash` must match the receipt exactly,
the receipt's checks/gates/route bind to the claim at hook
gate 80 by default, light/warn-cap need an explicit allow --
and `SHOWPROOF_REQUIRE_PROVE=1` makes the hook require prove's
`route` record, so only the full route counts.

## Proof strength: anti-padding, gate, safe mode

Padding does not raise the score. Coverage is weighted by how much
substance each check has, so existence-only checks count for a
fraction. Re-running the same test runner with different flags counts
as one check. Specificity decays across many small pins. Visual
credit scales with the dimensions asserted. A claim still carrying
`REPLACE_ME` placeholders is capped weak. Strong checks about other
work cap at moderate (74): when under a quarter of the salient
task/claim terms appear in the assertions themselves (paths, needles,
values, field names, a real command line — check names, absence
needles, and echo commands do not count), the PASS is labelled
shallow in the receipt's `non_claims`, because it could pass with the
claimed work missing. Some things earn nothing:
listing or dry-run commands (`pytest --collect-only`, `make -n`),
inline print snippets however they exit, self-comparisons (a baseline
that is the screenshot itself), alternation regexes (scored by their
weakest branch), unbounded duration windows, and `data:` URL needles.
One artifact split across content check types caps its specificity.
Explicit opt-outs bind too: `not_blank: false`, `not_static: false`,
and `not_silent: false` with no loudness floor cap their credit,
however large the dimensions are. Size-and-shape-only checks
(`min_bytes`, `min_length`, pages, rows, member counts, with no
content assertion) cap at 2 specificity points and half coverage
weight. Archive glob members and generic data column names earn
discounted credit. Exclusion filter flags (`--ignore-glob`,
`-k 'not ...'`, and similar), subset modes (changed-only,
last-failed, one shard), failure-ignore flags
(`-DtestFailureIgnore`), and injection env (`LD_PRELOAD`,
`NODE_OPTIONS=--require ...`) deduct like retry modes. Stock
page-furniture needles and generic success `equals` pins earn only
boilerplate credit. `lint` names each of these.

False-pass ceilings cap at 79, below the 80 gate, however strong
the rest of the claim is; lint/interrogate name the fix. A
test-presenting command whose test files are not locked
(`input_lock` inputs locked before the work, a `sha256` pin
matching the HEAD blob, or a clean git check pinned to a
commit identifying the tree; a bare sha256 pin in the claim
is stability, not provenance) caps beside any
anchor — including runners declaring no test count, wrappers
whose contents run tests (scripts, make/just/task recipes,
tox/nox sessions, npm scripts, inspected by content inside the
claim tree, never by name; lint/typecheck/build wrappers do not
cap), `mvn package`/`verify`/`install`/`deploy` and
`gradle build`/`check` (test phase by lifecycle), unpinned
conftest/helper/fixture/factory support (by name or by import
from the test tree), root `conftest.py`, and collection-steering
config (`addopts --ignore`/`--deselect`/`-k`, `collect_ignore`).
Locking those files clears the cap; locking proves identity
and reviewability, not honesty. Code proved only by source-text
assertions (file-`contains`/grep on code) with no behaviour
check beside it (test run, entry point, URL, screenshot; a data
recount does not count) also caps at 79 — version, licence/SPDX
and generated-marker needles and docs/config checks are exempt,
and source checks beside real behaviour never cap. The other
79 ceilings: no independent anchor, named deliverable unchecked,
provided/existing input unpinned, git `contains_commit` self-pin,
and partial requirements coverage (proportional). Own tests
without an acceptance spec cap at 89; `REPLACE_ME` placeholders
and trivial pins cap weak. Light mode refuses instead of capping
(see [Light mode](light-mode.md)): constant-return fixes
(constant folding — `5 + 0*a`, same-value lookup, helpers,
untouched default parameters escalate, indistinguishable from
the evasion — and constant tuple-keyed lookup tables, one
entry included; single-key dispatch and computing-fallback
caches pass), dirty tracked test support, and tests asserting on
the changed file's source text without importing it; honest new
fixtures and dirty test files still pass.

By default the score is advisory. A weak claim that passes still
exits 0. `--min-strength N` (0-100) turns the score into a gate.
Below N, the verdict is FAIL with exit code 1, even when every check
passed. The gate works on `check`, `prove` (default 80),
`verify-dir`, `lint`, `fix`, `badge`, and `watch`:

- `verify-dir`: every claim must clear the bar. The aggregate
  strength is the weakest claim's, and 0 if any claim errored or was
  not verified as the directory stands.
- `lint`: still runs nothing.
- `fix`: applies to the before and after verdicts.
- `badge`: below the bar, the badge is red FAIL, never green.
- `watch`: a weak PASS reports FAIL on every re-run and in history,
  but watching continues and Ctrl-C still exits 0. Gate your loop on
  a real `check`.

Every receipt format says when the gate fails: terminal, `--json`
(`strength_gate: {min_strength, score, grade, passed}`), markdown,
GitHub summary, bundle HTML and `receipt.json`, JUnit (an extra
`showproof.strength` testcase), SARIF (a `strength-gate` result), and
history. `passed/total` still counts checks only, so
"FAIL (3/3 checks passed)" plus the gate line is the honest shape.

Whoever runs the verifier sets the gate: the flag, MCP
`min_strength`, the Action's `min-strength` input, or pre-commit
`args`. The claim itself never sets it, so an agent that wrote a weak
claim cannot lower its own bar. A score equal to N passes. A bad
value (`101`, `75.5`, `-1`) is a usage error (exit 2), never a
silently weaker gate. `--dry-run --min-strength N` previews the gate
outcome without a verdict. Pick N from the grades: 50 keeps out weak
proof, 75 demands strong.

A few more scoring rules. Piles of similar content checks decay from
the third artifact. Vendored and dependency paths (`node_modules`,
`vendor`, `.venv`) earn quarter credit. A command echoing its own
expected output earns no needle credit. Archive member names cap at
4 specificity points. The score does not depend on check order.

Inspecting someone else's claim? Start with `--dry-run`. It prints
every check that would run and exits 0. It executes nothing, fetches
nothing, writes no bundle or history, and reaches no verdict. A
dry-run listing is not a PASS.

`--no-commands` is the next step. The other checks really run, but
each `command` check FAILs as `blocked by --no-commands` without
executing. Screenshot `url` capture is blocked the same way, because
Chromium's subresource, redirect, and `file://` fetches cannot be
confined. `url` checks may fetch only public addresses. Loopback,
private, link-local, and cloud-metadata targets FAIL as blocked,
including when they are reached through DNS or redirects. Blocked is
a failure, not a skip, so a claim with command checks can never PASS
in safe mode.

The same flag works on every command that runs a claim: `check`,
`prove`, `fix`, `verify-dir` (every claim in the directory; exit 1 if any is
blocked), `badge` (a blocked check makes the badge FAIL, never PASS),
and `watch` (blocked checks report FAIL on each re-run, and watching
continues). So an untrusted claims directory, or a badge for someone
else's claim, never needs plain execution. Safe mode is not a
sandbox, though. `url` checks still fetch public URLs, and file
checks still read the files they name. Read the claim first, or
`explain` / `--dry-run` it.

Report outputs cannot overwrite the proof. If `--junit`, `--sarif`,
badge `-o`, `--history-file`, or `$GITHUB_STEP_SUMMARY` points at the
claim, its evidence, another report, or inside the `--bundle`
directory, showproof refuses with exit 2 before any check runs. The
only exceptions are the canonical `junit.xml` and `showproof.sarif`
slots at the bundle root. Put reports beside the bundle.

Exit codes are simple. `0` means PASS, or a `--dry-run` listing,
which is not a verdict. `1` means FAIL: the claim was not proven.
`2` means a usage or claim error. Piping into a closed pipe
(`showproof check claim.json | head`) exits `141` (128+SIGPIPE)
quietly, with no traceback. That is the pipe closing, not a verdict.
Gate CI, or your agent loop, on a real `check` exit 0.

Output is never coloured, on a TTY or a pipe, so there is no colour
to disable. `NO_COLOR` is honoured trivially, and receipts paste
cleanly. Long flags may be abbreviated to any unambiguous prefix
(`--bund evidence/` for `--bundle`). That also means a typo that
happens to be a prefix runs instead of erroring. Spell flags out in
scripts and CI, where a future flag could make today's prefix
ambiguous. `--min-strength` exists on every verdict command:
`check`, `verify-dir`, `lint`, `fix`, `badge`, and `watch`.
`log --trend` and `compare` flag a bar that was lowered or removed
between runs when the new proof would have failed the old one
(`strength_gate_lowered`, a `--fail-on-regression` failure). A
gate-failed run reads FAIL in history and trend, even at n/n checks
passed.

## Fix loop details

On a multi-track file, every leg judges one track: the explicit
`audio_stream` on an `audio` or `video-score` check, or else the
disposition-default track that players play. Fix loudnorms and cuts
that track, carries the other tracks across, and preserves which
track is default in the fixed file. An audio-only fix keeps only the
selected track. It remaps that track's ordinal to 0 in the fixed
claim and reports the tracks it dropped.

What fix cannot fix, it says so: non-video failures, missing tools,
and anything that is taste rather than measurement. It will not tell
you a sound effect is forced, a cut feels wrong, or a hook is weak.
It fixes numbers. Ears and eyes are still yours.

A fix that still FAILs is reported as a FAIL, not dressed up as
progress. The report prints `[FIXED]` only when the recheck passes.
It prints `[RE-ENCODED]` when the encode succeeded but checks judging
that file still fail. Some caps a re-encode cannot lift: letterbox or
pillarbox bars baked into the canvas (`picture-area`), corrupt source
frames (`decode-errors`), fake motion over a still
(`structural-change`), and picture or audio not covering the
container (`stream-coverage`). Taste bounds that loudnorm cannot
reshape, such as a forced finale or charge-up spike, or flat-topped
clipping, are also named not auto-fixable. Each one names the human
redo: crop or re-export, re-export from source, animate the subject,
or re-mix the ending. Loudness and true-peak level stay
auto-fixable. The JSON report records each entry's `still_failing`
and the failing score legs, before and after.

Fix runs the claim's command checks before and after. For an
untrusted claim, use `showproof fix claim.json --no-commands` (MCP:
`no_commands: true`). Blocked checks FAIL in both verdicts without
executing, while media repair still writes new `.fixed` files.

`showproof fix --min-strength N` (MCP: `min_strength`) applies the
same proof-strength gate as `check` to the before and after verdicts.
Below N, the verdict is FAIL even when every check passes. Fix
repairs media, not claim strength, so a gate the claim cannot clear
stays FAIL after an otherwise successful fix. A check failing only
on stale or future-dated evidence is not repaired by re-encoding,
because that would just refresh the timestamp. Fix reports it
unfixable until fresh evidence exists.

## Parallel checks + timing

Checks run one at a time by default. `--jobs N` runs up to N checks
at once. It works on `check`, `prove`, `fix`, `verify-dir`,
`watch`, and `badge`. In MCP it is `jobs`, and in Python it is
`run_checks(claim, jobs=N)`. Checks spend most of their time waiting
on subprocesses and IO (ffmpeg, test commands, HTTP), so parallel
runs are much faster when a claim has several slow checks. Results
always come back **in claim order**, whatever order they finish in.

With more than one check, each check writes its bundle evidence into
its own `check-<index>/` subdir. That happens in sequential mode too,
so evidence with the same basename cannot overwrite itself, and
evidence paths do not change when `--jobs` does. `verify-dir` adds a
per-claim subdir above that. Generated evidence without a bundle,
such as video frames and screenshot captures, is also named per
check index. Ctrl-C during a parallel run terminates the running
command checks instead of waiting out their timeouts.

Only parallelize **independent** checks. If one check produces a file
that another check reads, for example a render command and then a
video check on its output, keep the default sequential run. In
parallel, the second check may read the file before it exists. A
file-backed check whose evidence changes identity mid-check, for
example because a sibling command swapped the file between hash,
probe, and bundle copy, FAILs as "evidence changed during the check".
Showproof would rather fail than compose a verdict from two versions
of the evidence. Two runs of the same claim at once, such as parallel
MCP calls, keep separate generated evidence. The second live writer
to a capture, frame, or bundle path gets a `-r2` sibling instead of
overwriting the first run's pixels. `--jobs` takes plain digits from
1 to 64. `--jobs 1_0` is a usage error, not 10.

Every check is timed. `duration_seconds` appears on each result and
in its evidence. The terminal verdict shows per-check times plus
total check time. The JSON, HTML, markdown, and JUnit reports carry
the same numbers, with JUnit using the standard `time` attribute.
Total check time is the sum of the per-check times. With `--jobs` it
can exceed wall-clock time. That gap is your speedup.

## Watch mode

`showproof watch claim.json` verifies once, then polls the claim file
and every evidence path its checks name (`path`, `before`/`after`, a
screenshot `baseline`, a command's `cwd`, included claim files).
Detection uses mtime, size, device, inode, mode, owner and ctime
(plus symlink targets), so same-size edits with a restored mtime,
chmod, chown, atomic-save replacement and symlink retargeting all
register. After a change, watch waits for
writes to settle before re-running, so a file caught mid-save does not
flicker a false verdict; a change that lands while checks are running
schedules one more run instead of being swallowed (evidence a check
itself rewrites every run, like a screenshot capture, does not loop;
a check rotating rewrites across several evidence files stops
scheduling re-runs after six consecutive during-run changes, with a
warning that the final state was not re-verified).
The verdict prints only when it changes — FAIL → PASS, a check
flipping, partial progress, or the claim itself edited — so the log
stays short while you or your agent fix the work. A passing check
under a `max_age_seconds` limit also re-runs at its freshness expiry,
even if nothing on disk changes, so an expired PASS flips instead of
staying on screen (a screenshot capture re-captures once per max-age
period). Ctrl-C stops cleanly (exit 0), and so do SIGTERM/SIGHUP —
a command check's child is terminated, never orphaned; a missing
claim or bad `--interval` exits 2 (plain ASCII decimal only,
like the other numeric flags: `+2`, ` 2`, `1_0` are usage
errors), and the interval
is floored at 0.05s and capped at 3600s so it can neither spin the CPU
nor overflow the sleep. A claim broken mid-edit prints one `ERROR:`
line and watching continues. Verdict changes are recorded in history
like `check` runs (`--no-history` to opt out); `--max-age-seconds`,
`--no-commands` (safe mode: blocked checks FAIL on every
re-run, watching continues), and `--min-strength N` (a weak PASS
reports FAIL on every re-run and in history; watching continues,
Ctrl-C still exits 0) work as on `check`. Only named paths are watched: files a command
reads internally are invisible, and a directory path notices entries
added/removed, not in-place edits inside it (a git repo also watches
`.git/HEAD`, `.git/index`, refs, config and info/exclude +
info/attributes, plus the root `.gitignore`/`.gitattributes`, so
commits and edits to the rules that decide clean re-trigger). Touch
the claim to force a re-run.

## Badge auditing

Generate the badge in CI or right before committing, never by
hand. To gate a committed badge in CI, `showproof badge claim.json --check .showproof/badge.svg
--no-history` re-runs the claim (repeat the generation options:
`--no-commands`/`--min-strength`/`--max-age-seconds`, and
`--label` to enforce a custom label; `--no-history` keeps the
audit from dirtying the tree) and exits 1 if the badge's
verdict, counts, strength gate, or `--label` disagree with the
fresh run, it carries no checked date or a future one, or it is
older than `--badge-max-age-seconds N` (your limit, set on the
command line). A current FAIL badge is honest and still exits 1;
a malformed or unreadable badge exits 2 before any check runs --
including a hand-edited SVG whose title says PASS while its
rendering (style/opacity/transform/cover rect/geometry) shows
something else: the badge must be exactly the shape `badge`
emits, so regenerate it rather than editing it.
`--json` prints the machine-readable audit. `--check` writes no
badge, so it cannot combine with `-o`, `--bundle`, or
`--exit-zero`.

## History, trend, compare, chain, reports

Every `check`, `verify-dir`, and `badge` run also appends its verdict
to `.showproof/history.jsonl` (time, task, claim hash, score, per-check
status, and the showproof version that judged it, so a trend strength
delta across an upgrade is disclosed as cross-version); `fix` appends
its after-fix verdict and `watch` appends verdict changes. That path is relative to your current directory,
not the claim file — history is per working directory, so run
`showproof log` from where you ran the checks (or pass
`--history-file`). `showproof log` prints the recent ones, newest first;
`showproof log -n 20 --json` for machines (each entry carries a
computed `inconsistent` flag: a hand-edited verdict that
contradicts its own check list is flagged, never trusted). Opt out per run with
`--no-history` (or `SHOWPROOF_NO_HISTORY=1`), or point elsewhere with
`--history-file`. A green badge plus a log entry from today is proof.
A green badge with no recent log entry is a story.

One green run is weak evidence, so `showproof log --trend` diffs the
latest run of a claim against the previous run of the same claim:
checks that REGRESSED (pass → fail), were FIXED, were REMOVED (proof
got smaller — the classic way red turns green without fixing
anything), were ADDED, or are STILL FAILING, plus whether the claim
itself changed between runs (claim hash), a checks-passed-%
sparkline over the window (`-n` runs, default 10), pass rate, current streak, and FLAKY
checks that flip-flopped at least twice. `--claim PATH` picks the
claim (default: the most recent entry's); `--json` gives the same
report to machines. Verdicts, counts and scores in the log/trend are
recomputed from the recorded check list, so a hand-edited PASS over
failing checks shows FAIL and is flagged inconsistent; history
entries also record proof strength, so softening assertions under
the same check names shows as a strength drop. In CI,
`showproof log --fail-on-regression` is a regression gate: exit 1
if a check regressed or was removed since the previous run, proof
strength dropped, the history chain is broken, or the latest
recorded verdict is FAIL (an added check failing, or one still
failing — a gate must not exit 0 over failing proof); exit 2 if there
is no previous run to compare against, either run has no recorded
check list to diff, a recent entry is inconsistent or has no claim
hash, the claim changed with no recorded strength to rule out
weakening, or the latest run's proof strength vanished while
the previous run recorded it — a gate with no baseline never
passes vacuously.

Trend only sees the local history file. Receipts that travel — a
bundle uploaded by CI, a before/after pair from fixing a claim, a
base-branch bundle versus a PR bundle — diff with
`showproof compare OLD NEW`, where each side is a bundle directory
or a `receipt.json` file (saved `check --json` output works too).
It runs nothing, writes nothing, and never echoes check detail or
evidence, so it is safe on an untrusted receipt; verdicts are
recomputed from the check lists, so a hand-edited PASS diffs as
the FAIL it is and is flagged inconsistent; a side carrying
history chain fields (an extracted sealed entry) has its seal
recomputed too, so a forged or edited seal is inconsistent, not
a clean PASS. Plain compare is a
report and exits 0 when both receipts read (fixes are a
difference too); `--fail-on-regression` is the gate, with the
same semantics as the log gate: exit 1 on a regressed or removed
check, a proof-strength drop, a strength gate lowered or removed
below the old bar, or a new verdict that is not PASS, exit 2 when
the diff cannot be trusted (inconsistent receipt — including a
present `receipt_version` that is not exactly `1`; an absent one
is a pre-versioning receipt — missing claim hash, claim changed
with no recorded strength, proof strength stripped from the new
receipt, or the "new" receipt predates the "old" one, is
stamped in the future, or either side has no parseable
`checked_at`). `--json` for machines; MCP `showproof_compare`
mirrors it, and its plain `ok`/`isError` mirror that gate even
without `fail_on_regression`.

The history itself is tamper-evident: every appended verdict is sealed
into a hash chain (`prev_hash`/`entry_hash`, plus an HMAC `sig` when
`SHOWPROOF_CHAIN_KEY` is set), so editing a recorded FAIL into a PASS,
deleting the bad run, or reordering runs breaks
`showproof log --verify-chain` (exit 1; exit 2 when there are no sealed
entries to verify — no vacuous pass). Pre-chain entries are a counted
legacy prefix, anchored at the last one. Anchor the reported
`head_hash` outside the repo (commit or CI log) to also catch tail
truncation. Details and honest limits: [chain.md](chain.md).

In GitHub Actions, `--github-summary` appends the verdict table to the
job summary and `--junit` feeds test reporters. Both also work on
`verify-dir` (combined report across claims), and neither changes the
exit code.

`--sarif FILE` writes a SARIF 2.1.0 log for GitHub code scanning and
editor problem panes: one error result per failed/errored check
(plus a `strength-gate` result when `--min-strength` fails a
passing claim, and one synthetic result for an empty claim)
(`ruleId` = check type, located at the evidence artifact where a path
is known, else at the claim file). A PASS writes valid SARIF with
empty results, which clears previous alerts when re-uploaded; an
empty claim still emits one result, so no evidence never reads as no
problems. It also works on `verify-dir` and never changes the exit
code. Run from the repo root so locations are repo-relative;
absolute paths outside the working directory degrade to the bare file
name rather than leaking local paths into an uploaded file. Upload
recipe: [integrations.md](integrations.md).

`--markdown` prints only the receipt — verdict, task, check table,
evidence links, claim hash — ready to paste into a PR description or
chat. It works on `verify-dir` too (one combined receipt).
