![showproof — receipt, not promise](assets/banner.png)

# <img src="assets/icon.png" width="40" alt="showproof PASS stamp icon"> showproof

**Receipt, not promise.** Your AI agent says "done." showproof makes it
prove it.

showproof is a checker/referee, not a maker: the agent builds, showproof
verifies real evidence — files, tests, numbers, screenshots, video — and
returns a PASS/FAIL receipt. FAIL means the agent fixes its work and
rechecks. No PASS receipt, not done.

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
[Claim format](docs/claim-format.md) · [Scaffold](docs/scaffold.md) ·
[Integrations](docs/integrations.md) ·
[Completions](docs/completions.md) · [Chain](docs/chain.md) ·
[FAQ](docs/faq.md) · [Contributing](CONTRIBUTING.md)

The agent writes a claim — what it says it did, plus machine-checkable
checks. showproof verifies every check against real evidence: files and
hashes, commands actually run, screenshots proven not blank, video
frames extracted, URLs fetched. You get a PASS/FAIL verdict and an HTML
evidence bundle you can look at. FAIL exits 1, so an agent or CI
pipeline cannot claim done on a lie.

For video, it closes the loop: `showproof fix` takes a failing
video claim, fixes the measurable problems (dead air, loudness,
caption placement, framing), and re-proves the result. Verify,
fix, re-verify — the receipt covers both sides.

## Quickstart (60 seconds)

From a checkout of this repo (public beta, not yet on PyPI, so there
is no `pip install showproof` yet — install from source):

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
git clone <showproof-repo-url> showproof; Set-Location showproof
python -m venv .venv
.venv\Scripts\python.exe -m pip install .
.venv\Scripts\showproof.exe doctor
.venv\Scripts\showproof.exe check examples/01-code-task.claim.json
```

Calling the venv binaries directly always works, including when
PowerShell execution policy refuses `Activate.ps1` ("running
scripts is disabled"); activation is optional.

(A venv because Debian/Ubuntu system Python refuses bare
`pip install .` under PEP 668 — `pip install --user .` and running
`./install.sh` outside a venv do not bypass PEP 668 either. Use an
activated venv, or `pipx install .` if you have pipx; inside an
existing venv, plain `pip install .` is fine.)

Then watch it catch a lie. The demo makes the identical claim twice —
once with fake evidence (black, silent video; blank frame; empty
captions), once with real evidence:

```bash
cd examples/demo && ./demo.sh   # POSIX/Git Bash; fake FAILs 0/5 (exit 1), real PASSes 5/5 (exit 0)
```

Now your own claim:

```bash
cd ../..                        # back to the repo root (demo left you in examples/demo)
showproof init claim.json       # starter claim full of REPLACE_ME placeholders
showproof check claim.json      # FAILs until every placeholder is real evidence
```

That first FAIL is the point: the starter claim is deliberately
unprovable until you point it at real files, a real test command,
and a real screenshot. Replace the placeholders, re-run, and only a
PASS (exit 0) means done. Needs Python 3.10+; `ffmpeg`/`ffprobe`
unlock the video/audio checks (`showproof doctor` tells you).

## Demo: catch the lie

<img src="examples/demo/demo.gif" alt="Terminal demo: the fake claim FAILs 0/5, the identical claim with real evidence PASSes 5/5" width="270">

Same claim, same checks, two agents. The fake one's evidence is
synthetic junk; showproof FAILs it 0/5 with the reason per check.
The honest one's evidence is real; PASS 5/5. Reproduce it yourself
with `./demo.sh` in [examples/demo](examples/demo/README.md), or see
the video fix loop end to end (FAIL → fix → PASS) in
[examples/fix-demo](examples/fix-demo/README.md).

## Before / after

Before: agent says *"Built the landing page, tests pass, screenshot
attached."* You open it. Blank page. Tests never ran.

After, the same claim checked against reality:

```bash
showproof check claim.json --bundle evidence/
```

```
Receipt for: Build the landing page
  [FAIL] file: index.html: file does not exist: index.html (0ms)
  [FAIL] command: python3 -m unittest discover -s tests: exit code 1,
         want 0; last stderr line: ImportError: Start directory is not
         importable: 'tests' (167ms)
  [FAIL] image: shot.png: image does not exist: shot.png (0ms)
