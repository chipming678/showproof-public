# Light mode: tiny low-risk check, not full proof

[← README](../README.md) · [Install](install.md) · [Recipes](recipes.md) · [Claim format](claim-format.md) · [Reference](reference.md) · [A/B results](ab-results.md) · [Benefit results 2026-12-22](benefit-results-2026-12-22.md) · [Benefit held-out results 2026-12-25](benefit-heldout-results-2026-12-25.md) · [Benefit results template](benefit-results-template.md) · [Scaffold](scaffold.md) · [Integrations](integrations.md) · [Completions](completions.md) · [Chain](chain.md) · [FAQ](faq.md) · [Architecture](architecture.md) · **Light mode**

Light mode is the explicit path for a tiny low-risk fix —
one tracked file changed, a typo or one-line bug, a
regression test that fails before the fix and passes after
— where a full claim would cost more than the change. It is
a preset, not a weaker verdict. Visual,
release, security, multi-file or uncertain work is never
light: escalate to the full route (`--min-strength 80`).

```bash
showproof init claim.json --light   # small 2-check starter claim
showproof check claim.json --light  # compact receipt, gate 50
```

## What `--light` does

- **Exactly 2 checks, both still run.** One `file` check on
  the changed code file — never a test file, rewinding the
  tests proves nothing — with a distinctive `contains`
  needle from the fix itself, and one `command` check
  running its test, declaring `min_tests_passed >= 3` — the
  regression case plus at least two extra/property cases
  with different inputs — `max_tests_skipped: 0`, and
  `expect_exit` absent or `0` (a nonzero expectation would
  let a suite with failing tests count as the green run).
  Any other shape is refused (exit 2) before anything runs:
  one weak test, skips hiding cases, or an inverted exit
  expectation cannot earn a LIGHT PASS. Light skips no
  evidence and softens no bound; the claim you wrote is the
  claim that is judged.
- **Red/green is verified, not claimed.** The green run's
  own summary must report `failed: 0`, `skipped: 0` and at
  least the declared passed count. When it would otherwise
  PASS, showproof rewinds the changed file to its pre-fix
  git version — `HEAD` for an uncommitted fix, `HEAD^` when
  the fix is already committed as `HEAD` — re-runs the same
  command check (it must FAIL: red, with at least one real
  test failure in its summary — a collection/syntax error,
  a stdout-needle miss, or a dropped passed count with zero
  failures does not count), restores the fix byte-for-byte
  (hash-verified, mode and times restored, never written
  through a symlink or hardlink: the changed file must be
  regular and singly-linked, every swap write is no-follow
  and inode-checked, and a path replaced during red is
  unlinked by name and recreated, never followed), then
  re-runs the command a third time (green again) and
  rechecks workspace identity — git status plus hashes of
  code/test/config files — after both extra runs, so a
  command that breaks or rewrites a helper file
  mid-verification fails. Base ref/commit, pre-fix/fixed
  SHA-256, green/red/re-green counts and the recheck land
  in the receipt (`light_red_green` evidence). No git
  base, a new/untracked file, an unchanged file, another
  dirty non-test file beside the fix (or changed in the
  fix commit), or a test that also passes on pre-fix code
  (never failed) flips the command result to FAIL — no
  LIGHT PASS on a recorded promise of a pre-fix run. The
  red and re-green runs always execute fresh, even when
  `--token-saver` caches green.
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
  rules: exactly 2 checks (file needle + command with >=3
  declared cases, refused pre-run otherwise), verified
  red/green against the pre-fix git version, and gate
  exactly 50 — any `min_strength`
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
and passed (`min_tests_passed: 3` — regression plus extra
cases — and `max_tests_skipped: 0`), failing on the file's
pre-fix git version (red/green, above).
Like every template it FAILs until the `REPLACE_ME`
placeholders point at real evidence, and filled in honestly
it clears the light gate of 50. It does not combine with
`--template`, `--from`, or `--suggest`.

## Remaining loopholes (honest limits)

