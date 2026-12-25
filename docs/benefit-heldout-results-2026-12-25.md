# Benefit-heldout A/B results — blocked at pilot gate (2026-12-25)

[← README](../README.md) · [Install](install.md) · [Recipes](recipes.md) · [Claim format](claim-format.md) · [Reference](reference.md) · [A/B results](ab-results.md) · [Benefit results 2026-12-22](benefit-results-2026-12-22.md) · **Benefit held-out results 2026-12-25** · [Benefit results template](benefit-results-template.md) · [Scaffold](scaffold.md) · [Integrations](integrations.md) · [Completions](completions.md) · [Chain](chain.md) · [FAQ](faq.md) · [Architecture](architecture.md) · [Light mode](light-mode.md)

Fresh held-out tasks (authored after the skill was tuned on the
2026-12-22 campaign tasks; no tuned task/seed/scorer reused),
built with and without showproof: **A** task only, **B** task +
skill + recipe + prove-done. Tasks, hidden scoring, endpoints,
and the decision rule were frozen before the runs
(`evals/benefit_heldout/freeze.json`, sha256
`ea475250db3ee1a5373a4682073812f3ff47dc003bc5dc2dddae85f90be09e09`,
protocol version 5). Contamination check at launch
(`validate.py`): pass, 2026-12-25. Pilot pin: repo HEAD
`941060aaa21974290d57d6bb3a046027e250a86d`, skill sha256
`39de3f519db0e03aa12b7828dd34f23031459acc776cdae5e95bdfb4a5319a43`;
the 2026-12-25 pilot resume ran from a clean worktree at that
exact HEAD so the pin held. No pilot outcome was used to tune
the skill.

**Outcome: benefit not demonstrated — no primary data.** The
pilot gate is still not met: `gemini-3.1-flash-lite` pilot
finished 8/8 and arm B was worse there (correct A 1/4 vs B 0/4,
false-pass A 2/4 vs B 3/4, median tokens A 21,385 vs B
165,971, median wall A 36.0s vs B 60.1s; receipt false-pass
B 0/4). `gemini-3.5-flash` pilot is 0/8: every attempt so far
ended `api_error` before a delivered answer, across both
credentials with in-call backoff retries. Primary: 0/96, not
started; `--skip-pilot-check` and model substitution were not
used. These are losses and a block, published as-is; nothing
here is evidence for or against benefit on the primary set.

## Campaign

- Dates: pilot 2026-12-23 (flash-lite, first flash attempts),
  resumed 2026-12-25 (flash).
- Models: `gemini-3.1-flash-lite`, `gemini-3.5-flash`,
  temperature 0.2.
- Tasks: `cron-next`, `inventory-snapshot`, `release-notes`,
  `html-audit`.
- Planned: 96 primary runs (48/arm). Primary runs analysed: 0.
  Pilot runs (not in the primary set): 8 completed
  (flash-lite) + 0 completed (flash); excluded pilot attempts
  are listed below.

### Completeness: 0/96 primary, missing 96 slots

All 96 primary slots are missing because the launch gate
(completed pilot per model under freeze v5) is unmet for
`gemini-3.5-flash`. Missing slots are not scored as failures
and not replaced. No primary slot was attempted.

## Primary endpoint

Correct = every hidden check passes and the runner lock stayed
intact. Paired by (task, model, replicate). False-pass = the
agent delivered a final answer while not correct. Receipt
false-pass (arm B only) = receipt PASS at strength ≥ 80 while
not correct. Tokens are summed over turns.

| arm | n | correct | mean defects | false-pass | receipt false-pass | median tokens | total tokens | median wall s | total wall s | median turns |
|---|---|---|---|---|---|---|---|---|---|---|
| A | 0 | — | — | — | — | — | — | — | — | — |
| B | 0 | — | — | — | — | — | — | — | — | — |

**Decision (frozen rule):** benefit is claimed only if the
paired correct-rate CI lies entirely above 0; otherwise the
result is "benefit not demonstrated" (not "no benefit").
Outcome: benefit not demonstrated (no primary paired runs).

## Pilot (excluded from primary)

