# Architecture: where everything lives

[← README](../README.md) · [Install](install.md) · [Recipes](recipes.md) · [Claim format](claim-format.md) · [Reference](reference.md) · [A/B results](ab-results.md) · [Scaffold](scaffold.md) · [Integrations](integrations.md) · [Completions](completions.md) · [Chain](chain.md) · [FAQ](faq.md) · **Architecture** · [Light mode](light-mode.md)

A map for auditors and new contributors: which module owns what, how a
claim becomes a verdict, and where to start reading for each kind of
question. Function names are the anchors (line numbers rot); grep for
them.

## The verdict path

```
claim.json / claim.yaml
  └─ claim.py        load_claim / parse_claim: parse + schema-validate
       └─ cli.py · mcp.py · precommit.py    entry points (argv / MCP / hook)
            └─ checks.py  run_checks → run_check → _run_check
                 │          dispatch via _RUNNERS[check["type"]]
                 │          safe-mode (--no-commands) gates live in _run_check
                 ├─ checks_network.py   URL redaction, safe-mode network,
                 │                      env proxy, secret scrubbing/masking
                 ├─ checks_text.py      text normalization, needle
                 │                      search, regex child process
                 ├─ checks_command.py   visible-stream judging,
                 │                      test-summary parsing
                 ├─ document.py / visual.py / screenshot.py / chart.py /
                 │  _videofix/          per-type evidence extraction
                 └─ CheckResult(passed, type, name, evidence, failures)
                      ├─ strength.py    proof_strength (static, advisory)
                      ├─ secretscan.py  silent secret/PII warnings
                      └─ report.py      terminal / JSON / HTML bundle
                           └─ history.py + chain.py   verdict log, hash chain
                              badge.py · prcomment.py · compare.py
```

A check PASSes only when its runner returns no failures. Evidence is
what was actually observed (hashes, dimensions, exit codes, statuses),
never what the claim asserted. `run_checks` also re-verifies judged
evidence identity at the end of the run (`_reverify_identity`), so a
file swapped mid-run cannot ride an earlier PASS.

## Module map

All under `src/showproof/`. Sizes are deliberately not listed; the
point is ownership.

### Entry points

| Module | Owns |
|---|---|
| `__init__.py` | Public API surface, loaded lazily (PEP 562) so `import showproof` and `--help`/`--version` stay cheap |
| `__main__.py` | `python3 -m showproof` → `cli.main` |
| `cli.py` | All subcommands: doctor, check, fix, watch, init, verify-dir, badge, explain, lint, interrogate, log, compare, completions |
| `mcp.py` | MCP stdio server (`showproof_check`/`fix`/`lint`/`explain`/`compare` tools) |
| `precommit.py` | pre-commit hooks (`showproof-precommit`, `-lint`) |

### Core verdict

| Module | Owns |
|---|---|
| `claim.py` | Claim loading and schema validation; rejects malformed/unsafe claim shapes before anything runs |
| `checks.py` | Check runners and dispatch (`_RUNNERS`, `_run_check`), freshness, identity re-verification, command supervisor |
| `checks_network.py` | URL normalization/redaction, safe-mode public-address validation and connection pinning, environment-proxy handling, secret collection/scrubbing/masking, `_CONFUSABLES` fold table. Split out of `checks.py`; `checks.py` re-exports every name, so old imports keep working |
| `checks_text.py` | Text normalization (BOM/NFC/line-ending/invisible/bidi/lookalike folds), needle search (`_contains_failures`, `_file_contains_failures`), streaming ANSI stripping, visible-content counting, child-process regex search, plus `_as_list` and the shared `_CACHE_LOCK`. Split out of `checks.py`; `checks.py` re-exports every name, so old imports keep working |
| `checks_command.py` | Command stream judging: visible-stream reconstruction (CSI/SGR/OSC/DCS, conceal and equal-colour hiding), `_stream_contains`, test-runner summary parsing (`_summary_candidates`, `_parse_test_counts`, per-runner regexes), BOM-aware `_decode_stream`. Split out of `checks.py`; `checks.py` re-exports every name, so old imports keep working |
| `strength.py` | Proof strength 0–100 (static analysis of how hard a claim is to fake) and the shared secret-redaction primitives (`redact_secrets`, `_is_sensitive_key`) |
| `secretscan.py` | Silent secret/PII scan of the claim and its evidence files; warnings ride on the receipt, they do not flip the verdict |
| `explain.py` | Explain/lint a claim **without running any check** |
| `interrogate.py` | Adversarial self-test: attack a claim, report false-PASS risks |

