# Integrations

[← README](../README.md) · [Install](install.md) · [Recipes](recipes.md) · [Claim format](claim-format.md) · [Reference](reference.md) · [A/B results](ab-results.md) · [Benefit results 2026-12-22](benefit-results-2026-12-22.md) · [Benefit held-out results 2026-12-25](benefit-heldout-results-2026-12-25.md) · [Benefit results template](benefit-results-template.md) · [Scaffold](scaffold.md) · **Integrations** · [Completions](completions.md) · [Chain](chain.md) · [FAQ](faq.md) · [Architecture](architecture.md) · [Light mode](light-mode.md)

showproof is a gate. These integrations put the gate where "done" gets
claimed: your commits, your CI, your agent.

> **Security, once, loudly:** claim files can run commands (the
> `command` check type). A claim file is code. Only run claims you
> trust, in hooks and CI exactly as you would a shell script from the
> same author. `showproof explain` and `showproof lint` run nothing
> and are safe on untrusted claims.

Claim files are named `claim.json` or `*.claim.json`/`*.claim.yaml`
(`.yml` too) by convention; the integrations below match on that.
Other names (`proof.json`, `my-claim.json`) do not match the hook —
rename the claim, or override `files:` on the hook in your config.

## pre-commit

Block commits whose proof-of-done claims fail:

```yaml
# .pre-commit-config.yaml
repos:
  - repo: https://github.com/chipming678/showproof-public
    rev: 70081aadb4a2371c6b56e7c8b9cd675efd1347d2  # pinned commit; no release tag yet (version 0.3.0)
    hooks:
      - id: showproof-check
```

Two hooks ship in `.pre-commit-hooks.yaml`:

| Hook | What it does |
|---|---|
| `showproof-check` | Runs every staged `claim.json`/`*.claim.json`/`*.claim.yaml`/`*.claim.yml` against real evidence. Any FAIL blocks the commit. |
| `showproof-lint` | Warns on weak checks (no visual evidence, echo-only commands, no freshness limit) without running anything; warnings exit 1, so they block the commit like any hook failure. Safe on untrusted claims. |

Options pass through `args`:

```yaml
      - id: showproof-check
        args: [--max-age-seconds, "3600"]   # evidence older than 1h is stale
        # args: [--min-strength, "80"]      # FAIL a weak PASS (proof
        #                                   # strength below 80); the
        #                                   # lint hook takes it too
        # args: [--no-commands]            # safe mode: command checks
        #                                  # FAIL blocked, never execute
```

Notes:

- The hook verifies files **on disk** — evidence must exist when you
  commit. If your agent produces the evidence and the claim in the
  same commit, that works. At the pre-commit stage the pre-commit
  framework stashes unstaged changes to tracked files before hooks
  run, so the hook judges the staged claim/evidence (what the commit
  will contain), not unstaged edits on top; untracked evidence is
  seen as-is. A partially staged claim is judged as staged.
- The hook only runs when a claim file changes. If evidence changes
  without the claim changing, add `always_run: true` to the hook so
  stale proof cannot ride along on an evidence-only commit:
  pre-commit then runs the hook with no filenames (no claim is
  staged), and the hook discovers the tracked claim files from the
  git index and judges those. A claim deleted in the commit is not
  checked (it is already gone from the index); a renamed claim is
  checked under its new name; untracked claims are not discovered.
- Claim files can execute: `command` checks run, and screenshot
  checks can capture. On claims you do not fully trust, pass
  `args: [--no-commands]` — command checks and screenshot `url`
  capture FAIL as blocked instead of executing and `url` checks
  fetch public addresses only, so the claim cannot PASS, and the
  other checks still run. `showproof-lint` runs nothing and is
  always safe.
- `args` are validated before any claim runs. `--dry-run`,
  `--help`, and `--version` are rejected (they exit 0 without a
  verdict, so a FAIL claim would pass — including under
  `always_run: true`, where an evidence-only commit hands the
  hook no filenames and the tracked claims are discovered and
  judged instead), as are unknown flags and `--lint` (it would
  downgrade the check hook to the lint hook, which also exits 0
  without a verdict on a strong-but-failing claim; use the
  `showproof-lint` hook id instead — the two hooks have separate
  entry points, `showproof-precommit` and
  `showproof-precommit-lint`). The hook never records
  history (no `.showproof/history.jsonl` write mid-commit), so
  `--history-file` is rejected rather than silently ignored.
  `--light` is rejected too (abbreviations included): light
  mode is a small-fix check, not full proof, and a commit
  gate judges in full or not at all
  ([light-mode.md](light-mode.md)).
- `--bundle`/`--junit`/`--sarif`/`--json` write one report, so they
  are rejected when several claim files are staged (each claim
  would overwrite the previous report, and `--json` documents
  would concatenate into invalid JSON — the lint hook's `--json`
  is rejected with several claims for the same reason); drop the
  flag or use `showproof verify-dir` for an aggregate. A bundle/report path
  inside tracked files will make pre-commit report "files were
  modified by this hook" — point it at an untracked/ignored path.
- Freshness matters here: without `max_age_seconds`, last week's
  screenshot proves this week's claim. Set it in the claim or via
  `args`.
- Run it manually any time: `pre-commit run showproof-check --all-files`.

## GitHub Actions