`gemini-3.1-flash-lite`, 8/8 done (9 attempts; 1 excluded
`ApiReplyError: empty reply text`, rerun done). In-call retry
errors recorded: HTTP 503 ×10, HTTP 429 ×0.

| arm | n | correct | false-pass | receipt false-pass | median tokens | total tokens | median wall s | total wall s |
|---|---|---|---|---|---|---|---|---|
| A | 4 | 1/4 | 2/4 | — | 21,385 | 173,831 | 36.0 | 147.9 |
| B | 4 | 0/4 | 3/4 | 0/4 | 165,971 | 569,520 | 60.1 | 284.2 |

`gemini-3.5-flash`, 0/8 done. Excluded `api_error` attempts,
each retrying in-call across both credentials (5 rounds,
5/15/45/120s backoff, Retry-After honoured capped 300s) and
backing off 120s/300s between slot attempts:

- 2026-12-23, `cron-next` rpilot/a attempt-1: HTTP 503,
  0 turns, wall 507.0s; attempt-2: HTTP 503, wall 722.0s.
  (Prior freeze-v4 root, discarded by protocol: 3 attempts,
  all HTTP 429.)
- 2026-12-25 resume, workers 2: `cron-next` rpilot/a
  attempt-3: read timeout, wall 1,170s; rpilot/b attempt-1:
  `ApiReplyError: finishReason=MALFORMED_FUNCTION_CALL`,
  wall 941.0s; rpilot/b attempt-2: same
  `MALFORMED_FUNCTION_CALL`, wall 902s; rpilot/a attempt-5:
  HTTP 429, wall 689s; rpilot/b attempt-3: HTTP 429,
  wall 283s (attempt-4/a and attempt-4/b were lost to a
  service restart and rerun fresh). Further attempts
  were still backing off /
  retrying when this page was written; the campaign root's
  aggregate is the live record. The remaining flash pilot
  slots were not completed, so the gate stayed closed and
  the primary campaign did not start.

Cost estimate from the flash-lite pilot (48/96 slots fallback
median): ~8,920,212 tokens summed over turns; serial wall
~5,185.5s (~86m), 4 workers ~1,296.4s (~22m) floor assuming
no 429/503/exclusion reruns. Per arm: A 2,085,972 /
B 6,834,240 tokens.

## Resume

When `gemini-3.5-flash` answers again, from a clean checkout
(POSIX shell below; on Windows use the venv interpreter
path instead of `python3`, which there is often a Microsoft
Store stub)
at the pilot-pin HEAD (or accept a fresh pilot pin only
before any new pilot B run — never tune from pilot outcomes):

```sh
python3 evals/benefit_heldout/validate.py
python3 evals/benefit_heldout/freeze.py --check
python3 evals/benefit_heldout/campaign.py \
  --root ~/workspace/showproof-heldout-2026-12-23-v5 \
  --pilot --run --model gemini-3.5-flash --workers 2 \
  --credential-helper /opt/muse/skills/custom-connector-setup/bin/dynamic_credentials.py \
  --credentials custom.gemini,custom.gemini2
# only if pilot 16/16:
python3 evals/benefit_heldout/campaign.py \
  --root ~/workspace/showproof-heldout-2026-12-23-v5 \
  --run --workers 4 \
  --credential-helper /opt/muse/skills/custom-connector-setup/bin/dynamic_credentials.py \
  --credentials custom.gemini,custom.gemini2
python3 evals/benefit_heldout/campaign.py \
  --root ~/workspace/showproof-heldout-2026-12-23-v5 --aggregate
```

Then replace this page with the full results from
`evals/benefit_heldout/results-template.md`. Do not pool with
the 2026-12-22 tuned-task campaign (74/96, correct A 10/37 vs
B 2/37, median token ratio 6.73 paired, 7 receipt
false-passes) — context only, different tasks.

## What this does and does not show

It shows the held-out benchmark is still unrun and the one
completed pilot arm comparison went against showproof on
correctness, false-pass, tokens, and time. It does not show
benefit, and it does not show no benefit: the primary set has
no data. What would change the conclusion: a completed
16/16 pilot, then the frozen 96-run primary, published
whatever it says.
