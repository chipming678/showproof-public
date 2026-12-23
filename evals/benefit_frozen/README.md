# Benefit-frozen A/B protocol

A pre-registered, frozen test of whether showproof actually helps a
builder ship correct work — designed after the 2026-12-22 results in
`docs/ab-results.md`, where it did not: on the messy-reconcile task
arm A scored 14/20 at ~16k tokens, arm B averaged 12.5/20 across
reruns at up to ~256k tokens, and the backup-task gate was not
passed. Those runs were small (n=2–3), single-task, and B-only
reruns kept changing the treatment between measurements. This
protocol exists so the next claim, in either direction, rests on
tasks, scoring, and analysis that were frozen **before** the runs.

Freeze v2 ran on 2026-12-22 (74/96 slots; see
`docs/benefit-results-2026-12-22.md`, including its correction:
all 31 completed `gemini-3.5-flash` primary runs returned empty
replies that the v2 harness scored as final answers). Freeze v3
fixes that class of failure (below); a v3 campaign starts in a
fresh root and never resumes or pools v2 runs. Pilot runs are
plumbing checks and are never part of the result.

## Tasks (frozen)

Four tasks, each with a visible spec + seed, a hidden deterministic
scorer (no LLM judge), and a reference solution the scorer passes
100% (an empty workspace scores near zero). The model never sees the
scorer or reference; the harness guard refuses commands that reach
for them.

| id | kind | hidden checks | what it probes |
|---|---|---|---|
| `messy-reconcile` | data | 20 | the existing messy order/payment task and scorer (`evals/ab_messy_reconcile/`), unchanged |
| `backup` | code | 15 | recursive `.txt` backup, sha256 manifest, skip-unchanged, changed/stale/empty/missing cases, README numbers |
| `code-fix` | code | 18 | fixing a buggy interval library; hidden edge cases (touching, nested, zero-length, clipping, invalid), visible tests must not be weakened |
| `document` | document | 12 | report from seeded messy sales data; exact headline/table numbers recomputed by the scorer, sections, provided citations only |

Registry: `tasks.json`. Specs/seeds/scorers: `tasks/<id>/`.
Reference solutions: `reference/<id>/`.

## Freeze

`freeze.py` pins the protocol constants (arms, models, temperature,
replicates, endpoints, decision rule, exclusions) plus a sha256 of
every task, seed, scorer, reference, the harness, the aggregator,
and `schedule.json` into `freeze.json`. The harness runs
`freeze.py --check` before any model call and refuses on mismatch.

```sh
python3 evals/benefit_frozen/freeze.py --check
python3 evals/benefit_frozen/harness.py --plan
```

Changing a task, scorer, or protocol constant after runs start
invalidates the campaign. A change before a campaign is a new freeze
version: bump `PROTOCOL["version"]`, rerun `freeze.py --write`,
record why in the commit. A scorer crash mid-campaign stops the
campaign; fixing it means a new freeze and a restart, never a patch
under existing runs.

The treatment is not frozen — it is what is measured — but it must
be constant inside a campaign. Every run records the repo HEAD and
the skill/recipe sha256; `--campaign-pin FILE` atomically creates
a pin (HEAD + skill sha256 + worktree fingerprint) on first use —
parallel shard workers racing to create it cannot overwrite each
other — and refuses later B runs whose HEAD, skill, or uncommitted
changes differ. The aggregator also warns if primary runs span
freezes, skill versions, or recipe versions. Freeze version 2
(2026-12-22, before any campaign run) added campaign execution:
sharding/resume, per-run caps, locked-input hashing, and the
aggregate completeness report; endpoints and the decision rule
are unchanged from version 1. Freeze version 3 (2026-12-23,
after the v2 campaign) combines two fixes: empty/abnormal model
replies are API errors with in-call retry/backoff and a
pilot-per-model gate (below), and the locked inputs are
runner-enforced: a lock failure now forces the run incorrect
instead of being a diagnostic, so `correct` gained the
lock-intact condition. Tasks, scorers, models, caps, and the
decision rule are unchanged. Runs under version 2 are not
comparable, resumable, or poolable with version 3 runs; a v3
campaign starts in a fresh root. Freeze version 4
(2026-12-23, before any v3 primary run) only stops model
shell commands writing `__pycache__` into the locked tree
(`PYTHONDONTWRITEBYTECODE=1`), a false tamper report the
held-out pilot caught on a root runner; protocol constants
unchanged. Freeze version 5 added the API-error attempt
budget (8, separate from the 3 non-API attempts) and per-run
failed check IDs in the aggregate. Freeze version 6 syncs
the shared harness/campaign/aggregate with the held-out
honest-run audit: pilot pin separate from the primary pin,
resume stops on slot-identity/freeze mismatch in existing
runs, atomic `run.json`, aggregate totals/pilot/exploratory
sections and off-schedule exclusion. Tasks, models, caps,
endpoints, and the decision rule are unchanged through v6;
no v3-v5 primary campaign has been run.