The composite action in `action.yml` installs showproof, verifies a
claim, writes the verdict table to the job summary, uploads the HTML
evidence bundle as an artifact, and fails the job on FAIL.

```yaml
# .github/workflows/proof.yml
name: proof
on: [push, pull_request]

jobs:
  showproof:
    runs-on: ubuntu-latest
    timeout-minutes: 15
    permissions:
      contents: read
    steps:
      - uses: actions/checkout@v7
      - uses: chipming678/showproof-public@70081aadb4a2371c6b56e7c8b9cd675efd1347d2
        with:
          claim: claim.json
```

Input paths are relative to the workspace root:
`defaults.run.working-directory` does not apply inside a composite
action, so in a monorepo prefix them (`claim: packages/app/claim.json`,
`bundle-dir: packages/app/showproof-evidence`). Evidence paths
inside the claim stay relative to the claim file. Keep
`timeout-minutes` on the job: a claim may set a per-check `timeout`
of up to a day, and the default job timeout is 6 hours.

Inputs:

| Input | Default | Meaning |
|---|---|---|
| `claim` | `claim.json` | Single claim file to verify |
| `claims-dir` | `""` | Directory of claims (`verify-dir`); overrides `claim` |
| `bundle-dir` | `showproof-evidence` | Where the evidence bundle is written (dedicated directory; workspace root refused while uploading, allowed with the upload off — see below) |
| `max-age-seconds` | `""` | Freshness limit; empty = claim's own limit |
| `min-strength` | `""` | Proof-strength gate 0–100 (`--min-strength`): FAIL if the claim scores below it, even when every check passes; empty = full-route default gate 80 (light keeps exact 50) |
| `prove` | `true` | Full route for a single claim (CLI `showproof prove`: lint + interrogate + check, tool-written receipt, stale PASS invalidated); `false` = plain `check`. `claims-dir` uses verify-dir and `light` its tiny check instead |
| `light` | `false` | Light mode (CLI `check --light`): explicit tiny low-risk check, not full proof — compact log receipt, exactly 2 checks (file needle + command declaring >=3 cases, none skipped, refused pre-run otherwise), verified red/green against the changed file's pre-fix git version, strength gate exactly 50 (combining with `min-strength` is exit 2), summary/bundle/JUnit/SARIF/PR comment labelled light; single claim only, `claims-dir` + `light` is exit 2 ([light-mode.md](light-mode.md)) |
| `no-commands` | `false` | Safe mode for untrusted claims: command checks and screenshot `url` capture FAIL blocked, never executed; `url` checks fetch public addresses only |
| `jobs` | `""` | Parallel checks, 1–64; empty = sequential |
| `sarif` | `""` | SARIF report path; empty = `<bundle-dir>/showproof.sarif` |
| `junit` | `""` | JUnit report path; empty = `<bundle-dir>/junit.xml` |
| `python-version` | `3.12` | Python for the engine (>= 3.10) |
| `install-ffmpeg` | `true` | Needed for video checks / blank detection; best-effort (warns, never kills the job) |
| `upload-bundle` | `true` | Upload bundle as a workflow artifact (verdict runs only) |
| `pr-comment` | `false` | Post/update one sticky PR comment with the compact receipt (verdict, strength, checks, non-claims), updated in place each run. Separate step after verification, so the token never enters the claim-running step. Needs `pull-requests: write` |
| `pr-number` | `""` | PR number for `pr-comment` when the event carries none |
| `github-token` | `${{ github.token }}` | Token for the `pr-comment` step only |
| `artifact-name` | `showproof-evidence` | Artifact name (distinct per use and per matrix leg) |

Sticky PR comment: set `pr-comment: "true"` and grant
`pull-requests: write`. One comment per PR, found by a hidden
marker and updated in place. Outside the action:
`showproof pr-comment showproof-evidence/receipt.json --dry-run`
prints the markdown with no network; without `--dry-run` it needs
`$GITHUB_TOKEN`, `--repo owner/repo` (or `$GITHUB_REPOSITORY`) and
`--pr N` (or `$SHOWPROOF_PR_NUMBER` / a pull_request ref), and
fails closed (exit 2) when any is missing.

Quote `python-version` (`"3.10"`, not `3.10`): unquoted YAML
reads it as the number 3.1, and setup-python then installs the
wrong Python or fails before verification.

Boolean inputs take `true`/`false` (case-insensitive); any other
value than `true` skips the ffmpeg install / bundle upload, and a
bad `no-commands` or `light` value is an exit-2 error. The numeric inputs
(`max-age-seconds`, `min-strength`, `jobs`) take plain ASCII
decimal only — a padded or signed spelling (`" 75"`, `"+5"`,
`"1_000"`) is exit 2, never a silently different gate. The ffmpeg install is
best-effort: on a self-hosted or container runner without
sudo/brew/choco it warns and continues — only the checks that need
ffmpeg fail — instead of killing the job before verification.

