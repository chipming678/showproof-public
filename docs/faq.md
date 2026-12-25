# showproof FAQ

[← README](../README.md) · [Install](install.md) · [Recipes](recipes.md) · [Claim format](claim-format.md) · [Reference](reference.md) · [A/B results](ab-results.md) · [Benefit results 2026-12-22](benefit-results-2026-12-22.md) · [Benefit held-out results 2026-12-25](benefit-heldout-results-2026-12-25.md) · [Benefit results template](benefit-results-template.md) · [Scaffold](scaffold.md) · [Integrations](integrations.md) · [Completions](completions.md) · [Chain](chain.md) · **FAQ** · [Architecture](architecture.md) · [Light mode](light-mode.md)

Honest answers, including the ones that make showproof look weaker.
It verifies checks against evidence. It does not understand your work,
judge taste, or read the agent's mind.

## How do I install it? Is it on PyPI?

Not yet — this is a pre-release, so install from a checkout:
`python3 -m venv .venv && source .venv/bin/activate && python3 -m pip install .`
(a venv because Debian/Ubuntu system Python refuses bare installs
under PEP 668, and `--user`/`./install.sh` outside a venv do not
bypass PEP 668; `pipx install .` also works). Windows PowerShell:
probe `python --version` (else `py -3 --version`; `python3` there
is often a Microsoft Store stub), then `python -m venv .venv;
.venv\Scripts\python.exe -m pip install .` — no `source`, no
`&&` in PowerShell 5.1, activation optional (PowerShell
`.venv\Scripts\Activate.ps1`, cmd `.venv\Scripts\activate.bat`).
Then `showproof doctor` (Windows venv: `.venv\Scripts\showproof.exe doctor`)
shows which optional tools (ffmpeg/ffprobe, Chromium, git, Poppler)
are present — and actually capable: ffmpeg/ffprobe are probed for
the filters/demuxers the checks use, so a banner-only shim or a
minimal build reads broken, not ready (`--strict` fails on it).
Doctor never hands credential-named environment variables to the
binaries it probes and scrubs such values out of its own report;
it writes nothing, so it does not prove the temp directory or
disk is writable, and only Chromium has an env override
(`SHOWPROOF_CHROMIUM`/`CHROME_PATH`). To ask about one claim
instead of the whole machine, `showproof doctor --claim
claim.json` reports only the tools its checks need — required
(a check cannot PASS without it: ffmpeg for image/screenshot/
diff blank detection, ffmpeg/ffprobe for video/audio, Chromium
for a screenshot `url`, git, ffprobe for AVIF/HEIF/TGA/PPM/JXL-style
image dimensions) vs degraded (a PDF without pdftotext falls back
to the minimal parser, which also counts pages when pdfinfo is
missing; a present-but-broken pdftotext still blocks). Irrelevant
missing tools neither print nor fail; degraded-missing exits 0
named, `--strict` fails on it, an unloadable claim exits 2, and
preflight runs no check and executes no claim command. Python
3.10+, no runtime
dependencies (PyYAML is an optional extra doctor does not
report).

## I ran `showproof verify-dir examples` and it FAILed. Is it broken?

