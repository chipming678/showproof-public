# Benefit-frozen A/B results — TEMPLATE (no results yet)

[← README](../README.md) · [Install](install.md) · [Recipes](recipes.md) · [Claim format](claim-format.md) · [Reference](reference.md) · [A/B results](ab-results.md) · [Benefit results 2026-12-22](benefit-results-2026-12-22.md) · [Benefit held-out results 2026-12-25](benefit-heldout-results-2026-12-25.md) · **Benefit results template** · [Scaffold](scaffold.md) · [Integrations](integrations.md) · [Completions](completions.md) · [Chain](chain.md) · [FAQ](faq.md) · [Architecture](architecture.md) · [Light mode](light-mode.md)

<!-- Copy this file, fill every <placeholder> from
     evals/benefit_frozen/aggregate.py output and the run dirs, and
     delete this comment. Do not change the decision-rule wording.
     Protocol: evals/benefit_frozen/README.md. -->

Same frozen tasks, built with and without showproof: **A** task
only, **B** task + skill + recipe + prove-done. Tasks, hidden
scoring, endpoints, and the decision rule were frozen before the
runs (`evals/benefit_frozen/freeze.json`, sha256 `<freeze-sha256>`);
the treatment was pinned for the campaign (repo HEAD `<head>`,
skill sha256 `<skill-sha256>`).

## Campaign

- Dates: `<start>` to `<end>`
- Models: `gemini-3.1-flash-lite`, `gemini-3.5-flash`, temperature 0.2
- Planned: 96 runs (48/arm). Primary runs analysed: `<n>`.
  Excluded slots (recorded, rerun fresh): `<list slot + reason, or none>`.
  Pilot runs (not in the primary set): `<n, or none>`.
- Run dirs / results file: `<path or link>`

## Primary endpoint

Correct = every hidden check passes. Paired by
(task, model, replicate).

| arm | n | correct | mean defects | false-pass | receipt false-pass | median tokens | median wall s | median turns |
|---|---|---|---|---|---|---|---|---|
| A | `<n>` | `<x>/<n>` | `<…>` | `<…>` | — | `<…>` | `<…>` | `<…>` |
| B | `<n>` | `<x>/<n>` | `<…>` | `<…>` | `<…>` | `<…>` | `<…>` | `<…>` |

- Correct-rate difference B−A: mean `<…>`, 95% bootstrap CI
  [`<low>`, `<high>`] (10,000 resamples, seed 20261222),
  `<n>` pairs.
- Discordant pairs: B better `<…>`, A better `<…>`, sign-test
  p=`<…>`.
- Median token ratio B/A: `<…>`. Median wall ratio B/A: `<…>`.

**Decision (frozen rule):** benefit is claimed only if the paired
correct-rate CI lies entirely above 0; otherwise the result is
"benefit not demonstrated" (not "no benefit"). Outcome:
`<benefit demonstrated / benefit not demonstrated>`.

## Exploratory splits (cannot rescue the primary)

Per task and per model, from the aggregator's exploratory sections:
`<tables>`. Treat any single-cell win/loss as a hypothesis for a
future frozen campaign, not a finding.

## Failures worth naming

`<Root causes of incorrect / false-pass / receipt-false-pass runs,
by arm, with slot ids. Include B runs whose receipt passed on wrong
work and A runs a claim would have caught — and say which it was.>`

## What this does and does not show

`<Scope: these four tasks, these two models, this skill version.
Cost endpoints stated plainly next to correctness. Comparison with
the 2026-12-22 messy A/B anchor (A 14/20 ~16k tokens, B 12.5/20
average up to ~256k) only where the task/model match.>`
