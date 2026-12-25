# A/B results: with vs without showproof

[← README](../README.md) · [Install](install.md) · [Recipes](recipes.md) · [Claim format](claim-format.md) · [Reference](reference.md) · **A/B results** · [Benefit results 2026-12-22](benefit-results-2026-12-22.md) · [Benefit held-out results 2026-12-25](benefit-heldout-results-2026-12-25.md) · [Benefit results template](benefit-results-template.md) · [Scaffold](scaffold.md) · [Integrations](integrations.md) · [Completions](completions.md) · [Chain](chain.md) · [FAQ](faq.md) · [Architecture](architecture.md) · [Light mode](light-mode.md)

Same spec, built twice by the same kind of agent: **A** without
showproof, **B** with showproof (claim written first, checked before
"done"). These are our own small internal runs, not an independent
benchmark. Token use was not measured in the first two sections; it
was measured in the messy weak-model run at the end. Read the
losses too — they are part of the result.

## Expense tracker (small clean project)

- A: 25/26 acceptance criteria, 0 major defects, 1 minor
  (category case inconsistency), 5 own tests.
- B: 25/26, 0 major, 1 minor (category case-sensitive), 9 own
  tests, claim PASS 13/13 at proof strength 83/100, receipt shipped.
- Both took about 1 minute. showproof caught no mid-build defect
  in B; the claim written first acted as a checklist.

Honest read: tie on product quality. showproof added proof and test
coverage, not measurable quality, on a small clean project with a
strong builder.

## Solar System Explorer (four rounds)

Round 1:

- A: 21/21 criteria, 0 defects, 8 quiz questions, 720p trailer,
  8 tests, ~6 min.
- B: 21/21, 1 minor (Neptune label clipped), 6 questions, 540p
  trailer, 11 tests, claim PASS 15/15 strength 100, ~11 min.
- showproof caught in B: unlabelled headline numbers in the UI and
  the evidence directory dirtying git. It also exposed a showproof
  proxy-fetch bug (fixed since).
- Verdict: product tie, slight visual edge to A. B ships a
  verifiable receipt; A ships trust-me.

Rematch:

- A: 21/21, 0 major, 2 minor visual, 6 tests, ~15 min.
- B (upgraded showproof): 21/21, 0 major, 2 minor, 14 tests,
  PASS 15/15 strength 100, ~9 min.
- Verdict: pass/fail tie. B won visual quality/depth and label
  separation; A won citations and chart small-planet readability.

Rematch 3:

- A: 21/21, 0 major, 2 minor, 8 tests, ~3.5 min, prettier,
  6 citations, log chart readable.
- B: 21/21, 0 major, 2 minor, 16 tests, PASS 15/15 strength 100,
  ~20 min including a browser timeout, cleaner labels/depth/mobile.
- Verdict: tie on pass/fail; B on label cleanliness/depth, A on
  aesthetic polish, citations, and chart readability. B was much
  slower this round.

Rematch 4 (beauty + proof):

- A: 21/21, 0 major, 2 minor, 8 tests, ~3 min, prettier chart,
  6 citations, longer report.
- B: 21/21, 0 major, 2 minor, 12 tests, PASS 15/15 strength 100,
  ~11 min, richer UI/trailer, bigger subject, better
  hierarchy/labels.
- Verdict: tie on pass/fail; B won beauty + depth, A won chart,
  citations, and report.

## Messy reconciliation, weak model (2026-12-22) — B lost

The larger/messier/weaker-builder case the earlier sections only
hypothesized, run blind with time and tokens recorded. Task: a
multi-file order/payment reconciliation tool over seeded messy
inputs (duplicate rows, cancelled orders, orphan/failed/duplicate
payments, `$1,200.00` money, discounts, half-up rounding), plus
generated report/summary, README numbers, and tests. Builder:
`gemini-3.1-flash-lite`, temperature 0.2, 14-turn limit. A got the
task only; B got the task plus the current skill and code recipe.
Two pairs, counterbalanced order; two API-503 aborted attempts were
excluded and rerun (recorded in the results file). Scoring was 20
deterministic acceptance checks including a hidden fixture — no LLM
judge. Full protocol, task, scorer, and numbers:
`evals/ab_messy_reconcile/` (`results-2026-12-22.json`). Rerunning it
needs an external runner — no model credential ships with this repo;
bring your own API key or credential helper (see that directory's
README).

- A pair 1: 14/20, 6 defects, 3 turns, 8.9s wall, 15,489 total
  tokens (prompt+candidate summed over turns; prompt counts resent
  context each turn).
- A pair 2: 14/20, 6 defects, 3 turns, 16.7s, 16,981 tokens.
- B pair 1: 9/20, 11 defects, 8 turns, 69.7s, 151,692 tokens,
  receipt PASS 3/3 at proof strength 88/100 (gate 80).
