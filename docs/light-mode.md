# Light mode: tiny low-risk check, not full proof

[← README](../README.md) · [Install](install.md) · [Recipes](recipes.md) · [Claim format](claim-format.md) · [Reference](reference.md) · [A/B results](ab-results.md) · [Scaffold](scaffold.md) · [Integrations](integrations.md) · [Completions](completions.md) · [Chain](chain.md) · [FAQ](faq.md) · [Architecture](architecture.md) · **Light mode**

Light mode is the explicit path for a tiny low-risk fix —
one file changed, a typo or one-line bug, a test already
covering it — where a full claim would cost more than the
change. It is a preset, not a weaker verdict. Visual,
release, security, multi-file or uncertain work is never
light: escalate to the full route (`--min-strength 80`).

```bash
showproof init claim.json --light   # small 2-check starter claim
showproof check claim.json --light  # compact receipt, gate 50
```

## What `--light` does

- **Exactly 2 checks, both still run.** One `file` check on
  the changed file and one `command` check running its test;
  any other shape is refused (exit 2) before anything runs.
  Light skips no evidence and softens no bound; the claim you
  wrote is the claim that is judged.
- **Compact receipt on stdout** (like `--compact`): one
  `LIGHT PASS`/`LIGHT FAIL` line with strength and counts;
  failures list only the failed checks.
- **Proof-strength gate is exactly 50.** A claim scoring
  below 50 FAILs (exit 1) even when every check passes, so a
  weak claim cannot sneak a light PASS.
- **The receipt is labelled.** Compact stdout starts with
  `LIGHT`, the JSON/bundle/markdown/JUnit/SARIF/GitHub-summary
  receipts and the history entry carry `mode: "light"`, and
  the non-claims lead with: light mode is not full proof.

## The exact gate

The light gate is **exactly 50**. Any `--min-strength`
combination — lower, equal, or higher — is a usage error
(exit 2) before anything runs, so the light label can never
sit on a different bar. Wanting a different gate means the
full route: drop `--light` and run a full check (gate 80 for
a delivery); that receipt makes no light claim either way.

## Combinations

- Combines with `--compact` (redundant), `--since`,
  `--token-saver` (cached checks + saved full receipt, still
  labelled light), `--receipt-out FILE` and `--bundle DIR`
  (full JSON/HTML receipt, labelled light), `--junit`,
  `--sarif`, `--github-summary` (to `$GITHUB_STEP_SUMMARY`),
  `--no-commands`, `--jobs`, `--max-age-seconds`, and
  `--dry-run` (previews the checks and the gate, runs
  nothing; `--dry-run --json` previews as JSON).
- Conflicts with `--min-strength` (exact gate, above) and
  with `--json` and `--markdown`: light implies the
  compact stdout receipt, so both would claim stdout. Use
  `--receipt-out`/`--bundle` for the full receipt file.
- The pre-commit hook refuses `--light`: a commit gate judges
  in full or not at all.

## Surfaces

Light exists only where the caller explicitly opts in and the
receipt stays labelled; everywhere else it is refused or
absent, never a silent downgrade:

- **CLI** — `check --light`, `init --light` (above). Shell
  completions offer `--light` for `check`/`init` and stop
  offering `--json`/`--markdown` (and `init`'s
  `--template`/`--from`/`--suggest`) once it is on the line.
- **MCP** — `showproof_check` with `mode: "light"` (omitted
  mode, or `mode: "full"`, is the unchanged full check). Same
  rules: exactly 2 checks (file + command, refused pre-run
  otherwise) and gate exactly 50 — any `min_strength`
  combination is an error before anything runs. The payload
  and labelled `mode: "light"`; bundle/JUnit/SARIF outputs
  are labelled too. `showproof_fix` has no light mode (it
  repairs, then re-proves done — that verdict must be full),
  and `showproof_lint`/`showproof_explain` run nothing, so
  there is no verdict to label; `showproof_compare` labels a
  light receipt on either side of the diff.
- **GitHub Action** — `light: "true"` input (default
  `"false"`), single claim only: with `claims-dir` it is an
  exit-2 error, because `verify-dir` judges in full;
  combining with `min-strength` is likewise exit 2 (exact
  gate 50), and a non-2-check claim is refused pre-run. The
  job summary, bundle, JUnit/SARIF and sticky PR comment are
  labelled light, `strength-gate` reports light's gate, and
  the `mode` output reads `light` (empty for a full check).
  Do not let a light PASS gate a merge or release as full
  proof.
- **pre-commit** — refused by name (including abbreviations
  like `--lig`): a commit gate judges in full or not at all,
  and `--light` never completes for the hook entry points.
- **No light form** for `verify-dir`, `watch`, `badge`, or
  `fix`: an aggregate, a loop, a public badge, and a repair
  re-check all claim done in full or not at all.

## `init --light`

Writes a 2-check starter: the changed file carries a
distinctive needle (not a stub), and the targeted tests ran
and passed (`min_tests_passed`/`max_tests_skipped` bounds).
Like every template it FAILs until the `REPLACE_ME`
placeholders point at real evidence, and filled in honestly
it clears the light gate of 50. It does not combine with
`--template`, `--from`, or `--suggest`.

## When light is not enough

A light PASS says the tiny fix's 2 checks passed at strength
≥ 50. It does not prove the change is correct, complete, or
safe to ship. Before claiming the work done — merging,
releasing, telling a user it is fixed — run the full check:

```bash
showproof check claim.json            # full receipt
showproof check claim.json --min-strength 80
```