Outputs: `verdict` (`PASS`/`FAIL`/`PARTIAL` -- partial requirements coverage, exit 1, never a PASS), `exit-code` (0 PASS, 1 FAIL/PARTIAL,
2 usage/tool error), `strength` (proof-strength score 0–100; for
`claims-dir`, the weakest claim's), `strength-gate` (`PASS`/`FAIL`
for the proof-strength gate — `min-strength`, or light mode's exact 50), `mode` (`light` for a light tiny low-risk verdict;
empty for a full check or no/unreadable verdict),
`bundle-dir`, `sarif`, `junit`
(report paths; on exit 2 — missing or invalid claim — no reports
are produced, but the job summary still gets an error note).
`strength`/`strength-gate` are read back strictly from the verdict
receipt and only on a real verdict (exit-code 0 or 1): on exit 2,
when no gate ran (`strength-gate` only: neither `min-strength`
nor `light` set), or when the
receipt cannot be trusted, they are empty — empty is unknown, not
0 and not `PASS`, so enforce with the `min-strength` input and use
the outputs for reporting. If an earlier step (Python setup,
install) fails before verification runs, `verdict` and `exit-code`
are empty too.

The step itself fails the job on FAIL (exit-code 1 or 2) after the
bundle upload. To inspect the outputs and decide yourself, add
`continue-on-error: true` and gate on the outputs — the step's
`outcome` is then `failure` while `outputs.verdict` /
`outputs.exit-code` still carry the result:

```yaml
      - uses: chipming678/showproof-public@70081aadb4a2371c6b56e7c8b9cd675efd1347d2
        id: proof
        continue-on-error: true
        with:
          claim: claim.json
      - if: steps.proof.outputs.exit-code != '0'
        run: echo "claim not proven" && exit 1
```

Gate on `!= '0'`, not `== '1'`: exit 2 (broken claim) and an empty
exit-code (setup/install failed before verification) must fail the
gate too, or `continue-on-error` turns a tool failure into a silent
pass.