### Evidence extraction (per check type)

| Module | Owns |
|---|---|
| `document.py` | Document text/page extraction for the `document` check |
| `visual.py` | Image dimensions/metrics, blank detection, image diff, contact sheets, PASS/FAIL stamps |
| `screenshot.py` | Headless-Chromium capture for the `screenshot` check |
| `chart.py` | Chart/data-visual proof for the `image` check |
| `_videofix/` | Vendored video probe/analyze/score/fix engine (`probe.py`, `analyze.py`, `score.py`, `fix.py`, `captions.py`) |
| `provenance.py` | Test-count provenance: who actually printed the summary a `command` check counted |
| `toolpath.py` | Safe PATH handling for every external tool showproof runs (`safe_env`, `safe_which`) |

### Output and history

| Module | Owns |
|---|---|
| `report.py` | Verdict rendering: terminal, JSON receipt, HTML evidence bundle; path/text redaction for shared receipts |
| `history.py` | Verdict history: one JSON line per check run |
| `chain.py` | Tamper-evident hash chain over the verdict history (see [chain.md](chain.md)) |
| `badge.py` | SVG verdict badge for READMEs |
| `prcomment.py` | PR sticky-comment receipt (one comment per PR, updated in place) |
| `compare.py` | `showproof compare OLD NEW`: diff two receipts, run nothing |
| `fingerprint.py` | Silent environment/tool fingerprint recorded in the JSON receipt |
| `drift.py` | Silent claim-drift / freshness guard for `showproof check` |
| `saver.py` | Token saver: caches repetition, never proof |

### Claim authoring and support

| Module | Owns |
|---|---|
| `scaffold.py` | `init --from artifact`: draft a claim measured from a real artifact |
| `draftclaim.py` | Draft a claim from the git diff, deterministically |
| `templates.py` | Starter claim templates: strong checks that can actually fail |
| `fix.py` | `showproof fix`: repair measurable video failures, then re-prove |
| `watch.py` | Watch mode: re-verify a claim whenever its evidence changes |
| `doctor.py` | `showproof doctor`: are the optional tools (ffmpeg, Chromium, git, …) present and capable |
| `completions.py` | Shell completion generation for bash, zsh, and fish |

## Check types

`CHECK_TYPES` in `checks.py` is the registry; `_RUNNERS` (end of
`checks.py`) maps each type to its runner. Field-level detail is in
[claim-format.md](claim-format.md).

| Type | Runner | Main helpers / external tools |
|---|---|---|
| `file` | `_check_file` | text normalization/needle search in `checks_text.py` |
| `command` | `_check_command` | command supervisor in `checks.py`, stream/summary parsing in `checks_command.py`, `toolpath.py`, `provenance.py` |
| `git` | `_check_git` | git binary via `toolpath.py` |
| `image` | `_check_image` | `visual.py`, `chart.py` |
| `screenshot` | `_check_screenshot` | `screenshot.py` (Chromium), `visual.py` |
| `video` | `_check_video` | `_videofix/probe.py`, ffmpeg/ffprobe |
| `video-score` | `_check_video_score` | `_videofix/analyze.py`, `_videofix/score.py` |
| `diff` | `_check_diff` | `visual.py` image diff |
| `audio` | `_check_audio` | ffmpeg/ffprobe, `_videofix/probe.py` |
| `url` | `_check_url` | `checks_network.py` (redaction, safe-mode pinning, proxy) |
| `json` | `_check_json` | — |
| `text` | `_check_text` | citations/completeness helpers in `checks.py`, needle search in `checks_text.py` |
| `document` | `_check_document` | `document.py` |
| `data` | `_check_data` | csv/sqlite via stdlib, credential masking in `checks_network.py` |
| `archive` | `_check_archive` | zip/tar via stdlib |

## Audit entry points

- **"Why did this PASS/FAIL?"** — `checks._run_check` (dispatch,
  safe-mode gates, name sanitization), then the type's runner above.
  Failures are plain-language strings; evidence is the observed facts.
- **"Can a claim make showproof run something?"** — `command` checks
  and claim-supplied executables are gated in `_run_check` under
  `--no-commands`; external tools resolve through `toolpath.py`
  (`safe_which`/`safe_env`), never a claim-controlled PATH.
