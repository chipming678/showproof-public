# A/B results: with vs without showproof

[← README](../README.md) · [Install](install.md) · [Recipes](recipes.md) · [Claim format](claim-format.md) · [Reference](reference.md) · **A/B results** · [Scaffold](scaffold.md) · [Integrations](integrations.md) · [Completions](completions.md) · [Chain](chain.md) · [FAQ](faq.md) · [Architecture](architecture.md) · [Light mode](light-mode.md)

Same spec, built twice by the same kind of agent: **A** without
showproof, **B** with showproof (claim written first, checked before
"done"). These are our own small internal runs, not an independent
benchmark. Token use was not measured. Read the losses too — they
are part of the result.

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

## What this does and does not show

- With a strong builder and a clear spec, there is little
  fake-done room, and showproof did **not** measurably raise
  product quality in these runs. Pass/fail tied every time.
- B consistently shipped more tests and a receipt a receiver can
  verify without trusting the builder. A shipped better
  citations and chart readability in every solar rematch (round 1
  recorded no such verdict), and was often faster.
- The effect, if any, should show on larger, messier, longer
  tasks, weaker builders, or handoffs where the receiver cannot
  trust "done". These runs do not prove that; they only fail to
  rule it out.
