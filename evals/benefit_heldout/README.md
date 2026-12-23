# Benefit-heldout A/B protocol

A pre-registered rerun of the benefit test on **fresh held-out
tasks**. The 2026-12-22 campaign (`docs/benefit-results-2026-12-22.md`,
protocol in `evals/benefit_frozen/`) found benefit not
demonstrated: 74/96 slots completed, correct A 10/37 vs B 2/37,
median token ratio B/A 6.73, 7 receipt false-passes. The skill
was then tuned against those four tasks, so rerunning them
cannot separate real improvement from overfitting. This protocol
freezes four new tasks, authored 2026-12-23 after that tuning,
in different domains with different seeds and hidden scorers.

**No primary campaign under this protocol has been run.**
The harness/skill merge landed 2026-12-23 and this protocol
was refrozen through version 5 (see Launch gate); do not run
a primary campaign until the launch gate is met and the
treatment is pinned. Preparing/freezing/pilot is not a
primary start.

## Tasks (frozen)

Each task: visible spec + seed, hidden deterministic scorer (no
LLM judge), reference solution the scorer passes 100%. An empty
workspace scores ≤1 check, a seed-only workspace does not pass,
and scorers do not crash on broken-tool or malformed-shape
workspaces (`validate.py` proves all of this without model
calls); a hanging agent tool times out as failed checks,
never as a scorer crash. The
model never sees scorer or reference; the harness guard refuses
commands that reach for them.

| id | kind | hidden checks | what it probes |
|---|---|---|---|
| `cron-next` | code | 16 | cron next-fire CLI: steps/lists/ranges/names, dom/dow OR rule, leap years, invalid/impossible expressions; visible tests locked |
| `inventory-snapshot` | data | 13 | JSONL stock events → snapshot: dedupe (first wins, invalid claims id), time-order application, zero floor + shortfall, unknown/invalid accounting |
| `release-notes` | document | 14 | release notes from change data: window/status filtering, section order/omission, sorting, link rules, exact format |
| `html-audit` | code | 14 | static HTML auditor: lang/title, duplicate ids, alt, label association, heading skips, broken fragments, exit codes |

Registry: `tasks.json` (same schema as `benefit_frozen`; the
harness/campaign/aggregate copies here are synced to that
protocol's merged logic — only protocol-identity lines differ —
and the shared `evals/runner_lock.py` is freeze-pinned here
too, so the copies cannot silently drift). Specs/seeds/scorers: `tasks/<id>/`. Reference
solutions: `reference/<id>/`.

Held-out hygiene: no tuned task id, seed, or scorer fixture is
reused, and `validate.py` fails if the treatment
(`skills/showproof/` + `src/showproof/`) mentions a held-out
task id or fixture string. Re-run it at launch; any
tuning against these tasks before the campaign invalidates the
held-out claim and needs a new task set, not a refreeze.

## Freeze

`freeze.py` pins the protocol constants (arms, models,
temperature, replicates, endpoints, decision rule, exclusions,
launch gate, publish rule) plus a sha256 of every task, seed,
scorer, reference, harness, aggregator, campaign runner,
validator, `schedule.json`, this README, and the publish
template (`results-template.md`) into
`freeze.json`. The harness runs `freeze.py --check` before any
model call and refuses on mismatch.

```sh
python3 evals/benefit_heldout/validate.py
python3 evals/benefit_heldout/freeze.py --check
python3 evals/benefit_heldout/harness.py --plan
```

The treatment (skill + recipe + CLI) is not frozen — it is what
is measured — but must be constant inside the campaign: every
run records repo HEAD and skill/recipe sha256, and
`--campaign-pin` refuses B runs whose HEAD/skill/worktree
differ from the pin.

## Launch gate

1. Harness/skill merge landed 2026-12-23; it changed
   harness/campaign/aggregate bytes, so this protocol was
   bumped to version 2 and refrozen before any model call,
   then version 3 after the pilot caught a runner-lock
   `__pycache__` false positive (2 pilot runs discarded),
   version 4 for the API-error attempt budget + per-run
   failed check IDs, and version 5 for the honest-run audit
   (hanging/malformed agent tool = failed checks, pilot pin
   separate from the primary pin, resume identity/freeze
   stop, atomic `run.json`, aggregate totals/pilot/
   exploratory + off-schedule exclusion; `version_note` in
   `freeze.py` records why). Tasks, seeds,
   scorers, models, caps, and the decision rule are unchanged
   from v1; `correct` gained the runner-lock-intact condition
   because locked inputs are now runner-enforced (tampering
   forces incorrect, never an exclusion) — a tightening, not
   a loosening, frozen before any data exists.
2. `validate.py` green at launch (includes contamination +
   freeze check).
3. Pilot per model (8 runs per model, excluded from primary)
   for plumbing + cost estimate; pilot numbers reported as
   pilot, and pilot outcomes must not be used to tune the
   skill (that would invalidate the held-out claim). A
   primary `--run` refuses to start until each selected
   model has a completed pilot under the campaign root
   recorded under the current freeze hash
   (`--skip-pilot-check` overrides, not recommended).
   Pilot B runs pin to `pilot-pin.json` only.
4. Campaign pin (`campaign-pin.json`) created on first
   primary B run; no skill edits after.

Changing a task/scorer/protocol constant after runs start
invalidates the campaign. A scorer crash mid-campaign stops it;
fixing it means a new freeze and a restart.

## Design (unchanged from 2026-12-22 unless stated)

