# Architecture: where everything lives

[← README](../README.md) · [Install](install.md) · [Recipes](recipes.md) · [Claim format](claim-format.md) · [Reference](reference.md) · [A/B results](ab-results.md) · [Benefit results 2026-12-22](benefit-results-2026-12-22.md) · [Benefit held-out results 2026-12-25](benefit-heldout-results-2026-12-25.md) · [Benefit results template](benefit-results-template.md) · [Scaffold](scaffold.md) · [Integrations](integrations.md) · [Completions](completions.md) · [Chain](chain.md) · [FAQ](faq.md) · **Architecture** · [Light mode](light-mode.md)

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
                 ├─ checks_core.py      run context, _resolve, sha256
                 │                      cache, evidence copy/masking
                 ├─ checks_git.py       git runner + test guard
                 ├─ checks_audio.py     audio runner + taste gates
                 ├─ checks_data.py      data runner (csv/json/sqlite)
                 ├─ checks_archive.py   archive runner (zip/tar)
                 ├─ checks_image.py     image + diff runners
                 ├─ checks_video.py     video + video-score runners
                 ├─ checks_url.py       url runner + HTTP transport
                 ├─ checks_screenshot.py screenshot runner
                 ├─ checks_document.py  text + document runners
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
| `cli.py` | All subcommands: doctor, check, prove (one-command lint -> interrogate -> check route, tool-written receipt), fix, watch, init, verify-dir, badge, explain, lint, interrogate, log, compare, pr-comment, completions, draft-claim, lock-inputs |
| `inputlock.py` | Locked provided inputs: `lock-inputs` hashes seed/input files before the work into a manifest outside the project (read-only, no silent re-lock); `run_checks` verifies it before and after checks, `SHOWPROOF_INPUT_LOCK` enforces it even when the claim drops `input_lock`, and `--read-only` is the runner form (inputs/tests + containing dirs chmodded read-only, directory entries pinned, `--unlock` restores modes) used by `evals/runner_lock.py` |
| `mcp.py` | MCP stdio server (`showproof_check`/`fix`/`lint`/`explain`/`compare` tools) |
| `precommit.py` | pre-commit hooks (`showproof-precommit`, `-lint`) |

### Core verdict

