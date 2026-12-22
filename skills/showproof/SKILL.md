---
name: showproof
description: Proof-of-done for AI agents. Before claiming done/fixed/built/verified: write claim, run showproof check, fix failures, attach PASS receipt. Triggers - done, verify, proof, receipt, QA, "it works".
---

# showproof

## Hard rule

**Never claim a task is done, fixed, built, or working until `showproof
check` PASSes (exit 0)** on a claim covering the work. Read the
receipt yourself. No receipt = not complete.

- Manual verification never substitutes; your own output is not
  evidence. Exit 1 = FAIL: fix the cause, re-run. Exit 2 =
  usage/claim error: fix the claim, not the work. Never a PASS.
- Cannot pass? Report FAIL + failing checks. No done wording in
  the check-running message; delivery wording comes only after
  reading the PASS receipt.
- Planned ≠ run until output read; never invent output/path.

## Pick one invocation

Bare `showproof` is a placeholder: pick one exact form (`PYTHONPATH=... python3 -m showproof`, `.venv/bin/showproof`, Windows `.venv\Scripts\showproof.exe`), for EVERY command; never mix.

- Bare `showproof` not given? Never use it. Command-not-found
  (exit 127; Windows 9009) never excuses no-receipt delivery:
  retry the given form verbatim.
- Else `<sticky-python> -m showproof`; probe FIRST: POSIX
  `python3 --version`; Windows `python --version`, then `py -3
  --version` (`python3` there is often a Store stub). Winner
  (3.10+) = sticky Python for ALL commands, claim `command` checks
  and template lines included. Never mix `python`/`python3`/`py`.
- No winner? Install per `recipes/workflow.md`; first working
  exact form stays for every later command, check included.

## Light or full?

**Light** — only when ALL hold: one file, tiny, low-risk, test
already covers it.

1. Skip doctor/init/lint/interrogate; hand-write 2 checks:
   `file` (distinctive `contains`, `not_contains` stubs) +
   test `command` (real `min_tests_passed`, `max_tests_skipped: 0`);
   set `max_age_seconds`.
2. `showproof check claim.json --light` (gate 50, labelled
   light, never full proof). FAIL? Fix, re-run, escalate.

**Escalate to full**: visual, release, security, >1 file, no
covering test, any doubt. Unsure = full.

## Full route

### 1. Route to a template first — when one fits

Claim from spec, before/while working, never after.

- Set workdir first, stay there: `mkdir -p <workdir> && cd
  <workdir>` (PowerShell `New-Item -ItemType Directory -Force
  <workdir>; cd <workdir>`).
- Doctor only when it can change something: first use, just
  installed, tools uncertain. Known tools: skip it. Unsure?
  `showproof doctor --claim claim.json`.
- Template fits (most code/document/web/video/api/data work)?
  Route first: init first, before deliverables:
  `showproof init claim.json --suggest`
  (or `--template code|video|web|api|document|data`,
  `--from ARTIFACT`, `draft-claim` from git diff).
- No template fits? Hand-write from spec, say why (1 line).
  `template route: ... is stronger` = add those in place or
  restart/pure-fill. Action, not advice.

Pure-fill generated claim:

- Edit in place: REPLACE_ME from spec, bounds from real files,
  add missing checks — never overwrite it with a hand-written
  claim, never re-run `init` over it, or delete template checks
  (only `OPT-IN` may go). Refusal = claim exists: edit it.
- Poor fit? Keep checks, add lacking. Wrong type? Re-route
  once (`init --force --template CORRECT`).

Claim rules:

- never reverse-engineered from output. `claim.json` next to the
  work; forward slashes every OS (`.venv/Scripts/python.exe`; lone
  `\` = invalid escape). Checks must FAIL on broken/fake work.
- Fields exact (unknown = error, never ignored): BOTH `task` AND
  `claim` (`task`-only = incomplete) + `checks` (each `type`);
  `max_age_seconds` optional, file-backed only. Recipe snippet =
  one `checks` entry, not a claim.
- Inputs a command reads (data/*.csv args included) are provided
  even if task/claim never says so: read-only, never overwrite;
  outputs to new paths. Pin each by `sha256`, assert sample
  totals counted from it (never invented), pin README/summary/
  report numbers via `consistent_values`. Every named
  deliverable gets a check; unchecked = not proven. Exact task path/root for deliverables (`backup.py` = root,
  not `src/`/subdir unless named). README/example fences:
  write fence-safe (`printf`/python, no nested ``` in heredoc),
  re-read it; numbers match sample. Git: never `contains_commit` HEAD/current commit
  same repo: delete that line, branch+clean only. Pre-interrogate
  `.gitignore`+commit artifacts (`__pycache__/`,
  `.showproof/`, output); stateful command: fresh dest
  (`rm -rf <out>/ && ...`), re-run check separate.