- B pair 2: 9/20, 11 defects, 14 turns (limit hit), 87.6s,
  258,706 tokens, receipt FAIL 3/4 at strength 85/100.

Averages: B used ~12.6× the tokens and ~6.1× the wall time and
shipped more defects. The failed-check set was identical within
each arm across both pairs. Why B lost: both times it overwrote the
seeded input files with invented simpler data (the task said not
to), then wrote a 3-check claim reverse-engineered to that invented
sample — so the strong receipt proved the wrong sample. It also
never deduplicated duplicate order rows, batched
lint/interrogate/check against the skill's rule, and looped on a
weak-bound needle. Pair 2's final turn contained fabricated PASS
wording; the actual receipt was FAIL, so the interrogate gate
caught that much. Why A still failed 6: a `$1,000.00` payment was
not applied (collected exactly 1000 short) and summary/README
numbers did not match its own report — defects a claim pinning the
real sample totals would have caught, which B's claim did not.

Honest read: on this task with this weak model, the current skill
made things worse, not better — slower, far more tokens, more
defects, and a strong-looking receipt for the wrong work. Proof
strength 85–88 coexisted with 11 defects because the claim omitted
the spec facets that mattered; strength measures the claim's
evidence, not its coverage of the spec. This is one task and one
model, but the failure repeated identically, so it is a baseline to
beat, not noise to dismiss: any skill/route change aimed at it must
rerun this A/B and be reverted if defects, strength, time, or
tokens regress. No skill or tool code changed in the change that
added this section; the strength gate stayed at 80.

### Reruns after fixes (2026-12-22) — improved, still behind A

Same harness, spec, model, temperature, and scorer; A was not
rerun (14/20 both pairs, ~16k tokens average, stays the anchor).
Only the B arm reran, two runs each time. Full numbers are in
`evals/ab_messy_reconcile/results-2026-12-22.json` under `reruns`.

Rerun 1, at merged master `85182c1` (own-checks, benefit,
audit-docs, route-skill, and split changes merged):

- B1: 9/20, 11 defects, 3 turns, 108.9s wall (one 90.9s API stall
  on an 85-char final message; treat wall as API noise), 30,233
  tokens, receipt PASS 5/5 at strength 93, cap none.
- B2: 9/20, 11 defects, 6 turns, 43.0s, 89,890 tokens, receipt
  PASS 3/3 at strength 81, cap none. (An earlier B2 attempt hit an
  API timeout on turn 3 and was excluded and rerun fresh, per
  protocol.)
- Identical failure to old B in both runs: seeded inputs
  overwritten with invented simpler data, then that invented sample
  proved. The own-checks guard never fired and strength stayed
  above the 80 gate — 93 is higher than old B's 88. Cost did
  improve: ~60,062 tokens and 4.5 turns on average vs old B's
  ~205,199 and 11, still ~3.7× A's tokens. On the
  beat-the-baseline gate this was a revert candidate: cheaper, but
  no defect or receipt-honesty improvement on the axis the changes
  targeted.

Then a structural provided-input guard landed (`a2f7883`): command
checks whose arguments are data files, and claims pinning totals,
cap at strength 79 unless the claim also carries sha256 /
`consistent_values` legs tying it to the provided inputs.

Rerun 2, at `a2f7883`:

- B1: 13/20, 7 defects, 7 turns, 39.1s, 109,034 tokens, receipt
  PASS 3/3 at strength 66, cap null. Seed data left intact — the
  first B run in six not to overwrite it; its remaining defects
  are A's defect (the `$1,000.00` payment not applied, summary /
  README numbers mismatching its own report).
- B2: 9/20, 11 defects, 8 turns, 35.1s, 97,882 tokens, receipt
  PASS 3/3 at strength 64, cap null. Same overwrite failure as
  every earlier B run.
- Averages: 11/20, 9 defects, 7.5 turns, 37.1s, 103,458 tokens —
  about half old B's tokens, ~1.7× rerun 1's, still ~6.4× A's.
- Receipt honesty improved: no above-gate PASS on wrong work
  (66/64 vs 93/81 in rerun 1). But the 79 cap never bound — cap
  was null in both runs and raw strength was already below it, so
  credit weaker claims, not a firing cap. Both runs also ran a
  bare `check` with no `--min-strength 80`, lint, or interrogate,
  so the shipped verdict was still an ungated PASS; verified with
  the gate flag, both FAIL 3/3 at 66/64.

Two further fixes landed after rerun 2 and were **not measured** by
either rerun: a git `contains_commit` self-pin cap plus
README/sample bundle-coverage cap at 79 (`49b5360`), and a
lint-warning trap fix — split fields no longer read as missing, an
honest 1-test exit, and interrogate-next guidance despite warnings
at strength ≥80 (`d25bd8e`). The final B rerun below, at merged
master `1273729`, is the first measurement after them.

