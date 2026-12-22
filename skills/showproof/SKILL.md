---
name: showproof
description: Proof-of-done for AI agents. Use before claiming done/fixed/built/verified — write claim, run showproof check, fix failures, attach PASS receipt. Triggers - done, verify, proof, receipt, QA, "it works". Done isn't done until there's a receipt.
---

# showproof

## The hard rule

**Never claim a task is done, fixed, built, or working until `showproof
check` returns PASS (exit 0)** on a claim covering the work, receipt
read by you. No receipt = not complete. Manual verification never
substitutes; your own reading of your own output is not evidence.
Exit 1 = FAIL: not done — fix cause, re-run, repeat. Exit 2 =
usage/claim error: fix claim, not work; never a PASS. Cannot pass?
Report FAIL verdict + failing checks honestly. Never write
done/complete/delivered in the message that runs the check —
delivery wording comes only after reading the PASS receipt. Planned commands are not
run commands: listing lint/interrogate/check (even batched) proves
nothing until each output returned and you read it. Never
predict/invent output, verdict, strength, or receipt path, or simulate
tool/harness output or future turns.

**Invocation — pick once, use it for EVERY command:** bare `showproof`
here/in recipes is a placeholder for the one invocation you choose (exact form, e.g.
`PYTHONPATH=... python3 -m showproof`, `.venv/bin/showproof`, Windows `.venv\Scripts\showproof.exe` / `.venv/Scripts/python.exe`, PowerShell `$env:PYTHONPATH="..."`; more:
`recipes/workflow.md`) — substitute it, env prefix included,
everywhere. Never mix forms in one task; if bare `showproof` was not given, it
must never appear in a command you run. Command-not-found (exit 127;
Windows 9009/"not recognized") never excuses delivering without a
receipt: retry given invocation verbatim (`No module named showproof`
= dropped prefix), else `<sticky-python> -m showproof` — probe FIRST
(POSIX `python3 --version`; Windows `python --version`, then
`py -3 --version`; `python3` there often a Microsoft Store stub).
Winner (3.10+) = sticky Python for ALL commands incl. claim `command` checks
and template `python3 ...` lines (rewrite = invocation fixing, not
weakening) — never mix `python`/`python3`/`py`. No winner? Install
per `recipes/workflow.md`; whichever form first works becomes the chosen invocation for
every command after it, check included — do not drift back to bare `showproof` for the final check.

## Workflow (core)