Verdict: FAIL (0/3 checks passed, 167ms check time)
Proof strength: 59/100 (moderate)
This FAIL does not prove the work is wrong everywhere — only that the checks above did not pass as written.
Not done. Fix the failing checks, then re-run showproof.
Evidence bundle: evidence/index.html
```

Exit code 1. Not done, and now nobody has to argue about it. When the
work is real, the same command prints:

```
Receipt for: Build the landing page
  [PASS] file: index.html: evidence verified (0ms)
  [PASS] command: python3 -m unittest discover -s tests: evidence
         verified (386ms)
  [PASS] image: shot.png: evidence verified (796ms)
Verdict: PASS (3/3 checks passed, 1.18s check time)
Proof strength: 59/100 (moderate)
Does not prove:
  - Proof strength is moderate (59/100): the checks are real, but they leave room a stronger claim would close.
  - Command checks prove the command ran and matched as asserted, not behaviour beyond what it exercised.
  - Visual checks prove pixels and dimensions as asserted, not that the design is good or any text in the image is correct (no OCR).
  - This PASS covers only the checks listed, at the time they ran; anything not checked is not proved.
Evidence bundle: evidence/index.html
```

The bundle is one HTML page: a PASS/FAIL verdict banner, one card per
check, and the actual evidence embedded — screenshots, extracted
frames, contact sheets, file hashes, command output. Dark mode and
print styles included, no external assets. Proof you can look at, not
a promise. The bundle also contains `receipt.json` (machine-readable)
and `receipt.md` (paste-ready markdown).

## Install

From a checkout of this repo (not yet on PyPI — `pip install
showproof` will not get you this project today):

POSIX, inside a venv:

```bash
python3 -m pip install .            # or: pipx install .
python3 -m pip install ".[yaml]"    # optional: PyYAML, only used by the MCP
                         # builtin-fallback verifier if the engine
                         # cannot be imported
./install.sh                        # fallback installer in the checkout
                         # root; run it inside an activated venv
                         # (--yaml optional; --from-pypi refuses
                         # until showproof is actually published)