- **"Can a URL check reach my LAN/metadata endpoint?"** — safe mode:
  `checks_network.safe_mode_url_block_reason` and
  `_resolve_public_addresses` (every DNS answer must be public, the
  connection is pinned to a validated address, each redirect hop is
  re-validated). Screenshot URL capture is blocked outright in safe
  mode, in `_run_check`. Without `--no-commands`, localhost is a
  legitimate target for claims you trust.
- **"Can a secret leak into a shared receipt?"** — redaction is
  layered: `checks_network.py` (`_redact_url`, `_scrub_secret_values`,
  `_mask_credential_values`, `_env_secret_values`) at evidence
  collection, `strength.redact_secrets` as the shared primitive,
  `report.py` redaction at rendering, and `secretscan.py` warnings on
  top. Receipts are meant to be shared; treat any unredacted
  credential in one as a bug.
- **"Is the claim itself well-formed / strong?"** — `claim.py`
  validation runs before any check; `explain.py` lints without
  running; `strength.proof_strength` scores fakeability statically.
  Strength is advisory by default; it only gates the exit code when
  the caller opts in with `--min-strength`.
- **"Was history tampered with?"** — `history.py` appends one JSON
  line per run; `chain.py` hash-chains entries (`log --verify-chain`,
  honest limits in [chain.md](chain.md)).
- **"What does the MCP server expose?"** — `mcp.py` tools mirror the
  CLI verdict path; they call the same `run_checks`, not a parallel
  implementation.

## Import conventions

- Stdlib only at runtime (PyYAML is an optional extra for YAML claims).
- `checks.py` imports only `claim.py`, `toolpath.py`,
  `checks_network.py`, `checks_text.py`, and `checks_command.py`
  at top level. Heavier or cycle-prone helpers
  (`strength`, `visual`, `document`, `_videofix`, …) are imported
  lazily inside the functions that use them. Keep it that way: a new
  top-level import in `checks.py` is paid by every CLI invocation.
- `checks_network.py` imports only the standard library at top level;
  its `.strength` imports are function-local, exactly as they were
  inside `checks.py` before the split. New code should import its
  helpers from `checks_network` directly; the re-exports in
  `checks.py` exist for compatibility. Monkeypatch where a name is
  looked up: `checks._resolve_public_addresses` /
  `checks._is_credential_name` (callers still in `checks.py`), but
  `checks_network._ip_is_public` (its callers moved with it).
- `checks_text.py` imports only the standard library plus
  `checks_network.py` (`_CONFUSABLES`) and `toolpath.py`
  (`safe_env`) at top level. Same re-export rule as
  `checks_network.py`: new code imports from `checks_text`
  directly, and monkeypatching follows the caller —
  `checks._file_contains_failures` (caller still in `checks.py`),
  but `checks_text._search_norm` (its `_contains_failures` caller
  moved with it). `_forbidden_haystack` has callers in both
  `checks.py` (archive scan) and `checks_command.py`
  (`_stream_contains`): patch the module whose caller is under
  test.
  `_REGEX_TIMEOUT` is read in both modules (`_regex_search` in
  `checks_text.py`, `_extract_consistent` in `checks.py`), so a
  patch that must shrink every regex child patches both.
- `checks_command.py` imports only the standard library plus
  `checks_text.py` (`_bom_encoding`, `_forbidden_haystack`,
  `_forbidden_norms`, `_lf`, `_search_norms`) at top level. Same
  re-export rule as `checks_network.py`: new code imports from
  `checks_command` directly, and monkeypatching follows the
  caller — `checks._stream_contains` / `checks._parse_test_counts`
  (the `_check_command` caller still in `checks.py`), but
  `checks_command._forbidden_haystack` (its `_stream_contains`
  caller moved with it).
- `__init__.py` lazy-loads the public API (PEP 562); adding a public
  name means adding it to `_LAZY` and `__all__` there.

## Tests

`tests/` is the suite (pytest). Test files are named by the loop that
added them plus a topic suffix (`test_loop79_safemode.py`,
`test_fix5_proxy_url.py`, …), so grep by topic or by the function name
you are auditing. Packaging tests pin what ships in the sdist/wheel;
docs tests pin user-facing wording in README/`docs/`.