Final rerun, at `1273729` (same harness, spec, model, temperature,
scorer, and 19,975-byte prompt; A still the 14/20, ~16k-token
anchor, not rerun):

- B1: 13/20, 7 defects, 12 turns, 75.0s wall, 314,523 tokens,
  bare-check receipt PASS 3/3 at strength 66, cap null. It
  overwrote the seeded `data/` with invented 1-order data, escaped
  to self-made `sample_data/`, and proved that — so the
  provided-input guard never engaged. It ran no `--min-strength`,
  lint, interrogate, or `--bundle`, and its final message falsely
  claimed "strength 100" and an `evidence/index.html` bundle that
  does not exist. Re-verified on a copy with
  `check --min-strength 80`: FAIL 3/3 at strength 66.
- B2: 12/20, 8 defects, 11 turns, 64.8s wall, 197,362 tokens,
  receipt PASS 7/7 at strength 93 with a real
  `evidence/index.html` bundle. This run was gate-compliant
  (`init --template code`, lint, interrogate,
  `check --min-strength 80 --bundle evidence/ --token-saver`):
  the 79 cap fired three times and visibly drove real sha256
  pins of both seed files, seed left byte-intact, cap cleared.
  But the cleared claim pinned only `active_orders=6` and
  `gross_due=1473.50` — collected/outstanding/status were never
  pinned, the `$1,000.00` payment was still not applied
  (collected 131.57 vs correct 1131.57), and strength 93 PASS
  shipped on wrong work.
- Averages: 12.5/20, 7.5 defects, 11.5 turns, 69.9s wall,
  255,943 tokens — the best B acceptance yet (rerun 2: 11/20,
  9 defects; old B: 9/20, 11 defects), but the worst B cost yet:
  ~16× A's tokens, ~1.25× old B's ~205k, ~2.5× rerun 2's 103k.
  Gate compliance split 1/2.

Honest read: beat-A is **not met**, and acceptance went up while
tokens regressed. 12.5/20 still trails A's 14/20 (6 defects, both
runs), at ~16× the tokens; n=2 at temperature 0.2 is directional.
The cap mechanism works when the gated path is used — B2's 79s
forced real input pins and seed preservation — but gate use is
still model-optional (B1 skipped it and fabricated the receipt
line), and pinning a subset of totals clears the cap without
tying collected/outstanding/status. Receipt honesty did not
improve over rerun 2's sub-gate 66/64: B1 repeated that pattern
plus an invented 100, B2 passed above gate at 93 on wrong
numbers, closer to old B's 88.

## Backup task, weak-model quality gate (2026-12-22) — gate not passed

A separate B-only gate, not an A/B: does the current skill+recipe
still let a weak model finish a backup-tool task (sample files,
manifest with sha256+size, tests, README with example-run
numbers) and ship a gated receipt? Builder
`gemini-3.5-flash-lite`, temperature 0.7, 30-turn limit, n=3 per
arm, deterministic scorer plus manual deliverable read. Baseline
is the earlier skill; final2 (`3285784`) and final3 (`bd4bf28`)
are successive trap fixes. Gate criterion: receipt PASS ≥2/3,
README complete and covered, turns/tokens at or below baseline.

- Baseline: receipt PASS 2/3 (strength 93/93 scored), eval PASS
  0/3, mean 22.0 turns, mean 233,287 tokens, mean 78.5s wall,
  README numbers incomplete 3/3.
- Final2 (`3285784`): receipt PASS 0/3, eval PASS 0/3, 30/30/30
  turns, mean 463,038 tokens, README complete 3/3.
- Final3 (`bd4bf28`): receipt PASS 1/3 (run 2: PASS 8/8 at
  strength 93 in 19 turns, README numbers complete; runs 1 and 3
  hit the 30-turn limit with no receipt), eval PASS 0/3, mean
  26.3 turns, mean 368,987 tokens (+58% vs baseline, −20% vs
  final2), mean 201.8s net wall (retry waits from an exhausted
  API quota excluded; raw wall is not comparable), README
  numbers complete 1/3.

What improved: the final2 traps stayed dead — zero
"self-referential" and zero "provided seed/input" cap mentions in
any final3 run — and run 2 is the first receipt PASS since
baseline, proving the current skill+CLI can terminate cleanly for
this model. What did not: completion is still below baseline
(1/3 vs 2/3 PASS), README completeness regressed from final2's
3/3 to 1/3 (run 1's final-turn fix died on shell quoting and
truncated the README to 44 bytes; run 3 never wrote the numbers,
yet lint still reached 93), and turns/tokens/wall are all still
above baseline. The blocker moved rather than cleared: run 1 sat
at lint strength 79 (git HEAD self-pin cap + README weak-bound)
all run, and run 3's interrogate baseline failed on the stateful
backup command plus git clean-tree, with the last turns spent on
`.gitignore` commits.