```

Windows (PowerShell; same Store-stub warning as the quickstart —
probe `python --version`, else `py -3 --version`; `install.sh`
is POSIX/Git Bash only):

```powershell
.venv\Scripts\python.exe -m pip install .
.venv\Scripts\python.exe -m pip install ".[yaml]"
.venv\Scripts\showproof.exe doctor
```

Python 3.10+, no runtime dependencies. The build backend is
setuptools>=77 (the floor in `pyproject.toml`; setuptools ≥ 77 —
older rejects the PEP 639 license metadata), which pip's build
isolation downloads on first source install — that step needs
network. `--no-build-isolation` is the offline source route only
when setuptools>=77 is already in the venv (Windows:
`.venv\Scripts\python.exe -m pip install --no-build-isolation .`);
without it, offline source install cannot build. A prebuilt wheel
needs neither: install it with `--no-index --force-reinstall` and
the exact wheel filename (see [docs/install.md](docs/install.md));
that route is fully offline. YAML claims are read by a
built-in subset parser, installed extra or not: the same claim file
must mean the same thing on every machine, so claim loading never
delegates to PyYAML. Video/audio checks and blank-image detection
require `ffmpeg`/`ffprobe` and FAIL without them rather than
skipping; everything else is pure standard library.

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

Agent skill: `skills/showproof/SKILL.md` is a slim core (hard rules
+ routing) with per-task detail in `skills/showproof/recipes/`
(code/document/visual/video/checks/workflow/commands), read only
for the task type — one agentskills.io-format skill that Claude Code, Codex, Cursor, Copilot, Gemini
CLI, OpenCode, and Muse all read. Copy that folder into your agent's
skills directory (`.agents/skills/` for most, `.claude/skills/` for
Claude Code) and the agent is under orders: no PASS receipt, no "done."

## The claim

```json
{
  "task": "Build the landing page",
  "claim": "Page exists with hero and CTA, tests pass, screenshot is not blank",
  "max_age_seconds": 3600,
  "checks": [
    {"type": "file", "path": "index.html", "min_bytes": 2000,
     "contains": ["Get started with your free trial",
                  "Pricing plans for every team"],
     "not_contains": ["TODO", "Lorem ipsum"]},
    {"type": "command",
     "command": "python3 -m unittest discover -s tests",
     "expect_exit": 0, "min_tests_passed": 42,
     "max_tests_skipped": 0, "stderr_contains": "Ran 42 tests",
     "stderr_not_contains": ["FAILED", "Traceback"]},
    {"type": "screenshot", "url": "http://localhost:8000/",
     "path": "evidence/landing.png",
     "viewports": [{"name": "desktop", "width": 1280, "height": 800},
                   {"name": "mobile", "width": 390, "height": 844}],
     "require_text": ["Get started with your free trial"],
     "no_console_errors": true, "no_horizontal_overflow": true,
     "no_clipped_elements": true, "no_overlap": true,
     "not_blank": true, "min_width": 390,
     "no_edge_clipping": true, "max_empty_band_ratio": 0.2}
  ]
}
```

On Windows the claim's command head is `python`, not `python3`
(the Microsoft Store stub): `"command": "python -m unittest
discover -s tests"`, or the venv interpreter with forward
slashes, `".venv/Scripts/python.exe -m unittest discover -s
tests"` — a lone `\` inside a JSON string is an invalid escape.
Claims generated by `showproof init`/`draft-claim` already use
the right head for the OS they were generated on.

YAML claims work too. Relative paths resolve against the claim file,
not your shell. Unknown fields are an error: a typo must fail loudly,
not quietly weaken the proof. Add `"$schema": "../claim.schema.json"`
(adjust the path) and your editor autocompletes all 15 check types and
flags typos as you type. Full reference:
[docs/claim-format.md](docs/claim-format.md).

### Reuse a proof suite with `include`

Teams should not copy-paste the same checks into every claim. A claim
file can include other claim files; their checks merge in (included
first, then your own), so a shared base suite is written once:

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

Include paths resolve relative to the including file, and each
included check's relative paths resolve relative to the file that
declared it — a suite in `shared/` keeps working wherever it is
included from. Included checks are labelled with their suite in the
verdict (`[base.claim] artifact exists`). Includes nest; cycles are an
error naming the chain; including the same file twice merges it once.
A claim may consist of includes alone. See
`examples/04-composed-task.claim.json`.

## Check types

| Type | Proves | Evidence recorded |
|---|---|---|
| `file` | Exists, size bounds, contains / not-contains, sha256 match | Bytes, sha256 |
| `command` | Command runs, exit code, stdout/stderr contains and not-contains (`stdout_not_contains`/`stderr_not_contains`, lookalike spellings folded), test-count bounds (`min_tests_passed`/`max_tests_skipped` from the runner summary — exit 0 with zero tests run fails; summary provenance verified, wrapper/custom declared with `expect_runner`) | Exit code, output tails, test counts, `tests_provenance` |
| `git` | Clean tree, branch, HEAD contains claimed commit, changed-file cap | Status porcelain, HEAD sha, branch |
| `image` | Exists, dimensions, not blank (stdev + contrast-weighted content coverage); format lies and leading/polyglot or trailing/polyglot data FAIL | Size, format, colour-profile signature, sha256, bundle copy |
| `screenshot` | Screenshot file — or `url` captured via headless Chromium — sized and not blank | Dimensions, luma stdev, sha256, browser, bundle copy |
| `video` | Duration, displayed resolution (SAR + rotation, not coded pixels), audio stream, frame not blank; a container/extension lie, an edit list presenting past the container span, or a slideshow duplicated into a fast container claiming `min_fps` FAILs | Codec, duration, HDR flag, subtitle count, effective fps, extracted frame |
| `video-score` | slopgone slop score at or above `min_score` (vendored engine built in; real slopgone optional/preferred for the default speech profile; `profile: "sfx"` always uses the vendored engine, so an external engine can never silently score it as speech; `profile: "sfx"` for declared SFX-only/restrained work, where intentional silence is not dead air; missing/stub subtitles, HDR colour, a container/extension lie, a materially black/frozen or provably static picture, and over-long edit lists cap below post-ready; duplicated-frame/VFR frame-rate disguises, interlaced-tagged-progressive, extreme SAR stretch and proven colour-range mis-tags warn; declared speech with a flat envelope and spectral centroid — a tone, pad or steady noise bed — caps at 64, a test-pattern picture caps below post-ready, and a flat continuous bed under `sfx` caps at 64) | Score, profile, captions source, effective fps, envelope/centroid variation, saturation/colour census, per-check detail |
| `diff` | Two images match (`max_mean_diff`, `max_changed_fraction`) or visibly changed (`min_mean_diff`, `min_changed_fraction`) | Mean/max diff, changed fraction, dimensions, diff image in bundle |
| `audio` | Audio exists, duration, not silent, loudness in LUFS bounds, taste bounds (silence ratio, event density, ending spike — decoded at 32kHz, so high bells/crickets count) | Codec, duration, peak dB, integrated LUFS |
| `url` | HTTP status, body contains / not-contains (charset decoded as a browser reads the label; a malformed response header line fails closed), final-response headers (`expect_headers` exact values, `not_expect_headers` absent) | Status, final URL, body excerpt, observed claimed headers |
| `json` | Parses, dot-path key exists / equals / contains | Observed value |
| `text` | Contains, regex, minimum length | Length, excerpt, regex result |
| `document` | PDF/DOCX/XLSX/MD/TXT displayed text contains (hidden text excluded; DOCX `altChunk` and PDF ToUnicode-decoded text included), page bounds, `min_length` over unique content (repeated copied sentences/lines count once), completeness (sections in order, title, min_words, no_placeholders, tables non-empty; same fields on `text`) | Format, pages, text/unique length, excerpt, sha256, bundle copy |
| `data` | CSV/JSON/JSONL parses, min rows, required columns, no nulls in named columns, column types; SQLite read-only SELECT with bound params, row bounds, scalar `equals` (credential columns masked) | Format, rows, columns, per-column null counts, query + sample rows (sqlite), sha256, bundle copy |
| `archive` | Zip/tar package contains claimed members, no forbidden/unsafe members (nested archives scanned too), contents verify (never extracted) | Format, member list + sizes, counts, uncompressed total, sha256 |

### Screenshot checks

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

### Archive and response-header checks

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
Full fields: [docs/claim-format.md](docs/claim-format.md).

## Use

```bash
showproof --version                                # print version, exit 0
showproof doctor                                   # tool readiness check
showproof doctor --claim claim.json                # preflight: only the
                                                   # tools this claim needs
                                                   # (required vs degraded)