In a fresh clone it should PASS — all four examples are
self-contained, fixtures included (`examples/video-task/` holds
example 02's render and frame). If it FAILs, check the usual causes:
ffmpeg/ffprobe missing (example 02 needs them; `showproof doctor`
says), or a checkout left untouched for over a week — the examples
carry a 7-day freshness limit, so stale evidence FAILs by design.
That second failure is the feature working, not a bug.

## If the agent writes its own checks, can't it just write weak ones?

Yes. That is the biggest hole, and no tool fully closes it. An agent
that wants to cheat can claim "file exists" for an empty stub and pass.

What showproof does about it:

- `showproof lint claim.json` flags proof that would pass on fake work:
  existence-only file checks, echo-only commands, too-short `contains`
  needles, visual tasks with no visual evidence, no freshness limit,
  leftover placeholders, self-compare diffs/baselines, match bounds
  too loose to catch a wrong page, contradictory needles, and
  secret-shaped text that would leak with a shared claim/bundle.
  Strength also discounts the gaming shapes: piles of trivial checks
  cannot buy coverage, fixture/snapshot and vendored paths count a
  quarter, a needle handed to the command verbatim (argument/env)
  earns nothing, a `sha256` pin of trivial content (the empty file,
  `"hello\n"`, `"{}"`) earns nothing, generic archive members and
  low-row data shape cap low, git clean/branch without a pinned
  commit caps low, and a video/video-score with no duration
  assertion cannot score like the claimed film on a 1-second clip.
  Self-carrying proof earns nothing either: inline text/data the
  claim itself supplies, a needle in the claim/receipt files, a
  screenshot of a `data:` URL. Freshness follows the effective
  per-check window (a tight claim window every check overrides
  wide is not fresh), loose diff/baseline bounds and strip
  dimensions earn no visual bonus, nested-empty `equals` and
  padding-hash pins are stub pins, wide audio bounds earn graded
  credit, and command summary gaming — retry flags,
  `--passWithNoTests` with no count bound, listing/skip modes,
  changed-only/last-failed/shard subsets, failure-ignore
  flags, injection env (`LD_PRELOAD` and friends),
  `min_tests_passed` beside a non-runner — deducts or earns
  nothing. It exits 1 on warnings and runs nothing.
- Every verdict carries a **proof strength score (0–100)**. A PASS
  under 50 is labelled weak everywhere it appears, including the
  bundle. "PASS (weak)" is a different signal from "PASS (strong)",
  and the score comes with concrete suggestions for raising it.
  Advisory by default — but `--min-strength 80` on `check`,
  `verify-dir`, `lint`, `fix`, `badge`, or `watch` (MCP `min_strength`,
  the Action's `min-strength` input) turns it into a gate: below
  the bar the verdict FAILs and exits 1 even when every check
  passed, in every receipt format (`watch` reports FAIL and
  keeps watching; Ctrl-C still exits 0). The claim cannot set
  its own gate.
- The skill orders the agent to write checks that would fail if the
  work were fake, and never to weaken a check to get a PASS.
- Expected values copied from the deliverable itself (needles,
  `equals`, entry-point stdout read off the work) pass by
  construction however specific they are, so a claim with no
  **independent anchor** caps at 79/100 — below the
  `--min-strength 80` final gate — and lint/interrogate name the
  missing second route. An anchor is an assertion whose expected
  side comes from somewhere other than the deliverable's own text:
  a runner with verified provenance, `min_tests_passed`, and its
  test files pinned (`input_lock` inputs, or a `sha256` check per
  test file -- green over rewriteable tests is own-checks, cap
  79), a
  derived recount/fetch that re-reads the evidence, `consistent_values`
  or citations against a source, a baseline or pinned commit, an
  external tool's judgement (compiler/linter/build), or a
  measured-spec bundle (video/audio/image/screenshot/data shape).
  Template shape alone is not an anchor — copying a template's slots
  with copied needles is still own-checks; the templates anchor
  through the recount/runner/measured checks inside them. The
  unpinned-runner cap binds beside any anchor and covers no-count
  runners, wrappers whose contents run tests (never judged by
  name), `mvn package`/`gradle build` lifecycle test phases,
  unpinned conftest/helper/fixture support, and
  collection-steering config; locking the files in
  input_lock before the work (a bare sha256 pin is stability,
  not provenance), or a clean git check pinned to a commit,
  clears it. Code proved only by
  source-text assertions with no behaviour check caps at 79 too;
  version/licence/generated needles are exempt. Light mode
  refuses constant-return fixes, dirty tracked test support, and
  source-text tests instead of capping. Tests the
  task asked to write, anchored only by their own runner with no
  acceptance-spec check, cap at 89: green proves the tests pass, not
  that they test the right thing. One exact value repeated as the
  expected side of two checks with no recount/source route deriving
  it warns as self-referential — except a README/report summary
  number repeated as the entry command's stdout, which is the
  cross-artifact corroboration deliverable coverage demands.
  Declared requirements must map the deliverables too: a
  requirement naming one (README, manifest, sample) mapped to a
  check that never checks it, and a checked deliverable no
  requirement maps to, cap at 79 -- complete coverage cannot
  skip part of the work. Padding checks lint warns about
  (size-only, stock needles, exists-only) earn no strength.
  Named deliverables nobody checked
  are the same hole from the other side: a strong claim whose
  task/claim names a README, sample, manifest, or artifact file
  (`report.md`) with no content check covering it — or only a
  weakened size bound an unfinished stub passes — caps at 79 and
  lint/interrogate name the gap, however strong the other checks
  are. Check names and needles elsewhere do not cover a named
  deliverable. Provided input is the mirror hole: when the task
  names seed/provided/input/source data, a claim that checks only
  a self-created sample's exact values, with no seed hash, no
  sample totals tied to the seed, and README/report numbers
  carrying no `consistent_values` against the source, caps at 79
  and lint/interrogate name it — overwriting the seed and
  inventing the sample otherwise passes at full strength. The
  claim's own shape triggers it too, task words or not: a command
  reading existing data files (`data/orders.csv` args) with totals
  pinned in stdout or generated report/summary/README checks must
  pin each input by `sha256` and tie the numbers with
  `consistent_values`, a recount, or sample totals counted from
  the input. Authored fixtures (test/sample/example paths) and
  generic conversions pinning no totals stay clear. This is
  static and claim-only: it
  cannot prove who wrote a baseline or spec, or that one pre-existed
  the task — a reviewer still reads the claim.

What it cannot do: force a dishonest agent to write honest checks, or
stop a human from accepting weak proof. Read the claim. The receipt
makes the claim and the evidence visible in one place — that is the
point — but somebody still has to look.

Stronger setups: keep the claim (or a shared base suite via `include`)
in your repo, written or reviewed by you, and let the agent only run
it. Then the agent cannot move the goalposts at all.

## Isn't this just tests?

Partly, and deliberately. A `command` check running your test suite
is exactly a test. showproof does not replace your test framework.

The difference is scope and audience:

- Tests prove code behaves. They say nothing about the screenshot
  being blank, the video being black, the PDF having no text, the
  spreadsheet having 3 rows, or the file being yesterday's stale copy.
  showproof checks artifacts, not just code.
- Test output is for developers. The evidence bundle is for whoever
  asked for the work: one HTML page with the verdict, the checks, and
  the actual screenshots, frames, hashes, and command output.
- The gate is the same shape everywhere: exit 1 means not done,
  whether the work was code, video, a document, or a web page.

If your work is pure code with a good test suite in CI, showproof
adds the receipt and the artifact checks around it — useful, not
revolutionary. If your agent makes things that aren't code, tests
alone were never covering you.

## Why not use an LLM as the judge?

Because "the model said it looks done" is the failure mode showproof
exists to kill. An LLM judge:

- Can be talked into passing. The agent's own summary is in the
  prompt, and judges anchor on it.
- Is not reproducible. Same artifact, different verdict on re-run.
- Costs money and time per check, and needs network access.
- Still cannot tell you whether the file exists, the tests ran, or
  the screenshot is blank without tools — at which point the tools
  are doing the proving.

showproof checks are deterministic: same claim, same evidence, same
verdict, exit code a script can gate on. Where judgment is genuinely
needed — does this design look good, is this paragraph well written —
a human or an LLM looking at the evidence bundle is the right call.
showproof's job is to make sure there is real evidence to look at,
and that the mechanical claims ("tests pass", "video is 60s with
audio", "screenshot is not blank") are actually true first.

Use both if you like: showproof for facts, a judge for taste. Never
the judge alone for facts.

## Is it safe to run a claim someone sent me?

No. Treat a claim file like a shell script, because `command` checks
run through your shell with your permissions. Verifying an untrusted
claim is running it. Full details in [SECURITY.md](../SECURITY.md).

Safe ways to inspect one:

1. `showproof explain claim.json` or `showproof check claim.json
   --dry-run` — runs nothing, fetches nothing, writes nothing.
2. `showproof check claim.json --no-commands` — the other checks
   run for real; every `command` check and every screenshot `url`
   capture FAILs as blocked without executing, and `url` checks
   may fetch only public addresses (loopback/private/link-local/
   cloud-metadata targets — literal, via DNS, or via redirect —
   FAIL blocked), so the claim cannot PASS in safe mode.

`--no-commands` is not a sandbox: `url` checks still fetch public
URLs with the claim's method/headers, and file checks read what
they name. For a claim you truly don't trust, stop at step 1 or
use a disposable sandbox/VM.

## Does it work offline?

Yes, for everything except the checks that are about the network.

- showproof itself makes no network calls: no telemetry, no account,
  no upload. Evidence bundles stay on your machine.
- `file`, `command`, `git`, `image`, `diff`, `video`, `video-score`,
  `audio`, `json`, `text`, `document`, `data`, `archive`, and file-based
  `screenshot` checks all run locally. Python 3.10+ standard
  library only; video/audio and
  blank detection require `ffmpeg`/`ffprobe` and FAIL rather
  than guess when they're missing.
- `url` checks and `screenshot` checks with a `url` fetch/capture
  what the claim names — that's their job. Point them at
  `localhost` and they work offline too.
- Your `command` checks can do whatever commands do, including
  network access. That's your claim, your call.

## PASS means the work is good, right?

No. PASS means every check in the claim matched reality at check
time. If the claim was weak, the PASS is weak — that's what the
proof strength score and `lint` are for. If the claim was strong,
PASS means the specific things claimed are true: the tests ran and
passed, the screenshot is real and not blank, the video has audio
and a non-black frame, the evidence is fresh.

It does not prove the design is good, the writing is clear, the code
is maintainable, or the agent didn't do something dumb outside the
claim's scope. Taste and judgment still need a human (or a judge
model) looking at the bundle.

## Can the agent fake the evidence itself?

Some of it, with effort. Honest list:

- **Stale evidence** (yesterday's screenshot, last week's render):
  covered if the claim sets `max_age_seconds`. Without it, old
  evidence passes. `lint` warns when no freshness limit is set, and
  the operator's `--max-age-seconds` is a ceiling no per-check value
  in the claim can loosen. Freshness proves the timestamp, not the
  file's birth — `touch` can forge an mtime. Separately, `check`
  silently compares any prior PASS receipt it finds
  (`.showproof/receipt.json`, or the `--receipt-out`/`--bundle`
  target) against the current claim/evidence: claim or evidence
  drift, a stale/future-dated prior receipt, is a compact
  `drift:` warning in the new receipt — warn-only, since the run
  judges current files; unchanged reruns stay silent.
- **Evidence swapped after judging** (a later command check rewrites
  the file an earlier check already passed): judged evidence
  identity is re-verified at the end of the run, and a rewrite or
  delete flips that check to FAIL. Produce evidence before the
  check that judges it.
- **Wrong-but-real evidence** (screenshot of the wrong page, frame
  from a different video): blank detection is pixel statistics
  (stdev, contrast-weighted coverage), not understanding. The bundle embeds the actual image so a human can
  see it's wrong; showproof cannot.
- **Command checks that lie** (`echo tests pass`): `lint` flags
  echo-only commands and the proof strength score gives them no
  command credit, but a determined agent can write a command that
  prints the right words. Pinning `contains` to real test output and
  checking exit codes raises the bar; it does not make it
  impossible.
- **Hashes** pin exact bytes when you know what the artifact should
  be: `sha256` is a `file`- and `archive`-check field, so pin an
  image/document/dataset with a `file` check on the same path
  (their own checks record the hash in evidence but do not take a
  `sha256` field; an `archive` check pins the package directly).
  Useless when you don't know the bytes — most generated work.

The realistic threat model is not a malicious agent forging evidence.
It's a confident agent claiming done on work that is missing, blank,
stale, or never ran. That is what showproof catches reliably.

## Why not just make the agent show a screenshot?

A screenshot in chat proves a screenshot exists. It doesn't prove
it's fresh, not blank, the right size, from the current build, or
that the tests behind it passed — and it vanishes into scrollback.
showproof bundles the screenshot with hashes, timestamps, the other
checks, and a verdict you can re-run later and gate CI on. The
screenshot is evidence; the receipt is the system around it.

## What does it cost to run?

Nothing. MIT, local, no account, no per-check pricing, no network.
Runtime is the checks themselves: file checks are instant, command
checks take as long as your tests take, video checks take an ffmpeg
probe plus a frame extract. `--jobs N` parallelizes independent
checks.

## Does the badge prove anything?

Only as much as the last run that wrote it. `showproof badge` runs
the claim and writes a green/red SVG whose title carries the date
that run was checked, so a stale badge shows its age; someone can
still commit a green badge and never re-run it. Generate it in CI,
gate the committed file with `showproof badge claim.json --check
.showproof/badge.svg` (re-runs the claim; exit 1 if the badge is
stale, mismatched, undated, future-dated, or older than
`--badge-max-age-seconds N`; `--json` for machines; `--check`
writes no badge, so it cannot combine with `-o`, `--bundle`, or
`--exit-zero`, and a malformed badge exits 2 -- including a
hand-edited SVG whose title says PASS while its rendering shows
something else; the badge must be exactly the shape `badge`
emits), and check
`showproof log` — `check`/`verify-dir`/`badge` runs append to
`.showproof/history.jsonl` with time and claim hash (`fix` appends
its after-fix verdict, `watch` verdict changes; lint/explain/
compare/MCP append nothing). A green badge plus a log entry from today
is proof. A green badge alone is a story.

## It passed yesterday. Did anything regress, or get quietly removed?

`showproof log --trend` diffs the latest run of a claim against the
previous run of the same claim: checks that regressed, were fixed,
were removed (proof got smaller — deleting the failing check is the
oldest fake-green there is), were added, or are still failing, plus
whether the claim itself changed, the checks-passed-% trend, and
checks that
keep flip-flopping (flaky). `showproof log --fail-on-regression`
makes it a CI gate: exit 1 on a regression or a removed check, a
proof-strength drop, a strength gate lowered or removed below the
old bar, a broken history chain, or a latest verdict of FAIL; exit 2 if there is no previous run to compare against
(or either run has no recorded check list to diff, an entry is
inconsistent or has no claim hash, or the claim changed with no
recorded strength). No shared history file — the two
runs live in different CI jobs or machines? Diff the receipts
themselves: `showproof compare OLD NEW` takes two bundle
directories or `receipt.json` files (saved `check --json` output
works too), runs nothing, recomputes both
verdicts from their check lists (a hand-edited PASS is flagged, not
trusted), and `--fail-on-regression` gates it the same way: exit 1
on a regressed/removed check, a strength drop, a strength gate
lowered or removed below the old bar, or a new verdict that is
not PASS; exit 2 when the diff cannot be trusted (inconsistent
receipt, including a present `receipt_version` that is not
exactly `1`, missing claim hash, claim changed with no recorded
strength, strength stripped from the new receipt, or
swapped/missing/future timestamps).

## Can the history itself be faked?

Editing it is detectable. Every appended verdict is sealed into a
hash chain, and `showproof log --verify-chain` exits 1 if a recorded
verdict was edited, deleted, inserted, or reordered (exit 2 if there
are no sealed entries yet). Set `SHOWPROOF_CHAIN_KEY` and entries
also carry an HMAC signature a file-rewriter cannot forge. See
[chain.md](chain.md) for the honest limits (anchor the head hash to
catch tail truncation).

## Can it fix the work, or only judge it?

For video, both — in that order. `showproof fix claim.json` runs
the claim, and if `video`/`video-score`/`audio` checks FAIL on
measurable problems (dead air, loudness off target, captions
outside the safe zone, framing), it fixes them via the slopgone
engine, writes `<name>.fixed.mp4` next to the untouched original,
and re-runs the same checks against the fixed file. You get
before/after verdicts. Already PASS means no-op — with one
exception: a claimed video carrying dead air no check caught still
gets that cut (into a new `.fixed` file, reported like any fix). The rewritten claim never weakens a
bound: video/audio checks move to the fixed file unchanged, and
non-video checks naming the same artifact (a sha256 pin, a
contains needle) keep judging the original bytes. The fixed
claim inherits the original claim's file permissions (it copies
command `env` values, so treat it as equally sensitive), and if
the claim file itself is edited while fix is running the report
flags it: the verdict describes the claim as loaded at the
start, so re-run fix to judge the current file. A `--bundle`
directory whose `index.html`/`receipt.json`/`receipt.md` would
land on the claim or its evidence is refused before anything
runs. Multi-track files are judged and fixed on one track
throughout — explicit `audio_stream`, else the
disposition-default track — with the default flag preserved in
the fixed file; the report names the track loudnorm followed.

`fix --min-strength N` gates the before/after verdicts on proof
strength exactly like `check --min-strength`; fix cannot raise
claim strength, so a gate the claim cannot clear stays FAIL
after the media repair. Stale evidence is not repaired either:
a check failing only on `max_age_seconds` is reported unfixable
rather than re-encoded into a fresh timestamp. `[FIXED]` means
the recheck (and strength gate) passed; an encode whose file
still FAILs prints `[RE-ENCODED]` instead, with the cap leg or
taste bound a re-encode cannot lift named not auto-fixable
(letterbox bars, corrupt frames, fake motion, stream coverage,
a finale spike, flat-topped clipping) and the human redo stated.
Verify from then on with `showproof check claim.fixed.json` --
the original claim still FAILs by design.

The line is measurable vs taste. Loudness is a number; whether a
sound effect feels forced, lands on the right frame, or earns its
place is taste. showproof fixes numbers and proves the fix. It
does not have ears, and it will not pretend a charge-up sound over
a static shot is wrong — that call stays human. Non-video failures
are reported as unfixable, not quietly skipped.

Why not just use a video fixer directly (ffmpeg-skill and friends
cut dead air, caption, and normalize loudness well)? Because a
fixer fixes without a proof gate: it tells you it improved the
video, and you take its word. showproof proves the failure first,
fixes second, re-proves third — same checks, original preserved,
receipt for both sides. If the fix didn't work, the verdict says
FAIL, not "enhanced."

## Can I pipe a claim in on stdin (`showproof check -`)?

No. `-` is a literal filename everywhere it is read: `check -`
verifies a claim file actually named `-` (dash-prefixed claim files
work as `showproof check -- -dash.json`), and stdin is never read as
a claim. As a report output it is refused instead of silently
creating a file named `-`: `--junit -`, `--sarif -`, `--bundle -`,
`--history-file -` and `badge -o -` exit 2 naming the problem
(`./-` still spells the literal file; omit `-o` to print the badge
to stdout).

## Which environment variables does it read? Is there a config file?

No config file: flags, the claim file, and these variables are the
whole configuration surface. For history, either off-switch wins:
`--no-history` or `SHOWPROOF_NO_HISTORY` stops recording even when
`--history-file` names a file (that flag only chooses where).

- `SHOWPROOF_NO_HISTORY` — `1`, `true`, or `yes` (any case) stops
  verdicts being appended to `.showproof/history.jsonl`. Any other
  value, including `0`/`false`/empty, leaves history on.
- `SHOWPROOF_CHAIN_KEY` — signs history entries (HMAC) so
  `log --verify-chain` can prove they were not edited. Withheld
  from command checks; see [chain.md](chain.md).
- `SHOWPROOF_CHROMIUM`, then `CHROME_PATH` — browser binary for
  screenshot capture, before searching `PATH`.
- `GITHUB_STEP_SUMMARY` — file `--github-summary` appends the
  markdown verdict to (stdout when unset or empty).
- `GITHUB_TOKEN` / `SHOWPROOF_GITHUB_TOKEN`, `GITHUB_REPOSITORY`,
  `SHOWPROOF_PR_NUMBER`, `GITHUB_REF`, `GITHUB_API_URL` — only
  `pr-comment` reads these (token, repo, PR number, API base);
  the token is never passed to claim command checks.
- `SHOWPROOF_TOKEN_SAVER` — `1`, `true`, or `yes` (any case)
  makes `check --token-saver` the default: lint warnings first,
  hash-keyed cached checks, compact failure-only stdout, full
  receipt saved to `.showproof/receipt.json`. Same checks,
  strength, and warnings; explicit `--json`/`--markdown` wins.
- `SHOWPROOF_CACHE_DIR` — where token-saver cached check results
  and lint-seen markers live (default `.showproof/cache` beside
  the claim). Cache entries are hash-keyed; a changed file is
  always rechecked.
- `SHOWPROOF_INPUT_LOCK` / `SHOWPROOF_INPUT_LOCK_SHA256` — the
  pre-work locked-input manifest path and its pinned digest
  (`showproof lock-inputs` prints both). Set both in the checker
  process: together they enforce the lock even when the claim
  has no `input_lock`; removing them removes an environment-only
  lock. See reference.md "Locked provided inputs".
- `SHOWPROOF_CMD_TOKEN` — not yours to set: showproof injects it
  into command-check children to spot escaped processes, and a
  claim-set value is overridden.

Terminal output is never coloured (no ANSI escapes), so `NO_COLOR`
is trivially honoured and `FORCE_COLOR` changes nothing. Help
wrapping follows `COLUMNS` like other argparse tools. There are no
`--quiet`/`--verbose` flags and nothing ever prompts: report
outputs (`--junit`, `--sarif`, `badge -o`, `--bundle`) overwrite
without asking, while `init` refuses an existing claim file unless
`--force`.

## What can't it check?

- Taste, quality, correctness beyond what you wrote as checks.
  `fix` inherits this limit: it repairs measurable video problems
  only, never creative choices.
- Anything with no artifact: advice given, a decision made, a
  conversation held. No evidence, no receipt — by design, an empty
  claim never passes.
- Layout and visual correctness beyond blank/dimension/diff checks.
  There is no OCR; exact wording is proven with `url`/`text` checks,
  and the image itself is for human eyes in the bundle.
- Scanned-image PDFs with no text layer fail document `contains`
  checks (page bounds still prove). That's honest failure, not a
  bug: the text isn't there to prove, and PDF metadata never counts
  as page text. Provably invisible text (white-on-white, rendering
  mode 3, hidden DOCX runs, covered PDF text) is excluded from the
  extracted text, so it cannot satisfy `contains` — but where
  invisibility cannot be proven the text counts, and the bundle
  copy is still for human eyes. DOCX page counts come from
  Word metadata, which can be stale or edited; PDF page counts come
  from the page tree and are stronger.

## It FAILed (or a tool is missing). What should the agent do?

Fix the cause and re-run the same claim — never weaken a check to
make it pass, never substitute "I verified it manually", and never
report done over a FAIL. Exit 127 (Windows cmd 9009 / PowerShell
"not recognized") means retry the invocation
(exact given invocation, then `<sticky-python> -m showproof` —
POSIX `python3`, Windows probed `python`/`py -3`), not deliver
without a receipt. A missing tool (ffmpeg, Chromium, pytest) is an
honest blocked report or a named non-claim, not a skipped check;
`showproof doctor --claim claim.json` says which tools a claim
actually needs. Strength under 80 gets strengthened once or
justified with non-claims named, and a receipt from before the
last edit proves nothing current. The full recovery playbook the
skill ships is `skills/showproof/recipes/failure-recovery.md`.
