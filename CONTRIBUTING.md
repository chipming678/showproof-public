# Contributing to showproof

Done isn't done until there's a receipt — including for contributions.
PRs that change behavior should come with a test or a claim that proves it.

## Dev setup

```bash
git clone https://github.com/chipming678/showproof-public.git
cd showproof-public
python3 -m venv .venv && source .venv/bin/activate
python3 -m pip install -e ".[yaml]" pytest
```

FFmpeg (`ffmpeg` + `ffprobe` on PATH) is needed for video checks and the
smoke test. Everything else is Python 3.10+ standard library; PyYAML is
the only optional dependency. Keep it that way — stdlib-first is a feature.
The package ships `py.typed` (PEP 561): keep public annotations accurate.

## Tests

```bash
python3 -m pytest tests/ -q -rs
```

`-rs` matters: a bare "N skipped" is not a receipt. For a long or
restart-prone run, the sharded runner runs the suite in sequential
resumable shards and prints the exact skip reasons aggregated per
shard and across all shards:

```bash
python3 scripts/run_tests_sharded.py . --shards 8
python3 scripts/skip_reasons.py --check   # static audit, runs nothing
python3 scripts/clean_install_smoke.py    # wheel -> clean venv -> run elsewhere
python3 scripts/skip_reasons.py --from-log ~/.cache/test-shards-showproof/shard-*.log
```

`skip_reasons.py` statically lists every declared skip reason
(declaration sites, not skipped tests) and `--check` fails on a
missing, non-literal, or vague reason; `--from-log` aggregates the
`-rs` lines of tests actually skipped on that machine. Every skip
reason must name the missing capability (`"mkfifo unavailable on
this platform"`, not `"no mkfifo"`; `"POSIX signals required"`, not
`"signals"`), so reasons aggregate instead of fragmenting.

CI is lean on push/PR: Ubuntu × Python 3.10 (floor) + 3.13, each
split into 4 parallel test shards (8 jobs, 30-minute cap each),
plus the cheap smoke and packaging jobs on every push/PR — the
end-to-end smoke claim (real video + file + command checks, a
false claim that must fail, the shipped examples verified in the
fresh checkout) and the packaging job (sdist + wheel build,
leaked-junk check, installed wheel/sdist run from a clean venv),
one Ubuntu job each, capped at 15 minutes. The full matrix
(Ubuntu/macOS/Windows × Python 3.10–3.14, unsharded, 90-minute
cap) and the composite-action job run on a manual
`workflow_dispatch` ("Run workflow") instead.
`scripts/clean_install_smoke.py` is that packaging receipt
locally, before you push: it builds the wheel, installs it into
a fresh venv with `--no-index`, and runs the installed entry
points from another directory (true claim must pass, false claim
must fail) — run it before a release or after touching packaging
or the module layout, since an editable install cannot see a
module missing from the wheel. A newer run cancels the
superseded run on the same ref.

Why: on a private repo GitHub bills Linux 1×, Windows 2×, macOS
10×, each job rounded up to a whole minute. A lean push costs
8 × S + smoke + package billed minutes (S = one shard job;
hard cap 270 if every job hangs to its timeout). The old
every-push shape — 15 unsharded test jobs plus
smoke/action/package — cost 65 × T + 3 Ubuntu jobs (T = one
unsharded test job). Run the manual full matrix before a
release or when touching platform-specific code. On a public
repo standard runners are free either way; lean is then just
faster signal. (Lean CI was applied 2026-12-21; it was formerly
the prepared-but-unapplied `scripts/lean-ci.patch`, now removed;
smoke/package moved to every push/PR 2026-12-22.)

Quick sanity checks that should pass in any checkout:

```bash
showproof doctor
showproof check examples/01-code-task.claim.json
showproof verify-dir examples    # all four examples PASS (needs ffmpeg)
cd examples/demo && ./demo.sh    # fake FAILs, real PASSes
```

All four examples are self-contained — fixtures live in `examples/`
(`code-task/`, `video-task/`, `web-task/`, `shared/`) — so a
`verify-dir examples` FAIL in a fresh clone is a real bug, not a
missing sibling project. (In a checkout older than the examples'
7-day freshness limit, expect honest stale-evidence FAILs instead;
see `examples/README.md`.)

## Ground rules

- **Evidence or it didn't happen.** A check must verify against something
  real (file bytes, exit code, pixels, HTTP response) — never trust the
  claim's own wording.
- **Fail loud, fail clean.** A failed check says what was expected and
  what was found. No tracebacks for user errors; exit 1 = claim failed,
  exit 2 = usage/tool error.
- **Local only.** No telemetry, no upload, no network except URL checks
  the user explicitly wrote. See SECURITY.md: claim files can run
  commands, so never add auto-run of untrusted claims.
- **Skill stays portable.** `skills/showproof/SKILL.md` follows the
  agentskills.io format: spec-only frontmatter, plain Markdown, no
  Claude-only syntax (`$ARGUMENTS`, shell injection), so it works in
  Claude Code, Codex, Cursor, Copilot, Gemini CLI, OpenCode,
  and Muse.

## Adding a check type

1. Implement it in `src/showproof/checks.py` (or a
   `checks_<type>.py` runner module re-exported from there, like
   `checks_git.py`): return pass/fail plus the evidence a human
   would want to see.
2. Add unit tests (pass case, fail case, missing-input case).
3. Wire it everywhere a check type is named, or it will drift:
   `claim.schema.json` (editor autocomplete), the README check-types
   table, `docs/claim-format.md`, and CHANGELOG.md under
   `[Unreleased]`. Check whether `lint`/proof-strength and `explain`
   need to know about it too.
4. If it executes or fetches anything, say so in SECURITY.md.

## Docs-only changes

Welcome, and held to the same receipt rule: every command you add or
change in README/docs must be one you actually ran, with the exit
code the text claims. Sample output must come from a real run, not
from memory — stale numbers in the README are a bug. No badges or
stats that claim something not yet true (CI/PyPI badges land at
public launch, with the `OWNER` placeholders).

## Releases

Maintainers: bump the version everywhere it is written down —
`pyproject.toml` (canonical), `__version__` in
`src/showproof/__init__.py` and the standalone fallback in
`src/showproof/mcp.py`, `.claude-plugin/plugin.json`, the `rev:` example
in `.pre-commit-hooks.yaml`, the `rev:`/`uses:` examples in
`docs/integrations.md`, and the tag example in
`.github/workflows/release.yml` — move `[Unreleased]` notes into a dated
section in CHANGELOG.md, commit, tag `vX.Y.Z`, push the tag.
`tests/test_loop10_version.py` fails if any of those drift apart.
The release workflow builds, publishes to PyPI via trusted publishing, and
creates the GitHub release. The tag must match the pyproject version.