showproof init claim.json                          # starter claim (refuses to
                                                   # overwrite; --force replaces;
                                                   # claim.yaml writes YAML)
showproof init other.json --template code          # code|video|web|api|document|data
showproof init claim.json --suggest                # pick template from repo signals / past claim, prints why
                                                   # strong checks, fail until real
showproof init final.claim.json --from out/final.mp4 \
    --task "Rendered the final short"              # scaffold: measure a real
                                                   # artifact into bounds with
                                                   # slack (docs/scaffold.md)
showproof draft-claim --out claim.json             # draft a claim from the
                                                   # git diff (deterministic,
                                                   # no LLM; fill REPLACE_ME
                                                   # before it can pass;
                                                   # --repo DIR, --base REF,
                                                   # --task TEXT, --force)
showproof check claim.json --bundle evidence/      # verify + HTML bundle
showproof fix claim.json                           # video claim FAILs?
                                                   # (--json, --bundle DIR
                                                   # for the after-fix report)
                                                   # fix measurable issues,
                                                   # re-check, before/after
showproof check claim.json --json                  # machine-readable verdict
showproof check claim.json --jobs 4                # parallel checks (see below)
showproof check examples/01-code-task.claim.json   # a passing example
showproof verify-dir claims/                       # every *claim*.json/yaml in a
                                                   # dir must PASS (that naming is
                                                   # discovery; proof.json is not
                                                   # found, claim.json is)
showproof verify-dir examples                      # all four examples PASS in a
                                                   # fresh clone (ffmpeg needed)
showproof verify-dir claims/ --no-commands         # safe mode for an untrusted
                                                   # claims dir: blocked checks
                                                   # FAIL, never execute (exit 1)
