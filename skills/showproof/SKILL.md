---
name: showproof
description: Proof-of-done for AI agents. Use before claiming done/fixed/built/verified — write claim, run showproof check, fix failures, attach PASS receipt. Triggers - done, verify, proof, receipt, QA, "it works". Done isn't done until there's a receipt.
---

# showproof

## The hard rule

**Never claim a task is done, fixed, built, or working until `showproof
check` PASSes (exit 0)** on a claim covering the work. Read the
receipt yourself. No receipt = not complete.

- Manual verification never substitutes; your own output is not
  evidence. Exit 1 = FAIL: fix the cause, re-run, repeat. Exit 2 =
  usage/claim error: fix the claim, not the work. Never a PASS.
- Cannot pass? Report FAIL + failing checks.
- Never write done/complete/delivered in the check-running message;
  delivery wording comes only after reading the PASS receipt.
- Planned ≠ run: listing lint/interrogate/check (even batched)
  proves nothing until each output returned and you read it.
- Never predict/invent output, verdict, strength, receipt path; never
  simulate tool/harness output or future turns.

## Pick one invocation

Bare `showproof` here/in recipes is a placeholder. Pick one exact
form (e.g. `PYTHONPATH=... python3 -m showproof`, `.venv/bin/showproof`,
Windows `.venv\Scripts\showproof.exe`; more: `recipes/workflow.md`).
Use it, env prefix included, for EVERY command.

- Never mix forms. If bare `showproof` was not given, it must never
  appear in a command you run.
- Command-not-found (127; Windows 9009/"not recognized") never
  excuses no-receipt delivery. Retry the given invocation verbatim
  (`No module named showproof` = dropped prefix).
- Else `<sticky-python> -m showproof`; probe FIRST: POSIX
  `python3 --version`; Windows `python --version`, then `py -3
  --version` (`python3` there is often a Store stub).
- Winner (3.10+) = sticky Python for ALL commands, claim `command`
  checks and template `python3 ...` lines included (rewriting =
  invocation fixing, not weakening). Never mix `python`/`python3`/`py`.
- No winner? Install per `recipes/workflow.md`. First form that works
  stays chosen for every later command, check included — never drift
  back to bare `showproof` for the final check.

## Route: light or full

**Light** — only when ALL hold: one file changed, tiny, low-risk,
test already covers it.

1. Skip doctor/init/lint/interrogate. Hand-write a 2-check claim:
   `file` on the changed file (distinctive `contains`, `not_contains`
   stub markers) + `command` running its test (`min_tests_passed`
   real size, `max_tests_skipped: 0`). Set `max_age_seconds` (e.g.
   3600); stale evidence must not pass.
2. Run `showproof check claim.json --light` (gate 50, receipt
   labelled light). Report it as light, never as full proof.
3. FAIL? Fix the work, re-run, or escalate. Never weaken to pass.

**Escalate to full**: visual, release/publishing, security, >1 file,
no covering test, any doubt. Unsure = full.

## Full route

### 1. Route to a template first

Route first, never from a blank page. No build-first/claim-later,
no hand-written claim first.

- Set workdir first, stay in it (paths relative to it):
  `mkdir -p <workdir> && cd <workdir>` (PowerShell `New-Item
  -ItemType Directory -Force <workdir>; cd <workdir>`; `&&` fails in
  5.1). Skip only if in project root — say so.
- First two commands, chosen invocation, before creating any file:
  `showproof doctor`, then `showproof init claim.json --suggest` (or
  `--template code|video|web|api|document|data`, `--from ARTIFACT`,
  `draft-claim` from git diff).
- Order: `doctor` -> `init --suggest` -> fill -> `lint` only after
  files exist; then interrogate -> check. Bounds from real files.

Pure-fill the generated `claim.json`:

- Edit in place: REPLACE_ME from spec, real bounds, add missing
  checks — never
   overwrite it with a hand-written claim (`cat >`/heredoc), never
   re-run `init` over it, never delete template checks to simplify
   (only `OPT-IN` may go). `init` refusing (exists) = claim exists:
   read and edit it.
- Poor fit? Keep its checks and add the checks it lacks. Wrong type?
  Re-route once (`init --force --template CORRECT`), say why.
- Lint `template route: ... is stronger` = stronger checks omitted:
  add them or restart/pure-fill. Action, not advice; never deliver
  weaker. Hand-writing: fallback only, no template fits — say why.

Claim rules:

- From the spec, before/while working, never reverse-engineered
  from output. `claim.json` next to the work (paths relative to it); forward slashes every OS (`.venv/Scripts/python.exe`; lone `\` in JSON = invalid
  escape). Checks must FAIL on broken/fake work.
- Fields exact (unknown = error, never ignored): BOTH `task` AND
  `claim` (`task`-only = incomplete) + `checks` (each `type`);
  optional `max_age_seconds` = freshness default, file-backed only
  (per-check overrides; `command`/`git`/`url` none). Recipe snippet =
  one `checks` entry, not a whole claim.

### 2. Read one recipe

One task recipe + add-ons only when they apply.

### 3. Lint, interrogate, check — one at a time

ONE command at a time; read output, then decide. Never batch
lint/interrogate/check in one message/block:

1. `showproof lint claim.json` (warnings only): strengthen the
   check, never pad the score.
2. `showproof interrogate claim.json`. STOP on FAIL/warn: strengthen
   first, do not run check yet.
3. Only after interrogate is clean:
   `showproof check claim.json --min-strength 80 --bundle evidence/`

- PASS never overrides same-round interrogate FAIL/warn. Never batch
  interrogate+check.
- INTERROGATE FAIL/warn (weak-bound) = BLOCKER like check FAIL: no
  DONE/delivery until the attacked check is strengthened + interrogate
  clean. Sole exception: risk named as explicit non-claim, with reason.
- Baseline FAIL (e.g. 2/6) is distinct, worse: claim does not pass
  honestly yet. Fix its cause; interrogate clean before check. A
  weak-bound non-claim never covers baseline FAIL.
- Strength under 50 = weak proof, do not report done. Under 80:
  strengthen once (output assertions, `consistent_values`, saved
  receipt, specific checks) or justify moderate proof, non-claims
  named. Never accept silently.
- `--min-strength 80` always on the final check; dropping it weakens
  the claim. Sole exception: light's labelled 50, within its limits.

### 4. Fix the work, re-run, report

Read every FAIL. Fix the work, not the claim: weakening a check
falsifies the receipt; unverified fix = new claim. Re-run until PASS.
Report printed verdict, attach visuals. Never make a check print
secrets; review bundle before sharing. Pack release before check
(bundle last), exclude evidence/.git.

## Setup facts

- Never assume a test runner: probe (`python3 -m pytest --version`,
  sticky substituted); stdlib `unittest` if pytest unproven
  (failed/refused/unseen probe).
- No `showproof` command? Skill alone installs nothing — install
  BEFORE any claim: bundled wheel first (`<python> -m pip install
  --no-index --force-reinstall <exact-wheel-filename>`; force, or pip
  keeps older same-version code; no `*.whl` glob — Windows shells
  don't expand it), else repo per `recipes/workflow.md`.
- Missing tool never licences hand-written fallback/init-after-draft.
  No wheel/repo? Stop: not verified, not done. Token saver:
  `check --token-saver` = compact stdout, hash cache, full receipt
  saved; same checks, strength, verdict.

## Which recipe to read

| Task | Read |
|---|---|
| Code bugfix/feature, git | `recipes/code.md` |
| Document/report/research/data | `recipes/document.md` |
| Web/UI/screenshot/chart/image | `recipes/visual.md` |
| Video/animation/audio/SFX | `recipes/video.md` |
| Extra check types | `recipes/checks.md` (+ task recipe) |
| Install, MCP, untrusted, fix, history | `recipes/workflow.md` |
| Other commands (badge/watch/log...) | `recipes/commands.md` |
| FAIL, weak strength, stale, exit 127 | `recipes/failure-recovery.md` |

## Majority recipes

- **Code bugfix/feature** (`--template code`): distinctive-line
  `file` + test `command` (real `min_tests_passed`,
  `max_tests_skipped: 0`) + entry-point output assert. Trap: exit 0,
  0 tests.
- **Document/report** (`--template document`): sections/
  `not_contains`/`min_length`; numbers from source, never hand-type;
  pinned `consistent_values` source+README (README-only proves
  nothing; dropping pin = numbers-match unproven) or derived recount.
  Trap: stub, drifted numbers.
- **Research/citations**: document + `url` per load-bearing citation
  (`expect_status: 200`, `contains` quote).
- **Everyday file/automation**: job `command` (count asserted) +
  output check + recount + `max_age_seconds`.

## Reporting format

Quote verdict exactly; invent no path:

```text
Receipt: PASS (6/6 checks, proof strength 87/100) — evidence: evidence/index.html
Receipt: FAIL (4/6) — failing: command pytest (exit 1). Not done.
Receipt (light): PASS (2/2, strength 63/100) — light, not full proof.
```

## Rules

- Never edit a check just to pass, or delete/overwrite the evidence
  bundle before reporting.
- `file exists` alone weak: add size/content/dimensions or an
  exercising command. Visual: screenshot/frame, viewed, attached.
- Fresh evidence only (`max_age_seconds`, file-backed only); stale =
  FAIL. Never widen it to pass stale files: rebuild (bare `touch`
  falsifies freshness) or name freshness an explicit non-claim.
- Silent extras: `secret-scan` FAIL = credential in claim/evidence:
  remove, never quote. Fake-secret fixtures: split-assemble runtime,
  never credential-shaped literal (push protection). Relay
  `next:`/`drift:`/repeat-risk/unchecked-area/`env_fp`; never silence
  by rerunning/widening.
- Large self-proof, low RAM: sharded/resume sequential, staging
  first; never shrink/fake receipt; stale = non-claim. SFX restraint:
  tied to event, silence allowed (`recipes/video.md`).

## When NOT to auto-fix

Measurable only. Never auto-fix, nor let FAIL authorise:

- **Taste / creative intent** (pacing, grade, music, hold): report,
  offer options, user decides. Measurable FAILs (loudness, duration,
  blank frame) fixable; "feels forced" is not.
- **The user's original**: fixes write a new file
  (`<name>.fixed.mp4`); never overwrite/trim/delete the original
  (same source/documents/data). Receipt = what shipped.
- **Changed brief**: update claim to it, say so; never "fix" work
  back or weaken silently.
- **Irreversible/outward-facing**: publish, send, spend, delete.

Only taste failures left? Stop; report verdict + options. Looping on taste is not rigor.
