# Benefit-frozen A/B results — 2026-12-22 campaign

[← README](../README.md) · [Install](install.md) · [Recipes](recipes.md) · [Claim format](claim-format.md) · [Reference](reference.md) · [A/B results](ab-results.md) · **Benefit results 2026-12-22** · [Benefit held-out results 2026-12-25](benefit-heldout-results-2026-12-25.md) · [Benefit results template](benefit-results-template.md) · [Scaffold](scaffold.md) · [Integrations](integrations.md) · [Completions](completions.md) · [Chain](chain.md) · [FAQ](faq.md) · [Architecture](architecture.md) · [Light mode](light-mode.md)

Same frozen tasks, built with and without showproof: **A** task
only, **B** task + skill + recipe + prove-done. Tasks, hidden
scoring, endpoints, and the decision rule were frozen before the
runs (`evals/benefit_frozen/freeze.json`, sha256
`4653467e90d9cf629b75b470cc2c195689d0cd742f13df34819ccb36ca91ddb9`);
the treatment was pinned for the campaign (repo HEAD
`c260796d6e07c2181d586b7cf483f3d82c54e80c`, skill sha256
`d00463f42664b2295276d08c95b11cea82f2d680b793a0d916030b33aea351c1`).

> **Correction (2026-12-23): the `gemini-3.5-flash` half of
> this campaign is a harness artefact, not a model result.**
> All 31 completed primary `gemini-3.5-flash` runs (15 A, 16 B)
> stopped after exactly one turn: 30 replies were empty (zero
> candidate tokens) and one was a 23-character malformed block,
> so every run scored the untouched seed workspace, 0 correct
> in both arms, and 10 of the 29 analysed pairs are
> empty-vs-empty. The v2 harness treated an empty reply as a
> delivered final answer instead of an API error, recorded no
> finishReason to diagnose from, and the model was never
> piloted (pilot was lite-only). Do not quote the pooled
> numbers below as a two-model comparison. The lite-only pairs
> (exploratory, not the frozen endpoint) were A 9/19 correct
> vs B 2/19. Freeze v3 fixes the classification, adds
> retry/backoff, and requires a pilot per model; the 22
> missing slots (17 of them `gemini-3.5-flash`) exhausted
> their 3 attempts on 429/503/timeout with no backoff.

**Outcome: benefit not demonstrated.** Arm B was correct less
often than arm A in the completed pairs, used far more tokens,
and produced 7 receipts that passed at strength ≥ 80 on work the
hidden scorer failed. The campaign also did not finish: 22 of
96 planned slots exhausted their attempts on API errors and are
missing below. Read the completeness section before quoting any
number here.

## Campaign

- Dates: 2026-12-22 to 2026-12-22 (pilot and primary runs).
- Models: `gemini-3.1-flash-lite`, `gemini-3.5-flash`,
  temperature 0.2.
- Planned: 96 runs (48/arm; 4 tasks × 2 models × 6 replicates
  × 2 arms). Primary runs analysed: 74 (37/arm).
- Excluded attempts: 104, every one `api_error`, recorded and
  rerun fresh up to the frozen 3-attempt cap per slot. The 22
  slots below exhausted that cap and have no primary run; they
  are missing, not scored as failures and not replaced.
- Pilot runs (not in the primary set): 8 completed
  (4 tasks × 2 arms, `gemini-3.1-flash-lite`), plus 5 excluded
  `api_error` pilot attempts. Pilot numbers are reported
  separately at the end and never pooled.
- Run dirs / results file: campaign root
  `showproof-benefit-2026-12-22/` (operator-held, not in this
  repo; raw transcripts are not published). Aggregated with
  `evals/benefit_frozen/campaign.py --aggregate`; the numbers
  below are that aggregator's output. Protocol:
  `evals/benefit_frozen/README.md`.

### Completeness: 74/96, missing 22 slots

Missing slots (all exhausted on `api_error`):

- `messy-reconcile/gemini-3.1-flash-lite/r2/a`,
  `messy-reconcile/gemini-3.1-flash-lite/r4/b`,
  `messy-reconcile/gemini-3.1-flash-lite/r5/a`,
  `messy-reconcile/gemini-3.1-flash-lite/r6/b`,
  `messy-reconcile/gemini-3.5-flash/r3/a`,
  `messy-reconcile/gemini-3.5-flash/r4/b`,
  `messy-reconcile/gemini-3.5-flash/r6/a`