showproof check claim.json --junit reports/junit.xml   # JUnit XML for CI
showproof check claim.json --sarif reports/showproof.sarif
                                                   # SARIF 2.1.0 for
                                                   # GitHub code scanning
showproof check claim.json --github-summary        # markdown table for
                                                   # $GITHUB_STEP_SUMMARY
                                                   # (stdout when unset)
showproof check claim.json --markdown              # copy-paste markdown
                                                   # receipt for PR/chat
showproof pr-comment evidence/receipt.json --dry-run
                                                   # sticky PR receipt
                                                   # comment markdown
showproof pr-comment evidence/receipt.json --repo owner/repo --pr 42
                                                   # post/update it
                                                   # (--api-url for GHES;
                                                   # token $GITHUB_TOKEN)
showproof check claim.json --markdown --bundle evidence/
                                                   # + embedded evidence
                                                   # image links
showproof check claim.json --compact               # token-cheap receipt:
                                                   # one-line verdict +
                                                   # strength; FAIL lists
                                                   # only failed checks
showproof check claim.json --token-saver           # save tokens from
                                                   # repetition only:
                                                   # lint first, cached
                                                   # checks, compact
                                                   # failure-only stdout,
                                                   # full receipt saved
                                                   # (SHOWPROOF_TOKEN_SAVER=1
                                                   # makes it the default)
showproof check claim.json --receipt-out r.json    # full JSON receipt
                                                   # to r.json; stdout
                                                   # stays compact with
                                                   # --token-saver/--compact
showproof check claim.json --since receipt.json    # delta receipt: compact
                                                   # verdict + only checks
                                                   # changed since prior
                                                   # receipt.json
showproof explain claim.json                       # plain-language: what
                                                   # will be verified, what
                                                   # could fail. Runs
                                                   # NOTHING — safe on an
                                                   # untrusted claim
showproof check claim.json --dry-run               # list checks that
                                                   # would run; executes
                                                   # and writes nothing,
                                                   # no verdict (not PASS)
showproof check claim.json --no-commands           # safe mode: command
                                                   # checks and screenshot
                                                   # url capture FAIL
                                                   # blocked, never execute;
                                                   # url checks fetch public
                                                   # addresses only; other
                                                   # checks still run
showproof check claim.json --max-age-seconds 3600  # evidence older than
                                                   # 1h FAILs as stale
showproof check claim.json --min-strength 80       # FAIL (exit 1) if proof
                                                   # strength scores < 80,
                                                   # even if checks pass
showproof badge claim.json -o .showproof/badge.svg # SVG verdict badge
                                                   # (-o/--output; stdout
                                                   # without it;
                                                   # --min-strength N gates
                                                   # it like check; --label
                                                   # TEXT renames the left
                                                   # side, non-blank,
                                                   # max 1000 chars;
                                                   # --no-commands = safe mode,
                                                   # blocked checks badge FAIL)
showproof badge claim.json --check .showproof/badge.svg
                                                   # audit committed badge:
                                                   # re-run claim, exit 1 if
                                                   # badge is stale/mismatched
                                                   # (--badge-max-age-seconds
                                                   # N caps badge age;
                                                   # --json for machines)
showproof log                                      # recent verdicts
                                                   # (-n/--limit N, default 10)
showproof log --trend                              # latest run vs previous:
                                                   # regressions, fixes,
                                                   # removed/added checks,
                                                   # flaky checks,
                                                   # checks-passed-% trend
showproof log --fail-on-regression                 # CI gate: exit 1 if a
                                                   # check regressed/was removed,
                                                   # strength dropped, the
                                                   # strength gate was lowered/
                                                   # removed below the old bar,
                                                   # the chain is broken, or
                                                   # latest verdict is FAIL
showproof log --verify-chain                       # tamper-evident chain:
                                                   # exit 1 if a recorded
                                                   # verdict was edited,
                                                   # deleted, inserted, or
                                                   # reordered
showproof compare before/ after/                   # diff two receipts
                                                   # (bundle dirs or
                                                   # receipt.json files):
                                                   # regressed/fixed/
                                                   # removed/added checks;
                                                   # runs nothing
showproof compare base/ pr/ --fail-on-regression   # CI gate over two
                                                   # bundles: exit 1 on
                                                   # regression/removal/
                                                   # strength drop/gate
                                                   # lowered/new FAIL, 2 if
                                                   # the diff cannot be
                                                   # trusted