1. **STEP 1 — TEMPLATE ROUTING, BEFORE ANYTHING ELSE.**
   Route first, never from a blank page: never build first/claim
   later, or hand-write a claim first. Set workdir first, stay in it for every command below
   (paths relative to it): `mkdir -p <workdir> && cd <workdir>`
   (PowerShell `New-Item -ItemType Directory -Force <workdir>; cd
   <workdir>`; `&&` fails in 5.1); skip only
   if in project root — say so. First, in order, chosen
   invocation, as your FIRST two commands (before creating any
   file): `showproof doctor`, then `showproof init claim.json --suggest` (or `--template code|video|web|api|document|data`,
   `--from ARTIFACT`, `draft-claim` from git diff). **Pure-fill:** generated `claim.json` edited in place — REPLACE_ME from spec, real
   bounds, added checks — never
   overwrite it with a hand-written claim, never re-run `init`
   over it (`cat >`/heredoc/whole-file write), or delete template
   checks to simplify (only `OPT-IN` may go); `init` refusing (exists)
   = that claim already exists: read and edit it. Poor fit? Keep its checks and add the checks it lacks; wrong type: re-route once (`init --force --template
   CORRECT`), say why. Order: `doctor` -> `init --suggest` -> fill -> `lint`
   only after create files; set the numeric bounds from the real files. Never lint a
   claim whose files do not exist yet. Then interrogate -> check. Hand-writing: fallback only,
   no template fits — say why. Lint `template route: ... is stronger`
   = stronger checks omitted: add or restart/pure-fill; action, not advice — never deliver weaker claim. Claim from spec before/while
   working, never reverse-engineered from the output. `claim.json`
   next to work (relative paths resolve against its dir); forward
   slashes every OS (lone `\` in JSON = invalid escape). Checks must
   FAIL on broken/fake work. Fields exact (unknown fields are an
   error, never ignored): BOTH `task` AND `claim` (`task`-only draft
   is incomplete) + `checks` (each `type`); optional
   `max_age_seconds` = freshness default, file-backed only (per-check
   overrides; `command`/`git`/`url` none). Recipe snippets = one
   `checks` entry, not a whole claim.
2. Before checks, read the one task recipe (table; mixed = both) +
   add-ons only when they apply: one task recipe (+ add-ons) only.
3. Create -> lint -> interrogate -> check, from step 1's workdir,
   chosen invocation throughout:

   Run ONE command, read its output, then decide the next —
   never put lint/interrogate/check in one message/block:
   `showproof lint claim.json` (warnings only), fix warnings;
   then `showproof interrogate claim.json`; STOP if it FAILs/
   warns — strengthen first, do not run check yet; only after
   interrogate is clean: `showproof check claim.json
   --min-strength 80 --bundle evidence/`. A PASS check never
   overrides an interrogate FAIL/warn from the same round.

   Strength under 50 is weak proof — do not report done. Under 80:
   strengthen once (output assertions, `consistent_values`, saved
   receipt, specific checks) or justify moderate proof, non-claims
   named. Never accept it silently. `--min-strength 80` is the default
   final check, always; dropping it weakens the claim. Lint warnings:
   strengthen the check, never pad the score. INTERROGATE FAIL/warn
   (weak-bound) = BLOCKER like check FAIL: no DONE/delivery until
   attacked check strengthened + interrogate clean, or risk is a named
   explicit non-claim with reason. Baseline FAIL (e.g. 2/6) distinct,
   worse: claim does not pass honestly yet — fix baseline cause,
   interrogate clean before check; a weak-bound non-claim never covers
   baseline FAIL. Never batch interrogate+check.
4. Read every FAIL. Fix the work, not the claim. Weakening a check to
   pass falsifies the receipt; unverified fix = new claim.
5. Re-run until PASS, report printed, attach visuals; never make
   a check print secrets; review bundle before sharing. Pack
   release before check (bundle last), exclude evidence/.git.

Never assume a test runner: probe that Python
(`python3 -m pytest --version`, sticky substituted); stdlib
`unittest` if pytest unproven (failed/refused/unseen probe). No
`showproof` command? Skill alone installs nothing — install BEFORE any
claim: bundled wheel first (`<python> -m pip install --no-index
--force-reinstall <exact-wheel-filename>`, offline; force, or pip
skips same-version wheel, keeps older code; no `*.whl` glob — Windows
shells don't expand it), else repo per `recipes/workflow.md`. Missing
tool never licences hand-written fallback/init-after-draft. No
wheel/repo? Stop: not verified, not done.

Token saver: `check --token-saver` — compact stdout, hash cache,
full receipt saved. Same checks, strength, verdict.

## Which recipe to read

| Task | Read |
|---|---|
| Code bugfix/feature, git proof | `recipes/code.md` |
| Document/report/research/data | `recipes/document.md` |
| Web/UI/screenshot/chart/image | `recipes/visual.md` |
| Video/animation/audio/SFX | `recipes/video.md` |
| Checks beyond a template (archive/data/json/...) | `recipes/checks.md` (+ task recipe) |
| Install, MCP, untrusted, fix, history, reports | `recipes/workflow.md` |
| Other commands (badge/watch/log/compare...) | `recipes/commands.md` |
| FAIL, strength under 80, interrogate, stale, exit 127, missing tool | `recipes/failure-recovery.md` |

## Majority recipes

Most work:

- **Code bugfix/feature** (`--template code`): distinctive-line
  `file` + test `command` (`min_tests_passed` real size,
  `max_tests_skipped: 0`) + entry-point output assert. Trap: exit 0,
  0 tests.
- **Document/report** (`--template document`): sections/
  `not_contains`/`min_length`; numbers from source, never hand-type,
  pinned `consistent_values` source+README (README-only proves
  nothing; dropping pin while claiming numbers match = unproven) or
  derived recount. Trap: stub, drifted numbers.
- **Research/citations**: document + `url` per load-bearing citation
  (`expect_status: 200`, `contains` quote).
- **Everyday file/automation**: job `command` asserting count + output
  check + recount + `max_age_seconds`.

## Reporting format

Quote verdict exactly (PASS x/y, strength, paths), invent no path:

```text
Receipt: PASS (6/6 checks, proof strength 87/100) — evidence: evidence/index.html
Receipt: FAIL (4/6 checks) — failing: command pytest (exit 1),
image landing.png (blank). Not done. Evidence: evidence/index.html
```

## Rules

- Never edit a check just to pass. Never delete or overwrite the
  evidence bundle before reporting.
- `file exists` alone weak; add size/content/dimensions or exercising
  command. Visual: screenshot/frame, viewed by you, attached.
- Fresh evidence only: `max_age_seconds`, file-backed checks only;
  stale = FAIL. Never widen `max_age_seconds` to pass stale files:
  rebuild evidence (bare `touch` falsifies freshness) or name
  freshness an explicit non-claim.
- Silent extras: `secret-scan` FAIL = credential in claim/evidence —
  remove, never quote. Fake-secret fixtures: split-assemble runtime,
  never credential-shaped literal (push protection).
  `next:`/`drift:`/repeat-risk/unchecked-area/`env_fp` qualify PASS:
  relay, don't silence by rerunning/widening.
- Large self-proof, low RAM: sharded/resume sequential, staging
  first; never shrink/fake receipt; stale = non-claim.
- SFX restraint: tied to the event, silence allowed (`recipes/video.md`).

## When NOT to auto-fix

Auto-fix: measurable only. Never auto-fix, nor let FAIL authorise:

- **Taste / creative intent** (pacing, grade, music, deliberate
  hold): report, offer options, user decides. Measurable FAILs
  (loudness, duration, blank frame) fixable; "feels forced" is not.
- **The user's original**: fixes write a new file
  (`<name>.fixed.mp4`); never overwrite, trim in place, or delete the
  original (same source/documents/data). Receipt = what shipped.
- **Changed brief**: update claim to it, say so; never "fix" work
  back or weaken silently.
- **Irreversible/outward-facing**: publishing, sending, spending,
  deleting.

Only taste failures left? Stop, report verdict + options.
Looping forever on taste is not rigor.