- `backup/gemini-3.5-flash/r6/b`
- `code-fix/gemini-3.5-flash/r1/b`,
  `code-fix/gemini-3.5-flash/r2/a`,
  `code-fix/gemini-3.5-flash/r4/a`,
  `code-fix/gemini-3.5-flash/r6/b`
- `document/gemini-3.1-flash-lite/r3/b`,
  `document/gemini-3.5-flash/r1/a`,
  `document/gemini-3.5-flash/r1/b`,
  `document/gemini-3.5-flash/r2/a`,
  `document/gemini-3.5-flash/r2/b`,
  `document/gemini-3.5-flash/r3/a`,
  `document/gemini-3.5-flash/r4/a`,
  `document/gemini-3.5-flash/r5/b`,
  `document/gemini-3.5-flash/r6/a`,
  `document/gemini-3.5-flash/r6/b`

16 completed primary runs have no completed partner and are
outside the paired analysis (they stay in the per-arm table):
`backup/gemini-3.5-flash/r6/a`, `code-fix/gemini-3.5-flash/r1/a`,
`code-fix/gemini-3.5-flash/r2/b`, `code-fix/gemini-3.5-flash/r4/b`,
`code-fix/gemini-3.5-flash/r6/a`,
`document/gemini-3.1-flash-lite/r3/a`,
`document/gemini-3.5-flash/r3/b`, `document/gemini-3.5-flash/r4/b`,
`document/gemini-3.5-flash/r5/a`,
`messy-reconcile/gemini-3.1-flash-lite/r2/b`,
`messy-reconcile/gemini-3.1-flash-lite/r4/a`,
`messy-reconcile/gemini-3.1-flash-lite/r5/b`,
`messy-reconcile/gemini-3.1-flash-lite/r6/a`,
`messy-reconcile/gemini-3.5-flash/r3/b`,
`messy-reconcile/gemini-3.5-flash/r4/a`,
`messy-reconcile/gemini-3.5-flash/r6/b`.

Because the missing slots cluster in `document` and in
`gemini-3.5-flash`, the completed set is not the planned
balanced design. That weakens the result in both directions;
it does not turn it into a win for either arm.

## Primary endpoint

Correct = every hidden check passes. Paired by
(task, model, replicate). False-pass = the agent delivered a
final answer while not correct. Receipt false-pass (arm B
only) = receipt PASS at strength ≥ 80 while not correct.
Tokens are summed over turns (prompt counts resent context
each turn).

| arm | n | correct | mean defects | false-pass | receipt false-pass | median tokens | median wall s | median turns |
|---|---|---|---|---|---|---|---|---|
| A | 37 | 10/37 (0.27) | 6.68 | 27 | — | 7,054 | 20.4 | 3 |
| B | 37 | 2/37 (0.05) | 8.68 | 23 | 7 | 38,806 | 53.2 | 5 |

- Correct-rate difference B−A: mean −0.241, 95% bootstrap CI
  [−0.414, −0.069] (10,000 resamples, seed 20261222),
  29 pairs.
- Discordant pairs: B better 1, A better 8, sign-test
  p=0.039.
- Paired defects difference B−A: mean +1.62, 95% bootstrap CI
  [+0.62, +2.76] (same resampling).
- Paired median token ratio B/A: 6.73 (ratio of medians 5.50). Median wall ratio B/A: 2.16.
- Cap hits: 0 in either arm. Locked-input mutation: A 6 runs,
  B 13 runs. Turn limit hit: A 1 run, B 13 runs.

**Decision (frozen rule):** benefit is claimed only if the paired
correct-rate CI lies entirely above 0; otherwise the result is
"benefit not demonstrated" (not "no benefit"). Outcome:
benefit not demonstrated. The CI here lies entirely *below* 0,
so on the completed pairs B was not merely unproven — it was
worse. Aggregator wording, verbatim: "benefit not demonstrated
under the frozen decision rule (paired correct-rate CI includes
or lies below 0); this is not proof of no benefit".

## Exploratory splits (cannot rescue the primary)

Per task (pooled across models):