showproof lint claim.json                          # warn on weak proof,
                                                   # runs nothing, exit 1
                                                   # on warnings/errors
                                                   # (e.g. REPLACE_ME)
showproof lint claim.json --min-strength 80        # + exit 1 below 80,
                                                   # even with no warnings
showproof interrogate claim.json                   # attack the claim in
                                                   # a temp copy: mutate
                                                   # evidence, fake-runner
                                                   # + weak-bound analysis;
                                                   # exit 1 on false-PASS
                                                   # risk, originals safe
showproof watch claim.json                         # re-verify on every
                                                   # evidence change,
                                                   # verdict changes only
showproof watch claim.json --interval 0.5          # poll mtimes faster
                                                   # (default 2s)
showproof watch claim.json --no-commands           # safe mode: blocked checks
                                                   # FAIL on every re-run,
                                                   # watching continues
showproof watch claim.json --min-strength 80       # weak PASS reports FAIL
                                                   # on every re-run; Ctrl-C
                                                   # still exits 0
```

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

### Proof strength (0-100)

Every verdict and lint run scores how hard the claim is to fake, from
0 to 100. The score has five parts:

- coverage, 25 points: how many checks there are, and how many
  different types
- specificity, 30 points: exact needles, hashes, exact values, real
  file sizes
- visual evidence, 15 points: screenshots, images, video frames
- freshness, 10 points: a `max_age_seconds` limit, so old evidence
  does not count as new work
- command meaningfulness, 20 points: a real test or build command,
  not `echo`

Under 50 is **weak**. Weak proof is warned about everywhere, even on a
PASS, because "the file exists" proves almost nothing. 50-74 is
moderate, 75-89 is strong, and 90+ is excellent. The score and the
per-part breakdown are in `--json` output and in the bundle's
`receipt.json` as `proof_strength`, with concrete suggestions for
raising it. Scoring is static analysis of the claim. It runs nothing.

When the score is under 80, the receipt also suggests the single
next check that would raise it most, for example
`next:add-command-test~+15`. It does the same when one part is weak
(under 40% of its max) even if the total is above 80. The estimate is
kept conservative, so it does not overpromise. The suggestion is also
in JSON as `proof_strength.next_best`, and in the compact receipt as
`next_best`. At 80+ with no weak part, it stays silent.

Every receipt also says what it does **not** prove. Look for
`non_claims` in `receipt.json` and `--json`, or the "Does not prove:"
list on the terminal, in `receipt.md`, in the bundle page, and in the
GitHub summary. The lines come from the shape of the claim: which
check types are present or missing, which fields were asserted, the
strength band, and where the claim came from, if it says. For
example: test counts without a verified runner do not prove the tests
are meaningful. A video score judges technical quality, not whether
the content is accurate or the speech is clear. A fetched URL proves
the page responded, not that it is correct or will stay up. A file
existing does not prove what is inside it. A FAIL receipt says the
short version: it does not prove the work is wrong everywhere, only
that the checks did not pass as written.

Padding does not raise the score. Coverage is weighted by how much
substance each check has, so existence-only checks count for a
fraction. Re-running the same test runner with different flags counts
as one check. Specificity decays across many small pins. Visual
credit scales with the dimensions asserted. A claim still carrying
`REPLACE_ME` placeholders is capped weak. Some things earn nothing:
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

By default the score is advisory. A weak claim that passes still
exits 0. `--min-strength N` (0-100) turns the score into a gate.
Below N, the verdict is FAIL with exit code 1, even when every check
passed. The gate works on `check`, `verify-dir`, `lint`, `fix`,
`badge`, and `watch`:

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
`fix`, `verify-dir` (every claim in the directory; exit 1 if any is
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

### Fix loop (video)

`showproof fix claim.json` is for claims with `video`,
`video-score`, or `audio` checks. The fix engine is vendored into
showproof, so it works from a plain install. A real slopgone install
(importable, or on PATH) is optional, and preferred when present.

Fix runs the claim first. If it already PASSes, fix says so and
changes nothing, unless a claimed video carries dead air that no
check caught. That dead air is still cut. If the claim FAILs on a
measurable video problem, such as dead air, loudness off target,
captions outside the safe zone, or wrong framing, fix repairs it
through the slopgone engine. It writes `<name>.fixed.mp4` beside the
original, rewrites the claim to point at the fixed file
(`<claim>.fixed.json`), re-runs the checks, and reports the
before/after verdict and score.

The original file is never overwritten, so the before receipt stays
honest. That also means re-checking the original `claim.json` still
FAILs after a successful fix. From then on, verify the fixed work
with `showproof check claim.fixed.json`. The fix output says so.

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

### Parallel checks + timing

Checks run one at a time by default. `--jobs N` runs up to N checks
at once. It works on `check`, `fix`, `verify-dir`, `watch`, and
`badge`. In MCP it is `jobs`, and in Python it is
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

### Watch mode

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

### Shell completions

```bash
mkdir -p ~/.local/share/bash-completion/completions
showproof completions bash > ~/.local/share/bash-completion/completions/showproof
mkdir -p ~/.zsh/completions   # and put this dir on your zsh fpath
showproof completions zsh  > ~/.zsh/completions/_showproof
mkdir -p ~/.config/fish/completions
showproof completions fish > ~/.config/fish/completions/showproof.fish
```

Generated from the installed CLI, so subcommands, flags, choice values
(`--template code|video|…`), and claim files always complete correctly.
The script also completes the `showproof-precommit` /
`showproof-precommit-lint` entry points and `showproof-mcp`
(terminal `--help`/`--version` only; no arguments serve).
Regenerate after upgrading.
Setup details per shell: [docs/completions.md](docs/completions.md).

## Badge + history

`showproof badge claim.json -o .showproof/badge.svg` runs the claim and
writes a shields-style SVG: green `PASS 3/3`, red `FAIL 1/3`. Commit it
and put it in your README:

```markdown
![showproof](.showproof/badge.svg)
```

Exit code mirrors the verdict; `--exit-zero` for badge-update CI steps
that must commit a red badge too. For an untrusted claim add
`--no-commands`: blocked checks FAIL without executing, so the
badge reads FAIL, never PASS. The badge is only as honest as the
last run that wrote it — its SVG title carries the date that run
was checked, so a stale badge shows its age; generate it in CI or
right before committing, never by hand. To gate a committed badge
in CI, `showproof badge claim.json --check .showproof/badge.svg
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
truncation. Details and honest limits: [docs/chain.md](docs/chain.md).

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
recipe: [docs/integrations.md](docs/integrations.md).