| Module | Owns |
|---|---|
| `claim.py` | Claim loading and schema validation; rejects malformed/unsafe claim shapes before anything runs |
| `checks.py` | Dispatch (`_RUNNERS`, `_run_check`), freshness, identity re-verification, command supervisor, and the runners that stay here (file, command, json). Re-exports every name from the `checks_*.py` split modules below, so old imports keep working and name the same objects |
| `checks_network.py` | URL normalization/redaction, safe-mode public-address validation and connection pinning, environment-proxy handling, secret collection/scrubbing/masking, `_CONFUSABLES` fold table. Split out of `checks.py`; `checks.py` re-exports every name, so old imports keep working |
| `checks_text.py` | Text normalization (BOM/NFC/line-ending/invisible/bidi/lookalike folds), needle search (`_contains_failures`, `_file_contains_failures`), streaming ANSI stripping, visible-content counting, child-process regex search, plus `_as_list` and the shared `_CACHE_LOCK`. Split out of `checks.py`; `checks.py` re-exports every name, so old imports keep working |
| `checks_command.py` | Command stream judging: visible-stream reconstruction (CSI/SGR/OSC/DCS, conceal and equal-colour hiding), `_stream_contains`, test-runner summary parsing (`_summary_candidates`, `_parse_test_counts`, per-runner regexes), BOM-aware `_decode_stream`. Split out of `checks.py`; `checks.py` re-exports every name, so old imports keep working |
| `checks_core.py` | Shared runner helpers: per-thread run context and generated-evidence path claiming (the one shared `_RUN_LOCAL`/`_ACTIVE_*` state), `_resolve`, file identity keys + sha256 cache, `_copy_evidence`, `_ffprobe`/`_codec_allowed`, strict JSON loading/equality/lookup, PII/secret-shaped masking, `_evidence_column_name`. Split out of `checks.py`; re-exported there |
| `checks_git.py` | The `git` runner (`_check_git`): .git directory/config/worktree/submodule inspection and the test guard. Split out of `checks.py`; re-exported there |
| `checks_audio.py` | The `audio` runner (`_check_audio`) and taste gates (`_audio_taste_failures`: loudness windows, band energy, motion arc, ending spike). Split out of `checks.py`; re-exported there |
| `checks_data.py` | The `data` runner (`_check_data`, `_check_data_sqlite`): csv/tsv/json/sqlite parsing, column typing, visible-content judging. The `document` runner lives in `checks_document.py` (citations verify through `checks_url._check_url`). Split out of `checks.py`; re-exported there |
| `checks_archive.py` | The `archive` runner (`_check_archive`): zip/tar member and structure judging, trailing-data/nested-archive detection, member caps. Split out of `checks.py`; re-exported there |
| `checks_image.py` | The `image` and `diff` runners (`_check_image`, `_check_diff`): dimensions/structure/SVG active-content judging, format/extension agreement, `_display_dimensions` (rotation/SAR, shared with the video runner), aesthetic bounds. Split out of `checks.py`; re-exported there |
| `checks_video.py` | The `video` and `video-score` runners (`_check_video`, `_check_video_score`): ffprobe stream judging, sampled-frame structure/motion, frame-extract cache, slopgone score + cap probes + score cache. Split out of `checks.py`; re-exported there |
| `checks_url.py` | The `url` runner (`_check_url`) and its HTTP transport: redirect/cookie/proxy-aware opener, response framing/header judging, charset/body decoding, header/JSON assertions, `_friendly_request_error`. Split out of `checks.py`; re-exported there |
| `checks_screenshot.py` | The `screenshot` runner (`_check_screenshot`): capture judging, UI-probe plan, baseline comparison, and the pre-capture HTTP status probe (`_probe_http_status`). Split out of `checks.py`; re-exported there |
| `checks_document.py` | The `text` and `document` runners (`_check_text`, `_check_document`): text-file format judging, citations (verified through `checks_url._check_url`), completeness, consistent-values, table-data consistency. Split out of `checks.py`; re-exported there |
| `requirements.py` | Requirements coverage: pinned-manifest/inline requirements, requirement_map validation, PARTIAL verdict + strength cap derivation (one definition for claim/checks/strength/report) |
| `light.py` | Light-mode shape refusal (>=3 declared cases) and verified red/green against the changed file's pre-fix git version; shared by CLI `check --light` and MCP `mode="light"` |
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
| `git` | `_check_git` (`checks_git.py`) | git binary via `toolpath.py` |
| `image` | `_check_image` (`checks_image.py`) | `visual.py`, `chart.py` |
| `screenshot` | `_check_screenshot` (`checks_screenshot.py`) | `screenshot.py` (Chromium), `visual.py` |
| `video` | `_check_video` (`checks_video.py`) | `_videofix/probe.py`, ffmpeg/ffprobe |
| `video-score` | `_check_video_score` (`checks_video.py`) | `_videofix/analyze.py`, `_videofix/score.py` |
| `diff` | `_check_diff` (`checks_image.py`) | `visual.py` image diff |
| `audio` | `_check_audio` (`checks_audio.py`) | ffmpeg/ffprobe, `_videofix/probe.py` |
| `url` | `_check_url` (`checks_url.py`) | `checks_network.py` (redaction, safe-mode pinning, proxy) |
| `json` | `_check_json` | strict loaders in `checks_core.py` |
| `text` | `_check_text` (`checks_document.py`) | citations/completeness helpers in `checks_document.py`, needle search in `checks_text.py` |
| `document` | `_check_document` (`checks_document.py`) | `document.py` |
| `data` | `_check_data` (`checks_data.py`) | csv/sqlite via stdlib, credential masking in `checks_network.py`/`checks_core.py` |
| `archive` | `_check_archive` (`checks_archive.py`) | zip/tar via stdlib |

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

## Trust boundaries: what can execute, fetch, or write

A claim file is code, not passive data — including any claim it
`include`s, whose checks merge in at the same trust level
(`claim.py`). The user-facing version is [SECURITY.md](../SECURITY.md);
this is the code-level summary.

| Mode | Executes | Network | Reads / writes |
|---|---|---|---|
| `explain` / `lint` / `check --dry-run` | nothing | nothing | reads the claim (and its includes) only; no evidence opened, nothing written, no verdict |
| `check` (default; trusted claims only) | `command` checks (a string runs through the shell, a list runs as argv with no shell — `_check_command`), a screenshot check's `chromium_path`, screenshot `url` capture in Chromium | `url` checks fetch what they name, localhost included | reads the files checks name; writes the bundle/history/receipt paths the caller chose. `fix` writes new `.fixed` files, never overwriting originals |
| `check --no-commands` (safe mode) | no claim-supplied code: `command`, `chromium_path`, and screenshot `url` capture FAIL as blocked — never skipped, so they can never PASS | `url` checks (and text/document citation fetches) fetch public addresses only: every DNS answer must be public, the connection is pinned to a validated address, every redirect hop is re-validated | still reads and parses the files checks name, anywhere the user can read, and a public `url` target still receives the claim's request. **Not a sandbox** |
| `compare`, `log --verify-chain` | nothing | nothing | read receipts/history only; a receipt is data to diff, never a verdict to trust |

