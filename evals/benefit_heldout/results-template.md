# Benefit-heldout A/B results — TEMPLATE (no results yet)

Protocol: [README.md](README.md) · Prior campaign: [docs/benefit-results-2026-12-22.md](../../docs/benefit-results-2026-12-22.md)

<!-- Copy this file to docs/benefit-heldout-results-<date>.md
     (and add it to every docs nav line, per the docs nav test),
     fill every <placeholder> from
     evals/benefit_heldout/campaign.py --aggregate output and
     the run dirs, and delete this comment. Publish whatever
     the outcome. Do not change the decision-rule wording, and
     do not pool with the tuned-task (benefit_frozen) campaign.
     Protocol: evals/benefit_heldout/README.md. This template
     is pinned in evals/benefit_heldout/freeze.json. -->

Fresh held-out tasks (authored after the skill was tuned on the
2026-12-22 campaign tasks; no tuned task/seed/scorer reused),
built with and without showproof: **A** task only, **B** task +
skill + recipe + prove-done. Tasks, hidden scoring, endpoints,
and the decision rule were frozen before the runs
(`evals/benefit_heldout/freeze.json`, sha256 `<freeze-sha256>`,
protocol version `<version>`); the treatment was pinned for the
campaign (repo HEAD `<head>`, skill sha256 `<skill-sha256>`).
Contamination check at launch (`validate.py`: treatment
skill+recipes+CLI mentions no held-out task/fixture):
`<pass / details>`. Pilot pin / pilot skill sha256 (pilot
must not have tuned the skill): `<pilot-pin / sha / none>`.

**Outcome: `<benefit demonstrated / benefit not demonstrated>`.**
`<One plain paragraph: correct per arm, false-pass and receipt
false-pass, token/time cost, completeness. State the bad news
in this paragraph too, not only below.>`

## Campaign

- Dates: `<start>` to `<end>`
- Models: `gemini-3.1-flash-lite`, `gemini-3.5-flash`,
  temperature 0.2
- Tasks: `cron-next`, `inventory-snapshot`, `release-notes`,
  `html-audit`
- Planned: 96 runs (48/arm). Primary runs analysed: `<n>`.
  Excluded attempts (recorded, rerun fresh): `<n + reasons>`.
  Pilot runs (not in the primary set): `<n, or none>`.
- Run dirs / results file: `<path or link>`

### Completeness: `<done>`/96, missing `<n>` slots

`<Missing slot ids + reason each (e.g. exhausted attempts on
api_error), unpaired completed runs, and whether missingness
clusters by task/model/arm. Missing slots are not scored as
failures and not replaced. Write "none" only if 96/96.>`

## Primary endpoint

Correct = every hidden check passes and the runner lock
stayed intact. Paired by
(task, model, replicate). False-pass = the agent delivered a
final answer while not correct. Receipt false-pass (arm B
only) = receipt PASS at strength ≥ 80 while not correct.
Tokens are summed over turns (prompt counts resent context
each turn).

| arm | n | correct | mean defects | false-pass | receipt false-pass | median tokens | total tokens | median wall s | total wall s | median turns |
|---|---|---|---|---|---|---|---|---|---|---|
| A | `<n>` | `<x>/<n>` (`<rate>`) | `<…>` | `<x>/<n>` | — | `<…>` | `<…>` | `<…>` | `<…>` | `<…>` |
| B | `<n>` | `<x>/<n>` (`<rate>`) | `<…>` | `<x>/<n>` | `<x>/<n>` | `<…>` | `<…>` | `<…>` | `<…>` | `<…>` |

- Correct-rate difference B−A: mean `<…>`, 95% bootstrap CI
  [`<low>`, `<high>`] (10,000 resamples, seed 20261223),
  `<n>` pairs.
- Discordant pairs: B better `<…>`, A better `<…>`, sign-test
  p=`<…>`.
- Paired defects difference B−A: mean `<…>`, 95% bootstrap CI
  [`<low>`, `<high>`].
- Median token ratio B/A: `<…>`. Median wall ratio B/A: `<…>`.
- Cap hits: A `<…>`, B `<…>`. Runner-lock failures /
  locked-input mutation: A `<…>` runs, B `<…>` runs.
  Turn limit hit: A `<…>`, B `<…>`.

**Decision (frozen rule):** benefit is claimed only if the
paired correct-rate CI lies entirely above 0; otherwise the
result is "benefit not demonstrated" (not "no benefit").
Outcome: `<benefit demonstrated / benefit not demonstrated>`.
`<If the CI lies entirely below 0, say so plainly here.>`

## Exploratory splits (cannot rescue the primary)

Per task and per model, correct/false-pass/median tokens/
median wall per arm, from the aggregator's exploratory
sections: `<tables>`. Treat any single-cell win/loss as a
hypothesis for a future frozen campaign, not a finding.

## Per-run failed checks

`<Aggregator per-run table verbatim: slot, correct, passed/
total, failed check IDs, receipt verdict/strength, receipt
false-pass. Every incorrect/false-pass run must be auditable
from this table alone; do not summarise it away.>`

## Failures worth naming

`<Root causes of incorrect / false-pass / receipt-false-pass
runs, by arm, with slot ids. Include B runs whose receipt
passed on wrong work and A runs a claim would have caught —
and say which it was. Name any task/scorer defect found; a
scorer defect found mid-campaign stops it (new freeze +
restart), it is not patched under existing runs.>`

## Pilot (excluded from primary)

`<Pilot n, correct/false-pass/median tokens/median wall per
arm, and the pre-campaign cost estimate vs actual totals.>`

## What this does and does not show

`<Scope: these four held-out tasks, these two models, this
skill version. Cost endpoints stated plainly next to
correctness. Comparison with the 2026-12-22 tuned-task
campaign (74/96, correct A 10/37 vs B 2/37, median token ratio
6.73, 7 receipt false-passes) as context only — different
tasks, never pooled. What would change the conclusion: a
larger/other held-out set, other models, a cheaper B arm.>`