- A changed file whose new code is a literal lookup table
  (`{(2, 3): 5, (0, 0): 0}[(a, b)]`) or a chain of
  literal-equality branches returning literals, keyed to the
  declared cases, is refused a LIGHT PASS (anti-hardcode
  scan, Python AST plus a narrow literal-table pattern for
  other languages). The one-entry form is refused too: a
  changed function whose every return is a constant or a
  lookup into a constant tuple-keyed table with a constant
  default (`{(2, 3): 5}.get((a, b), 0)` — one declared case
  answered, the rest defaulted) cannot earn a LIGHT PASS.
  Single-key (scalar) dispatch (`{200: "ok"}.get(code,
  "unknown")`) and a cache whose fallback computes
  (`.get((a, b), a + b)`) are not that shape and pass; a
  genuinely tuple-keyed constant dispatch escalates to the
  full route. The scan is syntactic: a formula fitted to
  the cases, a scalar-key table, a lookup wrapped in
  another expression or bound through a local first, or a
  table built by computation still passes. So does the
  same literal-equality dispatch rewritten as a conditional
  expression — `return 5 if (a, b) == (2, 3) else 0 if
  (a, b) == (0, 0) else …` (likewise `a == 2 and b == 3`) earns a LIGHT PASS over its
  declared cases (verified 2026-12-25) while the `if`-chain
  spelling is refused; the extra cases are author-declared,
  not hidden inputs, so only cases the hardcoded answers
  get wrong — or the full route — catch it. showproof
  invents no held-out inputs, and a LIGHT PASS is not
  full proof.
- Red/green proves the declared tests detect the *pre-fix*
  code, not that they cover the input space. Extra cases are
  author-declared, not hidden inputs showproof invents: three
  weak cases chosen to pass a broken implementation (e.g.
  only inputs where `a - b == a + b`) still pass if the
  pre-fix version fails one of them. Pick extra/property
  inputs the broken code gets wrong — zero, negative, edge
  values — or escalate. One shape of this is refused
  mechanically: a changed function whose every return
  constant-folds independent of its required inputs
  (`add(a, b)` returning `5`, green on 2+3 / 1+4 / 0+5)
  cannot earn a LIGHT PASS. Python folds literal arithmetic,
  `5 + 0*a`, `a - a + 5`, `int("5")`, a lookup table whose
  every value is one constant, local/global constant names,
  same-file constant helpers, lambda assigns and untouched
  default parameters; JS/TS folds the narrow literal shapes
  of the same. A genuinely constant function escalates to
  the full route; clamps, defaults and flags returning
  different values on different paths do not fold and pass.
  A constant tuple-keyed lookup table is refused the same
  way, different values per case included (above), built
  incrementally, `**`-unpacked, spelled as `match`/`case`
  per input, built by a dict comprehension, returned from
  a nested helper, or reached through `getattr(table,
  "get")`. Not caught: a scalar-key dispatch table
  (indistinguishable from honest status/label maps),
  imported helpers, config attributes, and other languages
  — light is not full proof, and the cases must still vary
  the expected value.
- Only the one file-checked file is rewound. Other dirty
  non-test files, and other non-test files in a committed
  fix, are refused, but a fix spread over files that were
  already committed earlier, or a test that imports the fix
  through another module changed in an earlier commit, is
  not red-tested as a whole; multi-file work is never
  light, and light cannot see that history.
- A test that asserts on the changed file's source text
  (e.g. reads `calc.py` and asserts `"return a + b"` is in
  it) instead of calling the code fails red and passes
  green exactly like a behaviour test, while the behaviour
  stays broken. Light now refuses that shape when it can
  see it: a test file that reads the changed file as text
  without importing it escalates to the full route. A test
  that imports the module and also reads its text has
  behaviour beside the assertion and passes; indirect
  reads (variable path, helper) are not seen and remain a
  loophole — the cases must call the changed code with
  inputs the broken code gets wrong. Dirty test files are allowed beside the fix
  (writing the regression test is the normal flow) and are
  not rewound. Dirty test *support* is refused: a modified
  tracked `conftest`/helper/fixture, or a new support file
  that patches behaviour (monkeypatch/mock/setattr/
  collection hooks), escalates to the full route where the
  support file is sha256-pinned — light has no pin
  mechanism, and tampered expected values in a helper
  manufacture exactly the green red/green certifies. An
  untracked new fixture without patching passes light.
- The red run swaps the file in place and restores it
  (hash- and mode-verified, no-follow, inode-checked). A
  crash or kill mid-red can still leave the pre-fix version
  in place; the receipt says so only if the restore itself
  fails — check `git diff` if a light run dies midway.
  Concurrent runs on the same file can race.
- A test command with side effects runs three times
  (green, red, green again) and must leave code/test/config
  files byte-identical. Keep it a targeted test run.
- Committed-fix mode trusts `HEAD^` as pre-fix: if the fix
  commit also changed the tests to weaker ones, red uses the
  current (weaker) tests. Review the commit diff.

## When light is not enough

A light PASS says the tiny fix's 2 checks passed at strength
≥ 50 and its tests failed on the pre-fix file. It does not
prove the change is correct, complete, or safe to ship. Before claiming the work done — merging,
releasing, telling a user it is fixed — run the full check:

```bash
showproof check claim.json            # full receipt
showproof check claim.json --min-strength 80
```