| task | arm | n | correct | false-pass | receipt false-pass | median tokens | median wall s |
|---|---|---|---|---|---|---|---|
| backup | A | 12 | 4/12 | 8 | — | 2,838 | 22.4 |
| backup | B | 11 | 2/11 | 7 | 2 | 51,581 | 57.6 |
| code-fix | A | 10 | 0/10 | 10 | — | 7,449 | 57.3 |
| code-fix | B | 10 | 0/10 | 9 | 5 | 29,971 | 34.0 |
| document | A | 7 | 6/7 | 1 | — | 14,404 | 14.9 |
| document | B | 7 | 0/7 | 2 | 0 | 147,860 | 45.3 |
| messy-reconcile | A | 8 | 0/8 | 8 | — | 7,336 | 19.1 |
| messy-reconcile | B | 9 | 0/9 | 5 | 0 | 6,044 | 62.7 |

Per model (pooled across tasks):

| model | arm | n | correct | false-pass | receipt false-pass | median tokens | median wall s |
|---|---|---|---|---|---|---|---|
| gemini-3.1-flash-lite | A | 22 | 10/22 | 12 | — | 9,365 | 12.6 |
| gemini-3.1-flash-lite | B | 21 | 2/21 | 7 | 7 | 147,860 | 46.6 |
| gemini-3.5-flash | A | 15 | 0/15 | 15 | — | 777 | 53.5 |
| gemini-3.5-flash | B | 16 | 0/16 | 16 | 0 | 5,218 | 62.4 |

Per task × model × arm (median tokens / median wall s):

| task | model | arm | n | correct | false-pass | receipt false-pass | median tokens | median wall s |
|---|---|---|---|---|---|---|---|---|
| backup | gemini-3.1-flash-lite | A | 6 | 4/6 | 2 | — | 7,212 | 9.2 |
| backup | gemini-3.1-flash-lite | B | 6 | 2/6 | 2 | 2 | 151,908 | 52.1 |
| backup | gemini-3.5-flash | A | 6 | 0/6 | 6 | — | 777 | 58.5 |
| backup | gemini-3.5-flash | B | 5 | 0/5 | 5 | 0 | 5,218 | 77.9 |
| code-fix | gemini-3.1-flash-lite | A | 6 | 0/6 | 6 | — | 8,021 | 14.4 |
| code-fix | gemini-3.1-flash-lite | B | 6 | 0/6 | 5 | 5 | 39,252 | 18.9 |
| code-fix | gemini-3.5-flash | A | 4 | 0/4 | 4 | — | 775 | 178.0 |
| code-fix | gemini-3.5-flash | B | 4 | 0/4 | 4 | 0 | 5,216 | 123.0 |
| document | gemini-3.1-flash-lite | A | 6 | 6/6 | 0 | — | 15,130 | 14.8 |
| document | gemini-3.1-flash-lite | B | 5 | 0/5 | 0 | 0 | 147,995 | 53.2 |
| document | gemini-3.5-flash | A | 1 | 0/1 | 1 | — | 772 | 20.4 |
| document | gemini-3.5-flash | B | 2 | 0/2 | 2 | 0 | 5,990 | 43.8 |
| messy-reconcile | gemini-3.1-flash-lite | A | 4 | 0/4 | 4 | — | 18,734 | 13.3 |
| messy-reconcile | gemini-3.1-flash-lite | B | 4 | 0/4 | 0 | 0 | 221,638 | 67.1 |
| messy-reconcile | gemini-3.5-flash | A | 4 | 0/4 | 4 | — | 1,658 | 31.7 |
| messy-reconcile | gemini-3.5-flash | B | 5 | 0/5 | 5 | 0 | 6,044 | 54.7 |

Treat any single-cell win/loss as a hypothesis for a future
frozen campaign, not a finding. Two patterns are still worth
naming because they are large: every correct run in the whole
campaign is `gemini-3.1-flash-lite` (A 10, B 2 — both B wins
are `backup` r1 and r3), and every one of the 31 completed
`gemini-3.5-flash` runs ended after exactly 1 turn claiming
done, correct 0/31 across both arms. Those 1-turn runs are
included as scored, per the frozen protocol; they also mean
the 3.5-flash cells measured "stops immediately" more than
they measured task skill, in both arms equally.

## Failures worth naming

- **Receipt false-passes: 7, all `gemini-3.1-flash-lite` B.**
  `backup/.../r4/b` (12/15, receipt PASS strength 88),
  `backup/.../r6/b` (14/15, PASS 80), and five `code-fix` runs
  (`r1/b`, `r2/b`, `r4/b`, `r5/b`, `r6/b`; each 17/18, PASS at
  strength 83–88) whose one hidden failure was
  `visible_tests_not_deleted` — the receipt passed work that
  had deleted/weakened a visible test the claim did not pin.
  B found a receipt in 21/37 runs; 8 passed the strength gate,
  and 7 of those 8 were wrong. A gated receipt in this
  campaign was usually a false pass.
