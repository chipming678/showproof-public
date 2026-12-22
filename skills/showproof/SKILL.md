---
name: showproof
description: Proof-of-done. Before claiming done: claim, check PASS, receipt. Triggers - done, proof.
---

# showproof

## Hard rule
- **Never claim a task is done, fixed, built, or working until `showproof check` PASSes (exit 0)** on a claim covering the work. No receipt = not complete. Manual verification never substitutes; your own output is not evidence.
- Exit 1 = FAIL: fix cause, re-run. Exit 2 = usage/claim error: fix claim. Never PASS. Cannot pass? FAIL + checks, delivery wording comes only after reading the PASS receipt. Planned ≠ run; never invent path.

## Cost rules
- Aim proof <3x; never overrides hard rules. Never re-run an unchanged command.
- Build first, prove last: inspect + lock, map, then deliverables batched. No doctor/init/lint/interrogate/prove until work exists, own checks pass; claim from map, never reverse-engineered from output.
- Exactly 1 task recipe (Max 2 with named add-on); never third/re-read.
- Stop caps = totals per prove, not per check: 3 prove runs total (initial + 2 fix/re-run); 2 lint passes; 2 interrogate strengthen passes. At cap: report FAIL, no loop. Light→full resets once.

## Step 0. One invocation, sticky
- Bare `showproof` = placeholder: one exact form (`.venv/bin/showproof`, Windows `.venv\Scripts\showproof.exe`, `PYTHONPATH=... python3 -m showproof`), for EVERY command; never mix.
- Form not given? Never bare; probe FIRST: POSIX `python3 --version`, Windows `python --version`, then `py -3 --version` (`python3` often a Store stub). Winner (3.10+) = sticky Python, ALL commands incl. claim `command` checks and template lines; Never mix `python`/`python3`/`py`: `<sticky-python> -m showproof`. Not-found (exit 127; Win 9009) never excuses no-receipt delivery: retry verbatim.
- No CLI? Skill installs nothing: install BEFORE any claim (`recipes/workflow.md`; wheel `pip install --no-index --force-reinstall <exact-wheel-filename>`, no glob). No wheel/repo = stop; never licences hand-written fallback. Runner `<sticky-python> -m pytest --version`, else stdlib `unittest`.

## Step 1. Set the workdir — inspect + Lock the inputs first
- `mkdir -p <workdir> && cd <workdir>` (PowerShell `New-Item -ItemType Directory -Force <workdir>; cd <workdir>`).
1. First turn = inspect only: read spec, seed/inputs. No deliverable/claim/template writes that same turn.
2. Locked inputs (seed, visible tests): Inputs a command reads are provided even if task/claim never says so: read-only, never overwrite/edit/delete. Never write/create seed files; missing = stop. Only a named deliverable is editable.
3. Before other work: `showproof lock-inputs <inputs>`, keep snippet + both `SHOWPROOF_INPUT_LOCK*` exports for claim `input_lock` (edit/delete FAIL). No input? Say so; no lock slot.
4. Pin each by `sha256`, test files too (unpinned runner caps 79); sample totals counted from it, never invented.

## Step 2. Light or full?
- Light only if ALL: tiny file tested. Escalate: visual/release/security/>1 file. Unsure = full.
1. Skip doctor/init/lint/interrogate; 2 checks: `file` (`contains`, `not_contains` stubs) + test `command` (`min_tests_passed` ≥3, `max_tests_skipped: 0`, `max_age_seconds`).
2. `showproof check claim.json --light` (gate 50, labelled light).
3. Red (FAIL)? Fix, re-run once; still red = full. Green (PASS)? red/green vs pre-fix `HEAD`/`HEAD^`; no base/never-failed = FAIL.

## Step 3. Map the requirements
1. Requirements + deliverables, BEFORE init; one check per requirement = requirements map; never map two requirements to one check.
2. Every named deliverable gets a check, mapped; unmapped caps 79. Exact task path/root for deliverables (`backup.py` = root, not `src/`/subdir unless named); unchecked = not proven, else non-claim.
3. `requirements`/`requirement_map`: each -> one check or `not_proven`; PARTIAL != done. Pinned manifest beats inline (89).