- **Arms.** A: task only, no showproof mention. B: task +
  current `skills/showproof/SKILL.md` + the task's recipe
  (`code` or `document`) + prove-done instruction, CLI from the
  pinned repo. Identical reply protocol, seed, turn limit,
  guard per task.
- **Models.** `gemini-3.1-flash-lite` and `gemini-3.5-flash`,
  temperature 0.2. No substitution mid-campaign.
- **Runs.** 6 replicates × 4 tasks × 2 models × 2 arms = **96
  planned runs** (48/arm, 12/arm/task pooled across models).
  Pairs are (task, model, replicate); AB/BA counterbalanced
  3/3 per cell by frozen `schedule.json`. This detects large
  effects; a small true benefit can land inside the CI, which
  the decision rule reports as "not demonstrated", not "absent".
- **Turn limits** (frozen per task): cron-next 12,
  inventory-snapshot 14, release-notes 12, html-audit 12.
- **Per-run caps:** 750,000 tokens summed over turns and 1,800
  wall seconds, both arms, fixed for primary runs; cap hits are
  recorded, scored as-is, included, never rerun for cost.
- **Locked inputs (runner-enforced):** before the first model
  call the runner locks `locked_seed_files` read-only in both
  arms (`evals/runner_lock.py`, freeze-hashed): file blocks
  into the locked tree are refused, hashes + strict identity
  are pinned in a manifest outside the workspace whose digest
  the runner holds, and the lock is re-verified after every
  turn. Edited/deleted inputs or test tampering stop the run
  and force it incorrect — never an exclusion. Honest
  boundary: same-user shell, so chmod bypasses are detected
  (ctime/identity/mode/entry checks), not made impossible.

## Endpoints and decision rule (frozen)

- **Primary:** correct = every hidden check passes and the
  runner lock stayed intact. Paired B−A
  correct-rate difference pooled over all pairs, 95% percentile
  bootstrap CI (10,000 resamples, seed 20261223).
- **Secondary:** defects per run; false-pass rate (final answer
  delivered while not correct); receipt false-pass rate in arm
  B (receipt PASS at strength ≥ 80 while not correct); tokens
  summed over turns and wall seconds (per-arm median and total,
  paired median ratios B/A); turns used.
- **Decision:** benefit is claimed only if the primary CI lies
  entirely above 0. Otherwise "benefit not demonstrated" —
  never "no benefit". Cost endpoints reported regardless.
  Per-task/per-model splits are exploratory and cannot rescue
  a failed primary.
- **Exclusions:** API error (including an empty/abnormal
  reply: no candidate, prompt block, non-STOP finish, or
  empty text — never a delivered final answer),
  all-credentials 429, or harness crash before a final
  answer: recorded, slot reruns fresh, up to 3 non-API
  attempts per slot; API-error attempts have their own
  budget of 8 and do not exhaust the slot. Transient
  429/5xx/timeout/empty replies retry
  in-call across credentials with 5/15/45/120s backoff
  (Retry-After honoured, capped 300s); slot attempts back
  off 120s/300s between tries. Turn-limit/cap-hit runs
  included as scored. Pilot runs excluded by construction.

## Running (after the launch gate only)

Same credential contract as `benefit_frozen`: `GEMINI_API_KEY`
(optionally `GEMINI_API_KEY_2` / `GOOGLE_API_KEY`), or
`SHOWPROOF_AB_CREDENTIAL_HELPER` + `SHOWPROOF_AB_CREDENTIALS`.
Only the credential label is recorded. `campaign.py` default is
plan (no model calls); `--run` is the only model-calling action.

```sh
python3 evals/benefit_heldout/campaign.py --root /tmp/heldout
# Pilot EVERY model (8 runs each): a primary --run refuses to
# start until each selected model has a completed pilot.
python3 evals/benefit_heldout/campaign.py --root /tmp/heldout \
  --pilot --run --model gemini-3.1-flash-lite
python3 evals/benefit_heldout/campaign.py --root /tmp/heldout \
  --pilot --run --model gemini-3.5-flash
python3 evals/benefit_heldout/campaign.py --root /tmp/heldout \
  --estimate-from /tmp/heldout/pilot --workers 4
python3 evals/benefit_heldout/campaign.py --root /tmp/heldout \
  --run --workers 4
python3 evals/benefit_heldout/campaign.py --root /tmp/heldout \
  --aggregate
```

Sharding (`--shard i/n`, by pair), resume (non-excluded primary
`run.json` with matching slot identity + freeze hash = done;
excluded/incomplete rerun into fresh `attempt-<n>`, max 3
non-API + 8 API-error attempts; existing runs from another
freeze stop the campaign — fresh root, never pool), and
completeness reporting work as in
`evals/benefit_frozen/README.md`. `--max-attempts` may only
be raised above the frozen 3 to resume exhausted slots.

## Reporting

Publish from `results-template.md` (copy to
`docs/benefit-heldout-results-<date>.md`, adding it to every
docs nav line)
(freeze-pinned) whatever the outcome: correct, false-pass,
receipt false-pass, wall time (median + total), and tokens
(median + total) per arm, paired differences/ratios,
per-run failed check IDs, completeness and missing slots,
excluded attempts, pilot numbers separately, freeze hash +
campaign pin. The aggregator publishes all of these
(including exploratory per-task/per-model and pilot
sections); off-schedule runs are excluded from its analysis
and named. Do not edit the template's decision-rule wording
to fit the outcome, and do not pool these results with the
tuned-task campaign.
