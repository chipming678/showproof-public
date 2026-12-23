---
name: showproof
description: Proof-of-done. Before claiming done: claim, check PASS, receipt. Triggers - done, proof.
---

# showproof

Never say done, fixed, built, or working until `showproof prove`
PASSes (exit 0) and you have read its receipt. No receipt = not
done. Your own output or a manual check is not evidence. Planned
is not run; never invent a path.

`showproof` below means your one exact invocation (for example
`.venv/bin/showproof` or `<python> -m showproof`). Use that same
form for every command; never mix forms. No CLI yet, unsure which
Python, or on Windows? Read `recipes/workflow.md` first and
install before any claim. This skill installs nothing.

1. **Look first. Lock the inputs.** `mkdir -p <workdir> && cd
   <workdir>`. First
   turn: read the spec and inputs only; write nothing. Inputs a
   command reads are read-only, even if the task never says so:
   never edit, delete, or create seed files. Missing input = stop.
   Only a named deliverable is editable. Before other work run
   `showproof lock-inputs <inputs>`; keep its snippet and both
   exports for the claim. Pin inputs and test files by `sha256`.
   Count sample totals from the inputs; never invent them. No
   inputs? Say so; use no lock slot.
2. **Map the work.** List requirements and deliverables before
   writing the claim. One check per requirement; never map two
   requirements to one check. Every deliverable gets a check at
   its exact named path, or is named `not_proven`. PARTIAL is not
   done. Each requirement also needs an anchor: independent
   evidence (test runner, recount, build, pinned baseline), not
   the deliverable repeating itself. Pin repeated numbers with
   `consistent_values`, counted from the locked input.
3. **Read one recipe. Build first.** Exactly one task recipe
   (max 2 with a named add-on); never a third, never re-read:
   code `recipes/code.md`, document/data `recipes/document.md`,
   web/UI `recipes/visual.md`, video `recipes/video.md`, checks
   `recipes/checks.md`, other `recipes/commands.md`.
   `recipes/workflow.md` and `recipes/failure-recovery.md`
   (FAIL, weak strength, stale, exit 127) are cap-exempt
   setup/recovery. Build the work, run it, read the
   output; prove last. The claim comes from the map, never
   reverse-engineered from the output. Light route only for a
   tiny tested one-file fix; visual, release, security, or more
   than one file = full. Unsure = full.
4. **Write `claim.json` last.** Copy the recipe example or a
   template (`showproof init claim.json --suggest`) and edit it
   in place: real bounds, no `REPLACE_ME`, keep its checks (only
   `OPT-IN` checks may go). Never overwrite it with a hand-written
   claim or re-run `init` over it. Fields are exact: `task` and
   `claim` and `checks`, each check with a `type`; unknown field
   = error. Use forward slashes in paths. Fill `input_lock`,
   `requirements`, and `consistent_values` from the spec, locked
   inputs, and output you read; never guess, never re-lock.
   `showproof doctor --claim claim.json` only when tools are
   uncertain. Details:
   `recipes/workflow.md`.
5. **Prove with one command.**
   `showproof prove claim.json --bundle evidence/`
   Prove runs lint, then interrogate, then check, at gate 80,
   and writes the receipt (`.showproof/receipt.json`). A typed
   PASS is not a verdict; the receipt is. Follow its `next:` line.
   Never batch separate lint/interrogate/check runs as the route.
   Diagnose only with `showproof lint claim.json`, then
   `showproof interrogate claim.json`, max 2 each.
6. **Fix, then re-prove.** Exit 1 = FAIL: fix the work, not the
   claim. Never weaken a check, lower the gate, delete the
   evidence bundle, or make a check print secrets. Exit 2 = fix
   the claim or invocation; it is never a PASS. Interrogate FAIL
   or warn blocks like a check FAIL (warn-cap exception:
   `recipes/workflow.md`). Re-run prove only after a change;
   never re-run an unchanged command. Same failure twice, or 3
   prove runs total: stop and report FAIL, not done. Stale
   evidence: rebuild it; never widen the age limit. Auto-fix
   measurable faults only, never taste, never overwrite the
   original. Aim for proof under 3x the work; cost never
   overrides these rules.
7. **Report the receipt.** Quote its verdict, counts, strength,
   and bundle path. Attach visual evidence you actually viewed.
   Name non-claims and moderate proof (strength 50-79) plainly;
   never dress them up as a full PASS.

```text
Receipt: PASS (6/6, strength 87/100) — evidence/index.html
Receipt: FAIL (4/6) — failing: command pytest (exit 1). Not done.
```