## Design

- **Arms.** A: task only, no showproof mention. B: task + current
  `skills/showproof/SKILL.md` + the task's recipe (`code` or
  `document`) + prove-done instruction, CLI from the pinned repo.
  Identical reply protocol, seed, turn limit, and guard per task.
- **Models.** `gemini-3.1-flash-lite` (continuity with the Dec 22
  messy A/B) and `gemini-3.5-flash` (stronger; availability verified
  via the models list on the existing connector 2026-12-22).
  Temperature 0.2 for both. No model substitution mid-campaign; a
  substitute is a new campaign.
- **Runs.** 6 replicates × 4 tasks × 2 models × 2 arms = **96
  planned runs**: 48 per arm, 12 per arm per task (pooled across
  models), 6 per arm in each task×model cell. Pairs are
  (task, model, replicate); AB/BA order is counterbalanced 3/3 in
  every cell by the frozen `schedule.json`. This detects large
  effects; a small true benefit can still land inside the CI, which
  the decision rule reports as "not demonstrated", not "absent".
- **Turn limits** (frozen per task): messy-reconcile 14, backup 14,
  code-fix 12, document 12.

## Endpoints and decision rule (frozen)

- **Primary:** correct = every hidden check passes and the
  runner lock stayed intact. Paired B−A
  correct-rate difference pooled over all pairs, 95% percentile
  bootstrap CI (10,000 resamples, seed 20261222).
- **Secondary:** defects per run; false-pass rate (agent delivered
  a final answer while not correct); receipt false-pass rate in arm
  B (receipt PASS at strength ≥ 80 while not correct); tokens summed
  over turns (prompt counts resent context each turn), wall seconds,
  turns used.
- **Decision:** benefit is claimed only if the primary CI lies
  entirely above 0. Otherwise the result is "benefit not
  demonstrated" — never "no benefit". Cost endpoints are reported
  regardless of the correctness outcome. Per-task/per-model splits
  are exploratory and cannot rescue a failed primary.
- **Exclusions:** API error, all-credentials 429, or harness crash
  before a final answer excludes the attempt; it is recorded and
  the slot reruns fresh into a new attempt dir, up to 3 non-API
  attempts per slot (API-error attempts have their own budget
  of 8 and do not exhaust the slot). An empty/abnormal reply (no candidate, prompt block,
  non-STOP finish such as MAX_TOKENS/SAFETY, or empty text) is an
  API error, never a delivered final answer — in the v2 campaign
  exactly that misclassification scored 31 empty
  `gemini-3.5-flash` replies as finished runs. Turn-limit and
  cap-hit runs are included as scored. Pilot runs are excluded
  from the primary set by construction.