## Step 4. Anchor per requirement
- Anchor = independent evidence, not deliverable echo: runner, recount, `consistent_values`, build, pinned baseline. Copied total caps.
- Every requirement: its one check + anchor check. Pin report numbers via `consistent_values`: one entry per repeated number, `value` counted from locked input/recount (README-only proves nothing). Fences: write fence-safe (`printf`/python, no nested ``` in heredoc), re-read it; numbers match sample.

## Step 5. Read one recipe
- Exactly one task recipe (Max 2 with named add-on). Read BEFORE filling (Step 6); never re-read.
- `recipes/`: code `code.md`, doc/data `document.md`, web/UI `visual.md`, video `video.md`, checks `checks.md`, other `commands.md`. cap-exempt (setup/recovery): `recipes/workflow.md`; FAIL/weak strength/stale/exit 127 `recipes/failure-recovery.md`.

## Step 6. Claim skeleton first — Route to a template if it adds checks
- Claim skeleton first — template when it adds checks. Recipe claim example = skeleton: copy, swap in map values, write `claim.json` last. Covers every map line? Skip doctor/init.
- Lacks a shape? Init after map+deliverables: `showproof init claim.json --suggest` (or `--template code|video|web|api|document|data`, `--from ARTIFACT`).
- Doctor only when it can change something (first use, just installed, tools uncertain): `showproof doctor --claim claim.json`. Known tools: skip it.
- No template fits? Hand-write from spec, say why. `template route: ... is stronger`: add/restart. Action, not advice.
Pure-fill:
- Build, run, read output/files first; only then fill claim checks (from spec + locked input + output read, never guessed). Fill `input_lock` from Step 1 snippet (never re-lock after work), `requirements` 1:1, `consistent_values` per number. Delete a slot only if none applies (non-claim).
- Edit in place: REPLACE_ME from spec, bounds real. Keep checks, add lacking. never overwrite it with a hand-written claim, never re-run `init` over it (refusal=exists, edit), never delete template checks (only `OPT-IN` may go). Wrong type? `init --force --template CORRECT`.
Claim rules:
- `claim.json` by work; forward slashes (`.venv/Scripts/python.exe`; lone `\\` = invalid escape). Fields exact (unknown = error, never ignored): BOTH `task` AND `claim` (`task`-only = incomplete) + `checks` (each `type`); checks FAIL on broken/fake work. `max_age_seconds` optional, file-backed.
- Git: never `contains_commit` HEAD/current same repo: delete that line, branch+clean only. Pre-interrogate `.gitignore`+commit artifacts (`__pycache__/`, `.showproof/`, output). Stateful: fresh dest (`rm -rf <out>/ && ...`).
Majority shapes: code `file`+test+entry; document sections+numbers; research +`url`.

## Step 7. Prove: one command, tool owns the verdict
- Lint + interrogate = one pre-check stage inside prove (lint -> interrogate -> check; tool writes receipt). Typed PASS/DONE is not a verdict. Prove alone replaces separate lint+interrogate+check runs. One command per block: never batch lint/interrogate/check. Follow `next:`.
1. `showproof prove claim.json --bundle evidence/` (gate 80 default, compact `--token-saver`, receipt `.showproof/receipt.json`; same checks, strength, verdict).
2. Stage FAIL? Diagnose (max 2 each): `showproof lint claim.json` (strengthen the check, never pad the score; Warnings not a gate: fix satisfiable, keep honest, interrogate next (errors/<80 block)), then `showproof interrogate claim.json`. STOP on FAIL/warn.
- INTERROGATE FAIL/warn = BLOCKER like check FAIL: no DONE until strengthened + interrogate clean. Exceptions: warn-cap, explicit non-claim+reason. PASS never overrides. Baseline FAIL is worse. Warn-cap plain: sole warning = coverage gap capping <80; proceed sans 80 gate, cap = non-claim, no loop.
- `--min-strength 80` always on the final check (prove default), except light 50/warn-cap. Strength under 50 = weak proof. Moderate 50–79 ≠ PASS at 80: strengthen, or name non-claims + lower gate pre-prove, report "moderate, not full". Never accept silently; never lower gate after FAIL.

## Step 8. Fix, re-run prove
1. Fix the work, not the claim (weakening a check falsifies the receipt). Re-run prove after change only; 3 prove runs total max. Same failure twice = stop/change. FAIL at cap? Report FAIL, not done. PASS? Verdict+visuals.
- Never make a check print secrets/edit to pass/delete/overwrite the evidence bundle pre-report. `file exists` weak: add content/size/command. Visual: frame, viewed, attached.
- Fresh evidence only (`max_age_seconds`); stale = FAIL, never widen: rebuild or non-claim. `secret-scan` FAIL: remove credential, never quote; fake secrets split-assembled at runtime. Relay `next:`/`drift:`/`env_fp`; low RAM sharded/resume; SFX restraint.

## Step 9. Report (quote verdict)
```text
Receipt: PASS (6/6, strength 87/100) — evidence/index.html
Receipt: FAIL (4/6) — failing: command pytest (exit 1). Not done.
```

## When NOT to auto-fix
Measurable only; never taste/irreversible acts. Original `<name>.fixed.mp4`; never overwrite/trim/delete the original. Taste only? Stop. Looping on taste is not rigor.