`--markdown` prints only the receipt — verdict, task, check table,
evidence links, claim hash — ready to paste into a PR description or
chat. It works on `verify-dir` too (one combined receipt).

## Integrations: CI, pre-commit, MCP, agent skill

- **GitHub Actions**: a composite action (`action.yml`) installs
  showproof, verifies a claim or a claims directory, writes the
  verdict to the job summary, and uploads the evidence bundle as an
  artifact — including on FAIL, which is when you want to look.
- **pre-commit**: `showproof-check` blocks commits whose staged
  claims FAIL; `showproof-lint` warns on weak proof without running
  anything.
- **MCP**: `showproof-mcp` is a stdio MCP server exposing five
  tools for agents that prefer tool calls over shell:
  `showproof_check` (verify a claim file or inline claim),
  `showproof_fix` (repair measurable video failures, then re-check;
  `claim_path` required, originals never overwritten),
  `showproof_lint` (warn on weak proof without running anything),
  `showproof_explain` (say what each check will verify and how
  it could fail, also running nothing — safe on untrusted claims),
  and `showproof_compare` (diff two receipts/bundles, also running
  nothing — safe on untrusted receipts).
  Point your MCP client at the `showproof-mcp` command (no
  arguments; `showproof-mcp --help` / `--version` print and exit
  0 without serving, any other argument is a usage error, exit
  2); this repo's `.mcp.json` is a working example.
- **Agent skill**: `skills/showproof/SKILL.md` (agentskills.io
  format, slim core + `recipes/` per task type) puts the agent under orders: write a claim, run the check,
  no PASS receipt, no "done."

Copy-paste configs for all of these: [docs/integrations.md](docs/integrations.md).

## Security warning