- **Retry/backoff (v3):** transient HTTP 429/500/502/503/504,
  timeouts, and empty/abnormal replies retry inside the call,
  across credentials, with 5/15/45/120s backoff (Retry-After
  honoured, capped at 300s); retries and per-turn reply
  diagnostics (finishReason, part kinds, prompt block) are
  recorded in `run.json`. Non-transient HTTP errors (bad model
  name/key) raise immediately. Slot attempts back off 120s/300s
  between tries so a slot cannot burn its 3 attempts inside one
  quota/outage window (v2 lost 22/96 slots that way); an
  exhausted slot resumes by rerunning `--run` with a higher
  `--max-attempts` after the window resets, never overwriting
  old attempts.
- **Per-run caps (frozen, symmetric):** 750,000 tokens summed over
  turns and 1,800 wall seconds, both arms, fixed for primary runs
  (a CLI override is refused — a mid-campaign budget cut would
  truncate arm B first). Sized ~2–3× the worst 2026-12-22 B token
  run (314,523) and >8× its wall, so they are safety ceilings,
  not budgets; a cap hit is recorded (`cap_hit`), scored as-is,
  and included like a turn-limit run, never rerun for cost. The
  wall cap is checked between turns, so one in-flight API call
  (240s timeout) or command (180s) can overshoot it. Pilot runs
  may lower both caps as a cost guard; pilot cap hits stay
  excluded and are dropped from estimates as censored.
- **Locked inputs (runner-enforced):** before the first model
  call, the runner locks seed/sample data and visible tests
  (`locked_seed_files` in `tasks.json`; for code-fix only
  `tests/test_intervals.py`, since `intervals.py`/`README.md` are
  named deliverables) read-only in both arms
  (`evals/runner_lock.py`, freeze-hashed): file blocks into the
  locked tree are refused by the harness, hashes + strict file
  identity are pinned in a manifest outside the workspace whose
  digest the runner holds, locked directories' entry lists are
  recorded, and the lock is re-verified after every turn.
  Edited/deleted inputs, writable-again files/directories,
  entries added to a locked directory (a planted
  `tests/conftest.py`), and root-level tamper plants
  (`conftest.py` above the tests, `sitecustomize.py`, `.pth`,
  `showproof.py`/`showproof/` shadowing the CLI) stop the run
  and force it incorrect — never an exclusion, and a PASS
  receipt over a broken lock is a receipt false-pass. New tests
  are new files *outside* the locked tree. Arm B gets the rule
  from the skill text in its prompt; the harness never reveals
  scorer/reference paths or the lock manifest to either arm,
  the guard refuses commands reaching for them, and the lock
  environment is stripped from model shell commands. Honest
  boundary: the model shell is the same user as the runner, so
  chmod bypasses are detected (ctime/identity/mode/entry
  checks), not made impossible.

## Running the campaign

External runner needed, same contract as `evals/ab_messy_reconcile`:
no credential ships with this repo. Set `GEMINI_API_KEY` (optionally
`GEMINI_API_KEY_2` / `GOOGLE_API_KEY` for 429 failover), or point
`SHOWPROOF_AB_CREDENTIAL_HELPER` + `SHOWPROOF_AB_CREDENTIALS` at an
operator-supplied helper. Only the credential label is recorded.

`campaign.py` is the execution surface. Default is plan (no model
calls); `--run` is the only action that calls a model. Layout
under `--root`: `campaign-pin.json`,
`runs/<task>/<model>/r<rep>-<arm>/attempt-<n>/`,
`pilot/<task>/<model>/r<label>-<arm>/attempt-<n>/`, and
`aggregate.md`/`aggregate.json` from `--aggregate`.