Where to audit each boundary:

- **Safe-mode gate:** `checks._run_check` is the single choke point.
  Its blocked branches run before `_RUNNERS` dispatch; a new check
  type that can execute or fetch must get its gate there, not inside
  its runner. CLI, MCP (`no_commands: true`), pre-commit, `fix`,
  `verify-dir`, `badge`, and `watch` all reach the same
  `run_checks`, so the semantics cannot drift per entry point.
- **Command execution:** `_check_command` (spec, timeout, env-secret
  scrubbing of the recorded copy) and `_spawn_command` (the actual
  `Popen`, stdin closed, process-group handling).
- **Network:** `checks_network.safe_mode_url_block_reason` for the
  static block, `_resolve_public_addresses` plus the pinned fetch in
  `_check_url` for DNS/redirect re-validation. Screenshot capture is
  blocked outright in safe mode because Chromium's subresource,
  redirect, and `file://` fetches cannot be pinned the same way.
- **External tools:** internal tools (git, ffmpeg, Chromium, …)
  resolve through `toolpath.safe_which` and run by resolved path,
  with `safe_env` stripping empty `PATH` entries (an empty entry
  means "current directory" — a stray `./git` in an untrusted
  checkout must never be the tool that produces evidence).
- **Receipts leaving the machine:** redaction is layered at
  evidence collection (`checks_network.py`), rendering
  (`report.py`), and warning (`secretscan.py`) — see the audit entry
  point above. A credential surviving into a shared receipt is a
  bug, not a caveat.

## Time and token cost: what is measured

- **Check time is measured; task time is not.** Every result
  carries `duration_seconds` (timed in `_run_check`); the receipt
  total is the sum of per-check times, so with `--jobs` it can
  exceed wall-clock time. It covers only the checks themselves —
  not the agent building the work, writing the claim, fix/re-check
  loops, or human review.
- **Token cost is not measured by showproof.** It runs locally and
  makes no model call of its own, so there is no token count to
  report; the cost sits on the agent side (reading the skill,
  claim, and receipt, plus any fix loops). `--compact` shrinks the
  receipt the agent reads back, and `--token-saver` (`saver.py`)
  caches only deterministic, file-backed check types, keyed by
  version + exact check spec + input fingerprints —
  `command`/`git`/`url`/`screenshot`/`video`/`audio`/`video-score`
  always run. Both cut repetition; neither is proof that a whole
  task used fewer tokens.
- **Reading the A/B numbers:** in [ab-results.md](ab-results.md) the
  times are approximate whole-task wall time for small internal
  runs (one B round includes a browser timeout, noted there), and
  token use was not measured. Those runs therefore support no
  speedup or token-saving claim either way. A future A/B that wants
  to claim a cost difference needs, per side: the same spec, model,
  and tools; a stated wall-clock start/stop; provider-reported
  input/output/cache tokens; the number of check runs and fix
  loops (claim-writing and receipt-reading included on the
  showproof side); and more than one run, with the spread shown.

## Import conventions

- Stdlib only at runtime (PyYAML is an optional extra for YAML claims).
- `checks.py` imports only `claim.py`, `toolpath.py`, and the
  `checks_*.py` split modules (`checks_network`, `checks_text`,
  `checks_command`, `checks_core`, `checks_git`, `checks_audio`,
  `checks_data`, `checks_archive`, `checks_image`, `checks_video`,
  `checks_url`, `checks_screenshot`, `checks_document`) at top
  level. Heavier or cycle-prone helpers
  (`strength`, `visual`, `document`, `_videofix`, …) are imported
  lazily inside the functions that use them. Keep it that way: a new
  top-level import in `checks.py` is paid by every CLI invocation.