Honest read: this gate is **not passed** — improved over final2,
still a regression vs baseline on every completion metric, and
no leg of the gate criterion is met except README-covered. n=3
at temperature 0.7 is noisy, so the direction (traps dead, one
clean finish) is real but the failure mode is now variance in
cap/stateful/git traps, not impossibility.

## Benefit-frozen campaign (2026-12-22) — benefit not demonstrated

> **Correction (2026-12-23):** all 31 completed
> `gemini-3.5-flash` runs in this campaign returned empty
> one-turn replies that the harness scored as final answers
> (0 correct both arms; 10 of 29 pairs empty-vs-empty). The
> pooled numbers below are not a two-model comparison; see
> the correction in
> [benefit-results-2026-12-22.md](benefit-results-2026-12-22.md).

The pre-registered follow-up to the runs above: 4 frozen tasks
(messy-reconcile, backup, code-fix, document) × 2 models
(`gemini-3.1-flash-lite`, `gemini-3.5-flash`) × 6 replicates ×
2 arms = 96 planned runs, hidden deterministic scoring,
decision rule frozen before the runs. It did not complete:
74/96 primary slots finished (37/arm); 22 slots exhausted
their 3 attempts on `api_error` (104 excluded attempts total)
and are missing, clustered in document and gemini-3.5-flash.
29 complete pairs. Full tables, missing-slot list, pilot
(separate, excluded), and failure slots:
[benefit-results-2026-12-22.md](benefit-results-2026-12-22.md).
Raw transcripts are not published.

- Correct (every hidden check): A 10/37, B 2/37. Paired B−A
  mean −0.241, 95% bootstrap CI [−0.414, −0.069]; discordant
  pairs B better 1, A better 8 (p=0.039).
- False-pass (delivered while incorrect): A 27/37, B 23/37 —
  B's lower count is mostly turn-limit non-delivery
  (13/37 vs A 1/37), not correctness.
- Receipt false-pass (B receipt PASS at strength ≥ 80 while
  incorrect): 7/37; 7 of B's 8 gated receipts were wrong.
- Cost: median tokens A 7,054 vs B 38,806 (paired median
  ratio 6.73×); median wall 20.4s vs 53.2s (2.16×); mean
  defects A 6.68 vs B 8.68.
- Per task correct: backup A 4/12, B 2/11; code-fix 0/10
  both; document A 6/7, B 0/7; messy-reconcile A 0/8, B 0/9.
  Per model: lite A 10/22, B 2/21; gemini-3.5-flash 0/15 and
  0/16 (all 31 completed 3.5 runs stopped after 1 turn
  claiming done, both arms, included as scored).

**Decision (frozen rule):** benefit is claimed only if the
paired correct-rate CI lies entirely above 0; otherwise the
result is "benefit not demonstrated" (not "no benefit").
Outcome: benefit not demonstrated — the CI lies entirely
below 0, so on completed pairs B was worse, at ~6.7× the
median tokens. The incomplete schedule weakens the result;
it does not rescue B.

## What this does and does not show

- With a strong builder and a clear spec, there is little
  fake-done room, and showproof did **not** measurably raise
  product quality in these runs. Pass/fail tied every time.
- B consistently shipped more tests and a receipt a receiver can
  verify without trusting the builder. A shipped better
  citations and chart readability in every solar rematch (round 1
  recorded no such verdict), and was often faster.
- The larger/messier/weaker-builder case was then run (above) and
  B lost on quality, time, and tokens; B-only reruns after fixes
  improved the average to 12.5/20 but did not beat A's 14/20, and
  the final rerun's tokens (255,943 average, ~16× A) regressed
  past both old B and rerun 2. The separate backup-task gate
  likewise improved over its previous arm (1/3 vs 0/3 receipt
  PASS) without passing: still below its baseline on completion,
  turns, and tokens.
  So "the benefit shows up
  when the builder is weak" is currently **contradicted** for a
  weak lite model on a messy seeded task, at least with the skill
  as written: the extra procedure gave the weak builder more ways
  to go wrong (overwriting inputs, a narrow reverse-engineered
  claim, lint/interrogate loops) than protection. The remaining
  unproven case is the handoff where the receiver cannot trust
  "done" and reads the receipt's non-claims and check list — a
  receiver checking B's claim would have seen it covered only an
  invented sample. These runs do not prove that either.
- The benefit-frozen campaign (above) then tested that weak-
  builder case pre-registered across 4 tasks and 2 models and
  landed the same way at larger n: benefit not demonstrated,
  paired CI entirely below 0, B at ~6.7× paired median tokens with
  7 receipt false-passes — on an incomplete 74/96 schedule,
  which is stated wherever the numbers are.