**A claim file is code.** `command` checks run through your shell with
your permissions, and `url` checks fetch whatever they name. Only run
showproof on claims you wrote or have read first. Never verify an
untrusted claim to "see if it's safe" — running it is the unsafe part.
Treat claim files like Makefiles. To inspect one safely: `showproof
explain claim.json` or `showproof check claim.json --dry-run` (both
run nothing), then `showproof check claim.json --no-commands` to
verify the other evidence with command checks and screenshot url
capture blocked and failing, and `url` checks fetching public
addresses only. See [SECURITY.md](SECURITY.md).

## Honest limits

- showproof verifies the checks you wrote. Weak checks mean weak
  proof. A file-exists check on an empty stub passes. Write checks
  that would fail if the work were fake: `contains`, `min_bytes`,
  real commands, not-blank images.
- It proves the artifact matched the claim at check time. It does
  not judge taste, correctness beyond your checks, or whether the
  agent wrote the checks honestly. Read the claim.
- `fix` only touches measurable video problems: silence, loudness,
  caption placement, framing, and score checks. SFX choice and
  timing taste, pacing feel, and hook strength are not measurable,
  so they are not fixed and not claimed. The fixed file is a new
  file. Compare before and after yourself before shipping it.
- Blank detection is pixel statistics (stdev and contrast-weighted
  coverage), not understanding. A screenshot of the wrong page can
  pass the image check. Look at the bundle.
- YAML support is a practical subset: maps, lists, inline values,
  and block scalars. It is not full YAML. Anchors and aliases, tags,
  merge keys, and multiple documents are an error naming the line,
  never silently read as literal text. JSON always works.
- Video checks need `ffprobe`. Without it they FAIL rather than
  guess.
- Document checks read extracted text, not layout. A scanned-image
  PDF with no text layer FAILS the contains test. Page counts are
  only proven when they are known, from the PDF page tree or DOCX
  metadata. Unknown pages FAIL instead of guessing.

## Rules the skill enforces

- No "done" without a PASS receipt attached.
- Checks must prove the claim, not decorate it.
- Visual work needs visual evidence in the bundle, viewed by the agent.
- FAIL means fix the work and re-run, never weaken the check to pass.
  For video, `showproof fix` does the measurable part of that loop;
  the re-check still has to PASS before "done."

## FAQ

**Is it on PyPI?** Not yet. The repo is public, but the package is
not on PyPI. Install from a checkout (see [Install](#install)).
`pip install showproof` will not give you this project today.

**If the agent writes its own checks, can't it write weak ones?**
Yes. That is the biggest hole, and no tool fully closes it.
showproof pushes back in three ways: `lint` flags proof that would
pass on fake work, every verdict carries a proof-strength score, and
the skill forbids weakening checks to pass. The strongest setup is
simple: you write or review the claim, and the agent only runs it.

**Isn't this just tests?** Tests prove code behaves. showproof
proves the claimed artifact exists and is real: the screenshot is
not blank, the video has audio, the file contains what was claimed,
and the evidence is fresh. It runs your tests too, as a `command`
check.

**PASS means the work is good, right?** PASS means the evidence
matches the checks you wrote, at check time. It does not judge
taste or correctness beyond those checks. Weak checks, weak proof.

**Is it safe to run a claim someone sent me?** No. A claim file is
code (see [Security warning](#security-warning)). Inspect first
with `explain` / `--dry-run`, which run nothing.

More, including vs an LLM judge, offline use, faked evidence, and
what it cannot check: [docs/faq.md](docs/faq.md).

## Docs

- [docs/install.md](docs/install.md) — install the CLI + skill on any
  AI runtime, confirm the agent uses it, update/uninstall
- [docs/recipes.md](docs/recipes.md) — majority recipes: code,
  document/report, research citations, everyday file jobs, visual
  work (UI/animation/chart viewing loop)
- [docs/claim-format.md](docs/claim-format.md) — every check type
  and field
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
- [examples/README.md](examples/README.md) — four example claims,
  demo, fix demo
- [SECURITY.md](SECURITY.md) · [CONTRIBUTING.md](CONTRIBUTING.md) ·
  [CHANGELOG.md](CHANGELOG.md)

## License

MIT — see [LICENSE](LICENSE).