- `checks_network.py` imports only the standard library at top level;
  its `.strength` imports are function-local, exactly as they were
  inside `checks.py` before the split. New code should import its
  helpers from `checks_network` directly; the re-exports in
  `checks.py` exist for compatibility. Monkeypatch where a name is
  looked up: `checks._resolve_public_addresses` (caller still in
  `checks.py`), `checks_data._is_credential_name` (the
  `_check_data` caller moved there), but
  `checks_network._ip_is_public` (its callers moved with it).
- `checks_text.py` imports only the standard library plus
  `checks_network.py` (`_CONFUSABLES`) and `toolpath.py`
  (`safe_env`) at top level. Same re-export rule as
  `checks_network.py`: new code imports from `checks_text`
  directly, and monkeypatching follows the caller —
  `checks._file_contains_failures` (caller still in `checks.py`),
  but `checks_text._search_norm` (its `_contains_failures` caller
  moved with it). `_forbidden_haystack` has callers in
  `checks_archive.py` / `checks_data.py` (member/cell scans) and
  `checks_command.py` (`_stream_contains`): patch the module
  whose caller is under test.
  `_REGEX_TIMEOUT` is read in both modules (`_regex_search` in
  `checks_text.py`, `_extract_consistent` in
  `checks_document.py`), so a patch that must shrink every regex
  child patches both.
- `checks_command.py` imports only the standard library plus
  `checks_text.py` (`_bom_encoding`, `_forbidden_haystack`,
  `_forbidden_norms`, `_lf`, `_search_norms`) at top level. Same
  re-export rule as `checks_network.py`: new code imports from
  `checks_command` directly, and monkeypatching follows the
  caller — `checks._stream_contains` / `checks._parse_test_counts`
  (the `_check_command` caller still in `checks.py`), but
  `checks_command._forbidden_haystack` (its `_stream_contains`
  caller moved with it).
- `checks_core.py` imports only the standard library plus
  `claim.py` (`nfc_existing_path`), `toolpath.py` (`safe_which`)
  and `checks_text.py` (`_CACHE_LOCK`, `_short_repr`) at top
  level. `checks_git.py` / `checks_audio.py` / `checks_data.py` /
  `checks_archive.py` import only the standard library plus
  `checks_core.py`, `checks_network.py`, `checks_text.py` and
  `toolpath.py` (as each needs) at top level — none imports
  `checks.py`, so there is no cycle. Same re-export rule: new
  code imports from the split module directly, and monkeypatching
  follows the caller — `checks_git._git` /
  `checks_git._git_local_config`, `checks_audio._audio_windows_db`
  / `checks_audio._motion_arc` / `checks_audio._TASTE_MAX_WINDOWS`
  / `checks_audio.safe_which`, `checks_data._ASCII_VISIBLE_RE` /
  `checks_data._NUMBER_RE` / `checks_data._is_credential_name`,
  and `checks_archive._archive_fold` / the `_ARCHIVE_*` caps.
  (`checks._value_matches_type` still patches the scaffold
  caller, which imports it from `checks` at call time.) Shared
  helpers keep both seams where callers split:
  `checks_image._ffprobe` / `checks_video._ffprobe` for the
  image/video runners, `checks_audio._ffprobe` for the audio
  runner.
- `checks_image.py` / `checks_video.py` / `checks_url.py` /
  `checks_screenshot.py` / `checks_document.py` import only the
  standard library plus the earlier split modules, `claim.py`
  and `toolpath.py` (as each needs) at top level — none imports
  `checks.py`, so there is no cycle; `visual.py`, `chart.py`,
  `screenshot.py` and `_videofix/` stay function-local imports.
  Same re-export rule: new code imports from the split module
  directly, and monkeypatching follows the caller —
  `checks_url._resolve_public_addresses` (the `_check_url`
  caller), `checks_video._image_stdev` / `_frame_structure` /
  `_FRAME_CACHE_BYTES` / `_slopgone_score` /
  `_slopgone_score_uncached`, `checks_document._REGEX_TIMEOUT`.
  Patching a shared standard-library module object through
  `checks` (e.g. `checks.socket.getaddrinfo`,
  `checks.subprocess.run`) still reaches every caller.
- `__init__.py` lazy-loads the public API (PEP 562); adding a public
  name means adding it to `_LAZY` and `__all__` there.

## Tests

`tests/` is the suite (pytest). Test files are named by the loop that
added them plus a topic suffix (`test_loop79_safemode.py`,
`test_fix5_proxy_url.py`, …), so grep by topic or by the function name
you are auditing. Packaging tests pin what ships in the sdist/wheel;
docs tests pin user-facing wording in README/`docs/`.