The bundle artifact contains `index.html` (verdict + embedded
evidence), `receipt.json`, `receipt.md`, and — at their default
paths inside the bundle — `junit.xml` for CI test reporters and
`showproof.sarif` for code scanning. A custom `sarif`/`junit`
path outside `bundle-dir` is written there (the outputs name it)
but is not part of the uploaded artifact; upload it separately
if you need it kept. The bundle
uploads on PASS and on FAIL — FAIL is exactly when you want to look
at it — but not on exit 2: there is no verdict to certify then (a
single broken claim writes no bundle at all; `claims-dir` with a
broken claim writes an aggregate bundle/summary with an error row
locally, as a diagnostic, but it is still not uploaded), and
uploading whatever already sits in `bundle-dir` could publish a
stale receipt as this run's. Hidden files are included (dotfile
evidence keeps its name in the bundle), so `bundle-dir` must be a
dedicated directory, never the workspace root or a `.git`
directory: while `upload-bundle` is on, a `bundle-dir` that
resolves to the workspace root (`.`, `./`, `ev/..`, a symlink to
it) is an exit-2 error, because the upload would publish the
whole workspace, `.git` included — and so is a `bundle-dir` that
is, or sits inside, a `.git` directory (`.git` itself, a symlink
to it, a submodule's `.git`), which would publish `.git/config`
and its checkout token as the evidence bundle. A relative
`bundle-dir` that resolves
outside the workspace through a committed symlink is refused the
same way (an explicitly absolute or `..` path is your stated
choice and stays allowed). A symbolic link (or FIFO/device)
*inside* `bundle-dir` is refused too, before the claim runs and
again after: upload-artifact follows links, the engine only
writes regular files into the bundle, so a committed
`showproof-evidence/link -> ../../.git/config` would otherwise
publish the checkout token as evidence even with
`no-commands: "true"`. Those root/`.git`/symlink refusals
guard the upload, so with `upload-bundle: "false"` a
`bundle-dir: "."` is your local choice and works: `index.html`,
the receipts, and the default `junit.xml`/`showproof.sarif`
slots land in the workspace root. What still applies with the
upload off is the bundle-interior rule below: a report output
inside the bundle — a custom `sarif`/`junit` path inside the
workspace when the bundle is `.`, or `$GITHUB_STEP_SUMMARY`
when the bundle directory contains it — is an exit-2 error
before any check runs. On hosted runners the job summary is a
runner-temp file outside the workspace, so the normal
`bundle-dir: "."` + upload-off shape does not trip it; if a
bundle directory ever does contain the summary file, move
`bundle-dir` (the runner owns the summary path, so it cannot
be moved beside the bundle). Because upload-artifact treats its
path as a glob pattern, a `bundle-dir` containing `* ? [ ] { }`
or an extglob group (`+(`, `@(`, `!(`), a newline/carriage
return, a leading `!`/`~`, or — on Linux/macOS, where it is a
glob escape rather than a separator — a backslash is also an
exit-2 error while `upload-bundle` is on (rename it, use
forward slashes, or turn the upload off). An
`artifact-name` upload-artifact would reject (empty, or
containing `" * : < > | ? / \` or a control character) is
likewise exit 2 up front instead of a job failure after a
PASS. Leading/trailing whitespace on
`bundle-dir`/`artifact-name` (while uploading) or on
`sarif`/`junit`, and a newline/carriage return in
`sarif`/`junit`, is also exit 2: downstream actions trim and
line-split their inputs, so the bundle/report would be read
under a different name than it was written under.

The verify step fails closed if `$GITHUB_OUTPUT` cannot be
written: empty outputs would skip both the bundle upload and
the final fail step and pass the job on a FAIL claim, so an
unwritable output file fails the step instead. It also
snapshots `$GITHUB_OUTPUT` and the other runner file-command
files (`$GITHUB_ENV`, `$GITHUB_PATH`, `$GITHUB_STATE`) before
the claim
runs and truncates them back afterwards: a forged
`strength=`/`strength-gate=` line must not survive as this
action's output when the real score is withheld, and a claim
must not set environment or PATH for every later step. A
replaced or shrunk file fails the step closed. The engine
withholds all five runner file-command variables (those four
plus `$GITHUB_STEP_SUMMARY`) from command-check children in
every mode, plain CI included, and snapshots/restores the job
summary around the checks, so only the engine's verdict table
lands there. Job-summary and
markdown-receipt cells also escape bare `https://…` / `www.…` /
email / `@mention` text from an untrusted claim, so it cannot
autolink into clickable links in the summary or a pasted receipt
(emails are PII-masked first, e.g. `a***@evil.example`, and the
prose around an address stays readable). Line/paragraph
separators (U+2028/U+2029) in claim text are neutralised in the
summary, terminal log, JUnit and SARIF alike — renderers break
the line there, which forged headings/table rows — and SARIF
message/name/task text carries no C0/C1/ESC controls into the
code-scanning pane.

If earlier steps already filled the job summary to the 950KB
budget, the verdict table (or the exit-2 error note) is not
appended — pushing past GitHub's 1MB summary limit would lose the
whole summary — and the step log carries a warning saying so; the
verdict, exit code, and bundle are unaffected. Short of that,
truncation keeps the verdict and the strength-gate line first:
a gate FAIL with every check passing always states its reason.

Pin the actions you use. The showproof recipes here pin a full
commit SHA (`chipming678/showproof-public@70081aadb4a2371c6b56e7c8b9cd675efd1347d2`)
because there is no release tag yet (version 0.3.0; a `v0.3.0`
tag does not exist, so no example invents one); `main` would
move under you. Other actions name release tags
(`actions/checkout@v7`) for readability; a tag can be moved by
its owner, so for a supply-chain-sensitive workflow pin every
`uses:` to a full commit SHA instead (that choice, and keeping
the pins updated, is yours — showproof's own CI currently
uses tags). Input values are passed to the action's
shell steps through the environment, never interpolated into the
script, so a claim path containing spaces, quotes, `$(...)`, or
backticks is a filename, not code.

Claims can run commands, so a workflow that verifies claims from a
fork pull request (or anywhere else it did not author) must set
`no-commands: "true"` — otherwise the claim file is code execution
in your CI, exactly like a shell script in the PR. Never combine
this with `pull_request_target` plus a checkout of the PR head:
that runs untrusted code with your repository's token and secrets.
And `no-commands` is not a sandbox: `url` checks still fetch
public URLs (loopback/private/link-local/metadata targets FAIL
blocked, including via DNS or redirects) and file checks still
read what they name, so keep the job token read-only as above.

```yaml
      - uses: chipming678/showproof-public@70081aadb4a2371c6b56e7c8b9cd675efd1347d2
        with:
          claim: claim.json
          no-commands: "true"
```

Surface FAILs in the Security tab by uploading the SARIF output
(needs `security-events: write`, plus `actions: read` and
`contents: read` on a private repository — a `permissions:` block
sets everything it does not name to none, so omitting them breaks
the upload there; `if: always()` so it runs on FAIL, and the
empty-results PASS upload clears old alerts):

```yaml
    permissions:
      actions: read
      contents: read
      security-events: write
    steps:
      - uses: actions/checkout@v7
      - uses: chipming678/showproof-public@70081aadb4a2371c6b56e7c8b9cd675efd1347d2
        id: proof
        with:
          claim: claim.json
      - uses: github/codeql-action/upload-sarif@v3
        if: always() && (steps.proof.outputs.exit-code == '0' || steps.proof.outputs.exit-code == '1')
        with:
          sarif_file: ${{ steps.proof.outputs.sarif }}
          category: showproof
```

The guard is `0` or `1`, not `!= '2'`: on exit 2 no SARIF was
written, and an empty exit-code (setup/install failure) must not
upload a stale or missing file either. Note the upload cannot work
from a fork pull request — the token there is read-only whatever
`permissions:` says — so expect that step to fail on forks, or skip
it with a same-repository condition. In a matrix, give each leg
its own `artifact-name` and its own SARIF `category`
(`category: showproof-${{ matrix.os }}`): legs sharing a category
overwrite each other's code-scanning alerts, just as legs sharing
an artifact name collide on upload.

Verify a whole folder of claims (one per agent task, say):

```yaml
      - uses: chipming678/showproof-public@70081aadb4a2371c6b56e7c8b9cd675efd1347d2
        with:
          claims-dir: claims/
          max-age-seconds: "86400"
```

Gate a release package and a deployed endpoint with the same
claim — `archive` proves the built zip/tar holds the claimed
members and no forbidden ones (never extracted), and `url` with
`expect_headers` proves the live response carries the headers you
shipped (exact final-response values; `not_expect_headers` for
ones that must be gone). `max-age-seconds` covers `archive` like
every other file-backed type, so a stale package from a cached
build FAILs instead of passing as this run's:

```json
{
  "task": "Release the package",
  "claim": "Release package built with claimed members and endpoint live with shipped version header",
  "max_age_seconds": 86400,
  "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
    "manifest_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
    "inputs": ["tests/test_release.py"]},
  "checks": [
    {"type": "archive", "path": "dist/release.zip", "format": "zip",
     "contains": ["app/main.py", "app/VERSION", "README.md"],
     "not_contains": ["*.env", ".git/*", "*.pem"],
     "min_members": 3},
    {"type": "url", "url": "https://example.com/health",
     "expect_status": 200, "contains": "\"status\": \"ok\"",
     "expect_headers": {"x-app-version": "1.2.3"},
     "not_expect_headers": ["x-debug"]},
    {"type": "command", "command": "python3 -m pytest tests/ -q",
     "expect_exit": 0, "min_tests_passed": 42,
     "max_tests_skipped": 0, "stdout_contains": "42 passed",
     "stdout_not_contains": ["FAILED", "Traceback"]},
    {"type": "file", "path": "app/VERSION", "min_bytes": 5,
     "contains": "1.2.3"},
    {"type": "git", "path": ".", "clean": true, "branch": "main",
     "contains_commit": "a1b2c3d4"}
  ]
}
```

Replace `example.com` with the real deployed endpoint —
until then lint warns on the reserved placeholder domain and
the url check earns boilerplate credit only, by design.
On a fork pull request keep `no-commands: "true"` with this
shape: `archive` still reads the package, and the `url` check
fetches public addresses only.

## Plain CI / shell

No integration needed anywhere else; the exit code is the API.
`0` PASS, `1` FAIL, `2` error (broken claim, missing file).

```bash
python3 -m pip install .   # from a checkout; not yet on PyPI
showproof check claim.json --bundle evidence/ --junit evidence/junit.xml
```

On a Windows runner use the probed `python`/`py -3` in place of
`python3` (`python3` there may be a Microsoft Store stub), and
remember claim string commands run via `cmd.exe` there, not
PowerShell — see [claim-format.md](claim-format.md). Writing files
from PowerShell, use `Out-File -Encoding utf8` (the default
UTF-16 breaks JSON parsers).

Preflight the runner before the claim, so a missing tool reads
as a runner problem instead of a claim FAIL:

```bash
showproof doctor --claim claim.json            # exit 1: a tool this
                                               # claim needs is missing
                                               # or broken; exit 2: the
                                               # claim does not load
showproof doctor --claim claim.json --strict   # also fail on degraded
                                               # needs (a fallback would
                                               # prove less)
showproof check claim.json
```

`doctor --claim` reports only the tools that claim's checks need
(required vs degraded; irrelevant missing tools neither print nor
fail), runs no check, executes no claim command, and writes no
history. It is a preflight, not a verdict: exit 0 means the tools
are ready, never that the claim is proven — the `check` exit code
is still the gate. In the composite action above there is no
separate doctor step to add: the action installs showproof (and
ffmpeg, best-effort) itself, so use this in plain-CI jobs where
you install the tools.

Gate a committed badge so a stale green cannot ride along:

```bash
showproof badge claim.json --check .showproof/badge.svg \
  --badge-max-age-seconds 604800 --no-history
# exit 0: badge current and the fresh run PASSes
# exit 1: badge stale/mismatched/undated/future-dated/too old,
#         or the fresh run FAILs (a current FAIL badge included)
# exit 2: badge missing/malformed, or the claim does not load
```

`--check` re-runs the claim, so repeat the options the badge was
generated with — `--min-strength`, `--max-age-seconds`,
`--no-commands`, and `--label` if a custom label must be
enforced (without `--label`, any label passes). `--no-history`
keeps the audit from dirtying the tree with
`.showproof/history.jsonl` mid-job. On a claim CI did not author
(fork PR), `--check` executes its command checks exactly like
`check` does: add `--no-commands`, accepting that a badge earned
with commands then reads blocked/FAIL rather than PASS. The age
limit judges the checked date inside the SVG, not the file
mtime, so a fresh checkout does not make an old badge young.

Useful flags for pipelines:

- `--junit FILE` / `--sarif FILE` / `--bundle DIR` — report outputs
  must not overwrite the claim, the evidence it names, the history
  file, or each other; that is an exit-2 usage error before any
  check runs. "The history file" means every recorded-verdicts
  file the run can see: the working directory's
  `.showproof/history.jsonl`, an explicitly named `--history-file`,
  and each claim directory's own `.showproof/history.jsonl` (so a
  report aimed at a subdirectory claim's committed history is
  refused even when the run appends elsewhere or not at all; the
  badge `-o` file, the `--bundle` directory itself, and the
  `$GITHUB_STEP_SUMMARY` append are refused there too, with the
  fix named). Only the history append itself may land in a
  history file. A symlink at a replace-shaped report path
  (junit/sarif/badge, bundle receipts) is replaced, not followed —
  its target, even the claim or evidence, is never touched — and
  the replacement warns on stderr, so a link you placed on purpose
  is never destroyed silently. Append-shaped outputs (history,
  summary) follow links instead, so one aimed at the claim or
  evidence is refused. No report output
  (junit/sarif/badge/history/summary) may sit inside the bundle
  directory either — the bundle writer owns it, and a report
  there would overwrite bundle evidence —
  except the canonical `junit.xml` / `showproof.sarif` slots at
  the bundle root (the Action's defaults above). Put other
  reports beside the bundle. The history and summary appends are
  guarded the same way: aimed at the claim, its evidence, another
  report, or inside the bundle, they are refused before any check
  runs (so `--bundle .` with the default history needs
  `--no-history` or `--history-file` outside the bundle, and
  `--github-summary` needs `$GITHUB_STEP_SUMMARY` outside the
  bundle — point `--bundle` at a dedicated directory that does
  not contain it, since the runner owns the summary path).
- `--min-strength N` — proof-strength gate (0–100) on `check`,
  `prove` (default 80), `verify-dir`, `lint`, `fix`, `badge`,
  and `watch`: below N the
  verdict FAILs (exit 1; `watch` reports FAIL, keeps watching,
  Ctrl-C exits 0) even when every check passed, so a weak PASS
  cannot go green in CI. Set by whoever runs the verifier, never
  by the claim; the Action's `min-strength` input and pre-commit
  `args` forward it.
- `--github-summary` — append the verdict table to
  `$GITHUB_STEP_SUMMARY` (prints to stdout when unset).
- `--sarif FILE` — SARIF 2.1.0 log for GitHub code scanning /
  editor problem panes: one error result per failed or errored
  check (plus a `strength-gate` result when `--min-strength`
  fails a passing claim, and one synthetic result for an empty
  claim; `ruleId` = check type, located at the evidence artifact
  where a path is known, else at the claim file); PASS writes
  empty results, which clears previous alerts on re-upload. Works
  on `verify-dir` too; exit code unchanged. Run from the repo root
  so locations are repo-relative (absolute paths outside the
  working directory degrade to the bare file name — the file gets
  uploaded, so it must not leak local paths). To surface alerts in
  the Security tab (needs `security-events: write`, plus
  `actions: read` and `contents: read` on a private repository;
  `if: always()` so the upload runs on FAIL, the job still fails
  on the check step; the `hashFiles` guard skips the upload when
  the check errored with exit 2 and wrote no SARIF):

  ```yaml
        - run: showproof check claim.json --sarif reports/showproof.sarif
        - uses: github/codeql-action/upload-sarif@v3
          if: always() && hashFiles('reports/showproof.sarif') != ''
          with:
            sarif_file: reports/showproof.sarif
            category: showproof
  ```
- `--markdown` — copy-paste receipt for a PR comment or chat.
- `--no-commands` — safe mode for untrusted claims: command
  checks and screenshot `url` capture FAIL as blocked without
  executing, `url` checks fetch public addresses only (exit 1,
  never PASS). Works on
  `check`, `prove`, `fix`, `verify-dir`, `badge` (blocked = red
  FAIL badge), `watch`, and `interrogate` (watch reports the
  block on every
  re-run); forwards through the pre-commit hook's `args`. Use it whenever
  CI verifies claims it did not author.
- `--json` — machine-readable verdict.

All of these outputs (and the bundle, JUnit, history, and MCP
results) redact local paths the same way: working-directory-
relative inside the working directory, bare file name outside it.
A receipt uploaded or pasted from CI does not carry the runner's
or author's home directory. Report limits, pinned by tests:
every recorded string (check name, detail, evidence path/
command/url/needle, task) is bounded at 4096 chars with a
`[truncated, N chars total, sha256:…]` marker — the claim's
strings are judged in full and the claim hash covers the real
claim, only the echo is cut, including when a forged/old
receipt or history entry is re-emitted by `compare`/`log`/
trend; strings at or under the cap are byte-identical.
JUnit per-case text caps at name 500 / detail 4000 / evidence
20000 chars (suite counts stay complete; an unknown check
status is an `<error>`, never a pass), SARIF messages cap at
2000 chars with unique rule names and fingerprints that survive
inserting an unrelated check, and the terminal verdict never
emits ANSI colour (TTY, `NO_COLOR`, and `FORCE_COLOR` alike),
so `--json` stdout is pure JSON even when the GitHub-summary
budget warning fires (that warning goes to stderr). Evidence
that cannot be copied into the bundle (missing, unreadable,
broken symlink, FIFO/device) is flagged on the check card and in
`receipt.md`, and listed as `evidence_missing` in
`receipt.json`; bundle copies and receipt files strip setuid
and group/other-write permission bits. Reusing a bundle
directory keeps stale files from earlier runs in `evidence/`
(they are never deleted); `evidence_files` lists only the
current run's copies, so use a fresh directory for a clean
upload.
- `--no-history` — don't append to `.showproof/history.jsonl`
  (the integrations above already pass this).

Regression gate: if `.showproof/history.jsonl` is kept between runs
(committed, or restored from cache), fail the pipeline when proof
regresses or shrinks versus the previous run of the same claim:

```bash
showproof check claim.json
showproof log --fail-on-regression   # 1 = regressed/removed check,
                                     # strength drop, strength gate
                                     # lowered/removed below the old
                                     # bar, broken chain, or latest
                                     # verdict FAIL;
                                     # 2 = no previous run to compare
                                     # (or no check list to diff)
showproof log --trend                # the full diff, for humans
showproof log --verify-chain         # 1 = recorded verdict tampered
                                     # with, 2 = nothing sealed yet
```

History entries are hash-chained (HMAC-signed when
`SHOWPROOF_CHAIN_KEY` is set from a CI secret); see
[chain.md](chain.md).

No shared history file? Gate on the bundles themselves — upload
the base branch's evidence bundle as an artifact, download it in
the PR job, and diff the two receipts:

```bash
showproof compare base-evidence/ pr-evidence/ --fail-on-regression
# 1 = regressed/removed check, strength drop, strength gate
#     lowered/removed below the old bar, or new verdict FAIL
# 2 = unreadable receipt or untrustworthy diff (inconsistent,
#     including an unknown receipt_version, missing claim hash,
#     claim changed with no recorded strength, strength stripped
#     from the new receipt, swapped/missing/future timestamps)
#     -- never vacuous
showproof compare base-evidence/ pr-evidence/   # the diff, exit 0
```

Each side is a bundle directory or a `receipt.json` file (saved
`check --json` output works too). Compare
runs nothing and writes nothing, so it is safe on a receipt from
an untrusted PR; verdicts are recomputed from the check lists, so
a hand-edited PASS in the PR bundle gates as the FAIL it is.

## Agents (Claude Code, Codex, Cursor, …)

The skill in `skills/showproof/` teaches the agent the hard rule:
write a claim, run `showproof prove` (one command: lint ->
interrogate -> check, tool writes the receipt), fix failures,
only then say done. Install with:

```bash
npx skills add chipming678/showproof-public
```

A skill is guidance; a hook is enforcement. The stop-hook pack
in `examples/agent-hooks/` (see its README for Claude Code,
Codex, Cursor and Gemini CLI registration) blocks the agent
finishing until proof is current: exit 2 blocks the stop with
one compact line, exit 0 lets it say done (Cursor gets a JSON
`followup_message` instead). Default `receipt` mode allows the
stop only when a fresh PASS receipt exists whose `claim_hash`
matches the claim as it stands now, whose strength clears the
gate (`SHOWPROOF_MIN_STRENGTH`, default 80), its checks
match the claim's, and no evidence
file changed after it was written — produce it with
`showproof prove claim.json`, which writes
`.showproof/receipt.json` itself (a FAIL receipt replaces any
stale PASS; `SHOWPROOF_REQUIRE_PROVE=1` additionally requires
prove's `route` record, so a plain `check` receipt does not
count). `recheck` mode runs `showproof prove` at stop time
instead (stronger, pays full-route cost; the Claude wrapper's
default), and `auto` picks receipt when one exists. A typed
PASS/DONE in the agent's final message is rejected unless a
matching fresh receipt backs it (typed counts/strength/
`claim_hash` must match exactly); that also closes the two
deliberate fail-open paths — no claim file (chat-only sessions;
`SHOWPROOF_REQUIRE_CLAIM=1` closes it generally) and
`stop_hook_active` after one block — whenever the message
claims a verdict. Otherwise fail-closed on every proof
problem, and `stop_hook_active` surfaces the failure to the
human instead of looping (`SHOWPROOF_STRICT_LOOP=1` closes it).
The hook never asks for approval, and a receipt is not signed:
it stops done-without-proof, it is not a security boundary
against a forged receipt — use `recheck` or CI for that.

There is also an MCP server (`showproof-mcp`, stdio) exposing six
tools for agents that prefer tool calls over shell. Point your MCP
client at the `showproof-mcp` command with no arguments; this
repo's `.mcp.json` is a working example. `showproof-mcp --help`
and `showproof-mcp --version` print and exit 0 without serving
(abbreviations included, like the CLI); any other argument is a
usage error (exit 2), never a silently started server.

| Tool | What it does |
|---|---|
| `showproof_check` | Verify a claim file (`claim_path`) or inline claim (`claim`) against real evidence; optional `outdir` for the evidence bundle, `jobs` for parallel checks, `sarif`/`junit` report paths, `max_age_seconds` (CLI `--sarif`/`--junit`/`--max-age-seconds`), `min_strength` (0–100 proof-strength gate, CLI `--min-strength`: verdict FAILs below it even when every check passes), `mode: "light"` for the explicit tiny low-risk check (CLI `check --light`: compact payload, exactly 2 checks (file needle + command declaring >=3 cases, none skipped, refused pre-run otherwise), verified red/green against the changed file's pre-fix git version, strength gate exactly 50 and any `min_strength` combination is an error, receipt labelled `mode: "light"` / not full proof; omitted/`"full"` is the unchanged full check), `compact: true` for a one-line verdict listing only failed checks, `since_receipt` for a delta receipt against a prior receipt path, and `no_commands: true` for safe mode on untrusted claims (command checks and screenshot `url` capture FAIL blocked without executing, `url` checks fetch public addresses only, like CLI `--no-commands`). Report/bundle outputs that would overwrite the claim, its evidence, or each other — or that cannot be written (unwritable parent/bundle, a file at `outdir/evidence`, a report inside the bundle) — are refused before any check runs; output spellings normalise like the CLI. MCP verdicts do not append to `.showproof/history.jsonl`. `isError` on a FAIL verdict. |
| `showproof_prove` | One-command full route (CLI `showproof prove`): lint -> interrogate -> check, gate 80 default, tool-written receipt; `claim_path` required, optional `receipt_out`, `min_strength` (0–100 gate, CLI `--min-strength`), `max_age_seconds`, `max_attacks`, `jobs`, and `no_commands: true` safe mode. `isError` on a FAIL verdict. |
| `showproof_fix` | Repair measurable video/audio failures via slopgone, then re-check; `claim_path` required (inline claims are rejected), originals never overwritten, optional `outdir` for the after-fix bundle, `jobs`, and `min_strength` (proof-strength gate on the before/after verdicts, CLI `fix --min-strength`). Each `fixes` entry carries the CLI label: `FIXED` only when the checks judging that file pass on the re-check (and the gate passes); an encode whose file still fails is `RE-ENCODED` with `still_failing: true` — `ok: true` alone means the encode ran, not that the file is repaired — and cap legs (picture-area, decode-errors, structural-change, stream-coverage) and taste bounds (finale/charge-up spike, flat-topped clipping) are named not auto-fixable with the human redo. The before/after checks execute command checks unless `no_commands: true` (safe mode, like CLI `fix --no-commands`: blocked checks FAIL in both verdicts; media repair still writes new `.fixed` files). `isError` when the after verdict is not PASS, the gate fails, or any entry is still failing. |
| `showproof_lint` | Warn on weak proof (visual task with no visual evidence, echo-only commands, trivial needles, no freshness limit) plus a proof-strength score, **without running anything** — no commands executed, no URLs fetched. Takes `claim_path` or an inline `claim`, plus optional `min_strength` (0–100 gate: `ok=false`/`isError` below it, even with no warnings); `isError` when warnings exist. Run it before `showproof_check` to strengthen the claim first. |
| `showproof_explain` | Explain in plain language what each check will verify and how it could fail, **without running anything**. Takes `claim_path` or an inline `claim`; safe on untrusted claims, so use it to sanity-check a claim before executing it with `showproof_check`. |
| `showproof_compare` | Diff two receipts (`old_path` -> `new_path`, bundle directories or `receipt.json` files) **without running anything**: regressed/fixed/removed/added checks, claim-hash and proof-strength change, verdicts recomputed from the check lists (a hand-edited PASS is flagged inconsistent). Safe on untrusted receipts; detail/evidence never echoed. Optional `fail_on_regression: true` adds the CLI gate result (`gate.exit_code` 0/1/2); `ok`/`isError` mirror that gate even without it — `isError` when the new verdict is not PASS, a check regressed or was removed, proof strength dropped, the strength gate was lowered/removed below the old bar, or the diff cannot be trusted (inconsistent receipt, including an unknown `receipt_version`; missing claim hash; claim changed with no recorded strength; strength stripped from the new receipt; swapped/missing/future timestamps). |

Tools carry `outputSchema` (open object schema pinning the common receipt keys, so clients can validate `structuredContent` without rejecting additive fields), `title`, and honest `annotations`: lint/explain/compare are read-only and closed-world, check/fix are not read-only and open-world because they execute command checks and may fetch URLs or write files. `initialize` returns server `instructions` stating the PASS-before-done rule.

Light mode is `showproof_check`-only over MCP: `showproof_fix`
repairs then re-proves done (that verdict must be full), and
`showproof_lint`/`showproof_explain` run nothing, so there is no
verdict to label; `showproof_compare` labels a light receipt on
either side of the diff ([light-mode.md](light-mode.md)).

There is no MCP badge tool: `badge` (including `badge --check`),
`watch`, `doctor`, `init`, `verify-dir`, `log`, and
`completions` are CLI-only, and asking MCP for one names the CLI
command instead of suggesting a near-miss tool. Report/bundle
outputs also refuse to overwrite the history file beside the
claim (not just the server cwd's), before any check runs — the
same guard the CLI applies to its report/badge/bundle/summary
outputs.

Pass `claim_path` or `claim`, never both; unknown arguments are
rejected rather than silently dropped (near-miss tool, method,
and argument names get a "did you mean" suggestion, CLI
spellings name their MCP form — `bundle` is `outdir` — or its
absence for badge/history flags; methods for
undeclared capabilities — resources, prompts, logging, roots,
sampling, elicitation — answer `-32601`, the server declares
the tools capability only). Integer arguments (`jobs`,
`min_strength`) accept integral JSON numbers (`75.0` is `75`);
any other float, string, or boolean is an error, and so is an
explicit `null` for any argument — omit optional arguments
instead of nulling them (a nulled gate must not silently drop).
The transport is newline-delimited JSON-RPC only: batch arrays
and Content-Length framing are rejected, an explicit `id: null`
is an Invalid Request (a missing `id` is a notification and is
never executed), client response frames are never answered
(the server sends no requests), and `notifications/cancelled`
suppresses the cancelled call's response (numeric ids correlate
by value, so `requestId: 1.0` cancels `id: 1`) without undoing
work already run — use `no_commands` for untrusted claims, not
cancellation. Frame numbers parse strictly like claim JSON
(non-finite, underflowing, or precision-losing numbers are a
parse error, so an inline claim means the same over MCP as in
a file), lone-surrogate ids are an Invalid Request, a frame
that is both a request and a response (method plus
result/error) is an Invalid Request and never executes, and
path arguments over 4096 characters or carrying a NUL byte /
lone surrogate are refused up front.
Relative `claim_path`, `outdir`, `sarif`, `junit`, `old_path`,
and `new_path` paths, and inline-claim evidence paths, resolve
against the server's working directory; a claim file's evidence
paths resolve against its own directory.