```sh
# Plan + shard plans (no model calls)
python3 evals/benefit_frozen/campaign.py --root /tmp/benefit
python3 evals/benefit_frozen/campaign.py --root /tmp/benefit --shard 0/4

# Pilot: 8 runs per model (4 tasks x 2 arms), excluded from
# primary. Pilot EVERY model: a primary --run refuses to start
# until each selected model has a completed pilot under --root
# (--skip-pilot-check overrides, not recommended).
python3 evals/benefit_frozen/campaign.py --root /tmp/benefit \
  --pilot --run --model gemini-3.1-flash-lite
python3 evals/benefit_frozen/campaign.py --root /tmp/benefit \
  --pilot --run --model gemini-3.5-flash

# Estimate tokens/time for the remaining schedule from the pilot
python3 evals/benefit_frozen/campaign.py --root /tmp/benefit \
  --estimate-from /tmp/benefit/pilot --workers 4

# Campaign: one process, 4 parallel slots (watch 429s), or four
# shard workers sharing --root: --shard 0/4 ... --shard 3/4 --run
python3 evals/benefit_frozen/campaign.py --root /tmp/benefit \
  --run --workers 4

# Aggregate (also: aggregate.py /tmp/benefit/runs /tmp/benefit/pilot)
python3 evals/benefit_frozen/campaign.py --root /tmp/benefit --aggregate
```

**Sharding.** `--shard i/n` partitions by (task, model, replicate)
pair, greedily balanced so each shard mixes tasks/models/arms
(4 shards = 24 slots each: 6 per task, 12 per model, 12 per arm)
and the counterbalanced AB/BA order inside a pair stays with one
worker. `--task`/`--model`/`--arm` (repeatable) carve out whole
cells instead or as well, e.g. one worker per task.

**Resume/exclusions.** Re-running `--run` resumes: a slot with a
non-excluded primary `run.json` whose slot identity and freeze
hash match this freeze is done and skipped; excluded or
incomplete attempts stay on disk and the slot reruns fresh into
the next `attempt-<n>` dir (never overwriting an attempt), up to
3 non-API + 8 API-error attempts, then the slot is reported
exhausted and shows as missing in the aggregate completeness
line. A scorer error, an identity/freeze mismatch in existing
runs (fresh root; never pool across freezes), or a pin mismatch
stops the campaign before new model calls. Pilot B runs pin to
`pilot-pin.json` only and never create the primary pin. The
aggregator counts one primary run per slot (duplicates are
warned about and ignored; off-schedule runs are excluded from
the analysis and named), lists excluded attempts, and reports
schedule completeness (done/96 + missing).

**Pilot + estimate.** Pilot runs are plumbing checks (harness,
guard, scorer, receipt extraction, locked-input hashing) and the
basis for the cost estimate: `--estimate-from` takes per
(task, model, arm) pilot medians of tokens/wall (falling back to
task/arm, then arm, then all pilots; cap-hit/excluded pilots are
dropped as censored) and extrapolates to the remaining slots,
with serial and per-worker wall. Parallel wall assumes workers
never idle and no 429 reruns — a floor, not a promise. Pilot
results are reported as pilot, with their numbers, and never
pooled into the primary set. Before any benefit pilot exists, the
2026-12-22 anchors (messy A ~16k tokens/~13s, B 103k–315k tokens/
35–109s; backup-gate B ~369k tokens at 30 turns) put a rough
prior at ~6–16M summed tokens and ~0.8–2.1h serial wall for 96
runs (~15–35 min at 4 workers if quota allows); replace it with
the pilot estimate before starting.

**Single slot** (debugging): `harness.py --task backup --arm b
--model gemini-3.1-flash-lite --replicate 1 --campaign-pin
/tmp/benefit/campaign-pin.json --out /tmp/benefit/one-slot`.
Each run dir holds `prompt.md`, `transcript.txt`, `score.json`,
and `run.json` (task/arm/model/replicate, freeze + prompt +
skill/recipe hashes, repo HEAD, turns, wall/API seconds, tokens,
caps + cap hit, locked-input mutations, score,
correct/false-pass, receipt verdict/strength, receipt
false-pass, exclusion reason). The hidden scorer runs only after
the agent finishes. `--dry-run-prompt` shows prompt size/hash,
seed + locked files, and caps with no credential and no model
call.

## Reporting

Use `docs/benefit-results-template.md`. It has placeholders only —
fill it from `aggregate.py` output and the run dirs, including
excluded slots and the cost endpoints, and link the freeze hash and
campaign pin. Do not edit the template's decision-rule wording to
fit the outcome.