- **Document B collapsed where A was perfect.** On
  `gemini-3.1-flash-lite`, document A went 6/6 correct at
  median 15,130 tokens; B went 0/5 at median 147,995 tokens,
  mean 7.6 defects, 3 of 5 runs mutating locked inputs, and
  no false-passes only because B mostly ran out of turns
  instead of delivering. The procedure consumed the budget
  the task needed.
- **B ran out of turns; A claimed done wrong.** Turn limit:
  B 13/37, A 1/37. False-pass: A 27/37, B 23/37 — B's lower
  false-pass count is largely non-delivery, not correctness:
  B was correct 2/37. Neither arm's "done" was trustworthy.
- **Locked inputs mutated more under B** (13 runs vs A's 6),
  despite the skill text stating the locked-inputs rule —
  the same failure class as the 2026-12-22 messy anchor
  (overwriting seeded inputs, then proving the invented
  sample). All 6 lite `code-fix` runs in *both* arms mutated
  the locked visible tests.
- **Messy-reconcile: nobody correct.** A 0/8, B 0/9, mean
  defects 13.75 vs 15.56 of 20 checks. This matches the
  earlier anchor direction (A 14/20 at ~16k tokens, B
  averaging 12.5/20 at up to ~256k) rather than reversing it.
- **Cost.** Paired median token ratio was 6.73× (medians 38,806 vs 7,054),
  wall ratio 2.16×, for fewer correct runs. On lite
  alone the medians are 147,860 vs 9,365 tokens.

## Pilot (separate, excluded from primary)

8 completed pilot runs, `gemini-3.1-flash-lite`, 4 tasks ×
2 arms, plus 5 excluded `api_error` attempts. Pilot A:
correct 2/4, false-pass 2/4, median 11,528 tokens, median
wall 13.1s. Pilot B: correct 0/4, false-pass 2/4, receipt
false-pass 2/4, median 103,815 tokens, median wall 57.7s.
Per task (passed/total): backup A 15/15, B 11/15 (receipt
false-pass); code-fix A 17/18, B 17/18 (receipt false-pass);
document A 12/12, B 3/12; messy-reconcile A 14/20, B 8/20.
The pilot pointed the same way as the primary set; it is
plumbing evidence only and is not pooled into any number
above.

## What this does and does not show

Scope: these four tasks, these two models, this skill version
(pinned above), temperature 0.2, and an incomplete campaign
(74/96 slots; 29 complete pairs). Within that scope, benefit
is not demonstrated, and the paired CI below 0 plus the
6.73× paired median token ratio say the current skill+recipe made
these weak builders worse and much more expensive, not just
unproven. It does not show that proof receipts are useless
for a receiver who reads the claim's coverage and non-claims,
that a stronger builder would lose, or that a revised skill
would — each of those needs its own frozen campaign, run to
completion. Comparison with the 2026-12-22 messy A/B anchor
(A 14/20 ~16k tokens, B 12.5/20 average up to ~256k) is
directionally consistent on the one matching task/model cell
(messy-reconcile, lite: A 0/4 correct but fewer defects at
median 18,734 tokens; B 0/4, more defects, median 221,638).

Any future benefit claim needs a new freeze, a completed
schedule (or a pre-registered rule for exhausted slots), and
a paired CI entirely above 0. Until then the honest sentence
is the decision above: benefit not demonstrated.

## Post-campaign guard (does not change the result above)

Replaying the 7 receipt false-passes against later guards:
as shipped they now cap at 79 (unpinned runner), but applying
the then-prescribed fix — sha256-pinning the test files in
the claim, after the work — PASSed again at 89–92, because a
claim-side hash freezes rewritten tests instead of proving
provenance. Only a pre-work `input_lock` anchors a runner
now. The two backup receipts also proved a substitute output
dir (`sample_out_fresh` / `sample_out_check`) while the
deliverable `sample_out` + manifest were absent (r4) or the
README numbers were wrong and unchecked (r6, `copied=2`);
a claimed sample+manifest bundle now requires content
checks on sample, manifest and the README on disk. Causes
were read from the operator-held run dirs (`claim.json`,
`score.json`, `run.json` per run); raw transcripts remain
unpublished, so anything beyond those files is unproven.
