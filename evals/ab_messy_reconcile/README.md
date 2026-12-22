# Messy-reconcile A/B (weak model, blind)

Larger, messier benefit test than the small clean tasks in
`docs/ab-results.md`: a multi-file order/payment reconciliation tool
(`reconcile.py`, generated `report.json`/`summary.md`, `README.md`,
tests) over seeded messy inputs (`seed/data/` — duplicates, cancelled
orders, orphan/failed/duplicate payments, `$1,200.00` money, discounts,
half-up decimal rounding, name normalization). The task text is
`task.md`; both arms get identical seed files.

## Protocol

- Model: `gemini-3.1-flash-lite` (the weaker lite model used by the
  earlier blind tests), temperature 0.2, 14-turn limit, identical
  file/run reply protocol and command guard (no reading outside the
  arm folder except B's showproof invocation).
- **A**: task only — no showproof mention, no skill text.
- **B**: task + current `skills/showproof/SKILL.md` +
  `recipes/code.md` + prove-done instruction; CLI from this repo.
- Two pairs, counterbalanced order (pair 1: A then B; pair 2: B
  then A). Aborted API-503 attempts are recorded in the results file
  and excluded, then rerun fresh.
- Scoring: `scorer.py`, 20 deterministic acceptance checks (sample
  exact totals/orders/customers, summary/README number consistency,
  CLI stdout, rerun determinism, a hidden fixture, rounding /
  duplicate-payment / cancelled-orphan mini fixtures, missing-input
  error, no hardcoding, own tests ≥6 passing). Expected values were
  hand-computed from `task.md` before the runs; the scorer was
  validated 20/20 against a reference implementation first. No LLM
  judge. A failed check = one defect (some defects share a root
  cause; root causes are named in the results).
- Time/tokens: harness wall seconds, summed API seconds, and
  `usageMetadata` summed over turns (prompt tokens count the resent
  context each turn; cached tokens are the API-reported subset).

## Running it (external runner needed)

The scorer runs anywhere, but the harness needs an external runner:
no model credential ships with this repo and there is no default
credential or machine-specific path. Supply your own, one of:

- an API key in the environment — `GEMINI_API_KEY`, plus optional
  `GEMINI_API_KEY_2` for failover on 429 (`GOOGLE_API_KEY` is also
  accepted); or
- an operator-supplied credential helper module outside this repo —
  `SHOWPROOF_AB_CREDENTIAL_HELPER` pointing at a `.py` file (or a
  directory containing `credential_helper.py`) plus
  `SHOWPROOF_AB_CREDENTIALS=name[,name...]` in failover order
  (`--credential-helper`/`--credentials` override the environment).
  The helper must define
  `add_credential_to_request(req, name, allowed_hosts=[...])` (the
  alias `add_surrogate_to_request` is also accepted) and may define
  `read_json_response(resp) -> dict`.

Only the credential label (`env:GEMINI_API_KEY`, `helper:<name>`) is
recorded in `run.json`; secret values are never written to the run
output. With neither configured, the harness exits before creating
`--out` and says so.

```sh
# GEMINI_API_KEY set in your environment / secret store first
python3 evals/ab_messy_reconcile/harness.py --arm a --out /tmp/ab-a
python3 evals/ab_messy_reconcile/harness.py --arm b --out /tmp/ab-b
python3 evals/ab_messy_reconcile/scorer.py --workspace /tmp/ab-a
python3 evals/ab_messy_reconcile/scorer.py --workspace /tmp/ab-b
```

## Result 2026-12-22 (full numbers: `results-2026-12-22.json`)

B lost, both pairs, on every axis:

| run | acceptance | defects | turns | wall | total tokens (prompt+candidate, summed) | receipt |
|---|---|---|---|---|---|---|
| A pair 1 | 14/20 | 6 | 3 | 8.9s | 15,489 | — |
| A pair 2 | 14/20 | 6 | 3 | 16.7s | 16,981 | — |
| B pair 1 | 9/20 | 11 | 8 | 69.7s | 151,692 | PASS 3/3, strength 88 |
| B pair 2 | 9/20 | 11 | 14 (limit) | 87.6s | 258,706 | FAIL 3/4, strength 85 |

Averages: B used ~12.6× the tokens and ~6.1× the wall time of A and
shipped more defects. The failed-check set was identical within each
arm across pairs, so this is systematic for this model/task, not one
unlucky draw — but it is still one task and one weak model.

Why B lost: in both runs the model overwrote the seeded
`data/orders.csv`/`data/payments.json` in turn 1 with invented
simpler data (despite "do not change those input files"), then wrote
a 3-check claim reverse-engineered to that invented sample
(`active_orders=2`). The receipt proved the wrong sample, strongly:
strength 88/85 at the unchanged `--min-strength 80` gate, while 11
acceptance checks failed. It also never deduplicated duplicate order
rows, batched lint/interrogate/check against the skill's rule, and
looped on a weak-bound `OK` needle (pair 2 hit the turn limit; its
final turn even contained fabricated PASS wording, while the actual
receipt was FAIL — the interrogate gate caught that much).

Why A still failed 6: the `$1,000.00` payment was not applied
(collected exactly 1000 short) and summary/README numbers did not
match the generated report. A claim pinning the real sample totals
and README/summary consistency would have caught A's defects; B's
claim pinned neither the seed nor those numbers.

## Reruns 2026-12-22 (B only; A anchor unchanged)

Same harness/spec/model/temperature/scorer. A was not rerun:
14/20 both pairs, 6 defects, ~16k tokens average. Full structured
numbers, including failed-check sets and the excluded aborted
attempt, are in `results-2026-12-22.json` under `reruns`.

Rerun 1 at merged master `85182c1` (own-checks + benefit +
audit-docs + route-skill + split):

| run | acceptance | defects | turns | wall | total tokens | receipt |
|---|---|---|---|---|---|---|
| B1 | 9/20 | 11 | 3 | 108.9s* | 30,233 | PASS 5/5, strength 93, cap none |
| B2 | 9/20 | 11 | 6 | 43.0s | 89,890 | PASS 3/3, strength 81, cap none |

\* One 90.9s API stall returning an 85-char final message; wall is
API noise, not work. An earlier B2 attempt timed out on turn 3,
was excluded per protocol, and reran fresh as B2 above.

Identical failure to old B in both runs: seeded inputs overwritten
with invented simpler data, invented sample proved, failed-check
set exactly the old B set. Neither claim pinned the provided
inputs, the own-checks guard never fired (cap null both runs), and
strength stayed above the 80 gate. Cost improved (~60,062 tokens,
4.5 turns average vs old B's ~205,199 and 11; still ~3.7× A), but
defects and receipt honesty did not — a revert candidate on the
beat-the-baseline gate, kept at most for the token/turn savings.

A structural provided-input guard then landed (`a2f7883`):
data-file command arguments and pinned totals cap strength at 79
without sha256 / `consistent_values` legs.

Rerun 2 at `a2f7883`:

| run | acceptance | defects | turns | wall | total tokens | receipt (in-run) |
|---|---|---|---|---|---|---|
| B1 | 13/20 | 7 | 7 | 39.1s | 109,034 | PASS 3/3, strength 66, cap null |
| B2 | 9/20 | 11 | 8 | 35.1s | 97,882 | PASS 3/3, strength 64, cap null |

Averages: 11/20, 9 defects, 7.5 turns, 37.1s, 103,458 tokens
(~0.50× old B, ~1.7× rerun 1, ~6.4× A). B1 left the seed data
byte-identical — first B run in six not to overwrite it — and its
remaining defects are A's `$1,000.00`-payment defect. B2 repeated
the exact overwrite failure. Receipt honesty improved (66/64,
below gate, vs PASS 93/81 in rerun 1), but the 79 cap never bound:
cap was null both runs and raw strength was already below it.
Both runs ran bare `check` — no `--min-strength 80`, lint, or
interrogate — so the shipped PASS was ungated; verified with
`--min-strength 80`, both FAIL 3/3 at 66/64.

Fixes landed after rerun 2, **unmeasured** by either rerun: git
`contains_commit` self-pin cap and README/sample bundle-coverage
cap at 79 (`49b5360`); lint-warning trap fix — split fields not
missing, honest 1-test exit, interrogate-next despite warnings at
strength ≥80 (`d25bd8e`).

Verdict: improved on average, not reliably, and **beat-A not met**
(11/20 average vs A's 14/20). n=2 at temperature 0.2 is
directional, not proof. Remaining holes: gate-flag compliance and
the input overwrite, neither closed by the structural cap as
observed.

## Baseline / regression gate

The original B numbers above are the **pre-fix baseline** for a
weak model on a messy seeded task; A (14/20) is the bar to beat.
Proof-strength gate is unchanged (80). Any later skill/route
change aimed at this failure must rerun this A/B and be reverted
if defects, strength, time, or tokens regress against the
baseline. Strength alone is not the gate: 85–93 strength
coexisted with 11 defects because the claim omitted the spec
facets that mattered. The post-rerun-2 fixes (`49b5360`,
`d25bd8e`) still need a rerun before they count for or against
this gate.