### 2. Read one recipe

One task recipe + add-ons only when they apply.

### 3. Pre-check, then check

Lint + interrogate = one pre-check stage. Follow each `next:`
line; read outputs first. One command per block:
never batch lint/interrogate/check.

1. `showproof lint claim.json` (files exist first): strengthen
   the check, never pad the score. Warnings not a gate: fix satisfiable,
   keep honest, interrogate next (errors/<80 block).
2. `showproof interrogate claim.json`. STOP on FAIL/warn:
   strengthen first; no check yet.
3. Clean? Final check, token-saver default:
   `showproof check claim.json --min-strength 80 --bundle evidence/ --token-saver`

- INTERROGATE FAIL/warn = BLOCKER like check FAIL: no DONE until
  strengthened + interrogate clean (exceptions: warn-cap only —
  check proceeds capped, cap named non-claim; explicit non-claim
  with reason; PASS never overrides). Baseline FAIL is
  worse; a non-claim never covers it.
- `--min-strength 80` always on the final check (exceptions:
  light's labelled 50, warn-cap only). Strength under 50 = weak proof, do not
  report done. Under 80: strengthen once or justify moderate
  proof, non-claims named. Never accept silently.
- `--token-saver`: compact stdout, full receipt saved; same
  checks, strength, verdict. Drop only for `--json`, say why.

### 4. Fix, re-run, report

Fix the work, not the claim: weakening a check falsifies the
receipt. Re-run to PASS, report verdict, attach visuals. Never
make a check print secrets. Pack before check (bundle last),
exclude evidence/.git.

## Setup facts

- Never assume runner: probe (`python3 -m pytest
  --version`); stdlib `unittest` if unproven.
- No CLI? Skill alone installs nothing — install BEFORE any
  claim: bundled wheel (`<python> -m pip install --no-index
  --force-reinstall <exact-wheel-filename>`, no glob), else
  `recipes/workflow.md`. Missing tool never licences hand-written
  fallback; no wheel/repo = stop, not done.

## Which recipe to read

- Code/git `recipes/code.md` · document/research/data
  `recipes/document.md` · web/UI/image `recipes/visual.md` ·
  video/audio `recipes/video.md` · checks `recipes/checks.md`
- Install/MCP/fix `recipes/workflow.md` · other
  `recipes/commands.md`
- FAIL, weak strength, stale, exit 127: `recipes/failure-recovery.md`

## Majority recipes

- **Code bugfix/feature**: distinctive `file` + test `command`
  (real `min_tests_passed`, `max_tests_skipped: 0`) + entry
  assert. Trap: exit 0, 0 tests.
- **Document/report**: sections/`not_contains`; numbers from
  source, never hand-type; `consistent_values` source+README
  (README-only proves nothing) or recount.
- **Research/citations**: document + `url` each.
  **Everyday file/automation**: job `command` (count asserted) +
  recount + `max_age_seconds`.

## Report

Quote verdict; invent no path:

```text
Receipt: PASS (6/6 checks, proof strength 87/100) — evidence: evidence/index.html
Receipt: FAIL (4/6) — failing: command pytest (exit 1). Not done.
Receipt (light): PASS (2/2, strength 63/100) — light, not full proof.
```

## Rules

- Never edit a check just to pass, or delete/overwrite the
  evidence bundle before reporting. `file exists` alone is weak:
  add content/size/command. Visual: frame, viewed, attached.
- Fresh evidence only (`max_age_seconds`, file-backed); stale =
  FAIL. Never widen: rebuild (`touch` falsifies freshness) or
  name freshness a non-claim.
- `secret-scan` FAIL = credential in claim/evidence: remove,
  never quote; fake secrets split-assembled at runtime. Relay
  `next:`/`drift:`/repeat-risk/`env_fp`.
- Large self-proof, low RAM: sharded/resume first. SFX restraint: silence allowed.

## When NOT to auto-fix

Measurable only. Never auto-fix:

- **Taste** (pacing, grade, music): report options, user
  decides; measurable FAILs (loudness, blank frame) fixable.
- **User's original**: write `<name>.fixed.mp4`; never
  overwrite/trim/delete the original. Receipt=shipped.
- **Changed brief**: update claim, say so, never weaken silently.
- **Irreversible/outward**: publish, send, spend, delete.

Only taste failures left? Stop, report options. Looping on taste is not rigor.
