![showproof — receipt, not promise](assets/banner.png)

# <img src="assets/icon.png" width="40" alt="showproof PASS stamp icon"> showproof

**Receipt, not promise.** Your AI agent says "done." showproof makes it
prove it.

The simple idea: the agent writes a claim — what it says it did, plus
machine-checkable checks. showproof verifies every check against real
evidence (files, tests, numbers, screenshots, video) and returns a
PASS/FAIL receipt. FAIL exits 1, so a done claim without
passing evidence is caught, not trusted;
the agent fixes its work and rechecks. No PASS receipt, not done.

showproof is a checker/referee, not a maker. For video it also
closes the loop: `showproof fix` repairs measurable problems (dead
air, loudness, caption placement, framing) and re-proves the result.

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)](pyproject.toml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Status: public beta, not yet on PyPI](https://img.shields.io/badge/status-public%20beta%20%C2%B7%20not%20yet%20on%20PyPI-orange)](#install)

<!-- Add live CI / PyPI badges when they exist.
     No badge here claims a number we have not earned. -->

[Quickstart](#quickstart-60-seconds) · [Demo](#demo-catch-the-lie) ·
[Before / after](#before--after) · [Install](#install) ·
[The claim](#the-claim) · [Check types](#check-types) · [Use](#use) ·
[Badge + history](#badge--history) · [Honest limits](#honest-limits) ·
[FAQ](#faq) · [Docs](#docs)

Docs: [Install guide](docs/install.md) · [Recipes](docs/recipes.md) ·
[Claim format](docs/claim-format.md) · [Reference](docs/reference.md) ·
[A/B results](docs/ab-results.md) · [Scaffold](docs/scaffold.md) ·
[Integrations](docs/integrations.md) ·
[Completions](docs/completions.md) · [Chain](docs/chain.md) ·
[FAQ](docs/faq.md) · [Architecture](docs/architecture.md) ·
[Light mode](docs/light-mode.md) ·
[Benefit results 2026-12-22](docs/benefit-results-2026-12-22.md) · [Benefit held-out results 2026-12-25](docs/benefit-heldout-results-2026-12-25.md) ·
[Benefit results template](docs/benefit-results-template.md) ·
[Contributing](CONTRIBUTING.md)

Does it actually help? Not proven yet. Earlier A/B runs tied on
product quality; the larger benefit-frozen campaign (2026-12-22)
found the skill arm behind on correctness and cost, with
measurement artifacts since fixed but not yet rerun. Read the
honest version, losses included, in
[docs/ab-results.md](docs/ab-results.md).

## Quickstart (60 seconds)

Public beta, not yet on PyPI, so install from a checkout:

POSIX (macOS/Linux):

```bash
git clone https://github.com/chipming678/showproof-public.git
cd showproof-public
python3 --version   # must be 3.10+; older? make the venv with e.g. python3.11
python3 -m venv .venv && source .venv/bin/activate
# Windows PowerShell: .venv\Scripts\Activate.ps1   cmd: .venv\Scripts\activate.bat
python3 -m pip install .
showproof doctor                                    # what's ready, what's missing
showproof check examples/01-code-task.claim.json    # a real claim: PASS, exit 0
```

Windows (PowerShell; `python3` there is often a Microsoft Store
stub — probe `python --version`, else `py -3 --version`, and use
that winner everywhere; no `source`, and `&&` is a parse error in
PowerShell 5.1, so separate commands with `;`):

```powershell
git clone https://github.com/chipming678/showproof-public.git; Set-Location showproof-public
python -m venv .venv
.venv\Scripts\python.exe -m pip install .
.venv\Scripts\showproof.exe doctor
.venv\Scripts\showproof.exe check examples/01-code-task.claim.json
```

Calling the venv binaries directly always works, including when
PowerShell execution policy refuses `Activate.ps1` ("running
scripts is disabled"); activation is optional. A venv because
Debian/Ubuntu system Python refuses bare `pip install .` under
PEP 668 — `pip install --user .` and `./install.sh` outside a venv
do not bypass PEP 668 either. Use an activated venv, or
`pipx install .` if you have pipx.

Then watch it catch a lie — the identical claim twice, once with
fake evidence, once with real evidence:

```bash
cd examples/demo && ./demo.sh   # POSIX/Git Bash; fake FAILs 0/5 (exit 1), real PASSes 5/5 (exit 0)
cd ../..                        # back to the repo root
showproof init claim.json       # starter claim full of REPLACE_ME placeholders
showproof check claim.json      # FAILs until every placeholder is real evidence
```

That first FAIL is the point: replace the placeholders with real
files, a real test command, and a real screenshot, re-run, and only
a PASS (exit 0) means done. Needs Python 3.10+; `ffmpeg`/`ffprobe`
unlock the video/audio checks (`showproof doctor` tells you).

## Demo: catch the lie

<img src="examples/demo/demo.gif" alt="Terminal demo: the fake claim FAILs 0/5, the identical claim with real evidence PASSes 5/5" width="270">

Same claim, same checks, two agents. The fake one's evidence is
synthetic junk; showproof FAILs it 0/5 with the reason per check.
The honest one's evidence is real; PASS 5/5. Reproduce it with
`./demo.sh` in [examples/demo](examples/demo/README.md), or see the
video fix loop end to end (FAIL → fix → PASS) in
[examples/fix-demo](examples/fix-demo/README.md).

## Before / after

Before: agent says *"Built the landing page, tests pass, screenshot
attached."* You open it. Blank page. Tests never ran.

After: the same claim, written strongly enough to be hard to fake
(exact needles, a counted test run, a sized non-blank screenshot,
a freshness limit), checked against reality. This exact claim was
run both ways to produce the receipts below:

```json
{
  "task": "Build the landing page",
  "claim": "Page exists with hero and CTA, tests pass, screenshot is not blank",
  "max_age_seconds": 3600,
  "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
    "manifest_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
    "inputs": ["tests/test_page.py"]},
  "checks": [
    {"type": "file", "path": "index.html", "min_bytes": 2000,
     "contains": ["Get started with your free trial",
                  "Pricing plans for every team"],
     "not_contains": ["TODO", "Lorem ipsum"]},
    {"type": "command",
     "command": "python3 -m unittest discover -s tests",
     "expect_exit": 0, "min_tests_passed": 12,
     "max_tests_skipped": 0, "stderr_contains": "Ran 12 tests",
     "stderr_not_contains": ["FAILED", "Traceback"]},
    {"type": "image", "path": "shot.png",
     "min_width": 1280, "min_height": 800, "not_blank": true,
     "no_edge_clipping": true, "safe_margin_px": 16,
     "max_empty_band_ratio": 0.2}
  ]
}
```

With no real work behind it:

```bash
showproof check claim.json --bundle evidence/
```

```
Receipt for: Build the landing page
  [FAIL] file: index.html: file does not exist: index.html
  [FAIL] command: python3 -m unittest discover -s tests: exit code 1,
         want 0; last stderr line: ImportError: Start directory is not
         importable: 'tests'; …
  [FAIL] image: shot.png: image does not exist: shot.png
Verdict: FAIL (0/3 checks passed)
Proof strength: 94/100 (excellent)
This FAIL does not prove the work is wrong everywhere — only that the checks above did not pass as written.
Not done. Fix the failing checks' work first (claim only if check wrong); re-run showproof.
Evidence bundle: evidence/index.html
```

Exit code 1. Not done, and now nobody has to argue about it. When
the work is real, the same command prints:

```
Receipt for: Build the landing page
  [PASS] file: index.html: evidence verified
  [PASS] command: python3 -m unittest discover -s tests: evidence verified
  [PASS] image: shot.png: evidence verified
Verdict: PASS (3/3 checks passed)
Proof strength: 94/100 (excellent)
Does not prove:
  - Not checked: rendering of index.html (add a screenshot check).
  - Passing tests do not prove the tests cover the change or assert the right thing.
  - Visual checks prove pixels and dimensions as asserted, not that the design is good or any text in the image is correct (no OCR).
  - This PASS covers only the checks listed, at the time they ran; anything not checked is not proved.
Evidence bundle: evidence/index.html
```

Strong checks are the difference: the same three checks written
weakly (file exists, command exits 0, image is wide) score 59/100
moderate. Written as above they score 94 — hard to fake, and the
receipt still says what it does not prove.

The bundle is one HTML page: a PASS/FAIL verdict banner, one card
per check, and the actual evidence embedded — screenshots,
extracted frames, contact sheets, file hashes, command output.
Dark mode and print styles included, no external assets. It also
contains `receipt.json` (machine-readable) and `receipt.md`
(paste-ready markdown).

## Install

From a checkout (not yet on PyPI — `pip install showproof` will not
get you this project today). POSIX, inside a venv:

```bash
python3 -m pip install .            # or: pipx install .
python3 -m pip install ".[yaml]"    # optional PyYAML; claim loading
                                    # never delegates to it
./install.sh                        # fallback installer; run it inside
                                    # an activated venv (--yaml optional;
                                    # --from-pypi refuses until published)
```

Windows (PowerShell; same Store-stub warning as the quickstart —
probe `python --version`, else `py -3 --version`; `install.sh` is
POSIX/Git Bash only):

```powershell
.venv\Scripts\python.exe -m pip install .
.venv\Scripts\showproof.exe doctor
```

Python 3.10+, no runtime dependencies. The build backend is
setuptools>=77 (setuptools ≥ 77; older rejects the PEP 639 license
metadata), which pip's build isolation downloads on first source
install — that step needs network. `--no-build-isolation` is the
offline source route only when setuptools>=77 is already in the
venv; a prebuilt wheel installed with `--no-index --force-reinstall`
and the exact wheel filename needs neither and is fully offline
(see [docs/install.md](docs/install.md)). YAML claims are read by a
built-in subset parser on every machine, so a claim means the same
thing everywhere. Video/audio checks and blank-image detection
require `ffmpeg`/`ffprobe` and FAIL without them rather than
skipping; everything else is pure standard library.

`showproof doctor` reports what is ready (core = Python; ffmpeg/
ffprobe unlock video/audio, Chromium screenshot-url, git git
checks, pdftotext/pdfinfo PDF checks). It probes capability, not
just banners, writes nothing, probes without credential-named
environment variables, and scrubs credential-shaped values
from its report. `showproof doctor --claim claim.json` preflights
one claim: only the tools its checks need, required vs degraded.
Details: [docs/reference.md](docs/reference.md#doctor-and-claim-preflight).

Agent skill: `skills/showproof/SKILL.md` is a slim core (hard rules
+ routing) with per-task detail in `skills/showproof/recipes/`,
read only for the task type — one agentskills.io-format skill that
Claude Code, Codex, Cursor, Copilot, Gemini CLI, OpenCode, and Muse
all read. Copy that folder into your agent's skills directory
(`.agents/skills/` for most, `.claude/skills/` for Claude Code) and
the agent is under orders: no PASS receipt, no "done."

## The claim

A claim is JSON (or YAML): a task, the claim in words, an optional
freshness limit, and checks — the landing-page claim above is a
complete example. On Windows the claim's command head is `python`,
not `python3` (the Microsoft Store stub):
`"command": "python -m unittest discover -s tests"`, or the venv
interpreter with forward slashes, `".venv/Scripts/python.exe -m unittest
discover -s tests"` — a lone `\` in a JSON string is an invalid
escape. Claims from `showproof init`/`draft-claim` already use the
right head for the OS they were generated on.

Relative paths resolve against the claim file, not your shell.
Unknown fields are an error: a typo must fail loudly, not quietly
weaken the proof. Add `"$schema": "../claim.schema.json"` (adjust
the path) and your editor autocompletes all 15 check types and
flags typos as you type. Full reference:
[docs/claim-format.md](docs/claim-format.md).

Reuse a shared suite instead of copy-pasting checks:

```json
{
  "task": "Ship the landing page",
  "claim": "Landing page shipped; shared suite plus hero shot pass",
  "max_age_seconds": 3600,
  "include": ["shared/base.claim.json"],
  "checks": [
    {"type": "image", "path": "evidence/landing.png",
     "min_width": 1280, "min_height": 800, "not_blank": true,
     "no_edge_clipping": true, "safe_margin_px": 16,
     "max_empty_band_ratio": 0.2}
  ]
}
```

Included checks merge in first, then your own; includes nest,
cycles are an error, the same file twice merges once, and a claim
may consist of includes alone. See
`examples/04-composed-task.claim.json` and
[reference](docs/reference.md#include-details).

## Check types

| Type | Proves | Evidence recorded |
|---|---|---|
| `file` | Exists, size bounds, contains / not-contains, sha256 match | Bytes, sha256 |
| `command` | Runs, exit code, stdout/stderr contains and not-contains, test-count bounds (exit 0 with zero tests run fails; runner summary provenance verified) | Exit code, output tails, test counts |
| `git` | Clean tree, branch, HEAD contains claimed commit, changed-file cap | Status porcelain, HEAD sha, branch |
| `image` | Exists, dimensions, not blank (stdev + contrast-weighted content coverage); format lies and leading/polyglot or trailing/polyglot data FAIL | Size, format, colour-profile signature, sha256, bundle copy |
| `screenshot` | Screenshot file — or `url` captured via headless Chromium — sized and not blank | Dimensions, luma stdev, sha256, bundle copy |
| `video` | Duration, displayed resolution (SAR + rotation), audio stream, frame not blank; container/extension lies and edit list tricks FAIL | Codec, duration, effective fps, extracted frame |
| `video-score` | slopgone slop score at or above `min_score` (vendored engine built in; `profile: "sfx"` for declared SFX-only work; black/frozen/static picture and other caps below post-ready; `audio_stream` picks the judged track) | Score, profile, captions source, per-check detail |
| `diff` | Two images match, or visibly changed | Mean/max diff, changed fraction, diff image |
| `audio` | Exists, duration, not silent, loudness in LUFS bounds, taste bounds (decoded at 32kHz, so high bells/crickets count) | Codec, duration, peak dB, integrated LUFS |
| `url` | HTTP status, body contains / not-contains (a malformed response header line fails closed), final-response headers (`expect_headers` / `not_expect_headers`) | Status, final URL, body excerpt, observed headers |
| `json` | Parses, dot-path key exists / equals / contains | Observed value |
| `text` | Contains, regex, minimum length | Length, excerpt, regex result |
| `document` | PDF/DOCX/XLSX/MD/TXT displayed text contains (hidden text excluded; DOCX `altChunk` and PDF ToUnicode-decoded text included), page bounds, completeness | Format, pages, text length, sha256, bundle copy |
| `data` | CSV/JSON/JSONL parses, min rows, required columns, no nulls, column types; SQLite read-only SELECT | Format, rows, columns, sha256, bundle copy |
| `archive` | Zip/tar contains claimed members, no forbidden/unsafe members (nested scanned too), never extracted | Format, member list + sizes, sha256 |

Screenshot checks prove a page actually rendered. Either point at
a file, or give a `url` and let headless Chromium capture it
(`path` + `url` captures to that `.png`-named path; `url` alone captures
into the bundle). A blank shot FAILs (`not_blank` defaults true), a
non-2xx page FAILs unless `expect_status` claims it, and there is
no OCR — prove exact wording with a `url`/`text` check and view the
shot in the bundle yourself. Capture and baseline details:
[reference](docs/reference.md#screenshot-checks).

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

Member globs, exact header values, and their edge cases:
[reference](docs/reference.md#archive-and-response-header-checks).

## Use

```bash
showproof --version                     # print version, exit 0
showproof doctor                        # tool readiness check
showproof doctor --claim claim.json     # preflight: only the tools
                                        # this claim needs
showproof init claim.json               # starter claim (refuses to
                                        # overwrite; --force replaces;
                                        # claim.yaml writes YAML)
showproof init other.json --template code   # code|video|web|api|document|data
showproof init claim.json --suggest     # pick template from repo signals
showproof init final.claim.json --from out/final.mp4 \
    --task "Rendered the final short"   # scaffold from a real artifact
                                        # (docs/scaffold.md)
showproof lock-inputs data/orders.csv   # BEFORE the work: hash provided
                                        # inputs into a manifest outside
                                        # the project; check FAILs if they
                                        # were edited/replaced/deleted
showproof draft-claim --out claim.json  # draft a claim from the git
                                        # diff (deterministic, no LLM)
showproof prove claim.json --bundle evidence/   # full route, one
                                        # command: lint ->
                                        # interrogate -> check,
                                        # tool writes the receipt
showproof check claim.json --bundle evidence/   # verify + HTML bundle
showproof check claim.json --light      # tiny low-risk fix only:
                                        # exactly 2 checks (changed
                                        # file + >=3 test cases),
                                        # red/green vs pre-fix git
                                        # version, gate exactly 50,
                                        # labelled light, not full proof
                                        # (init --light writes
                                        # its starter claim)
showproof check claim.json --min-strength 80    # full delivery bar
showproof fix claim.json                # video FAILs? fix measurable
                                        # issues, re-check, before/after
showproof check claim.json --json       # machine-readable verdict
showproof check claim.json --jobs 4     # parallel checks
showproof verify-dir claims/            # every *claim*.json/yaml in a
                                        # dir must PASS (that naming is
                                        # discovery; proof.json is not
                                        # found, claim.json is)
showproof verify-dir claims/ --no-commands   # safe mode, untrusted dir
showproof check claim.json --junit reports/junit.xml   # JUnit for CI
showproof check claim.json --sarif reports/showproof.sarif
showproof check claim.json --github-summary   # $GITHUB_STEP_SUMMARY
showproof check claim.json --markdown   # paste-ready receipt
showproof pr-comment evidence/receipt.json --dry-run   # sticky PR
                                        # receipt comment markdown
                                        # (--api-url for GHES)
showproof check claim.json --compact    # token-cheap receipt
showproof check claim.json --token-saver    # save tokens from
                                        # repetition only, full
                                        # receipt still saved
showproof check claim.json --receipt-out r.json
showproof check claim.json --since receipt.json   # delta receipt
showproof explain claim.json            # what will be verified; runs
                                        # NOTHING, safe on any claim
showproof check claim.json --dry-run    # list checks; no verdict
showproof check claim.json --no-commands    # safe mode: command and
                                        # screenshot-url blocked, url
                                        # public addresses only
showproof check claim.json --max-age-seconds 3600   # stale = FAIL
showproof badge claim.json -o .showproof/badge.svg  # SVG badge
                                        # (-o/--output; --min-strength
                                        # N gates it like check)
showproof badge claim.json --check .showproof/badge.svg  # audit it
showproof log                           # recent verdicts
                                        # (-n/--limit N, default 10)
showproof log --trend                   # regressions, fixes, flaky
showproof log --fail-on-regression      # CI gate over history
showproof log --verify-chain            # tamper-evident chain check
showproof compare before/ after/        # diff two receipts; runs nothing
showproof compare base/ pr/ --fail-on-regression
showproof lint claim.json               # warn on weak proof, runs
                                        # nothing, exit 1 on warnings
showproof lint claim.json --min-strength 80
showproof interrogate claim.json        # attack the claim in a temp
                                        # copy; exit 1 on false-PASS risk
showproof watch claim.json              # re-verify on evidence change
showproof watch claim.json --min-strength 80
showproof completions bash              # bash/zsh/fish completions
```

`prove` is the full route as one command: lint, then
interrogate, then check, short-circuiting at the first failing
stage, with the proof-strength gate at 80 by default and compact
token-saver stdout. The tool writes the receipt itself
(`.showproof/receipt.json` beside the claim, `--receipt-out` to
move it; the bundle copy carries the same `route` record of each
stage). A stage FAIL still writes a FAIL receipt, replacing any
stale PASS, and exits 1; a usage/claim error exits 2 with no
verdict. Quote that receipt: a typed PASS/DONE with no matching
fresh receipt behind it is not a verdict, and the stop-hook pack
in `examples/agent-hooks/` rejects it. Lint warnings are advice
and do not block prove; lint errors, strength under the gate,
interrogate risks, and check failures do. `--json` prints the
full receipt, `--full` the terminal verdict.

Three commands judge the claim itself, not the work. `explain`
says check by check what will be verified and how it could fail,
running nothing. `lint` flags proof that would still pass if the
work were fake (`echo done`, a too-short needle, no freshness
limit, leftover `REPLACE_ME`, dangerous commands). `interrogate`
goes further: it copies the claim folder to a temp sandbox,
destroys evidence one file at a time, and exits 1 if any check
still PASSes — a false-PASS risk. No LLM judge anywhere. Depth,
secret-scrubbing (labelled credentials, including adjacent/glued
and encoded forms), and output caps:
[reference](docs/reference.md#explain-lint-interrogate).

Safe mode for claims you did not write: `--dry-run` lists checks
and executes nothing; `--no-commands` really runs the other checks
but command checks and screenshot `url` capture FAIL as blocked
without executing, and `url` checks fetch public addresses only
(loopback/private/metadata targets FAIL, including via DNS or
redirects). Blocked is a failure, not a skip. It works on `check`,
`prove`, `fix`, `verify-dir`, `badge`, and `watch`. Safe mode is not a
sandbox — read the claim first. Report outputs cannot overwrite
the proof: a report path pointing at the claim, its evidence, or
inside the `--bundle` directory is refused (exit 2).
Put reports beside the bundle. Exit codes: `0` PASS (or a dry-run listing,
which is not a verdict), `1` FAIL, `2` usage/claim error; piping
into a closed pipe exits `141` quietly, which is not a verdict.
Full rules: [reference](docs/reference.md#proof-strength-anti-padding-gate-safe-mode).

### Proof strength (0-100)

Requirements coverage closes the other gap: declare what a person or separate process said the work must do -- a manifest pinned by sha256 (`requirements: {file, sha256}`) or an inline list -- and map every requirement to named check(s) or explicit `not_proven` in `requirement_map`. Unmapped/duplicate/unknown mappings fail lint/check; partial coverage verdicts `PARTIAL` (exit 1, strength capped below the 80 gate), never a plain PASS; and a claim with no requirements says so on the receipt (`requirements: not declared`) instead of implying a list nobody wrote. See [Requirements coverage](docs/claim-format.md#requirements-coverage).

Every verdict scores how hard the claim is to fake: coverage (25),
specificity (30), visual evidence (15), freshness (10), and command
meaningfulness (20). Under 50 is **weak** and warned about even on
a PASS; 50-74 moderate, 75-89 strong, 90+ excellent. The breakdown
and concrete suggestions are in `--json` and the bundle's
`receipt.json`; under 80 the receipt also names the single next
check that would raise the score most. Every receipt says what it
does **not** prove (`non_claims` in JSON, "Does not prove:" on the
terminal). Padding does not raise the score — existence-only
checks, re-run runners, listing/dry-run commands, and self-
comparisons earn little or nothing; strong checks about other
work cap at moderate (74) and are labelled shallow in
`non_claims` when under a quarter of the salient task/claim
terms appear in the assertions themselves (check names, absence
needles, and echo commands do not count), because such a claim
could pass with the claimed work missing; `lint` names each one.

By default the score is advisory. `--min-strength N` makes it a
gate: below N the verdict is FAIL (exit 1) even if every check
passed, on `check`, `verify-dir`, `lint`, `fix`, `badge`, and
`watch` — `--min-strength` exists on every verdict command.
Whoever runs the verifier sets the bar, never the claim, so an
agent cannot lower its own. Pick N by job size: for a tiny
low-risk fix, `showproof check claim.json --light` requires
exactly 2 checks (changed file with a fix needle + its test
declaring >=3 cases, none skipped), verifies red/green —
the same test must fail on the changed file's pre-fix git
version (`HEAD`, or `HEAD^` for a committed fix) — sets the
strength-50 bar exactly (no `--min-strength` combination),
and labels the receipt light — not full proof, so the lower
bar is never passed off as the full one (weak proof still
fails; light implies the compact receipt, so
`--json`/`--markdown` stdout conflicts). Visual, release,
security, multi-file or uncertain work, and every full
delivery, keeps the strength-80 bar (`--min-strength 80`). A gate lowered or
removed between runs is flagged by `log --trend` and `compare`
(gate lowered = a `--fail-on-regression` failure). Anti-padding
rules and gate semantics per command:
[reference](docs/reference.md#proof-strength-anti-padding-gate-safe-mode).

### Fix loop (video)

`showproof fix claim.json` is for claims with `video`,
`video-score`, or `audio` checks; the fix engine is vendored in,
so it works from a plain install (a real slopgone install is
optional and preferred when present). If the claim already PASSes,
fix changes nothing — unless a claimed video carries dead air no
check caught, which is still cut. If it FAILs on a measurable
problem (dead air, loudness, captions outside the safe zone,
framing), fix writes `<name>.fixed.mp4` beside the original,
rewrites the claim to `<claim>.fixed.json`, re-runs the checks,
and reports before/after. The original is never overwritten, so
re-checking the original claim still FAILs; verify the fixed work
with `showproof check claim.fixed.json`.

What fix cannot fix, it says so: non-video failures, missing
tools, and taste — a forced sound effect, a cut that feels wrong,
a weak hook. A fix that still FAILs is reported as FAIL, never
dressed up as progress: `[FIXED]` only when the recheck passes,
`[RE-ENCODED]` when the encode worked but checks still fail, and
caps a re-encode cannot lift (`picture-area`, `decode-errors`,
`structural-change`, `stream-coverage`) are named not
auto-fixable with the human redo. Multi-track handling and
`--no-commands`/`--min-strength` behaviour:
[reference](docs/reference.md#fix-loop-details).

### Parallel, watch, completions

Checks run one at a time by default; `--jobs N` runs up to N at
once (`check`, `fix`, `verify-dir`, `watch`, `badge`), results
always in claim order, each check timed. Only parallelize
independent checks — if one produces a file another reads, keep
the sequential default. `showproof watch claim.json` verifies
once, then re-verifies when the claim or its evidence changes,
printing only verdict changes; Ctrl-C exits 0. Shell completions
are generated from the installed CLI (`showproof completions
bash|zsh|fish`, also covering `showproof-mcp` and the pre-commit
entry points); regenerate after upgrading. Internals:
[reference](docs/reference.md#parallel-checks--timing),
[watch mode](docs/reference.md#watch-mode), and
[docs/completions.md](docs/completions.md).

## Badge + history

`showproof badge claim.json -o .showproof/badge.svg` runs the
claim and writes a shields-style SVG: green `PASS 3/3`, red
`FAIL 1/3`. Commit it and put it in your README:

```markdown
![showproof](.showproof/badge.svg)
```

Exit code mirrors the verdict (`--exit-zero` for badge-update CI);
`--no-commands` makes an untrusted claim's badge FAIL, never PASS;
`--min-strength` gates it like `check`, and `watch` reports a weak
PASS as FAIL too. The badge is only as honest as the last run that
wrote it — its title carries that run's date, and
`showproof badge claim.json --check .showproof/badge.svg
--no-history` re-runs the claim in CI and exits 1 if the committed badge is stale or
mismatched, older than `--badge-max-age-seconds N`, or hand-edited
(`--check` cannot combine with `-o`). Never edit a badge by hand;
regenerate it. Audit rules:
[reference](docs/reference.md#badge-auditing).

Every `check`, `verify-dir`, and `badge` run appends its verdict
to `.showproof/history.jsonl` in the current directory (`fix`
appends its after-fix verdict, `watch` verdict changes;
`--no-history` opts out). `showproof log` prints recent verdicts;
`showproof log --trend` diffs the latest run against the previous
— REGRESSED, FIXED, REMOVED, ADDED, STILL FAILING checks, a
checks-passed-% sparkline, pass rate, streak, and FLAKY checks —
with verdicts recomputed from the recorded check list, so a
hand-edited PASS shows FAIL. `showproof log --fail-on-regression`
gates CI on regressions, removals, strength drops, a gate lowered
below the old bar, a broken chain, or a latest FAIL.
`showproof compare OLD NEW` does the same diff for receipts that
travel (bundle dirs or `receipt.json` files), running nothing;
its gate exits 1 on a strength gate lowered or removed below the
old bar, and 2 when a receipt cannot be trusted (for example a
`receipt_version` that is not exactly `1`). MCP
`showproof_compare`'s plain `ok`/`isError` mirror that gate.
History is tamper-evident: each verdict is sealed into a hash
chain, so editing, deleting, or reordering runs breaks
`showproof log --verify-chain`. A green badge plus a log entry
from today is proof; a green badge with no recent log entry is a
story. Audit, trend, compare, chain, SARIF, and markdown details:
[reference](docs/reference.md#history-trend-compare-chain-reports)
and [docs/chain.md](docs/chain.md).

## Integrations: CI, pre-commit, MCP, agent skill

- **GitHub Actions**: a composite action (`action.yml`) installs
  showproof, verifies a claim or a claims directory, writes the
  verdict to the job summary, and uploads the evidence bundle as an
  artifact — including on FAIL, which is when you want to look.
- **pre-commit**: `showproof-check` blocks commits whose staged
  claims FAIL; `showproof-lint` warns on weak proof without running
  anything.
- **MCP**: `showproof-mcp` is a stdio MCP server exposing six
  tools —
  `showproof_check`, `showproof_prove` (full route, gate 80 by
  default, tool-written receipt), `showproof_fix`,
  `showproof_lint`, `showproof_explain`, `showproof_compare`
  (the last three run
  nothing, so they are safe on untrusted claims/receipts). Point
  your MCP client at the `showproof-mcp` command with no arguments
  (`showproof-mcp --help` / `--version` print and exit 0 without
  serving, any other argument is a usage error, exit 2); this
  repo's `.mcp.json` is a working example.
- **Agent skill**: `skills/showproof/SKILL.md` (agentskills.io
  format, slim core + `recipes/` per task type) puts the agent
  under orders: write a claim, run the check, no PASS receipt, no
  "done."

Copy-paste configs for all of these: [docs/integrations.md](docs/integrations.md).

## Security warning

**A claim file is code.** `command` checks run through your shell
with your permissions, and `url` checks fetch whatever they name.
Only run showproof on claims you wrote or have read first. Never
verify an untrusted claim to "see if it's safe" — running it is
the unsafe part. Treat claim files like Makefiles. To inspect one
safely: `showproof explain claim.json` or `showproof check
claim.json --dry-run` (both run nothing), then `showproof check
claim.json --no-commands` to verify the other evidence with
command checks and screenshot url capture blocked and failing, and
`url` checks fetching public addresses only. See
[SECURITY.md](SECURITY.md).

## Honest limits

- showproof verifies the checks you wrote. Weak checks mean weak
  proof. A file-exists check on an empty stub passes. Write checks
  that would fail if the work were fake: `contains`, `min_bytes`,
  real commands, not-blank images.
- It proves the artifact matched the claim at check time. It does
  not judge taste, correctness beyond your checks, or whether the
  agent wrote the checks honestly. Read the claim.
- Benefit is not demonstrated. Earlier A/B runs tied on product
  quality; the benefit-frozen campaign found the skill arm behind
  (correct 2/37 vs 10/37, median tokens 38,806 vs 7,054) with
  harness artifacts that have since been fixed in code but not
  rerun. Until a frozen rerun, treat showproof as a receipt
  mechanism, not a proven quality or cost improvement. See
  [docs/ab-results.md](docs/ab-results.md).
- `fix` only touches measurable video problems: silence, loudness,
  caption placement, framing, and score checks. SFX choice and
  timing taste, pacing feel, and hook strength are not measurable,
  so they are not fixed and not claimed. The fixed file is a new
  file. Compare before and after yourself before shipping it.
- Blank detection is pixel statistics (stdev and contrast-weighted
  coverage), not understanding. A screenshot of the wrong page can
  pass the image check. Look at the bundle.
- YAML support is a practical subset: maps, lists, inline values,
  and block scalars. It is not full YAML. Anchors and aliases,
  tags, merge keys, and multiple documents are an error naming the
  line, never silently read as literal text. JSON always works.
- Video checks need `ffprobe`. Without it they FAIL rather than
  guess.
- Document checks read extracted text, not layout. A scanned-image
  PDF with no text layer FAILS the contains test. Page counts are
  only proven when they are known; unknown pages FAIL instead of
  guessing.

## Rules the skill enforces

- No "done" without a PASS receipt attached.
- Checks must prove the claim, not decorate it.
- Visual work needs visual evidence in the bundle, viewed by the agent.
- FAIL means fix the work and re-run, never weaken the check to
  pass. For video, `showproof fix` does the measurable part of
  that loop; the re-check still has to PASS before "done."

## FAQ

**Is it on PyPI?** Not yet. The repo is public, but the package is
not on PyPI. Install from a checkout (see [Install](#install)).
`pip install showproof` will not give you this project today.

**If the agent writes its own checks, can't it write weak ones?**
Yes. That is the biggest hole, and no tool fully closes it.
showproof pushes back in three ways: `lint` flags proof that would
pass on fake work, every verdict carries a proof-strength score,
and the skill forbids weakening checks to pass. The strongest
setup is simple: you write or review the claim, and the agent only
runs it.

**Isn't this just tests?** Tests prove code behaves. showproof
proves the claimed artifact exists and is real: the screenshot is
not blank, the video has audio, the file contains what was
claimed, and the evidence is fresh. It runs your tests too, as a
`command` check.

**PASS means the work is good, right?** PASS means the evidence
matches the checks you wrote, at check time. It does not judge
taste or correctness beyond those checks. Weak checks, weak proof.

**Is it safe to run a claim someone sent me?** No. A claim file is
code (see [Security warning](#security-warning)). Inspect first
with `explain` / `--dry-run`, which run nothing.

More, including vs an LLM judge, offline use, faked evidence, and
what it cannot check: [docs/faq.md](docs/faq.md).

## Docs

- [docs/install.md](docs/install.md) — install the CLI + skill on
  any AI runtime, confirm the agent uses it, update/uninstall
- [docs/recipes.md](docs/recipes.md) — majority recipes: code,
  document/report, research citations, everyday file jobs, visual
  work (UI/animation/chart viewing loop)
- [docs/claim-format.md](docs/claim-format.md) — every check type
  and field
- [docs/reference.md](docs/reference.md) — edge details moved out
  of this README: doctor preflight, lint/interrogate depth,
  strength anti-padding and gate rules, safe mode, fix caps,
  parallel/watch internals, badge/history auditing
- [docs/ab-results.md](docs/ab-results.md) — A/B runs with and
  without showproof, ties and losses included
- [docs/scaffold.md](docs/scaffold.md) — `init --from`: measure an
  artifact into a claim; `init --suggest`: pick a template
- [docs/integrations.md](docs/integrations.md) — GitHub Actions,
  pre-commit, MCP, agent skill
- [docs/completions.md](docs/completions.md) — bash/zsh/fish
  completions
- [docs/chain.md](docs/chain.md) — tamper-evident history chain:
  `log --verify-chain`, signing, honest limits
- [docs/faq.md](docs/faq.md) — honest answers, including the weak
  spots
- [docs/architecture.md](docs/architecture.md) — module map, check
  types, trust boundaries, safe mode, and time/token cost notes
- [docs/light-mode.md](docs/light-mode.md) — `check --light`:
  tiny low-risk check, exactly 2 checks, red/green verified,
  gate 50, not full proof, honest loopholes
- [examples/README.md](examples/README.md) — four example claims,
  demo, fix demo
- [SECURITY.md](SECURITY.md) · [CONTRIBUTING.md](CONTRIBUTING.md) ·
  [CHANGELOG.md](CHANGELOG.md)

## License

MIT — see [LICENSE](LICENSE).
