# showproof recipe: code

Core SKILL.md rules apply. `python3` = sticky Python:
on Windows write probed winner (`"python -m pytest tests/ -q"`
or `"py -3 -m pytest tests/ -q"`);
`python3` there is often a Microsoft Store stub.

## Claim examples

Feature + tests pass:

```json
{
  "task": "Add CSV export to the reports module",
  "claim": "CSV export exists in the reports module and the test suite passes",
  "max_age_seconds": 86400,
  "checks": [
    {"type": "file", "path": "src/reports/export.py", "min_bytes": 500,
     "contains": ["def export_csv(rows, path):", "csv.writer",
                  "raise ValueError"],
     "not_contains": ["NotImplementedError", "TODO"]},
    {"type": "command", "command": "python3 -m pytest tests/ -q",
     "expect_exit": 0, "min_tests_passed": 42, "max_tests_skipped": 0,
     "stdout_not_contains": ["FAILED", "Traceback"]},
    {"type": "command", "command": "python3 -m app.cli export --format csv",
     "expect_exit": 0,
     "stdout_contains": ["wrote reports.csv", "42 rows exported"],
     "stderr_not_contains": ["Traceback"]},
    {"type": "git", "path": ".", "clean": true, "branch": "main"}
  ]
}
```

Evidence strength: `min_bytes: 500` is not a default — measure, floor ~80%, or drop it. A lone `"contains": "def export_csv"` passes a stub/comment/dead code, hence distinctive needles per behaviour (signature, writer, error path) + `not_contains` stub markers, paired with commands — static text never proves code runs. The export command runs the entry point on a known 42-row fixture, so `42 rows exported` derives from input, not the program's own output; `min_tests_passed` = measured suite size. A `stdout_contains` needle must come from that command's own output: result needles (`Total revenue: 441.00`) sit on the entry command, never the test-runner check (unittest/pytest print `Ran N tests`/`OK`/`N passed`). Ask what cheapest fake passes; if a padded stub passes, add the assertion it fails. Provided/seeded inputs are read-only — never overwrite to match totals; pin each by `sha256`, assert totals counted from real input, pin README/summary numbers to sample/output with `consistent_values`. Every named deliverable gets a check.

Deliverable at exact task path/root: `backup.py` here = `./backup.py`, never `src/backup.py`/new subdir unless named. README/examples with ``` fences: write fence-safe via `printf` or python file-write, never nested ``` inside heredoc (truncates README at fence); then re-read README, check first-run/re-run numbers match sample, needle those exact number lines.

The `git` check proves work is committed: clean tree, right
branch. Never `contains_commit` HEAD/current commit; same-repo
claim: delete the contains_commit line, branch+clean only
(ancestor pin only if claim sits outside that repo). Before
first interrogate, write+commit `.gitignore` for proof
artifacts (`backup_out/`, `backup_out*/`, `sample_out/`,
`__pycache__/`, `.showproof/`, output dirs) — not after a
clean-tree FAIL. Stateful command (backup/copy): a fresh
destination in the same command, `rm -rf backup_out/ &&
python3 backup.py sample_in backup_out` asserts first-run
counts on every baseline; re-run check separate, same dest,
asserts skipped counts. Never `rm -rf` an input/sample dir. Optionally
`changed_files_max` caps
changed/untracked files still carried (submodule dirty files count individually). Evidence records clean-lie risks: status porcelain, HEAD/branch, stashes, in-progress ops, stale locks/grafts, status warnings (unreadable dir = `clean` unproven), worktrees, promisor remotes, `info_attributes`, alternates, content-absent tracked files, embedded repos, submodule equivalents. Non-regular git-dir file (FIFO `packed-refs`/`config`/`HEAD`/`index`/refs, submodule too) fails fast: `git_dir_unreadable`. Uncommitted/outside-repo FAILs. Fields: `docs/claim-format.md`. Opt-in `test_guard: true` (or
`{base, allow_test_deletions, allow_assertion_drop_pct, allow_skips_added, allow_test_count_drop, reason}`)
FAILs when tests weakened since base (default `contains_commit`, else HEAD): deleted files, assertion
drop, added skip/xfail, lost tests. Allowances require `reason` (in receipt); pin `base` pre-task or committed weakening is unguarded. showproof's own untracked artifacts are excluded from the clean count; a modified tracked file still breaks `clean: true`.

Error path: `expect_exit: 1` + `stderr_contains`; bare exit warns.

## Light route (tiny fix, one file)

Core limits apply, else full route. Skip doctor/init/lint/
interrogate; 2 checks; `showproof check claim.json --light`
(gate 50, labelled light, never full proof):

```json
{"task": "Fix add() returning a - b",
 "claim": "add returns the sum and its test passes",
 "max_age_seconds": 3600,
 "checks": [
  {"type": "file", "path": "src/calc.py",
   "contains": ["def add(a, b):", "return a + b"],
   "not_contains": ["TODO", "NotImplementedError"]},
  {"type": "command", "expect_exit": 0, "min_tests_passed": 3,
   "max_tests_skipped": 0,
   "command": "python3 -m pytest tests/test_calc.py -q"}]}
```

`max_age_seconds` is load-bearing (else under 50, honest FAIL).
Other shapes exit 2: escalate to full.
