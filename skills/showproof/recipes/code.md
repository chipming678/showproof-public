# showproof recipe: code

With core SKILL.md (hard rules apply). `python3` in examples =
sticky Python: on Windows write the probed winner (`"python -m pytest tests/ -q"`
or `"py -3 -m pytest tests/ -q"`); `python3` there is often a Microsoft Store stub.

## Claim examples

Code task — feature implemented and tests pass:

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
    {"type": "git", "path": ".", "clean": true, "branch": "main",
     "contains_commit": "REPLACE_ME_COMMIT_SHA"}
  ]
}
```

Evidence strength (`recipes/checks.md` canonical): `min_bytes: 500` above is not a default to copy — measure the finished file, floor ~80% of real size, or drop it. A lone `"contains": "def export_csv"` likewise passes a stub/comment/dead code, hence distinctive needles from different behaviours (signature, writer, error path) + `not_contains` stub markers, paired with commands — static text never proves code runs. The export command runs the real entry point on a known 42-row fixture, so `42 rows exported` is derived from the input, not read back from the program's own output; `min_tests_passed` is the measured suite size. A `stdout_contains` needle must come from that command's own output: result needles (`Total revenue: 441.00`) sit on the entry-point command, never the test-runner check (unittest/pytest print `Ran N tests`/`OK`/`N passed`, not program results). Ask what cheapest fake passes each check; if a padded stub passes, add the assertion it fails.

The `git` check proves code work is actually committed: clean
tree, right branch, HEAD contains your commit (`contains_commit`); optionally `changed_files_max` caps
changed/untracked files the tree may still carry (dirty files inside a submodule count individually). Evidence records whatever could make "clean" lie: status porcelain, HEAD sha/subject/times, branch (only a real `refs/heads/…` counts; detached/tag/remote named in `head_ref`), stashes, unfinished operations (`in_progress_operations` — reads clean, named not dirty), stale locks/grafts/replace refs, status warnings (unreadable directory makes `clean`/`changed_files_max` unproven), resolved `contains_commit` sha (tag/branch ambiguity flagged), sibling worktrees, separate-git-dir, alternates, promisor remotes, content-absent tracked files (LFS pointers, broken symlinks — named, not dirty; rename detection pinned), uncommitted `.git/info/attributes` (`info_attributes`) and repo-local `core.autocrlf`/`core.eol`/`core.excludesFile` (`local_autocrlf`/`local_eol`/`local_excludes_file`), embedded repos (`embedded_repos`/`ignored_embedded_repos`), submodule equivalents. Non-regular git-dir file (FIFO `packed-refs`/`config`/`HEAD`/`index`/refs, submodule too) fails fast as `git_dir_unreadable`, never hangs git. Uncommitted work claimed as done FAILs; outside a repo FAILs loudly. Exhaustive fields: `docs/claim-format.md`. Opt-in `test_guard: true` (or
`{base, allow_test_deletions, allow_assertion_drop_pct, allow_skips_added, allow_test_count_drop, reason}`)
FAILs when tests were weakened since the base commit (default `contains_commit`, else HEAD): deleted test files, assertion
drop, added skip/xfail markers, lost tests. Allowances require a `reason`, recorded in the receipt; pin `base` to the
pre-task commit or committed weakening is unguarded. showproof's own untracked artifacts (claim, bundle, `.showproof/history.jsonl`) are excluded from the clean-tree count, so `clean: true` works without committing the claim first. A tracked file you modified — tracked claim included — still breaks `clean: true`.

Error path: `expect_exit: 1` + distinctive `stderr_contains` = clean; bare exit warns.

## Light route (tiny fix, one file)

Core limits apply, else full route. Skip doctor/init/lint/
interrogate; exactly 2 checks; `showproof check claim.json --light`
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

`max_age_seconds` is load-bearing: without freshness a 2-check claim
scores under 50 and FAILs honestly. `min_tests_passed` = measured
count. Other shapes exit 2 before running: escalate to full route.
