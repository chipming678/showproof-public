# Claim format reference

[← README](../README.md) · [Install](install.md) · [Recipes](recipes.md) · **Claim format** · [Reference](reference.md) · [A/B results](ab-results.md) · [Benefit results 2026-12-22](benefit-results-2026-12-22.md) · [Benefit held-out results 2026-12-25](benefit-heldout-results-2026-12-25.md) · [Benefit results template](benefit-results-template.md) · [Scaffold](scaffold.md) · [Integrations](integrations.md) · [Completions](completions.md) · [Chain](chain.md) · [FAQ](faq.md) · [Architecture](architecture.md) · [Light mode](light-mode.md)

Done isn't done until there's a receipt. A claim is the receipt
request: what the agent says it did, plus checks showproof can verify
against reality.

## File formats

- `.json` — full JSON, parsed strictly like evidence JSON:
  duplicate keys, `NaN`/`Infinity` constants, numbers overflowing
  to infinity (`1e999`), underflowing to zero (`1e-999`), or losing
  precision as floats (`1.0000000000000001` reads as `1.0` — quote
  it as a string or use fewer digits), and lone surrogates
  (`"\ud800"`) are errors, in `equals` too.
- `.yaml` / `.yml` — a practical YAML subset: nested maps by
  indentation, lists with `- `, list-of-maps, inline lists `[a, b]`,
  inline maps `{k: v}`, quoted keys and scalars, plain scalars,
  numbers, `true`/`false`/`null` (plus YAML 1.1 `yes`/`no`/`on`/`off`),
  comments, and block scalars (`|`/`>` with `-`/`+` chomping and an
  optional indent digit 1-9). A single-line JSON document is valid
  YAML-subset input (inline values close on the same line).
  Tabs and other non-space whitespace (NBSP, em/ideographic
  spaces, a stray BOM) in indentation are an error — invisible
  structure a reviewer cannot see is not indentation. Anchors/aliases (`&a`/`*a`), tags
  (`!!str`), merge keys (`<<`), directives, complex keys, and multiple
  documents are outside the subset: anything outside it raises an error
  naming the line, instead of guessing — quote a value to use those
  characters literally (e.g. `not_contains: "*evil*"`). Duplicate keys
  are an error, including quoted-vs-plain spellings of the same key.
  Ambiguous numbers fail loudly too: a leading-zero integer (`0100`,
  octal to YAML), non-finite spellings (`.inf`, `nan`), floats
  underflowing to zero (`1e-999`), and floats losing precision
  (`1.0000000000000001`) are errors;
  `0x`/`0b`/`0o` integers parse as integers. Dates (`2026-12-14`) and
  ratios (`9:16`) stay literal strings, unlike PyYAML. Claim loading
  never delegates to PyYAML, installed or not, so a claim means the
  same thing on every machine.
- Other extensions are sniffed: JSON first, then the YAML subset.
  The format follows the extension for `.json`/`.yaml`/`.yml`, so
  YAML in a `.json` name (or pretty-printed JSON in a `.yaml` name)
  is a parse error that names the rename; JSON comments, trailing
  commas, and single quotes likewise name their fix, and an empty
  or comment-only claim points at `showproof init`.

A bare JSON list is accepted as shorthand for `{"checks": [...]}`.

Every claim-load error names the file that contains the problem
exactly once, as a prefix: `path/to/claim.json: duplicate key
'task' in claim JSON`, YAML parse errors as
`claim.yaml:12: ...`, schema errors as
`claim.json: checks[0]: ...`. That holds for missing, oversize,
empty, non-UTF-8/UTF-16, FIFO/dangling-symlink/symlink-loop and
unreadable
claim files too, and across surfaces: the CLI prints
`error: <that message>`, `verify-dir` prints
`[ERROR] <that message>` (adding the claim name only when the
error names a different file, e.g. an included suite), and MCP
reports the same text. An included suite's error names the suite
file, not the including claim; a missing include prefixes the
including file and names the referenced file in the body; an
include cycle spells the whole chain. Offending values are
echoed bounded (a head plus the true length), so a malformed
claim cannot flood CI logs with a 200k-character field value
quoted back in its own error, and URL userinfo / secret-shaped
query values (`?token=...`) are masked in every echo, including
generated check labels. Integer fields must be spelled as
integers: `width: 100.0` is a claim error even though JSON
Schema `integer` admits it — write `100`.

Relative paths in checks resolve against the claim file's directory,
not the current working directory. Command `cwd` resolves the same way.

## Top-level fields

| Field | Required | Meaning |
|---|---|---|
| `checks` | yes* | List of check objects (below). *May be omitted or empty only when `include` supplies the checks; the merged claim must end up with at least one check. |
| `include` | no | Claim file path, or list of paths, whose checks merge into this claim. See Composition below. |
| `max_age_seconds` | no | Default freshness limit for file-like evidence in this claim (per-check value wins). Composition composes limits strictest-wins (below). |
| `task` | no | Short title shown in the verdict. Falls back to `claim`. |
| `claim` | no | The agent's statement of what it did, in its own words. |
| `id` | no | Your identifier for this claim, carried into reports. |
| `agent` | no | Which agent made the claim, carried into reports. |
| `$schema` | no | Editor hint only (see Editor autocomplete below); ignored by the engine. Must be a string when present. |
| `fixed_from` | no | Provenance written by `showproof fix` into `<claim>.fixed.json`; ignored by the engine. Must be a string when present. |
| `input_lock` | no | Pre-work lock on provided inputs, written by `showproof lock-inputs` before the work: `{manifest_env, manifest_sha256, inputs}` (or `manifest` path instead of `manifest_env`; `manifest_env` may only name `SHOWPROOF_INPUT_LOCK` or a `SHOWPROOF_INPUT_LOCK_<SUFFIX>` variable). Check FAILs if a locked input was edited/replaced/deleted/symlink-swapped or the manifest was edited. See Locked provided inputs in [reference](reference.md#locked-provided-inputs). Root claim only — an included suite's `input_lock` is an error, never silently dropped. |
| `requirements` | no* | Requirements defined outside the checks: an inline `[{id, text}]` list, or a pinned manifest `{"file": "requirements.json", "sha256": "<pin>"}`. *Requires `requirement_map`. See Requirements coverage below. |
| `requirement_map` | no* | One entry per requirement: `{"id": ..., "checks": [check names]}` or `{"id": ..., "not_proven": "reason"}`. |

`task`, `claim`, `id`, `agent`, `$schema`, and `fixed_from` are
single-line strings (or `null`, meaning omitted): a newline,
control character (C1 controls included — U+009B/U+009D are
terminal escape introducers), or bidi/invisible format control
(U+202E, zero-width space, word joiner, tag characters, and
friends, which visually reorder or hide printed text) in claim
metadata -- or in a check `name` or `include` entry -- is an
error, because metadata is printed in verdicts and must not
forge verdict lines. The same set is an error in archive
`contains`/`not_contains` patterns and command `env` names.
ZWNJ/ZWJ stay legal. Metadata fields are at most 4,096
characters and a check `name` at most 1,024 (both are printed in
verdicts; a 15MB single-line `task` flooded CI logs). A
whitespace-only `task`/`claim`/`name` is an error too: it is
truthy, so it hid the fallback/generated label and printed a
blank verdict title. A claim
file is at most 16MB with at most 10,000 checks and at most
20,000 needles in total across every check and
contains-style field (the per-field cap alone allowed
10,000 x 1,000 needles, which made lint/strength and the
evidence search itself the denial of service; over the
total cap is a validation error, not a lint warning).
Required and forbidden needles over the same haystack must not
contradict: `contains: "longer needle"` with
`not_contains: "needle"` (or an NFC/NFD, homoglyph, or
tab/space respelling of it) is a claim error, judged with the
runner's search normalization; case still differs, so
`contains: "SECRET"` with `not_contains: "secret"` is fine.
Numeric bounds must be finite numbers a float can represent:
a bound past float range (`min_bytes: 10**400`) is a claim
error, while exact big integers remain legal in json
`equals`/`data`/`contains`.

## Requirements coverage

Checks prove what the claim author chose to check. Requirements
are the other half: what a person or a separate process said the
work must do, declared before/independently of the checks, with
every requirement accounted for. Receipt, not promise: partial
coverage can never read as a plain `PASS`.

Declare them one of two ways, plus a mapping:

```json
{
  "task": "Checkout charges the right amount",
  "claim": "Checkout charges the right amount and the payment sandbox is exercised",
  "max_age_seconds": 86400,
  "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
                 "manifest_sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                 "inputs": ["tests/test_checkout.py"]},
  "requirements": [
    {"id": "REQ-1", "text": "Checkout charges the right amount"},
    {"id": "REQ-2", "text": "Payment sandbox is exercised"}
  ],
  "requirement_map": [
    {"id": "REQ-1", "checks": ["checkout impl", "checkout tests"]},
    {"id": "REQ-2", "checks": ["sandbox charge"]}
  ],
  "checks": [
    {"type": "file", "name": "checkout impl",
     "path": "src/checkout.py", "min_bytes": 800,
     "contains": ["def charge_checkout(order):",
                  "total = sum(item.price for item in order.items)"],
     "not_contains": ["TODO"]},
    {"type": "command", "name": "checkout tests",
     "command": "python3 -m pytest tests/test_checkout.py -q",
     "expect_exit": 0, "stdout_contains": "passed",
     "stdout_not_contains": "Traceback",
     "min_tests_passed": 12, "max_tests_skipped": 0},
    {"type": "command", "name": "sandbox charge",
     "command": "python3 -m app.checkout --sandbox --amount 42",
     "expect_exit": 0,
     "stdout_contains": "sandbox charge approved: 42.00",
     "stderr_not_contains": "Traceback"}
  ]
}
```

A requirement that cannot be checked yet maps to
`{"id": "REQ-2", "not_proven": "no payment sandbox access yet"}`
instead of `checks` — the verdict is then PARTIAL, never PASS.
For the pinned form, replace the inline list with
`"requirements": {"file": "requirements.json", "sha256": "<pin>"}`.
The manifest (`requirements.json`, JSON or YAML) is a list, or
`{"requirements": [...]}`, of `{"id": "REQ-1", "text": "..."}`
(`description` is accepted for `text`; extra keys such as
priority are ignored). Ids must be unique. The `sha256` pin is
required for the file form (`sha256sum requirements.json`):
whoever defines the requirements supplies the pin, so the agent
being judged cannot edit the manifest down to what already
passes — a changed manifest is a claim error, and one rewritten
mid-run flips the verdict. An inline list
(`"requirements": [{"id": ..., "text": ...}]`) is allowed for
person-authored claims, but the receipt labels it self-declared
(not pinned) and strength caps at 89.

`requirement_map` must carry exactly one entry per requirement:
`checks` naming check(s) by their explicit `name` (unique when
requirements are declared), or `not_proven` with a reason.
Unmapped, duplicate, unknown-id, or unknown-check entries are
claim errors — `lint` and `check` both fail (exit 2) instead of
silently shrinking the bar. Requirements belong to the root
claim; an included suite declaring them is an error. Extra
checks mapped to no requirement are allowed (lint notes them).

Verdicts: every requirement proven by its mapped checks (and
every other check passing) is `PASS`. Any `not_proven`
requirement with everything else passing is `PARTIAL` — exit 1,
one FAIL result per NOT PROVEN requirement in every format
(terminal, JSON, markdown, bundle, JUnit/SARIF, badge red,
history, compact), and proof strength capped in proportion to
the mapped share of 79, always below the `--min-strength 80`
gate: a strength-93 claim that never proved the payment
requirement is not 93 proof of the work. A mapped check failing
(or missing) is `FAIL`. The receipt always carries a
`requirements` block: per-requirement `proven` / `failed` /
`not_proven` with source and pin, or — for claims without
requirements, which behave exactly as before —
`"status": "not_declared"`, and the verdict line says so: that
PASS covers only the checks in the claim, not a requirements
list nobody wrote down.

Every surface that reads a receipt back validates the block
against the verdict, counts, check list, and strength beside
it: a receipt hand-edited to `PASS` while its own block says
`not_proven > 0` (or counts/status/items that contradict each
other, or strength above the partial cap) recomputes `PARTIAL`
and flags inconsistent in `compare` and `log`/trend, is refused
by `pr-comment`, and is a high risk in `interrogate` (which
also compares the block against the claim's own requirements).
`verify-dir` merges coverage from every claim's results: the
aggregate is `pinned`/`complete` only when every claim declared
pinned requirements; claims that declared none (or errored)
make it `incomplete` (cap 89), and a manifest rewritten by any
claim's command, before or after its owner's turn, is an error
like a rewritten claim. History and receipt writers never
write through a symlink onto the manifest.

## Composition: `include`

A claim file can reuse other claim files as proof suites:

```json
{
  "task": "Ship the landing page",
  "claim": "Landing page shipped; shared suites plus hero shot pass",
  "max_age_seconds": 3600,
  "include": ["shared/base.claim.json", "shared/visual.claim.yaml"],
  "checks": [
    {"type": "image", "path": "evidence/landing.png",
     "min_width": 1280, "min_height": 800, "not_blank": true,
     "no_edge_clipping": true, "safe_margin_px": 16,
     "max_empty_band_ratio": 0.2}
  ]
}
```

Rules:

- `include` is a path string or a non-empty list of path strings.
  JSON and YAML claim files can include each other.
- Merge order is depth-first: each included file's checks (in
  `include` order) run before the including file's own checks. Every
  merged check must pass; composition never weakens the verdict.
- Include paths resolve relative to the including file (backslash
  separators from a Windows-authored claim work on POSIX too).
  Paths are literal: `$VAR`, `~`, and glob characters are never
  expanded, in `include` entries or in check paths. Each
  included check's relative paths (`path`, `cwd`, `before`, `after`,
  `chromium_path`, screenshot `baseline`, and a relative screenshot
  `file:` URL) resolve relative to the file that declared the check,
  and a suite `command` check with no `cwd` runs in the suite's
  directory. A bare `chromium_path` name or `~/...` keeps its usual
  meaning instead of becoming suite-relative.
- Included checks are labelled with their suite in verdicts and
  reports: `[base.claim] artifact exists`. The merged claim records
  every included file (`includes` in JSON output), and the receipt
  claim hash covers the merged checks, so editing a suite changes the
  hash. The hash is over the exact claim values, so respelling a
  bound (`1` as `1.0`) changes it even though the bound means the
  same thing — a conservative "claim changed", never a silent
  "unchanged" for an edited claim.
- Freshness limits compose strictest-wins: an included file's
  top-level `max_age_seconds` applies to every check it merged
  (including nested suites'), and an including claim's limit can
  tighten a merged check's inherited limit but never loosen it,
  whatever the include order. An explicit per-check value still
  wins over every claim-level limit.
- The including file's `task`/`claim`/`id`/`agent` are the claim's
  identity; included files' metadata is ignored.
- Cycles (including a file including itself) are an error naming the
  chain: `claim include cycle detected: a.json -> b.json -> a.json`.
  Including the same file twice — directly, through a diamond, or
  via a symlink/hardlink alias — merges it once. Nesting is capped
  at 32 levels, and a composition is capped at 10,000 include
entries per file, 10,000 distinct claim files, 64MB of claim
  files total, 10,000 merged checks, and 20,000 merged needles.
- A missing included file is an error naming the including file and
  the unresolved path. Nothing is silently skipped.
- `include` only works in claim files (`load_claim`, the CLI, MCP
  `claim_path`). Inline claim objects cannot include, because the
  paths would have nothing to resolve against; that is an error, not
  a silent ignore.
- `showproof watch` polls included claim files too, and
  `showproof explain` lists them.

> **Security:** including a claim imports its `command` checks, which
> run with your permissions. Read included suites before verifying,
> exactly like the claim itself. `--no-commands` and `--dry-run` cover
> merged checks the same way.

## Common check fields

Every check has:

| Field | Required | Meaning |
|---|---|---|
| `type` | yes | One of `file`, `command`, `git`, `image`, `screenshot`, `video`, `video-score`, `diff`, `audio`, `url`, `json`, `text`, `document`, `data`, `archive`. |
| `name` | no | Human label in the verdict. Default is generated from type and target. |
| `max_age_seconds` | no | Freshness limit: evidence file older than this FAILS as stale. Accepted on every file-backed type (`file`, `image`, `screenshot`, `video`, `video-score`, `diff`, `audio`, `json`, `text`, `document`, `data`, `archive`) — not on `command`, `git`, or `url`. Per-check value wins over the top-level limit, but the operator's `--max-age-seconds` / MCP `max_age_seconds` is a ceiling that tightens every file-backed check strictest-wins — a claim cannot out-vote it with a loose per-check value. Age is measured against check time (not the claim file's mtime), symlinks are judged by their target, future mtimes beyond a 300s clock-skew allowance FAIL as future-dated, and mtime itself is forgeable with `touch`: freshness proves the timestamp, not the file's birth. |

Unknown fields are an error, per type. A typo like `min_byte` fails
loudly instead of silently weakening the proof; a field in the
wrong place (a check field at the top level, `include` inside a
check) is named as misplaced. Contradictory bounds are claim
errors too: `min_width` above `max_width`, an exact `width`
outside its own min/max, `pages` outside `min_pages`/`max_pages`,
or `frame_at` past `max_duration` cannot pass on any evidence,
so they fail at load instead of after a render. `contains` and
`not_contains` accept a string or a list of strings everywhere they
appear (at most 1,000 needles per field, 20,000 per claim);
every entry must hold.
Every `timeout` field is in seconds, greater than 0 and at most
86,400 (24h) — an unbounded timeout is a hang budget, not proof.

## `file`

Proves a file exists (or does not), with size, content, and hash
evidence. Recorded: resolved path, existence, kind
(`file`/`directory`/`symlink`/`broken symlink`/`fifo`/`device`/…),
bytes, sha256. `exists: false` requires NOTHING at the path — a
directory, FIFO, or broken symlink left behind FAILs — and
cannot combine with `min_bytes`/`max_bytes`/`sha256`/`contains`/
`not_contains`/per-check `max_age_seconds` (an absent file has no
size, hash, content, or age to prove; a claim-level freshness
limit still composes and is skipped for absent evidence).
`exists: true` requires a regular file (a symlink to one counts,
recorded as a symlink with its target kind). Bytes are bytes
actually read, not the stat size: procfs/sysfs files stat as
0/4096 over real content, so bounds judge the real bytes and
`stat_bytes` is recorded when they differ. A file over 256MB
with no `sha256` claimed is not hashed for evidence
(`sha256_skipped` recorded, size judged by stat, identity
re-verified by stat); a claimed pin always hashes. An unreadable
file FAILs with its evidence intact. A file that changes
mid-check FAILs:
size, hash, and contains must describe one version. `contains` /
`not_contains` search is line-ending-insensitive (CRLF/CR/LF are
the same line ending), so a forbidden LF needle cannot slip past
in a CRLF file. SGR colour codes are stripped for both (they are
zero-width display noise); `not_contains` additionally strips
every ANSI sequence and control character and folds lookalike
spellings and whitespace variants, as described under `text`, so
a forbidden needle split by an erase sequence, a hyperlink
wrapper, or a tab/newline spelling of its space still FAILs. A
needle that is only colour codes is trivial and rejected.

| Field | Required | Default | Meaning |
|---|---|---|---|
| `path` | yes | — | File path, relative to the claim file. |
| `exists` | no | `true` | Set `false` to prove a file is gone. |
| `min_bytes` | no | — | Fail below this size. Kills empty-stub claims. |
| `max_bytes` | no | — | Fail above this size. |
| `contains` | no | — | Text the file must contain. |
| `not_contains` | no | — | Text the file must not contain. |
| `sha256` | no | — | Exact hash the file must match. |

```json
{"type": "file", "path": "dist/index.html", "min_bytes": 2000,
 "contains": ["Pricing", "Get started"], "not_contains": "TODO"}
```

## `command`

Runs a command and proves exit code and output. Recorded: command,
whether it ran through a shell, cwd, exit code (plus the signal name
when the command was killed by one), the names of any `env`
overrides (never their values — they may be secrets; a command
that prints a credential-named variable has that value scrubbed
from the recorded output, other printed values stay; the exact
shell directory variables `PWD`/`OLDPWD` are not credentials and
are never scrubbed out of receipt paths, while `pwd`, `DB_PWD`
and friends stay sensitive),
last 2000 characters of stdout and stderr, and test counts when the
output carries a runner summary. A command that looks
repeat-sensitive — wall clock (`date`, `sleep`), unseeded
randomness (`$RANDOM`, `shuf`, inline `random.*`), network
(external `curl`, `git pull`), or shuffled order (`--shuffle`,
`--order random`) — also records `repeat_risk` signals and a
warn-only note in the receipt: one run is not proof it passes
every run. Detection is a static scan of the command as
written; showproof never reruns the command to check, and the
note never changes the verdict. Fixed seeds, localhost URLs,
and literals inside `echo`/`grep` stay silent.

Stdin is `/dev/null`: a command reading stdin gets EOF immediately,
never the verifier's terminal or pipe. Leftover background
processes are terminated (SIGTERM, then SIGKILL after a short
grace) on timeout, on interrupt (Ctrl-C), and after a normal exit —
including daemons that `setsid` and double-fork away from the
process group, found by descendant snapshot, by the injected
`SHOWPROOF_CMD_TOKEN` in their environment, or by the
stdout/stderr pipe they still hold open, so a background job
cannot rewrite evidence after the verdict. Termination keeps
rediscovering tree members while it waits, so a SIGTERM handler
that spawns a daemon and exits does not orphan it past the
verdict either. On Linux the command runs under a small
subreaper supervisor anchor, so even a daemon that scrubs its
environment, closes both pipes, and detaches before any
snapshot — or is spawned by a SIGTERM handler as its parent
exits — reparents to the anchor and is named and terminated
before the verdict; the anchor also terminates the tree if
the verifier itself dies. Off Linux (or in a frozen binary)
that fully-scrubbed shape remains the documented residual,
with the identity re-verify still catching it rewriting
judged evidence during the run. Output is decoded as UTF-8,
or as UTF-16/32 when it carries that BOM (PowerShell/Windows
runners); other encodings (latin-1, cp1252) are not guessed
at and decode with replacement characters. A command that needs a server must start it, use
it, and stop it inside the one check. The inherited
`SHOWPROOF_CHAIN_KEY` is withheld from the command (it is the
verifier's history-signing secret; the receipt notes
`chain_key_withheld`), and so are the inherited CI runner
file-command variables (`GITHUB_OUTPUT`, `GITHUB_ENV`,
`GITHUB_PATH`, `GITHUB_STATE`, `GITHUB_STEP_SUMMARY`; the receipt
notes `runner_env_withheld`): a command must not forge step
outputs, set environment/PATH for later CI steps, or append to
the job summary. A claim that explicitly sets one of these in
`env` gets its own value, visible in the claim. Rewriting the claim file itself during a
run flips every passing check to FAIL — the PASS would describe a
claim the file no longer contains.

> **Security:** string commands run through your shell with your
> permissions. A claim file is code. Only verify claims you wrote or
> have read. See the README security warning.

| Field | Required | Default | Meaning |
|---|---|---|---|
| `command` | yes | — | String (shell) or list of strings (exec, no shell; empty arguments allowed). Prefer the list form when no shell features are needed. |
| `cwd` | no | claim directory | Working directory, relative to the claim file. On POSIX `$PWD` is set to match it (Windows has no `PWD` convention; `%CD%` in cmd reflects the directory). |
| `timeout` | no | `120` | Seconds before the check fails as timed out and its process tree is terminated. |
| `expect_exit` | no | `0` | Exact exit code required, from -64 to 255 (an impossible value such as 256 is a claim error, before anything runs). A command killed by a signal has a negative exit code (`-9` for SIGKILL, not the shell's 137); the receipt names the signal. |
| `stdout_contains` | no | — | Text stdout must contain (searched in the first 16MB per stream plus the last 8KB tail; output beyond that is drained and counted, and the receipt shows the stream's actual tail. Matching normalizes CRLF, unicode composition, and colour codes). |
| `stderr_contains` | no | — | Text stderr must contain. |
| `stdout_not_contains` | no | — | Text stdout must not contain (same searched regions as `stdout_contains`, plus the full `not_contains` fold: homoglyph/fullwidth spellings, ANSI/control-split spellings, and tab/newline spellings of a needle's space still FAIL; positive `stdout_contains` stays exact-spelling apart from colour codes). If stdout exceeds the searched capture, the gate FAILs as unverifiable — absence from a prefix is not absence. |
| `stderr_not_contains` | no | — | Text stderr must not contain; same truncation rule. |
| `min_tests_passed` | no | — | At least this many tests passed, counted from the runner's summary (see below). |
| `max_tests_skipped` | no | — | At most this many tests skipped, counted from the runner's summary. |
| `expect_runner` | no | — | Runner provenance declaration beside test-count bounds: a runner name (`"unittest"`, `"pytest"`, `"make"`, …) the wrapper/tool invokes live, or `"custom"` for declared trust in an unidentifiable runner. Only meaningful with `min_tests_passed`/`max_tests_skipped`. |
| `env` | no | — | Extra environment variables, merged over the current environment. A `null` value unsets the variable (an empty string does not). Two exceptions: `PATH` set to `null`/`""`/only empty entries becomes the platform default search path, never the cwd (an empty PATH entry means cwd to execvp/sh; the receipt notes `path_sanitized`), and a claim-set `SHOWPROOF_CMD_TOKEN` is overridden by the injected escape-tracking token (the receipt notes `cmd_token_overridden`). |

```json
{"type": "command", "command": ["python3", "-m", "unittest", "discover", "-s", "tests"],
 "expect_exit": 0, "stderr_contains": "Ran 42 tests",
 "stderr_not_contains": ["FAILED", "Traceback"],
 "min_tests_passed": 42, "max_tests_skipped": 0}
```

String commands run through `/bin/sh` on POSIX with **no
pipefail**: a pipeline's exit code is its last command's, so
`pytest | cat` and `false | true` exit 0 even when the left side
fails (lint flags the masked shapes). Prefer the list form; when
a pipeline is really needed, make the failure visible, e.g.
`["bash", "-o", "pipefail", "-c", "pytest -q | tee log"]`. A shell
also reports an inner command's signal death as 128+signum when it
does not exec it (`wait` on a killed job exits 137, not -9); the
failure message names that mapping when it applies.

On Windows a string command runs through `cmd.exe` — not
PowerShell, not `/bin/sh`. POSIX shell shapes break there:
single quotes do not quote (`'a b'` is two arguments with quotes
attached), `$VAR` and `export`/`FOO=bar cmd` do not work (cmd:
`%VAR%`, `set FOO=bar`), `|| true`, `./run.sh`, and `| head` have
no cmd equivalent, and `python3` is often a Microsoft Store stub
rather than Python (probe `python --version`, else
`py -3 --version`, and write the winner — in list form too:
`["python", "-m", "pytest", "-q"]`). Conversely a list-form
`.bat`/`.cmd` shim (`npm`, `yarn`, `gradlew.bat`) cannot exec
directly on Windows; use the string form for those, or name the
real `.exe`. Claim paths keep forward slashes on every OS
(`.venv/Scripts/python.exe` in a command); a lone `\` inside a
JSON string is an invalid escape.

### Test-count bounds: "tests pass" must mean tests ran

Exit code 0 alone does not prove a suite ran: pytest exits 0 when
every test is skipped, a wrong path can collect zero tests, and a
filtered run can quietly drop the tests that matter. Set
`min_tests_passed` (and usually `max_tests_skipped`) and showproof
counts the results from the summary the runner itself printed:

```json
{"type": "command", "command": ["python3", "-m", "pytest", "-q"],
 "expect_exit": 0, "min_tests_passed": 120, "max_tests_skipped": 2}
```

Supported summaries: pytest, unittest, jest, vitest, cargo (summed
across test binaries), mocha, dotnet, phpunit, rspec, node --test
(TAP and spec reporters), deno, maven surefire/failsafe,
cargo-nextest, playwright, exunit, minitest, crystal,
flutter/dart, testthat, scalatest, vstest, bun, junit-platform,
pest, `go test -v` (top-level `=== RUN`/`--- PASS|FAIL|SKIP`
pairs summed across packages, verdict and package line must
agree; subtests are not counted separately), gotestsum (the
`DONE` line; build errors count as failures), gtest (DISABLED
tests count as skipped), catch2, doctest, cucumber/behat
(scenarios are the counted unit), busted, testng, jasmine,
robot framework, meson, autotools, ginkgo, twisted trial,
behave (scenarios counted; undefined steps with no failed
scenario is a dry run, not a summary), forge (aggregate line
only), ctest (the did-not-run list moves skipped/disabled
tests out of the passed percent; the `-N` listing prints no
summary), bazel (`Executed X out of Y tests: P tests pass and F fails locally.` — pass + fail must account for the stated total; a target is the counted unit), and TAP (prove -v, bats, pgTAP: a `1..N` plan accounting for
every top-level `ok`/`not ok` line; `# SKIP` and `not ok # TODO`
count as skipped, a `Bail out!` voids the block) — each anchored
and totals-accounted (parts must
add up to the runner's own total; verdict words must agree with
the failed count; a scalatest run with an aborted suite, whose
tests are hidden, is not a verifiable summary). (Some runners
cannot verify bounds:
plain `go test`'s `ok pkg 0.123s` carries no count (use `-v`),
xctest's failure
count is assertion failures rather than failed tests, and gradle
prints a count only when tests fail — use a runner that prints an
accountable summary.) Errors
count as failed;
xfailed/todo count as skipped; xpassed counts as passed. Node
cancelled tests count as failed; playwright flaky tests (passed
on retry) count as passed (its summary block must be contiguous
— a `999 flaky` line printed during the run, with log lines
between it and the real summary, is not glued on). Tests a
runner reports as filtered out of the invocation count as
skipped — nextest's `skipped`, pytest `deselected`, and cargo /
deno `filtered out` — so a filtered shard cannot claim the full
suite under `max_tests_skipped`. A summary a reviewer could
not see earns nothing: concealed (SGR 8), foreground equal to
background, inside an OSC/DCS payload, overwritten by CR, or
erased afterwards (erase-line/display, cursor-up overwrite,
alternate-screen exit) is not the visible final summary.
testthat's PASS counts
expectations, the unit it reports. The counts
are recorded in evidence as `tests: {runner, passed, failed,
skipped, total}` whenever a summary is present, even without
bounds — except from truncated or never-EOF output, where the
searched prefix's summary may not be the last one: evidence then
records `tests: null` with `tests_partial_output` instead of
counts the run may not have earned.
With bounds set: no recognisable summary FAILs (never a guess), too
few passed or too many skipped FAILs, and a summary reporting
failures FAILs even if the command exited 0. One suite per check —
the last summary in the output wins (by position, whatever the
format: a jest-shaped line printed by a test cannot outrank the
real pytest summary after it), so split checks for several
suites. Summaries on stdout and stderr that disagree FAIL as
ambiguous (their interleaving is unrecoverable; merge with `2>&1`
or split checks), output truncated past the searched 16MB prefix
cannot verify bounds, and a jest/vitest summary whose parts do
not add up to its stated total is not a summary. A summary that
prints a category twice (`5 passed, 5 passed in 0.1s`) is not a
summary either, and counts hidden behind terminal erase/cursor
sequences or overwritten by a carriage return (`999 passed…\rDone.`)
are not visible output and never count — only the final visible
summary does. The same visible-output rule applies to positive
`stdout_contains`/`stderr_contains`: a needle inside an OSC
title, a hyperlink target, a DCS/APC payload, or under SGR
conceal (`ESC[8m`) earns nothing, while progress output that was
visible when printed still proves the stream contained it.
Forbidden needles still catch those invisible spellings. Counts
are plain ASCII digits as runners print them: grouped (`1,234`),
decimal, lookalike-digit, and absurdly long digit runs are not
summaries. Cargo results
must add up to their binary's `running N tests` header, so a
result line printed by a test is not summed with the real
binaries. Pytest `rerun` attempts and `subtests passed` do not
add tests (failed subtests count as failures); unittest expected
failures count as skipped, not failed.
`min_tests_passed: 0` is rejected as trivial.

#### Provenance: who printed the summary?

Counts are only proof when the summary's producer is identifiable.
Evidence records `tests_provenance`:

- `verified` — a direct runner invocation (`pytest`,
  `python3 -m unittest`, `cargo test`, `./gradlew test`), or
  `make`/`npm`/`yarn`/`pnpm` whose recipe/script resolves one
  level to a direct runner invocation (`make test` ->
  `python3 -m unittest`, `npm test` -> `jest`).
- `verified-via-wrapper` — a wrapper script or unknown program
  declared with `expect_runner` naming the runner it invokes
  live: not dead code, not `--version`/`--collect-only`, and its
  exit code propagates (`set -e`, `&&` chain, or last command).
  `./run_tests.sh` with `"expect_runner": "unittest"`, and
  `./ci.sh` -> `make test` with `"expect_runner": "make"`, are
  the canonical shapes.
- `declared-custom` — `"expect_runner": "custom"`: explicit
  declared trust in a runner showproof cannot identify. Bounds
  are still checked, but strength caps the command credit at 8
  and bounds earn no bonus.
- No declaration and no identifiable runner FAILs the bounds
  with the exact fix (the declaration to add, or run the runner
  directly). A summary-shaped literal printed by the command, a
  wrapper script's printer lines, a Makefile recipe or a
  package.json script is self-printed and FAILs in every tier,
  and a workspace-local runner program (`./pytest`,
  `PATH=. pytest`) is not a verified identity — the file could
  be a renamed echo — except the conventional `gradlew`/`mvnw`
  wrappers. The parsed summary's runner must also match the
  identified runner, so a fake summary printed after a real
  1-test run cannot borrow its provenance.

## `git`

Proves the work is committed: repository state at check time.
Recorded: repo root, HEAD commit sha and subject (truncation past
200 chars named as `head_subject_truncated`), author/committer
times (forgeable receipt context — there is no git freshness
claim field; `contains_commit` is the anchor), branch (null on
detached HEAD or when HEAD points at a non-branch ref such as
`refs/tags/…`/`refs/remotes/…`, with the full ref in `head_ref`;
only `refs/heads/…` satisfies a `branch` claim, and HEAD pointing
at a non-commit object fails), `status --porcelain` lines,
changed-file count, clean flag, commit count, tags at HEAD,
shallow flag, upstream with ahead/behind counts (committed is not
pushed — read `ahead_of_upstream`), linked-worktree/superproject
markers, `separate_git_dir` (the git dir is not `<repo>/.git` —
a `.git`-file redirect, `--separate-git-dir`, or a submodule
gitdir, or a `.git` symlink to another directory; clean/branch
are judged against that git dir's index
and refs), `git_dir_symlinks` (symlinked git-dir internals —
`objects`, `index`, `refs`, `HEAD`, `config`, `packed-refs` —
borrowing state from elsewhere; named, never counted dirty),
`worktree_count` (sibling worktrees exist; their dirt is
out of scope; locked/prunable siblings counted in
`worktree_locked_count`/`worktree_prunable_count`, siblings
carrying unfinished-operation state in
`worktree_in_progress_count`),
`object_alternates` (objects borrowed from another
repo, e.g. a shared clone; per-submodule
`submodule_object_alternates`, plus `submodule_shallow`,
`submodule_grafts`, `submodule_replace_refs`,
`submodule_lock_files`), `grafts_file`/`replace_refs` and
`git_lock_files` (neutralized/stale state, named, never counted
dirty; ref locks such as `refs/heads/main.lock` included),
`partial_clone`/`promisor_remotes`
(transport is disabled during the check, so missing promisor
objects fail closed instead of lazy-fetching over the network;
only a promisor remote git could actually fetch from — named
by `extensions.partialclone` or flagged `promisor`, with a
url — counts, so a dangling promisor mention does not exempt
missing objects),
submodules with their initialized state, stash counts (top-level
`stash_entries`, per-submodule `submodule_stash_entries`,
including a deinitialized submodule's retained gitdir —
shelved work is named, never counted dirty), unfinished operations
(`in_progress_operations` / `submodule_in_progress_operations`:
merge, cherry-pick, revert, rebase, bisect, sequencer,
squash-merge, merge-message — a
`--no-commit -s ours` merge, an identical-result squash or
`cherry-pick -n`, or a stopped rebase reads clean but
is not done; named, never counted dirty), status warnings
(`status_warnings`, capped — an unreadable directory git could
not open makes a passing `clean`/`changed_files_max` fail as
unproven, since tracked edits or untracked work inside it are
invisible to status; the same applies inside submodules and to
an unreadable subdir of an uninitialized submodule directory),
and ignored paths
(`ignored_files`, directories listed once, capped, submodule
paths prefixed) — ignored is not dirty and never breaks `clean`,
but work hidden via the uncommitted `.git/info/exclude` is named
in the receipt instead of invisible. Uncommitted attribute rules
in `.git/info/attributes` are named as `info_attributes`
(per-submodule `submodule_info_attributes`): they are invisible
in the tree yet decide clean — a `text`/`ident`/
`working-tree-encoding` rule there can make a byte-different
worktree renormalize to the index blob and read clean (comment
padding cannot push the rule past the scan window). Repo-local
`core.autocrlf`/`core.eol`/`core.excludesFile` decide clean the
same invisible way and are named as `local_autocrlf`/
`local_eol`/`local_excludes_file`, never counted dirty — a
Windows checkout legitimately carries autocrlf; the operator's
global values stay unnamed. An
untracked embedded repo collapses to one status entry and
counts once in `changed_files`, but is named in
`embedded_repos` (an ignored one in `ignored_embedded_repos`)
so a bound pass over a whole nested repo does not read like
one stray folder. There is no tag, remote, or
commit-count claim field; those are receipt evidence only, and
unknown fields are rejected. Assume-unchanged/skip-worktree index
bits (including inside submodules), replace refs, and
`.git/info/grafts` cannot forge a clean tree or an ancestor; the
commit-graph and multi-pack-index caches are disabled, so a
crafted cache cannot forge the commit count either. Index
objects missing from the object store are named as
`missing_objects` (submodule paths prefixed) and an unwalkable
HEAD history as `history_unreadable`: a passing
`clean`/`changed_files_max` then fails as unproven — the tree
agrees with a hollow index — unless that same repository's promisor partial clone
explains the absence (a partial submodule does not exempt the
parent, or vice versa), where they are named but not failed.
A non-regular `objects/info/alternates` (FIFO/device/directory)
fails fast instead of hanging git's object lookup — in a
submodule too, where the parent status recursion would
otherwise block on it. The same fail-fast covers the other
git-dir files git reads (`packed-refs`, `config`, `HEAD`,
`index`, loose refs, `info/attributes`/`info/exclude`/
`info/sparse-checkout`, sibling-worktree `HEAD`/`gitdir`/
`locked`, `reftable/*.ref`, the
`.git` file itself, root `.gitignore`/`.gitattributes`/
`.gitmodules`): a FIFO there is named as `git_dir_unreadable`
(per-submodule `submodule_git_dir_unreadable`) and fails
before any git command can block on it, and
repo-controlled evidence strings are control/bidi-escaped,
labelled-secret-scrubbed, and length-capped with a truncation
marker.
Repo-local config cannot redirect the worktree or the index,
hide case-twin
files, silence the `contains_commit` ambiguity warning, define
attributes from an uncommitted local `core.attributesFile`
(neutralized and named as `local_attributes_file_neutralized`;
the operator's global attributes file stays), re-enable a
transport per-protocol, or make status execute a locally-defined clean filter —
including drivers defined in files pulled in via
`include.path`/`includeIf` (global/system drivers such as a
typical git-lfs install are untouched; a repo needing a local
filter reads dirty; a local filter name that cannot be
overridden, e.g. containing `=`, fails the check closed instead
of running status, as do more than 256 local drivers, whose
neutralization overrides would bloat every status argv;
driver evidence lists are capped with truncated counts). Absent skip-worktree files are sparse
checkout only when that repo's actual sparse patterns exclude
them (named as `skip_worktree_absent_files`); a hand-set sparse
flag with no patterns, patterns that include the file, or no
sparse checkout at all makes them a hidden deletion that breaks
`clean`. Files shelved inside an
uninitialized submodule directory (no `.git`, invisible to parent
status) are named as `uninitialized_submodule_files` and break
`clean`; a genuinely deinitialized (empty) submodule does not.
The submodule scan is capped (50, depth 5): hitting the cap sets
`submodules_truncated` and a passing `clean`/`changed_files_max`
fails as unproven instead of guessing. `changed_files` counts
distinct paths, with dirty files inside a submodule counted
individually (the collapsed ` M sub` entry is replaced by them
when the submodule HEAD still matches the gitlink; a moved
submodule HEAD counts as its own change too; an unstaged rename
is two paths, a staged rename one, and repo-local
`status.renames=false` / a tiny `diff.renameLimit` cannot split
a staged rename into two — rename detection is pinned to git's
defaults). Non-UTF-8 filenames count distinctly (receipt spellings
collapse each raw byte to U+FFFD), so `changed_files` cannot
undercount name twins. Content-absent tracked files are named, never
counted dirty: `lfs_pointer_files` (a `filter=lfs` file still
holding its pointer, bytes never smudged; submodule paths
prefixed, capped with a count) and `broken_symlink_files`
(tracked symlink whose target is missing, git-annex style) —
clean there proves index/worktree agreement, not that the
bytes are on disk. Clean is
git-status clean under the repo's committed attributes and the
operator's global filters: a CRLF-only edit reads dirty while
the index stat cache is stale, but a worktree that
renormalizes to the index blob under a `text` rule reads clean
once the stat cache is reset — which is why uncommitted
`.git/info/attributes` rules are named (above) — and an LFS
pointer vs smudged content is
whatever the configured filter makes of it — clean proves
index/worktree agreement, not byte identity with a remote. Like
`git diff` in CI,
a same-size edit with its mtime restored to the index value can
fool git's stat cache — that is a git limitation, not proof of
byte identity. Outside a git repository (or with git missing)
the check FAILs loudly — it never passes on a guess. showproof's
own artifacts (the claim file, evidence bundle, `.showproof/`
history) are excluded from the changed-file count by their own
path and listed in evidence as `excluded_showproof_artifacts`,
so `clean: true` works from inside the repo; a symlink pointing
at an artifact is not the artifact and stays dirty.

| Field | Required | Default | Meaning |
|---|---|---|---|
| `path` | yes | — | Repo directory, or any directory inside it. |
| `clean` | no | — | `true` requires zero changed/untracked files; `false` requires a dirty tree. |
| `branch` | no | — | Exact current branch name required. A name git forbids (`-x`, `a..b`, `feat~1`, `x.lock`, `@`) is a claim error, since it can never be the current branch. |
| `contains_commit` | no | — | Sha or ref that must be an ancestor of HEAD (the claimed commit is actually in history; evidence records `contains_commit_resolved`, and `contains_commit_ambiguous` when the name is both a tag and a branch and git's lookup order picked one). |
| `changed_files_max` | no | — | Maximum changed/untracked files allowed. `clean: false` with `changed_files_max: 0` is contradictory (a dirty tree has at least one changed file) and is a claim error. |
| `test_guard` | no | off | Opt-in test-weakening guard: `true`, or an object `{base, allow_test_deletions, allow_assertion_drop_pct, allow_skips_added, allow_test_count_drop, reason}`. See below. |

```json
{"type": "git", "path": ".", "clean": true, "branch": "main",
 "contains_commit": "a1b2c3d", "changed_files_max": 0,
 "test_guard": {"base": "a1b2c3d"}}
```

`test_guard` is off unless a claim opts in — legitimate refactors
delete and move tests, so it is never a default. When on, it
compares the test files at a base commit (`test_guard.base`, else
`contains_commit`, else `HEAD` — note the `HEAD` default only
guards *uncommitted* weakening; pin `base` to the pre-task commit
to guard committed work) against the working tree as it stands
(tracked plus untracked, ignored files excluded). It FAILs when,
past the declared allowances: a test file was deleted (a move or
rename carrying at least the same tests and assertions is excused
and named in evidence as `moved_test_files`), total assertions
dropped by more than `allow_assertion_drop_pct` percent, net
skip/xfail markers grew by more than `allow_skips_added`, or the
test count dropped by more than `allow_test_count_drop`. Any
allowance past the zero defaults requires `reason`; the receipt
records the allowances, the reason, exact base/current counts,
deleted files, and any weakening that landed inside an allowance,
so the escape hatch is a visible declaration, not a silent knob.
Coverage is textual and deliberately narrow: Python
(`test_*.py`, `*_test.py`, test directories; `assert`, `self.assert*`,
`pytest.raises`, `pytest.mark.skip/skipif/xfail`, `unittest.skip*`),
JavaScript/TypeScript (`*.test.*`, `*.spec.*`, `__tests__/`;
`expect(`, `assert`, `.should`, `it/test/describe.skip`, `xit`),
Go (`*_test.go`; `t.Error/Fatal/Fail`, `assert./require.`, `t.Skip`),
and Rust (`tests/`, `*_test.rs`, inline `#[test]` modules;
`assert!`/`assert_eq!`/`assert_ne!`, `#[ignore]`). Other languages
and non-test files are ignored, never guessed at; assertions in
comments/strings count and assertion helpers count once, so it is
a weakening tripwire, not a proof the tests are good. Submodule
test files are not scanned. An unresolvable base, an
unreadable/oversize (>2MB) test file, or more than 2000 candidate
files FAILs as unproven rather than passing quietly.

## `image`

Proves an image exists, has the claimed dimensions, and is not blank.
Dimensions are *display* dimensions (EXIF orientation applied), parsed
from PNG/JPEG/GIF/BMP/WebP/SVG/TIFF headers directly; AVIF/HEIF
dimensions come from ffprobe. Blank detection decodes with `ffmpeg`,
composites alpha over black and white (a fully transparent image is
blank however colourful its hidden RGB; an alpha-only drawing is not),
samples animated GIF/APNG/WebP/AVIF/JPEG XL across their duration (an
animation within the frame budget is decoded frame for frame, so
a brief content frame between long blanks is judged, not sampled
past; animated WebP delta frames are composited with their
blend/dispose flags), and
measures stdev (near 0 means flat/blank) on an area-averaged
downscale to at most 640px (neighbour sampling aliased: dots
parked on sampled positions passed as content). Near-blank also
FAILS: every channel within 16 levels (subtle gradient/noise/
tint), or contrast-weighted content coverage under 0.05% (a lone
pixel or spinner ring; small low-contrast marks need
proportionally more area). The file must actually
decode: a truncated file with a valid header FAILS, as do zero
dimensions, images over 100 megapixels, video files renamed as
images, and header dimensions the decoded stream does not back
(e.g. a WebP canvas claiming 1920x1080 around a 64x64 frame).
A known image extension must match the actual format (PNG bytes
named `.jpg` FAIL; unknown/absent extensions are recorded, not
judged; `.svgz` must be gzipped SVG and `.svg` must not be),
leading data before the signature FAILS for formats whose
decoders scan forward for it (JPEG/JPEG-LS/GIF/JPEG 2000/JPEG
XL/AVIF/HEIF — a prepended script/archive is a polyglot a browser
sniffs as HTML; whitespace/NUL padding is not counted), and
trailing data after the logical end FAILS (appended script,
archive, or second image — the decoder stops at the end and
would judge clean pixels while the bundle copy is a polyglot;
padding and a declared gain-map/MPF second JPEG are part of the
image; the logical end is parsed for PNG/JPEG/GIF/WebP/BMP/
AVIF/HEIF/TIFF/ICO, PNM/PAM, TGA, PCX, EXR, HDR, SGI,
SunRaster, DDS, XBM/XPM, JP2 and JPEG-LS, and QOI's decoder
rejects trailing bytes itself). The file is capped at 64MiB —
the same proof cap as screenshot/baseline — enforced before
hashing, decoding, or copying into the bundle: a valid image
padded with a 65MiB ancillary chunk (`tEXt`/`iTXt`, EXIF, XMP)
is bundle denial of service, not proof, and is not copied.
Strip ancillary chunks or shrink the image. Declared gain maps
are part of the image file, not judged pixels; the judged
pixels are the main image a viewer shows. An embedded EXIF/JFIF
thumbnail is recorded (`embedded_thumbnail_sha256`) because
file managers show that preview, not the main image — and a
`diff` pair whose embedded thumbnails differ FAILS (below). A PNG chunk with a corrupt CRC FAILS (the decoder
ignores CRCs), as does a multi-page TIFF — the decoder judges
the first page only, so the other pages would be unjudged
evidence (export the page you mean; a reduced-resolution
thumbnail IFD is not a page). Container structure viewers
judge but the decoder ignores also FAILS: APNG `acTL`
understating its `fcTL` count, `acTL` after `IDAT`, gapped
sequence numbers (frames no viewer plays), or an undefined
`fcTL` dispose/blend operation, WebP VP8X
animation/ICC/EXIF/XMP/alpha flags disagreeing with their
chunks or animation rects escaping the canvas, a PNG `IDAT`
zlib stream ending early or split by other chunks, a missing
PNG `IEND` / JPEG EOI / GIF trailer, a GIF frame rectangle
escaping (or zero-size on) the canvas, and PNG chunk lies
libpng viewers reject while ffmpeg decodes on: an unknown
critical chunk, duplicate singleton chunks (`PLTE`/`gAMA`/
`sRGB`/`iCCP`/…), colour chunks after `PLTE`/`IDAT`, a
palette image with no `PLTE` or `PLTE` after `IDAT`, `tRNS`
in an alpha image, malformed `gAMA`/`cHRM`/`sRGB`/`cICP`/
`sBIT`/`bKGD`/`hIST`/`pHYs`/`PLTE` lengths or values, an
invalid IHDR bit-depth/colour-type pair or filter/interlace
method, and a bogus ICC profile (PNG `iCCP` or JPEG
`ICC_PROFILE` segments that are not an ICC profile, or a
split JPEG profile with missing/duplicated parts). Non-square
pixel aspect (PNG `pHYs`, JFIF density, GIF aspect, TIFF
resolution, BMP ppm, AVIF `pasp`) is recorded as
`sample_aspect_ratio` when present. AVIF/HEIF format is decided by
compatible brands and codec, not the major brand alone (a
mif1-major AVIF is AVIF), and a `meta` box is required, so a
video container rebranded `avif`/`heic` is not an image. An SVG
carrying script (namespaced included), event
handlers, SMIL or CSS animation, or external references FAILS
(entity- or CSS-escape-obfuscated forms, nested
`data:image/svg+xml` documents at any depth, and script inside
a gzipped `.svgz` included) — the decoder renders none of that, so the
judged pixels would not be what a browser shows from the bundle
copy. Inline SVG assets as `data:` URIs instead. SVG renders at
the judged size, so a huge-canvas SVG does not allocate its
native raster. Recorded: bytes, sha256, width, height, format,
stdev, channel range, content fraction, sampled dimensions,
animated/frames sampled (and total, duration, and loop when
known), colour-profile/gamma signature (PNG/JPEG/WebP/TIFF/BMP/
AVIF/HEIF forms; recorded, not applied — blank metrics judge raw
pixels), and a copy in the bundle.

| Field | Required | Default | Meaning |
|---|---|---|---|
| `path` | yes | — | Image path. |
| `width` / `height` | no | — | Exact dimensions. |
| `min_width` / `min_height` | no | — | Minimum dimensions. |
| `max_width` / `max_height` | no | — | Maximum dimensions. |
| `not_blank` | no | `true` | Fail if the image looks flat. `false` is rejected at claim validation (blank evidence cannot pass). |
| `min_stdev` | no | `2.0` | Alpha-aware stdev floor for the not-blank test (must be >= 2.0). |
| `no_edge_clipping` | no | — | `true` fails when label-sized foreground components touch an edge (possible clipped label/content). Full-bleed bars/panels/photos are excluded, as are ambient corner-glow/full-bleed gradient caps (smooth low-contrast many-colour ramps); flat or high-contrast clipped bars still fail. |
| `safe_margin_px` | no | — | Minimum original-pixel margin between non-full-bleed foreground content and every edge (1–100000). |
| `min_contrast_ratio` | no | — | Minimum local edge contrast, 90th percentile of visible neighbour edges (1.5–21; 4.5 is the readable-text floor). |
| `min_color_diversity` | no | — | Minimum effective colours, exp(quantized-colour entropy) (1.1–4096). |
| `max_blank_region_ratio` | no | — | Maximum fraction matching the dominant background within 16 levels (0–0.99). |
| `max_empty_band_ratio` | no | — | Maximum empty band on any side (0–0.95): edge to significant-content bounding box, as a fraction of width (left/right) or height (top/bottom). Full-bleed panels count as content; tiny specks do not fill a band. |
| `max_empty_top_ratio` / `max_empty_bottom_ratio` / `max_empty_left_ratio` / `max_empty_right_ratio` | no | — | Side-specific empty-band caps (0–0.95), applied in addition to the general cap. |
| `max_interior_empty_region_ratio` | no | — | Maximum largest interior empty panel region as a fraction of the content bounding box (0–0.95): a framed, background-like quiet rectangle inside the composition (fact panel with text at the top and a large empty bottom). Saturated hero/brand blocks do not count. Evidence records `interior_empty_region_ratio`/`interior_empty_region_bbox_px` and warns over 10% even unclaimed. |
| `no_label_collisions` | no | — | `true` fails on possible label collisions: glyph components (fragments merged) intersecting, stacked/crowded, fused two-band rows, or overlapping a subject/figure. Solid bars/discs/pills/panels, axis/grid/orbit/border strokes, headings over body text, chart titles/axes and avatar initials are classified out, so rich clean UI/chart frames pass. Proxy, not OCR. |
| `no_subtitle_intrusion` | no | — | `true` fails when a label component crosses materially into the bottom 12% subtitle safe zone from above (depth at least ~1% of height and a quarter of the component's height); a bottom edge dipping a few pixels into the band top, and page footer content fully inside the band, do not count. |
| `min_palette_hues` | no | — | Minimum effective saturated hue families (1.1–12). Plain/monochrome near 0–1. |
| `min_palette_harmony` | no | — | Minimum palette harmony proxy (0.05–1): hues fitted to analogous/complementary/split/triadic/tetradic templates; uniform-random/garish hues near 0. |
| `min_subject_coverage` | no | — | Minimum largest foreground component coverage (0.001–0.95); tiny subjects fail. |
| `min_composition_balance` | no | — | Minimum composition balance (0.05–1): foreground mass near centre/rule-of-thirds plus quadrant spread. |
| `min_hierarchy_layers` | no | — | Minimum significant separated visual layers (integer 2–8): background/panel/subject/accent/text. |
| `min_gradient_texture` | no | — | Minimum smooth gradient/texture neighbour-transition share (0.001–1); flat shapes near 0, noise mostly jumps too far to count. |
| `chart` | no | — | Bar-chart/data-visual proof (below). |

**Chart proof** (`chart`): a not-blank chart can still lie — wrong
bar heights, reordered bars, a truncated axis. `chart` measures
the bars from the decoded pixels and compares each bar's length
ratio against the longest bar with the value ratio
`(value - baseline) / (max - baseline)` within `tolerance`
(default `0.08` ratio points). Values come from inline `series`
(`[{label, value, color?}]`, 2–50 bars) or a `data` file
(CSV/JSON with `label_column`/`value_column`) — not both.
`orientation` is `vertical` (default) or `horizontal`;
`bar_color` (`"#rrggbb"`, or per-bar `color`) names the bar
colour when decoration shares the palette; otherwise every
significant saturated colour cluster is auto-detected and
unioned, so multi-colour and gradient bars measure without
naming each colour — a rich chart never has to flatten to
one plain colour to be provable. Evidence records
`bar_colors_detected` per bar and `distinct_bar_colors`; if
decoration pollutes the union, a dominant-colour fallback is
tried and recorded. Claimed `title`/`x_label`/`y_label` also
need plot room: bars crowding the edge where the title or
axis label sits FAIL as a spacing collision
(`readability.plot_margins_px`), and value labels above the
tallest bar warn under 16px headroom. Large printed value
labels should use thousands separators (`139,820`); spec
strings printing them bare warn.
Labels, `title`, `x_label` and `y_label` cannot be read from
pixels without OCR, so they are verified against the `spec`
text (chart spec/source file, or the SVG itself): every series
label and any claimed title/axis label must appear there.
Without `spec`, labels are honestly recorded unverified and
lint warns. Label-associated value labels in the spec
(`value_labels`, or `"Earth: 999"` in a plotting script) must
agree with the series — right bars do not bless a wrong printed
number — and bars fitting log10 while failing the claimed
linear scale are named as an undisclosed log axis. A non-zero linear `baseline` (truncated axis) is
measured from that baseline but recorded as a warning in the
evidence and by lint — internally consistent bars can still
exaggerate.

**Readability / scale.** When positive values span 20x or more
(`max/min`), `scale` must be declared: `"linear"` or `"log"`.
Linear keeps tiny bars tiny — bars under 16px or 5% of the
longest warn in evidence unless `value_labels: true` verifies
every value in the spec, and lint steers toward value labels
or log. Both scales are provable at huge range, with opposite
trade-offs recorded as `scale_guidance`: linear keeps lengths
honestly comparable but needs labels for the small bars;
disclosed log makes small values readable but compresses
length differences, so every value must be labelled. `min_bar_px` turns that floor into a failure.
`"log"` measures `(log value - log baseline) /
(log max - log baseline)` from a positive `baseline` below the
smallest value (all values positive), and must be disclosed:
`scale_label` (containing "log", e.g. `"Log scale"`) verified
in the spec, whose text must also declare the log scale. A
spec declaring log while the claim says linear (or omits
scale) FAILs as undisclosed. `min_label_px` (6–72) verifies
the smallest font size declared in the spec; label-collision
geometry (longest label vs bar slot, bar thickness) warns in
evidence. `order: "descending"|"ascending"` verifies sorted
bars; six or more unsorted bars warn in evidence/lint unless
category/time order is the point. Evidence records `scale`,
`value_range_ratio`, sorted flags and a `readability` block.
Limits: one series of non-negative bars (solid, multi-colour
or gradient) separated by gaps; stacked/grouped/diverging, line and pie charts are
not measured and fail closed (wrong bar count or colour)
rather than passing unjudged. Label legibility is geometry +
spec font sizes, not OCR.

```json
{"type": "image", "path": "chart.png", "min_width": 800,
 "chart": {"kind": "bar", "data": "data/planets.csv",
           "label_column": "name", "value_column": "diameter_km",
           "spec": "chart.spec.json", "scale": "log",
           "baseline": 1000, "scale_label": "Log scale",
           "value_labels": true, "min_label_px": 11,
           "title": "Planet diameters", "y_label": "Diameter (km)"}}
```

If `ffmpeg` is missing, the not-blank test cannot run and the check
FAILS rather than guessing. Test patterns FAIL `not_blank` too:
random noise, SMPTE colour bars and a full-frame checkerboard clear
every variance gate while picturing nothing, so they are detected
(noise by neighbour-pixel correlation, bars/checkerboard by scanline
runs) and recorded as `pattern_kind`. Blank detection is still not
understanding: a screenshot of the wrong page passes. Look at the
bundle copy yourself.

Visual QA bounds are opt-in failures; the metrics themselves
(dominant background, blank-region/grid ratios, foreground fraction,
quantized/effective colours, local and foreground/background
contrast, edge-clipping components, edge foreground fractions,
content margins, composition bounding box/margins, empty-band
ratios per side, content-span/bbox fractions,
near-touching/overlapping label bounding-box pairs, aesthetic
richness — palette hue families/harmony, subject coverage,
composition balance, hierarchy layers, gradient/texture share
and a composite `aesthetic_richness_score`, warnings) are recorded as `visual_qa` evidence
whenever a bound is claimed. Empty bands over 30% warn even
unclaimed. Composition fit: choose the viewport height to end
near the content/footer for a full-page shot, or put the fold at
a section boundary for a viewport shot — never far below the
content (dead bottom) and never through a control. This is deterministic layout/richness proof,
not OCR or taste: it cannot tell a beautiful page from an ugly
one, but a label cut by the edge, pale unreadable text, a
mostly-empty canvas, a plain one-hue palette, garish random
hues, a tiny subject, unbalanced mass, flat hierarchy or
gradient-free flatness no longer passes silently. Suggested
rich floors from calibration: hues 2.5, harmony 0.4, subject
coverage 0.03, balance 0.6, layers 4, gradient/texture 0.02 —
pin from the viewed artifact, deliberate minimalism claims less. Empty
padding cannot inflate a size claim either: content spanning
under half a claimed `min_width`/`min_height` FAILs, and
label bounding boxes that overlap (pixels a pixel apart) warn.

```json
{"type": "image", "path": "evidence/landing.png", "min_width": 800,
 "not_blank": true, "no_edge_clipping": true, "safe_margin_px": 16,
 "min_contrast_ratio": 4.5, "max_blank_region_ratio": 0.9,
 "max_empty_band_ratio": 0.2}
```

## `screenshot`

Proves a screenshot exists, is sized, and is not blank — or captures one
from a `url` with headless Chromium first. Evidence image is copied into
the bundle. Blank/flat screenshots FAIL (`not_blank` defaults to true).
No OCR: `contains_text` is rejected; for a `url` capture use
`require_text` (rendered DOM text), else prove wording with
`url`/`text` and view the bundle image yourself. A screenshot must be a still (an
animated GIF/APNG/WebP FAILS, as does an animated or blank
`baseline`), the
capture destination must be `.png`-named (Chromium writes PNG;
capturing to `claim.json`, `receipt.json`, or any non-`.png` name
is refused before anything is overwritten, as is a destination
naming the claim file, the `baseline`, the `file://` page, or the
`chromium_path` executable itself), and
capture-only fields (`viewport_*`, `wait_ms`, `timeout`,
`chromium_path`) without a `url` are rejected instead of silently
ignored. There is no `wait_for` selector/text, full-page,
dark-mode, or device-scale capture mode — claiming one is an
unknown-field error, and capture is pinned to light scheme,
screen CSS, and scale factor 1. `wait_ms`/`timeout` are recorded
in the evidence.
An unreachable `http(s)` URL FAILs the check (even without `expect_status`) — Chromium's error page is never counted as proof.
Capture limits, stated plainly: the HTTP status is probed with a
separate GET before Chromium captures (cookies are kept across the
probe's redirect chain, as Chromium keeps them, but the probe and the
capture are two requests with no shared session — a one-time-token or
headless-detecting page can still serve the capture something else,
which is what `baseline` and viewing the bundle image are for; a
redirect to a login page returning 200 is recorded as `final_url`,
not auto-failed, and a client-side JS/meta-refresh redirect is
invisible to the probe entirely — `baseline` is what catches it).
`wait_ms` is a virtual-time budget: timers are
fast-forwarded, so a page that paints after real network/font delay
may still capture its loading shell — raise `wait_ms` and check the
bundle image. A page whose network never settles (long-poll,
hanging subresource, download response) stalls virtual time and
the capture FAILs at `timeout` with no shot claimed; take that
screenshot yourself and use `path`. A nonzero Chromium exit FAILs even if a partial PNG was
written, and a capture timeout kills the whole browser process tree.
The one exception is a browser that writes the complete PNG and
then hangs on exit: the finished shot stands (the receipt records
`browser_hung_after_capture`), because the pixels were captured
inside the budget and only the shutdown overran it. Capture launch
also disables the browser's background networking/component
updates and pins the light colour scheme and sRGB output, so a
fresh-profile browser's housekeeping cannot stall virtual time
until the timeout and the scheme does not follow the host OS theme.
Capture is viewport-only (device scale factor pinned to 1, no
full-page mode; pixels must match the claimed viewport exactly) and
the captured PNG is capped at 64MiB — a larger capture FAILs instead
of being hashed and copied into the bundle, so shrink the viewport.
The same 64MiB cap binds an existing-file screenshot and the
`baseline` (a valid PNG padded with a 65MiB `tEXt` chunk is bundle
denial of service, not proof, and is not copied). Capture writes a
private temporary name and publishes to the destination atomically
only on success, pinning `captured_sha256`: a failed, timed-out,
oversize, or empty capture publishes nothing and leaves any
previous file at the destination untouched, so no partial PNG is
left for a later check to judge. Bytes swapped into the destination
between capture and judging FAIL instead of composing a PASS, and
the baseline diff runs on private copies verified byte-identical
to the judged shot and baseline (`baseline_sha256` is recorded).
Browser stdout/stderr is drained with only a bounded tail kept, and
capture errors redact URL secrets in every form (userinfo, query/
fragment and `;jsessionid=` path parameters, and the Basic-auth
base64 of the credentials).

| Field | Required | Default | Meaning |
|---|---|---|---|
| `path` | one of path/url | — | Existing screenshot file; with `url`, capture destination. |
| `url` | one of path/url | — | `http(s)://` or `file://` page to capture headlessly. |
| `min_width` / `min_height` | no | — | Minimum dimensions. |
| `width` / `height`, `max_width` / `max_height` | no | — | Exact / maximum dimensions. |
| `not_blank` | no | `true` | Fail if blank/flat. |
| `min_stdev` | no | `2.0` | Luma stdev floor for not-blank. |
| `no_edge_clipping` | no | — | Fail on label-sized edge-touching components (clipped labels/content; ambient gradient glow caps excluded). |
| `safe_margin_px` | no | — | Minimum content margin from every edge, original pixels. |
| `min_contrast_ratio` | no | — | Minimum local edge contrast (use 4.5 for readable UI text). |
| `min_color_diversity` | no | — | Minimum effective colours. |
| `max_blank_region_ratio` | no | — | Maximum dominant-background fraction. |
| `max_empty_band_ratio` | no | — | Maximum empty band on any side (0–0.95). Pin fitted composition: a viewport far taller than the page ships a dead bottom. |
| `max_empty_top_ratio` / `max_empty_bottom_ratio` / `max_empty_left_ratio` / `max_empty_right_ratio` | no | — | Side-specific empty-band caps (0–0.95). |
| `max_interior_empty_region_ratio` | no | — | Maximum interior empty panel region inside the content bounding box (0–0.95); pin panel UIs around 0.1–0.2 so a mostly-empty fact/side panel fails instead of hiding inside a filled frame. |
| `no_label_collisions` | no | — | Fail on possible label collisions/crowding/subject overlap (rich clean UI/chart frames pass; see image row). |
| `no_subtitle_intrusion` | no | — | Fail on label components crossing materially into the subtitle safe zone. |
| `min_palette_hues` | no | — | Minimum effective saturated hue families (1.1–12). Plain/monochrome near 0–1. |
| `min_palette_harmony` | no | — | Minimum palette harmony proxy (0.05–1): hues fitted to analogous/complementary/split/triadic/tetradic templates; uniform-random/garish hues near 0. |
| `min_subject_coverage` | no | — | Minimum largest foreground component coverage (0.001–0.95); tiny subjects fail. |
| `min_composition_balance` | no | — | Minimum composition balance (0.05–1): foreground mass near centre/rule-of-thirds plus quadrant spread. |
| `min_hierarchy_layers` | no | — | Minimum significant separated visual layers (integer 2–8): background/panel/subject/accent/text. |
| `min_gradient_texture` | no | — | Minimum smooth gradient/texture neighbour-transition share (0.001–1); flat shapes near 0, noise mostly jumps too far to count. |
| `viewport_width` / `viewport_height` | no | `1280` / `800` | Capture window size for `url` (max 16384 each, 100 megapixels total). The captured pixels must match it exactly, so dimension bounds contradicting the effective viewport (the default included) are a claim error — set `viewport_width`/`viewport_height` to the claimed size. |
| `wait_ms` | no | `2000` | Virtual time budget before capture (positive, max 600000). |
| `timeout` | no | `60` | Capture timeout, seconds (positive, max 86400). |
| `chromium_path` | no | — | Explicit Chromium/Chrome binary. A relative path with a directory part is claim-relative; a bare name is a PATH lookup. |
| `expect_status` | no | `2xx` | HTTP status the `url` must return (probed before capture, recorded as `http_status`/`final_url`; http(s) only). A styled 404/login page is not blank, so without this an error page would pass, and a final 3xx means the redirect was never followed to a page; set `expect_status: 404` to claim an error page itself. A `file://` url must name an existing regular file. |
| `baseline` | no | — | Known-good image the shot must still look like (same dimensions required, and a different file from the shot/capture destination). Catches wrong-page/login-redirect shots. The comparison runs at a sampled size (recorded as `baseline_sampled_dimensions`), and a colour-profile/gamma difference between baseline and shot FAILs even at mean diff 0. |
| `max_mean_diff` | no | `2.0` | Baseline bound, mean diff 0–255 (luma + colour). Requires `baseline`; 255 is rejected as trivial. |
| `max_changed_fraction` | no | — | Baseline bound: share of sampled pixels (0–1) allowed to differ visibly (>16 levels) from the baseline. Catches a small modal/banner changing completely, which barely moves the mean. Requires `baseline`; 1 is rejected as trivial. Recorded as `baseline_changed_fraction`. |
| `max_age_seconds` | no | — | Freshness limit for a file screenshot (the `baseline` is known-good reference and is not freshness-checked; a `url` capture is fresh by construction). |
| `viewports` | no | — | UI probe: 1–4 `{name, width, height, baseline?}` captures via CDP (url only). First is the primary capture; extras land beside it as `stem.name.png`, each judged not-blank at exact size, with optional per-viewport `baseline` diff. |
| `require_text` | no | — | 1–20 strings that must visibly render in the DOM (`innerText`, not OCR) at every viewport. |
| `no_console_errors` | no | — | `true` fails on console.error/assert, uncaught exceptions, or browser log errors at any viewport. |
| `no_horizontal_overflow` | no | — | `true` fails when page content is wider than the viewport. |
| `no_clipped_elements` | no | — | `true` fails on visible text or interactive elements clipped by `overflow: hidden/clip` ancestors, extending past the viewport, or partially below/above the fold (a button sliced by the viewport bottom, text or not). Fully below-fold scroll content is not clipped; wholly below-fold controls are counted in evidence, and `require_text` only counts text intersecting the viewport. |
| `no_overlap` | no | — | `true` fails when interactive elements overlap each other materially (ancestor nesting excluded). |

UI-probe example (desktop + mobile, deterministic DOM geometry — no
LLM, no OCR):

```json
{"type": "screenshot", "url": "http://localhost:8000/",
 "path": "evidence/landing.png",
 "viewports": [{"name": "desktop", "width": 1280, "height": 800},
               {"name": "mobile", "width": 390, "height": 844}],
 "require_text": ["Pricing plans for every team"],
 "no_console_errors": true,
 "no_horizontal_overflow": true, "no_clipped_elements": true,
 "no_overlap": true, "not_blank": true, "min_width": 390,
 "no_edge_clipping": true, "safe_margin_px": 16,
 "max_empty_band_ratio": 0.2}
```

Evidence records per-viewport path/sha256/bundle copy, console
errors, overflow pixels, missing text, clipped elements,
partially-below-fold controls (with cut-off pixels) and
overlapping pairs. No Chromium → UI capture FAILs closed like any
url capture. Lint warns when a url screenshot claims pixels only, or
when `viewports` has no mobile width.

Screenshots always record `visual_qa` evidence and warnings, even
without bounds: an unclaimed clipped/pale label warns in the
receipt instead of passing silently, and lint names the missing
bound. Explicit bounds turn those warnings into failures.
Path-only screenshots record `capture_provenance:
unverified-file`; generator metadata naming an image
library/editor (Pillow, matplotlib, …) adds a provenance
warning — a drawn representation is not browser capture
provenance. Url captures record `browser-capture`.

Browser discovery: `chromium_path`, `$SHOWPROOF_CHROMIUM`/`$CHROME_PATH`,
PATH (`chromium`, `google-chrome`, …), common install paths, Playwright
cache. No browser found → `url` check FAILS with a clear error; `path`
screenshots never need a browser.

```json
{"type": "screenshot", "path": "evidence/landing.png",
 "baseline": "evidence/landing-baseline.png",
 "max_changed_fraction": 0.02, "min_width": 800,
 "min_height": 600, "not_blank": true,
 "no_edge_clipping": true, "safe_margin_px": 16,
 "max_empty_band_ratio": 0.2}
```

or, capturing it yourself is not needed when Chromium is available:

```json
{"type": "screenshot", "url": "http://localhost:3000/",
 "viewport_width": 1440, "viewport_height": 900,
 "min_width": 1440, "not_blank": true,
 "require_text": ["Pricing plans for every team"],
 "no_console_errors": true, "no_horizontal_overflow": true,
 "no_clipped_elements": true, "no_overlap": true,
 "no_edge_clipping": true, "safe_margin_px": 16,
 "max_empty_band_ratio": 0.2}
```

## `video`

Proves a video exists with the claimed duration, resolution, and audio,
and extracts a frame as visual evidence. Needs `ffprobe` (and `ffmpeg`
for the frame). Cover art (`attached_pic`), timed-thumbnail, still-image and
dependent-view streams are not the video stream. With
several video streams the disposition-`default` one is judged — the
stream players show — and the evidence records its index and the
stream count. Alpha is composited before judging: a fully transparent
video is blank however textured its hidden RGB. The picture must
cover the container: a video stream starting seconds in or ending
under long audio fails (small muxing offsets are fine), and asserted
audio (`has_audio: true` or an `audio_codec` claim) must cover it
too — a 0.2s sting under 6s of picture is not the claimed track;
audio the claim never mentions is not judged. Stream spans on
Matroska/WebM come from the muxer's per-stream `DURATION` end tag
(ffprobe reports no stream duration there), so the coverage legs
and span evidence work on `.mkv`/`.webm`, not just `.mp4`. Frames
sampled at seven irregular points must not be majority blank/black
(short clips included). Duration is the container span, not the
raw format field: Matroska/ASF report the end timestamp, so a 6s
clip muxed at a 3600s offset is 6s, not 3606s. `audio_codec`
judges the disposition-default audio stream a player plays, like
the video stream. A known extension must match the actual
container (Matroska renamed `.mp4`, H.264 named `.webm` fail), as
with the audio check. An MP4/MOV edit list that presents longer
than the container span (repeat/hold/dwell segments players show
but duration bounds and frame samples would not cover) fails;
a trim edit list stays legal. Dimension bounds judge displayed
dimensions (SAR + rotation), like `aspect_ratio`: coded portrait
rotated to landscape does not satisfy a portrait claim, and a
landscape-coded phone clip displaying portrait does. Recorded:
bytes, duration, coded width/height, displayed dimensions, aspect
ratio, fps, video/audio codec, has-audio, video/audio stream
index/count, video/audio start/duration, container format, MP4
faststart (moov before mdat), pixel format, alpha presence,
colour space/transfer/primaries/range, field order and HDR flag,
subtitle stream count and the judged track's
index/codec/language/default/forced, judged audio
language/title/dispositions, stream bitrates, chapter count,
edit-list presentation, extracted frame path and its luma
stdev.

| Field | Required | Default | Meaning |
|---|---|---|---|
| `path` | yes | — | Video path. |
| `min_duration` / `max_duration` | no | — | Duration bounds in seconds. |
| `width` / `height` | no | — | Exact displayed dimensions (SAR- and rotation-aware; coded dims are recorded in the evidence). |
| `min_width` / `min_height` | no | — | Minimum displayed dimensions. |
| `max_width` / `max_height` | no | — | Maximum displayed dimensions. |
| `has_audio` | no | — | `true`/`false` audio-stream expectation. `true` also asserts coverage: the judged track must span the container (0.75s/3% muxing slack), like the picture. `has_audio: false` with `audio_codec` is a claim error: a codec claim needs an audio stream to judge, so no video can satisfy both. |
| `not_static` | no | — | `true`: sampled frames must show structural change in the picture area (centre 70%×70% edge-structure comparison across seven irregular samples). One frozen frame looped fails, and so do grain, a strong noise overlay over a duplicated still (blur-vetoed: picture structure must survive blurring that averages pixel noise away), brightness/hue pulsing, corner timestamps/watermarks and animating letterbox bars over a still — light and overlays are not motion. A slow zoom/pan over a still and a slideshow of stills do count as structural change. It proves change somewhere across the samples, not throughout: a moving head over a long end-card passes — the score's frozen-frames leg is the tail proof. Scaffold and the video template set it; remove it for a legitimately static card. |
| `aspect_ratio` | no | — | Displayed shape, `"9:16"` (or a width/height number). Rotation- and SAR-aware: a landscape-coded phone clip with a 90° rotation flag counts as portrait; anamorphic pixels count at their displayed width; a non-right-angle rotation counts at its rotated bounding box. 1% tolerance for odd crops. An aspect no dimensions inside the claimed width/height bounds can have is a claim error. |
| `min_fps` / `max_fps` | no | — | Frame-rate bounds from `avg_frame_rate` (catches 2fps slideshow exports). 1% slack, so 29.97 satisfies `min_fps: 30`. Unknown rate fails, never passes vacuously; a rate past any camera (a timebase in disguise) is unknown. With `min_fps` ≥ 12 the effective (unique-picture) fps is also measured and recorded (`effective_fps`, `duplicate_frame_ratio`, `time_weighted_fps`): a slideshow duplicated into a fast container fails when the picture changes at under a quarter of the claimed rate with most frames duplicated — animation on twos still passes. SAR and rotation behind the displayed dims are recorded too. |
| `video_codec` / `audio_codec` | no | — | Allowed codec name or list, case-insensitive (`"h264"`, `["h264", "hevc"]`, `"aac"`). `audio_codec` fails if there is no audio stream. |
| `min_palette_hues` | no | — | Minimum effective saturated hue families (1.1–12). Plain/monochrome near 0–1. |
| `min_palette_harmony` | no | — | Minimum palette harmony proxy (0.05–1): hues fitted to analogous/complementary/split/triadic/tetradic templates; uniform-random/garish hues near 0. |
| `min_subject_coverage` | no | — | Minimum largest foreground component coverage (0.001–0.95); tiny subjects fail. |
| `min_composition_balance` | no | — | Minimum composition balance (0.05–1): foreground mass near centre/rule-of-thirds plus quadrant spread. |
| `min_hierarchy_layers` | no | — | Minimum significant separated visual layers (integer 2–8): background/panel/subject/accent/text. |
| `min_gradient_texture` | no | — | Minimum smooth gradient/texture neighbour-transition share (0.001–1); flat shapes near 0, noise mostly jumps too far to count. |
| `frame_at` | no | `min(1.0, duration/2)` | Second to extract the evidence frame from. A blank frame fails the check. |

Without a bundle directory, the frame lands in `.showproof-evidence/`
next to the video.

```json
{"type": "video", "path": "out/explainer.mp4", "min_duration": 55,
 "width": 1080, "height": 1920, "has_audio": true,
 "not_static": true,
 "aspect_ratio": "9:16", "min_fps": 24, "max_fps": 60,
 "video_codec": "h264", "audio_codec": "aac"}
```

## `video-score`

Proves a short is post-ready by taste, not just present: runs slopgone's
score (dead air, captions, loudness, hook, frozen frames) and fails
below `min_score`. The scoring engine is vendored into showproof (a
real slopgone install is preferred when present for the default
speech profile; `profile: "sfx"` always uses the vendored engine, so
an external engine can never silently score it as speech; an explicit
`audio_stream`, a multi-track file, a subtitle track, missing audio,
HDR colour, a container/extension lie, or an over-long edit-list
presentation also force the vendored engine, whose legs judge
those), so no separate install is needed; a scoring error FAILs
loudly, never silently passes. Recorded: score, grade, profile,
engine (`via`), judged audio stream (ordinal, absolute index,
track count, language/title/dispositions — an audio-description
or commentary default track is named, not silently judged as
the narration), captions source (burned-declared /
subtitle-measured / none), subtitle stream/language/forced and
measured coverage, HDR flag, edit-list presentation, container
format, video/audio codec, pixel format, colour
matrix/range, field order, stream bitrates, chapter count,
video/audio start offsets, full-band + audible-band mean volume
and the out-of-band flag, per-check detail.

| Field | Required | Default | Meaning |
|---|---|---|---|
| `path` | yes | — | Video path. |
| `min_score` | yes | — | Minimum slopgone score, 0-100 (85 = post-ready). |
| `captions_burned` | no | `false` | Captions already in the picture; credited as declared, not measured. Without it, the judged subtitle track is measured instead; no captions at all fails the captions leg and caps the score at 84. |
| `audio_stream` | no | default stream | Which audio stream the silence/loudness legs judge, 0-based among audio streams; default is the disposition-default stream players play, else the first. Same numbering as the `audio` check. |
| `profile` | no | `"speech"` | `"speech"`: narrated-short calibration (hook, dead air, captions). `"sfx"`: declared SFX-only/restrained work — see below. |
| `min_palette_hues` | no | — | Minimum effective saturated hue families (1.1–12). Plain/monochrome near 0–1. |
| `min_palette_harmony` | no | — | Minimum palette harmony proxy (0.05–1): hues fitted to analogous/complementary/split/triadic/tetradic templates; uniform-random/garish hues near 0. |
| `min_subject_coverage` | no | — | Minimum largest foreground component coverage (0.001–0.95); tiny subjects fail. |
| `min_composition_balance` | no | — | Minimum composition balance (0.05–1): foreground mass near centre/rule-of-thirds plus quadrant spread. |
| `min_hierarchy_layers` | no | — | Minimum significant separated visual layers (integer 2–8): background/panel/subject/accent/text. |
| `min_gradient_texture` | no | — | Minimum smooth gradient/texture neighbour-transition share (0.001–1); flat shapes near 0, noise mostly jumps too far to count. |
| `timeout` | no | `600` | Scoring timeout in seconds. |

```json
{"type": "video-score", "path": "out/explainer.mp4",
 "min_score": 85, "captions_burned": true}
```

Pair it with a `video` check on the same path asserting
`min_duration` (and the delivery size/fps): the score alone
lets a polished 1-second clip pass as the claimed film, and
lint warns until the duration bound exists.

Hook delay measures the first sustained (≥0.2s) non-silent
*sound* — a loud click at 0s followed by dead air is not a
hook — not detected speech — nothing in the score detects speech; under the speech
profile the author declares the track is narration. Motion is
measured in the centre picture area (letterbox bars, corner
overlays and captions do not count as subject motion), alpha is
composited before judging, and a sub-second clip fails the
frozen-frames leg as unverifiable rather than passing it unrun.
The stream-coverage leg requires the picture and the judged
(disposition-default) audio to cover the container span, by
probe stream spans and by the end timestamp each decode leg
actually reached: a short picture under long audio, a short
audio track under long picture, a late-starting stream, or a
truncated file that decodes only a prefix fails it and caps the
score at 64 — the uncovered tail is unverified however good the
covered part measures. A presentation running past the span
(edit-list repeat/hold/dwell) fails it the same way. Small muxing
offsets stay legal, but they are still judged as what a viewer
gets: an audio track starting late is silence until it starts
(hook delay, dead air, longest gap), a picture starting late is
black/frozen until it starts, and a stream ending early leaves
trailing silence/black — detectors alone report none of that,
since they only see inside their stream. A materially black
picture (over 1s and over 15% of runtime), a materially frozen
picture (over 1s and over 15% of runtime, e.g. frozen
head/tail padding or a long frozen end-card under a moving
head) and a container/
extension lie (H.264 named `.webm`, Matroska named `.mp4`, a
video named `.mp3`/`.gif`, VP9+AAC named `.webm` — WebM audio
is Vorbis/Opus only) cap
the score at 84; antiphase stereo cancelling in mono fold-down
caps at 64 (mono playback is silent) and a dead stereo channel
caps at 84, with channel RMS and mono mean in the receipt.
So do a mostly-bar canvas (`picture-area`: active picture
under 40% of the canvas or uniform letterbox/pillarbox bars
over half of it — format judges the canvas, this judges the
picture inside it; square-in-vertical warns), corrupt frames
hidden by decoder error concealment (`decode-errors`, >=10
decoder errors; the `video` check fails on its sampled
extracts too), and a still plus flicker/flashing box/noise
patch whose edge structure barely changes
(`structural-change`). Picture head/tail absence beyond
max(0.75s, 3%) is a stream-coverage failure (audio keeps
max(1s, 10%) slack for priming/reverb overhang). Codec
profile/level/tag are recorded in the evidence;
interlaced fields warn in the format leg — tagged, or
detected by idet in a file tagged progressive — as does an
extreme anamorphic stretch (SAR past 2.5x, e.g. coded
180x1280 displaying 720 wide; coded dims/SAR/rotation are in
the receipt). The frame-rate leg judges the measured
picture-change rate, not just the container average:
duplicated frames (5 unique fps in a 30fps container) and a
VFR burst averaging over a slow majority runtime warn/fail
like the honest rates, with `effective_fps`,
`duplicate_frame_ratio` and `time_weighted_fps` recorded. A
colour-matrix/primaries mismatch, a bt2020 matrix with
unspecified primaries, 4:2:2/4:4:4 chroma, and a colour-range
tag the luma histogram proves wrong (full-range pixels tagged
limited, or limited pixels parked on the 16/235 boundary
tagged full) warn in the colour leg; range is named there
either way. A provably static
picture (frozen-frames and
visual-change both fail) caps the score at 84, below post-ready,
however perfect the audio, captions and format are. So do failed
or missing captions and HDR colour (PQ/HLG/Dolby Vision; post-ready
is SDR bt709, which `fix` tonemaps to — bt2020 primaries with an
SDR transfer only warn). Under the speech profile a missing audio
track fails every speech leg: unmeasured legs never skip out of
the denominator into a post-ready score. Soft subtitles are
measured on the disposition-default (else first) track: cue
time intersected with the non-silent seconds (captions over
silence cover no speech) and text density credited only for
the serialized cue portion covering speech at a readable
rate, so a one-cue stub, a full-span "hi", captions clustered
over the silent half, or a 0.1s cue carrying 600 chars fails;
bitmap subtitle tracks are unverified and fail the leg. ASS/SSA
tracks are judged with their styling: transparent, off-screen,
tiny-font/scale, clipped to a sliver (or inverse-clipped away),
margined off the play area, faded in over the whole cue,
opaque-box text the colour of its box, or drawing-mode cues
earn no credit (counted as `subtitle_invisible_cues` in the
receipt).

**SFX-only / restrained work (`profile: "sfx"`).** The default
profile is calibrated for narrated shorts: hook delay, dead air,
longest gap, end tail and captions carry 52 of 126 points, so
intentional silence is expensive — measured on this repo's SFX
scraps, owner-approved restrained mixes scored 52–73 ("needs
work"/"close") while a wall-to-wall bed would have *gained* those
points. That is the opposite of the audio-taste rule (sounds tied
to visible events, silence allowed, no forced finale). With
`"profile": "sfx"` the speech-timing and caption checks are
skipped, loudness passes at −24..−8 LUFS instead of the −14 feed
norm (sparse SFX integrates below −14 by construction; a silent
or missing track still fails), and peak/frozen/black/format/fps/
visual-change/anti-metronome are judged as usual. A continuous
bed with under 5% silence caps below post-ready under this
profile (`sfx-restraint` leg): restrained, event-tied SFX
breathes, and a wall of sound is not SFX-only work; if that
bed's envelope is also flat (envelope CV under 0.08 — a tone,
pad or steady noise, not event-tied sound) it caps at 64,
below "close".

Two more zero-weight cap legs refuse the synthetic fake no
weighted leg caught (a constant sine under a test pattern
scored 80, 90 with declared captions, 100 after loudnorm
fix). `speech-presence` (speech profile): over active
windows in the first 120s, speech modulates both the 25ms
RMS envelope and the spectral centroid; both flat
(envelope CV under 0.08 and centroid CV under 0.10 — a
tone, pad or steady noise bed) fails and caps at 64, one
flat-ish (envelope CV under 0.15 or centroid CV under
0.10) warns and caps at 84. Speech over a music bed still
modulates both and passes. `test-pattern` (both profiles):
mean saturation over 0.85 with at least 150 unique
quantized colours at 2fps 180x320 is a colour chart, not a
film, and caps at 84; a saturated gradient (few colours)
and noise (low saturation) each miss one signal and pass.
The four metrics (`audio_env_cv`, `audio_centroid_cv`,
`picture_saturation`, `picture_unique_colors`) are recorded
in the evidence; unmeasured legs skip, never cap. A third
zero-weight leg, `sound-sync`, is warn only: it correlates the
audio onset envelope with the picture-change envelope in 0.5s
bins and warns only when sound events strongly match picture
events at a clearly nonzero lag (shifted A/V sync). Quiet or
continuous work with too few distinct events skips, weak
correlation is not judged, and sync never caps or fails the
score. `sync_correlation`, `sync_best_correlation`,
`sync_best_lag_seconds` and the event counts are recorded in
the evidence.
Fourteen visual-quality/beauty legs are likewise warn only, zero weight,
never capping or failing: `edge-clipping` (persistent detail
touching the frame edge — a label clipped or outside safe
margins; full-bleed texture can warn, check the edges),
`contrast` (brightest/darkest 0.5% luma means under 48 levels
apart — subject barely separates from backdrop),
`subject-travel` (motion centroid travels under 12% of the
frame in one of 9 zones, or changed area under 0.3% per
sample — subject stuck centre-frame or too small; intentional
talking-head framing can ignore), `motion-smoothness`
(>=60% duplicated frames with uneven active frame diffs,
CV >=0.15 — jump-and-hold judder, not even animation on
twos/threes), and `scene-variety` (12s+ with one dominant
palette and barely-changing edge structure). Their metrics
(`edge_detail_ratio`, `edge_persistent_ratio`,
`contrast_range`, `subject_travel`, `subject_zones`,
`subject_area_ratio`, `scene_palette_variety`,
`motion_diff_cv`), plus `label-collision` (text-like detail
components colliding, merged, or stacked closer than a line
height in >=30% of sampled frames — inner labels overlapping
each other) and `subtitle-safe-zone` (detail crossing into
the bottom subtitle band in >=30% of sampled frames — a label
touching the subtitle; a caption pill fully inside the band
does not cross), `aesthetic-richness` (median sampled-frame
richness under 35/100, or 4+ hue families with harmony under
0.30 — plain/flat or garish/clashing; deliberate minimalism can
ignore), with `label_collision_frame_ratio` /
`subtitle_intrusion_ratio` and the `aesthetic_*` metrics in the
evidence. Claimed aesthetic floors on `video`/`video-score`
fail like any bound; the leg itself never caps. Six beauty legs
name plain/garish/flat extremes the same way:
`palette-richness` (<=1 hue family, or >=8 hue families at
mean saturation over 0.65), `subject-scale` (moving-subject
bbox under 4% or over 85% of frame height),
`composition-thirds` (centroid dead-centre in >=80% of
samples), `easing` (acceleration spike over 4x mean speed),
`depth-layers` (backdrop detail under 0.5% in one
band, or one detail band with no parallax shift), and `title-reveal` (no
title-like detail in the first 4s; skipped on short/long
sampling). Their metrics (`palette_hue_bins`,
`palette_saturation`, `subject_scale_height_ratio`,
`composition_center_lock_ratio`, `easing_jerk_ratio`,
`depth_detail_bands`, `depth_background_detail_ratio`,
`depth_parallax_ratio`, `title_detail_peak_ratio`,
`title_reveal_ratio`) are recorded in the evidence;
intentional minimalism, mono grades, flat design and cold
opens can ignore them. Pair
`video-score` with a `video` check pinning the delivery
floors the score does not gate: `min_width`/`min_height`
(e.g. 720x1280) and `min_fps` (e.g. 24) — a polished
360x640 12fps export can score well and still be the wrong
deliverable. A
`min_score` under 65 lets these capped fakes pass the gate,
so proof strength deducts there and lint warns.
`captions_burned: true` with `profile: "sfx"` is a claim error —
there is no speech to caption. The profile is declared by the claim
author and recorded in the receipt. It does not bound the silence
itself — pair it with an `audio` check on the same path bounding
silence/event density (`min_silence_ratio`, `max_events_per_second`,
`max_end_spike_db`, …); lint warns when no such paired `audio` check
exists (it does not verify the bounds themselves).
`showproof fix` respects it too: no dead-air cut, loudnorm aims at
−20 LUFS unless the claim's audio bounds say otherwise.

```json
{"type": "video-score", "path": "out/bouncing-ball.mp4",
 "min_score": 85, "profile": "sfx"}
```

## `diff`

Proves two images match, or that they visibly changed. Mean per-pixel
difference (0-255) is the max of luma diff and mean RGB channel diff
— an isoluminant red-to-green swap is a change, not a match —
alpha-aware (composited over black and white, so RGB hidden under
transparency does not count) and sampled across animation (a still
must match every sampled frame). Images are compared at the larger
side's sampled size (area-averaged downscale, recorded as
`sampled_dimensions`), so a thumbnail reference cannot hide the other
image's detail; EXIF orientation is applied to both. `identical` is
claimed only when the comparison ran at full size and, for
animations, every frame was compared and frame total, duration,
and loop count also agree (the same frames at 100x duration are
not identical, and a sampled match over 12 of 100 frames is not
identity). Leading data before either side's signature fails like
trailing data. Differing
colour metadata (PNG gAMA/cHRM/iCCP/sRGB/cICP, JPEG/WebP/TIFF/BMP
ICC, AVIF/HEIF `colr` — including a tagged file against an
untagged one across formats) fails the diff: the decoder ignores
it, colour-managed viewers do not. Differing pixel aspect
(non-square pixels: PNG `pHYs`, JFIF density, GIF aspect, TIFF
resolution, BMP ppm, AVIF `pasp`) fails the same way — one side
displays stretched — and is never `identical`; isotropic DPI
differences are print size, not shape, and keep identity.
Differing embedded thumbnails (EXIF/JFIF preview, including a
thumbnail against none) also fail and are never `identical`:
file managers show the preview, so identical main pixels with
different previews do not look the same. (A screenshot
baseline records `baseline_embedded_thumbnail_differs` without
failing — a capture has no preview, so a camera-JPEG baseline
would always differ there; the baseline claim is the main
image.)
Either side's container structure (APNG/WebP flag lies,
truncated PNG stream, missing terminator) fails as in `image`. Trailing data after either
image's logical end also fails, as does either side over the
64MiB image cap (ancillary-chunk padding is not proof; the cap
is enforced before hashing or decoding either side, and each
side's byte size is recorded). Two blank or
near-blank images fail a match claim (their match proves nothing
about content; a change claim between solid colours still passes
via its min bound). Trivial bounds are rejected: min bounds of 0,
and `max_mean_diff: 255` / `max_changed_fraction: 1` (alone or
together) unless paired with a positive min bound to prove a
change, or with `same_dimensions` as the only assertion. The amplified diff image is written into the bundle
under a name hashed from the input pair, so two diff checks never
overwrite each other's evidence; it is published atomically
(a planted symlink at that name is replaced, never followed),
its sha256 is taken from the bytes written, and its identity
is re-verified at the end of the run like the baseline diff's. Recorded: both paths and hashes,
mean/max diff, changed fraction, identical flag (same pixels at the
same dimensions), blank flags, both dimensions, animated flags,
frames compared, and each side's frame total/duration/loop.

| Field | Required | Default | Meaning |
|---|---|---|---|
| `before` | yes | — | Reference image path. |
| `after` | yes | — | Image under test. |
| `max_mean_diff` | no | `2.0` for a match claim; unbounded when a min bound is present | Fail above this mean diff (match/regression). |
| `min_mean_diff` | no | — | Fail below this mean diff (prove a change). |
| `max_changed_fraction` | no | — | Fail if more than this fraction (0–1) of pixels differ visibly (>16 levels). Catches a small region changing completely, which barely moves the mean. |
| `min_changed_fraction` | no | — | Fail if fewer than this fraction of pixels differ visibly (prove a real change, not a global tint shift). |
| `same_dimensions` | no | — | `true` fails if dimensions differ; `false` fails if they are the same. |
| `max_age_seconds` | no | — | Freshness limit on both `before` and `after` images. |

```json
{"type": "diff", "before": "evidence/before.png",
 "after": "evidence/after.png", "min_mean_diff": 5,
 "max_mean_diff": 80, "min_changed_fraction": 0.05,
 "max_changed_fraction": 0.9, "same_dimensions": true}
```

## `audio`

Proves an audio file (or a video's audio track) exists, lasts, and is
audible. One ffmpeg decode measures `astats` + `volumedetect` plus a
`loudnorm` measure pass. Duration bounds apply to the **decoded**
duration, not the container header (a truncated MP3 keeps its
header duration; a video's format duration is the video's, not its
audio track's), and audio that decodes materially shorter than its
container claims fails as truncated/corrupt. Duration is the audio's
own span: a track starting at t=5 in a 7s container is 2s of audio
(`audio_start_offset_s` is recorded, and taste windows include the
leading silence). A known audio extension must match the actual
container/codec (WAV named `.mp3` fails; video containers are
judged on container only, so a WAV named `.mp4`/`.mkv` fails
while a real video's track passes; playlist/MIDI/lyrics names
like `.m3u`/`.cue`/`.mid` are not audio data and always fail;
unknown extensions are not judged). Silent means: no audio
stream, or AC peak (sample peak with DC offset removed) at or below
-60 dB — pure DC offset is not sound, while LFE-only and
sub-second audio still count as audible even though their LUFS
reads `-inf`. Energy outside the 15Hz–17kHz audible band
(ultrasonic/infrasonic tones that meter loud) also fails as silent,
but quiet audible content under an out-of-band tone is still sound
— though it cannot pad `min_lufs`: when the full-band mean
collapses over 15 dB into the audible band, the bound must be
provable from the audible band alone, since K-weighting counts
ultrasonic energy nobody hears. DC encoded as AAC is silent too
(its priming step fools peak extremes and step ringing lifts the
audible-band mean, but the file's middle is constant: DC
dominance near 1 in every loud channel with no sustained AC
there is an offset; DC in one channel beside a quiet audible
tone in another is sound, not DC-only).
Audible-band mean, sustained-AC mean, stereo channel-difference
peak (dual mono reads ≈ -91 dB, true stereo near the channel
peak) and mono fold-down peak are recorded (antiphase
stereo or 5.1 fronts show mono peak ≈ -91 dB but are audible in
stereo, so it is evidence, not silence; fold-down is the plain
channel average for 2–64 channels). Ancillary payload (cover art,
metadata, junk chunks, trailing bytes) beyond a generous upper
bound on the streams' own bytes is capped at 64MiB, like image
ancillary chunks — the audio itself is not capped, so a long WAV
narration or a video's track stays legal, but a 70MiB cover on a
2s tone fails instead of riding into the evidence bundle whole. LUFS bounds on loud audio that loudnorm
gates to `-inf` (shorter than its 400ms block, or LFE-only) fail as
unmeasurable rather than passing or reading "too quiet"; the same
holds past 8 channels when loud content sits in channel positions
loudnorm does not weight (it weights only the first 5.1 positions,
so a full-scale tone in channel 16 otherwise passes `max_lufs`
unmeasured). Gated integrated loudness ignores silence by
definition — one loud burst in a mostly silent file can pass
`min_lufs`; pair it with `max_silence_ratio`.
NaN/Inf samples always fail (decoders render them as
full-scale noise). With several audio streams the
disposition-default stream a player plays is judged (an explicit
`audio_stream`, including `0`, wins); codec priming/padding
within 0.1s of the stream's edit-list span does not count as
playable duration. Clipping is the worst channel's ratio (measured per channel up
to 64 channels; past that the bound fails as unmeasurable) and is
level-independent: the peak's own 1 dB bucket counts alongside the
top bucket, so a hard-clipped waveform attenuated to -12 dB still
reads ≈0.56 instead of 0 (the peak bucket's excess over a pure
sine's ≈0.30 share, so quiet test tones still pass a tight bound;
lossy codecs smooth exact flat tops, so an encoded clipped master
can still read low). One brief decoy peak cannot hide a
flat-topped body either: with `max_clipped_ratio` set, per-0.25s
blocks measure pinned-at-peak sample excess
(`block_flat_excess_ratio`), so a square wave under a head click
still reads ≈0.67, and per-block crest factor
(`block_low_crest_ratio`, share of blocks under 1.5 dB crest)
catches the same body dithered with a whisper of noise, which
defeats exact pinned-at-peak counting (square/clipped/tanh
bodies read ≈0.96; a pure sine's crest is 3.1 dB). Per-channel peaks/means are recorded, so a dead channel in a
"stereo" file shows in the receipt. Past 64 channels ffmpeg cannot
negotiate a channel layout, so loudness/audible-band legs are
absent and their bounds fail as unmeasurable (plain audibility
still proves). Taste windows take the max
RMS across channels (up to 64), never a mono downmix (antiphase
stereo cancels in a downmix; 5.1 LFE vanishes from one), are
highpassed at 20Hz so DC/subsonic energy reads as the silence it
is, and are streamed window-by-window, so long files do not load
the whole decode into memory; past 10 hours of windows the
taste bounds fail as unmeasurable rather than exhausting RAM. Taste windows decode at 32kHz, so
silence/onset/ending bounds see content to ~16kHz — bells,
crickets, and glass above 8kHz count as sound and onsets, while
ultrasonic content still reads as silence. Spectral onset bands
come from the first eight channels, so an event in a 5.1 center
or surround channel over an L/R bed counts (past eight channels
an event over a bed can still hide from the spectral leg; the
broadband leg sees every channel). True peak is oversampled at
least 4x the source rate, including hi-res sources above 48kHz
where loudnorm's 192kHz resample alone would miss inter-sample
overs. The ending-energy bounds judge the
ending where the sound actually ends: trailing silent seconds
do not hide a finale/charge-up before a silent rest, and an
audible outro after a loud second-half gesture does not hide
one either — a finale standing ≥6 dB over the first half's
baseline with every later second ≥10 dB below it, or decaying
to that level in a staircase outro, is judged at
full excess whatever the outro's absolute level, and a
4-second charge-up rise (one dip second allowed) ending in
such an outro is judged by its own slope. The
baseline comes from the first two thirds of the audible span.
A slow-attack swell cut off abruptly (reversed hit, charge-up
gesture) counts as an event via its offset, since it has no onset
to count, and a same-band tick train over a bed sustained
past ~4s counts in full instead of grouping as sub-pulses
(birdsong/cricket bursts stay grouped). Known limits: a constant-level pitch-rise charge-up is invisible
to the loudness spike/slope bounds, a sustained loud ending
occupying the last ~45% of the audible span reads as the body's
own level (spike ≈ 0), discrete echoes count as onsets, a
soft sustained bed start counts as one onset (a speed-following
bed's edge is an audible gesture; it can occasionally
double-count on its own band fluctuation), and density/silence
bounds judge the whole file, so a wall-to-wall burst diluted
by a long silent tail passes the averages — the receipt shows
`leading_silence_s`/`trailing_silence_s` and
`max_events_in_5s`; pair `max_duration`.
Recorded: bytes, sha256, decoded + container duration, start offset,
container format, codec, sample format / bit depth,
sample rate, channels/layout, judged audio stream (ordinal, absolute
index, is-default) and stream count, mean/max volume
dB, sample/AC peak, integrated LUFS, loudness range (LRA), true
peak, DC offset +
dominance (worst + least-dominated loud channel), clipped +
flat-top ratio (per-block pinned excess when the bound is set),
per-channel peaks/means,
ancillary payload estimate, NaN/Inf sample
counts, audible-band + sustained-AC means, mono fold-down and
channel-difference peaks, silent flag.

| Field | Required | Default | Meaning |
|---|---|---|---|
| `path` | yes | — | Audio or video path. |
| `min_duration` / `max_duration` | no | — | Decoded-duration bounds in seconds. |
| `not_silent` | no | `true` | Fail silent/inaudible audio (AC peak ≤ -60 dB or out-of-band-only energy). |
| `min_lufs` / `max_lufs` | no | — | Integrated loudness bounds (feeds sit near -14 LUFS). |
| `max_true_peak_db` | no | — | True-peak ceiling in dBTP, inter-sample overs included (try `-1`). |
| `max_dc_offset` | no | — | Max per-channel DC offset, fraction of full scale (clean ≈ 0; try `0.01`). |
| `max_clipped_ratio` | no | — | Max worst-channel fraction of samples in the top 1 dB bucket, the peak-bucket excess over a pure sine's ≈0.30 share, the per-block pinned-at-peak excess, or the per-block low-crest share (hard clipping ≈ 0.7–1.0 at any level, pure sine ≈ 0, normal master ≈ 0; neither a decoy peak nor dither noise can hide a flat-topped body). |
| `audio_stream` | no | default stream | Which audio stream to check, 0-based among audio streams; default is the disposition-default stream players play, else the first. |
| `audio_codec` | no | — | Allowed codec name(s), e.g. `"opus"` or `["mp3", "aac"]`. |
| `channels` | no | — | Exact channel count (1 mono, 2 stereo, 6 for 5.1). |
| `sample_rate` | no | — | Exact sample rate in Hz (Opus always probes as 48000). |
| `max_events_per_second` | no | — | Forced-SFX proxy: sound onsets/sec cap (calm SFX-only ≲2; onsets count notes/pops, including events over a continuous bed via per-band spectral contrast). |
| `min_silence_ratio` / `max_silence_ratio` | no | — | Fraction of 50ms windows below -45 dBFS (breathing room / sound actually present). |
| `max_end_spike_db` | no | — | Ending energy (last ~1/7 of the audible span; trailing silence trimmed) vs the loud-second baseline of the first two thirds (median of its loudest seconds, so a normal event ending a sparse track is not a finale); catches forced finales, including one ending before a silent rest or behind an audible or staircase-decay outro at any level (calm ≲0 dB, charge-up ≈30 dB). Try `6`. |
| `max_tail_slope_db_per_second` | no | — | Loudness rise over the last quarter (of the file, and of the audible span when that quarter is continuous sound), plus a 4-second rise (one dip allowed) ending in a ≥10 dB-quieter or staircase outro; catches charge-up swells, including one disguised by an audible outro. Try `1.0`. |
| `min_motion_correlation` | no | — | Video only: loudness arc vs frame-diff motion arc correlation (-1..1). |
| `timeout` | no | `300` | Analysis timeout in seconds. |
| `max_age_seconds` | no | — | Freshness limit. |

```json
{"type": "audio", "path": "out/voiceover.mp3", "min_duration": 55,
 "not_silent": true, "min_lufs": -20, "max_lufs": -10,
 "max_true_peak_db": -1, "max_dc_offset": 0.01,
 "audio_codec": "mp3", "channels": 2, "sample_rate": 48000}
```

## `url`

Fetches a URL and proves status and body content. Follows redirects
(the chain is recorded — only hops actually taken; a loop, a
redirect to a non-http(s) URL, an https→http downgrade, or
conflicting duplicate `Location` headers, or an ambiguous
`Location` form a browser reads as a different origin
(`http:host/path`, `///host/path`) fail — assert a redirect
itself with `follow_redirects: false`); method rewriting follows
the fetch spec (303 turns non-GET/HEAD into GET, 301/302 turn POST
into GET, 307/308 and every other combination preserve the method;
no body is ever sent, so there is nothing to replay). Informational
1xx responses (103 Early Hints and friends) are skipped to the
final response; 101 stays final, and a flood of 1xx responses
with no final response fails instead of judging an interim
status. A redirect target with an invalid authority (bad or
zero port, missing/whitespace host) is refused, never fetched
at the default port. A redirect is followed on its headers:
its body is closed unread, never drained, so a huge or
trickling redirect body cannot hold the check open. A 204/205
response carrying actual content bytes fails closed (a fetch
client's body there is null, whatever the server sent; a
genuinely empty 204/205 stays honest), and chunked 304/101
bytes are not quoted as a body excerpt. Meta-refresh, a `Refresh`
header, and JavaScript navigation are not followed — the raw
body is judged. A malformed response header line (space before
the colon, no colon, control bytes in a status/header line)
fails closed: the parser drops or re-splits it and every header
after it, so the judged response would not be the served one.
Chunked trailers count as final-response headers for
`expect_headers`/`not_expect_headers` (a malformed trailer line
fails closed, and trailers past the read cap are unverifiable);
framing/representation fields in trailers (`Content-Encoding`,
`Content-Type`, `Content-Length`, `Transfer-Encoding`) fail
closed — browsers ignore them there, so the judged body would
not be the served one.
Dot segments in the claimed URL are removed the way a browser
removes them (`/a/../echo` and `/%2e%2e/echo` fetch `/echo`;
percent-encoding, query order, and the fragment — never sent —
are otherwise preserved), the default port is dropped and an
empty path spelled `/`, matching the browser URL serialization
`final_url` and the redirect chain record; a hop fetched with
redirect-minted userinfo shows `***@` in the chain, so an
authenticated landing page is visible in the receipt. A redirect `Location` with no fragment inherits the request
URL's fragment, as in a browser. Session
cookies set on a redirect are carried to its target, domain-scoped,
with browser prefix rules enforced (`__Host-` requires `Secure` +
`Path=/` + no `Domain`, `__Secure-` requires `Secure`,
`SameSite=None` requires `Secure`, `Partitioned` requires
`Secure` + `SameSite=None`, and a
`Domain` attribute on an IP host must name that exact address —
cookies a browser would drop are not carried here either; attributes a browser ignores —
`Path` without a leading slash, `Max-Age=abc`, empty `Domain` —
fall back the way a browser falls back instead of storing a
cookie that is never returned);
`Domain=localhost` cookies come back to localhost, a `Secure`
cookie set over `http://localhost`/`127.0.0.1` is carried like
a browser carries it (loopback is a trustworthy origin; other
http hosts keep the https-only rule), and a cookie
deleted (`Max-Age=0`) or scoped out by path on a later hop is
not carried onward.
429/503 responses are not retried and `Retry-After` is not obeyed:
one fetch, judged as answered (assert it with `expect_headers`).
An `Alt-Svc` header is recorded, not followed; HTTP/2 is not
spoken, so an HTTP/2-style status line fails as a protocol error. Reads at most 512 KB of body (gzip/deflate decoded
with stream integrity verified, repeated `Content-Encoding` headers
fully decoded, Content-Type charset honoured the way a browser
reads the label (`iso-8859-1`/`us-ascii` mean windows-1252,
`shift_jis` the cp932 superset), a byte-order mark outranking
the header, an XML declaration's `encoding` honoured for XML
types, and an HTML `<meta charset>` prescanned when the header
names none — comments skipped, first 1024 bytes, like a
browser — parameters are parsed quote-aware, so
`boundary="charset=iso-8859-1"` is not a charset and a
single-quoted or RFC 2231 `charset*=` value is not one either,
as in a browser, and an unrecognized label (`charset=bogus`,
`utf-7`, `latin-1`, `utf-32` — labels are the WHATWG list,
not whatever Python's codec registry knows, and the
replacement encoding `iso-2022-kr` reads as U+FFFD) does not
end sniffing — the meta prescan still runs,
skipping unrecognized metas, and only a real `charset`
attribute or `http-equiv` declaration counts, not prose
mentioning `charset=`; a JSON body's `charset` parameter is
ignored (JSON is UTF-8); a missing, empty, or invalid
`Content-Type` is MIME-sniffed like a browser navigation
(HTML/XML patterns, recorded as `sniffed_content_type`,
blocked by `X-Content-Type-Options: nosniff`) — conflicting
duplicate `Content-Type` headers
(formatting-only duplicates are one type) or duplicate
`charset` parameters refused; a truncated or incompletely framed
body fails as unverifiable, as does inexact `Transfer-Encoding`
spelling (`chunked ` with a trailing space is not decoded as
chunked by the fetcher) or chunked framing carrying a
`Content-Length` too; `Transfer-Encoding: identity` is the
absence of a transform and is judged under `Content-Length`
framing). `contains`/`not_contains` search the raw body text
(comments and scripts included), not visible page text, and
also the text a consumer decodes from it: JSON string values
unescaped (`"SECR\u0045T"` in an `application/json` or `+json`
body reads SECRET to every API client, duplicate-key values
included) and HTML/XML entities
decoded (`&#83;ECRET` renders SECRET) — a forbidden needle
cannot hide behind an escape, and a needle only present
decoded satisfies `contains`. Search uses
the same normalization as `text` (SGR stripped for both; the
forbidden search also strips ANSI/control splitters and folds
lookalikes and whitespace variants), and cannot
be verified on HEAD/304/1xx responses, which carry no body this
check can judge, and `not_contains` cannot be verified on a 206
partial-content slice (the unserved ranges are invisible).
`timeout` is a total deadline including the body
download, so a drip-feed server cannot hold the check open.
Sensitive headers (`Authorization`, `Cookie`, API keys,
`X-Key`, `Signature`, …) are
stripped when a redirect crosses origins, so credentials never leak
to a redirect target. The operator's environment proxy is honoured
(`http_proxy`/`HTTP_PROXY`, `https_proxy`/`HTTPS_PROXY`,
`all_proxy`/`ALL_PROXY` fallback; lowercase wins, an empty value
disables proxying for that scheme, uppercase `HTTP_PROXY` is
ignored under CGI), with `no_proxy`/`NO_PROXY` bypasses (domain
suffix, `*.domain`, `host:port`, CIDR, `*`; loopback targets are
always direct) — networks with no direct egress fetch through the
proxy like curl does, TLS SNI/certificate hostname still naming
the claimed target, never the proxy. Proxy credentials from the
environment go only to the proxy and are scrubbed from the
receipt; evidence records at most `env_proxy: true`, never the
proxy address. In safe mode (`--no-commands`) the target is still
resolved and validated locally first and the proxy is asked only
for the pinned validated address (CONNECT/absolute-form with the
IP), so it cannot reach a private target for the claim; a name
with no locally validated public address (for example split-DNS
or fake-IP answers) is refused before the proxy is contacted
rather than handed over to resolve unverified. Citation fetches
inherit all of this through the `url` check. Bidi/control characters in the claimed
URL are percent-encoded in the receipt, as fetched, so they
cannot reorder how the recorded URL reads. URL userinfo (`http://user:pass@host/`) is sent
as Basic auth; userinfo, sensitive query/fragment/path parameters
(`?api_key=***` `#access_token=***` `;jsessionid=***`), and any
credential a server echoes back (token parts, cookie/`Set-Cookie`
values, passwords — in any header, in any case) are scrubbed from
the receipt; sensitive response headers asserted with
`expect_headers` are recorded redacted by name. Recorded: method, status, final URL, redirect chain,
content type/encoding, wire bytes read, body excerpt, and the names
(never values) of any claim request headers, so a Host override or
preview header is visible in the receipt.

| Field | Required | Default | Meaning |
|---|---|---|---|
| `url` | yes | — | URL to fetch. |
| `expect_status` | no | `200` | Exact HTTP status, a status class (`"2xx"`), or a list of exact statuses (`[200, 204]`). |
| `expect_headers` | no | — | Map of final-response header names to exact values (names case-insensitive, values trimmed, any duplicate may match). Observed claimed headers are recorded in evidence, credential values scrubbed. |
| `not_expect_headers` | no | — | List of final-response header names that must be absent. |
| `contains` | no | — | Text the body must contain. |
| `not_contains` | no | — | Text the body must not contain. |
| `timeout` | no | `15` | Seconds. |
| `headers` | no | — | Extra request headers as a map. Names must be HTTP tokens, values latin-1 text without control characters (obs-text like `café` is fine); framing headers (`Content-Length`, `Transfer-Encoding`, `Connection` — the fetcher always sends `Connection: close`) and a malformed `Host` are refused before fetching. |
| `headers_from_env` | no | — | Secret request headers by environment reference: map of header name to ENV_VAR_NAME. The value is read from the environment at fetch time and never appears in the claim or receipt (names and variable names are recorded); an unset variable FAILs before fetching. A header also set in `headers` is refused. Lint steers literal secret headers here. |
| `json_assertions` | no | — | Assertions over the parsed JSON response body: a list (max 100) of `{path, equals/contains/type/exists}`. `path` is a dot path (`user.name`, `items.0.id`, `""` = whole document). `equals` is exact deep equality (bool never equals a number), `contains` is substring for strings, membership for arrays, subset for objects, `type` is one of string/number/integer/boolean/object/array/null, `exists: false` asserts absence and cannot combine with a value assertion. Strict parsing (duplicate keys and non-finite numbers FAIL); a truncated, partial (206), HEAD, or undecodable body FAILs closed. Observed values are recorded evidence-capped, credential-named paths masked. |
| `method` | no | `GET` | HTTP method (case-normalized, hyphenated verbs like `M-SEARCH` allowed; `CONNECT` is refused — it opens a tunnel, not a page). |
| `follow_redirects` | no | `true` | `false` asserts the redirect itself (`expect_status: 302`, `Location` recorded). |

```json
{"type": "url", "url": "http://localhost:8000/", "expect_status": 200,
 "contains": "Pricing"}
```

API endpoint proof — status, header subset, and JSON body data,
with the credential supplied by environment reference:

```json
{"type": "url", "url": "http://localhost:8000/api/user",
 "expect_status": 200,
 "expect_headers": {"X-Api-Version": "3"},
 "headers_from_env": {"Authorization": "API_TOKEN"},
 "json_assertions": [
   {"path": "user.name", "equals": "Ada"},
   {"path": "user.id", "type": "integer"},
   {"path": "user.roles", "contains": "admin"}]}
```

## `json`

Proves a JSON file (or inline data) parses and a value is what was
claimed. `key` is a dot path; numeric parts index into lists
(`items.0.name`, negative indexes allowed), and `\.` addresses a key
that literally contains a dot (`"a\\.b"` in JSON). Parsing is strict:
duplicate keys, `NaN`/`Infinity`, numbers overflowing to infinity,
numbers underflowing to zero (`1e-999` is not `0`), and numbers
losing precision as floats (`1.0000000000000001` is not `1`;
`9007199254740993.0` is not `9007199254740992`) fail, and
`equals`/`contains` never match `true` against `1` at any depth
and compare correctly at any nesting depth.
String `contains` is text search (line endings, unicode composition,
invisible characters, and SGR colour codes normalize, as in
`text`); list membership
and object keys are exact. `not_contains` also folds lookalike
spellings (homoglyphs, fullwidth, ligatures) and strips ANSI/
control splitters, raw and parsed, so a unicode-escaped colour
code (`"SE\u001b[31mCRET"`) cannot split the forbidden needle. A bare check on `null`/`{}`/`[]`/`""`
fails as a stub — assert a key/value, or `equals` if emptiness is
the claim. A UTF-8/16/32 BOM is honoured. Recorded: path, bytes,
top-level type, key, observed value.

| Field | Required | Default | Meaning |
|---|---|---|---|
| `path` | one of `path`/`data` | — | JSON file path. |
| `data` | one of `path`/`data` | — | Inline JSON string or value. |
| `key` | no | whole document | Dot path to the value under test. |
| `equals` | no | — | Exact value required. Inline (API/MCP) `equals`/`contains`/`data` must be JSON values (string keys only): a Python set/bytes/tuple/object can never equal JSON evidence and is a claim error. |
| `contains` | no | — | Substring (string value), member (list), or key (object). A list of needles must all hold; to probe a list member that is itself a list, nest it (`[[1, 2]]`). |
| `not_contains` | no | — | Forbidden text anywhere in the file, raw, unicode-escaped in parsed keys/values, or lookalike-spelled. |
| `exists` | no | `true` | Requires `key`: set `false` to prove the key is absent. Cannot combine with `equals`/`contains`. |

```json
{"type": "json", "path": "reports/q4-data.json", "key": "revenue.total",
 "equals": 128400}
```

## `text`

Proves text content: a file, or an inline string. Recorded: length,
content length, excerpt, regex result. `contains`/`not_contains`
match on search-normalized text: line endings (CRLF/CR become LF),
unicode composition (NFC), invisible format characters removed,
and SGR colour codes removed (zero-width display noise, as in
command output; a needle that is only colour codes is trivial
and rejected) — a forbidden needle cannot hide behind CRLF,
decomposition, a zero-width character (`T\u200bODO` is TODO), or
a colour code (`SE` + ESC`[31m` + `CRET` is SECRET).
`not_contains` goes further, because joining text there can only
fake a FAIL, never a PASS: it strips every ANSI sequence (erase/
cursor CSI, OSC hyperlink/title strings, charset designations,
C1 spellings) and control character, folds lookalike spellings
(Cyrillic/Greek/Armenian/Coptic/Cherokee homoglyphs, fullwidth,
mathematical/circled/squared/small-cap forms, ligatures,
typographic slash/minus), and folds whitespace variants (tab,
LF, VT, FF, NEL, ogham and line/paragraph separators, NBSP and
other unicode spaces) onto a needle's space, so a line-wrapped
or tab-spelled placeholder still FAILs. A bidi override is
searched in both displayed and logical order, so neither
`"\u202eTERCES"` (displays SECRET) nor `"SE\u202eCRET"` (the
logical string a consumer reads) slips a forbidden needle
past — and a bidi override inside the needle itself is
searched under both of its readings, so an invisible
character in the needle cannot rewrite the gate. A word
broken at a soft hyphen or hyphen across any line break
(LF, FF, VT, NEL, line/paragraph separator), with invisible
characters around the break, reads as one word; enclosing
combining marks (keycap/circle/square) decorate a letter
without changing it, and a braille blank folds like a
space. It stays case-sensitive
and accent-sensitive (list the variants), whitespace run length
is content (a double space is not a single space), and
`contains` stays exact-spelling apart from the normalization
above: it never joins across an erase sequence and keeps tab/
NBSP distinct from a space. The file must actually be text: binary magic
(PDF/zip/PNG/JPEG/GIF), NUL bytes outside a UTF-16/32 BOM, and
bytes that do not strictly decode as UTF-8 (or the BOM-declared
UTF-16/32) fail — convert latin-1/Shift-JIS deliverables to UTF-8.
`regex` matches on the same search-normalized text in a child
process with a 5s timeout, so a catastrophic pattern fails instead
of hanging; a match of only whitespace/invisible characters or
only ANSI escape sequences proves nothing. An empty,
whitespace-only, invisible-only, or colour-code-only file
fails as a blank deliverable (`min_length: 0` claims emptiness
explicitly).

| Field | Required | Default | Meaning |
|---|---|---|---|
| `path` | one of `path`/`text` | — | Text file path. |
| `text` | one of `path`/`text` | — | Inline text under test. |
| `contains` | no | — | Required substrings. |
| `not_contains` | no | — | Forbidden substrings. |
| `regex` | no | — | Regular expression, multiline mode. |
| `min_length` | no | — | Minimum content characters, grapheme-ish: combining marks, invisible/format characters, control bytes, ANSI escape sequences (parameter bytes included), private-use/unassigned/filler codepoints do not count, a ZWJ emoji sequence and a flag pair count once, CRLF counts once. Whitespace counts. |
| `citations` | no | — | Citation proof (see below). Requires `path`; inline text cannot carry citations. |

`citations` proves a research document's sources are real, on both
`text` and `document` checks. `"citations": true` requires at least
one cited URL and every unique cited URL resolving with HTTP 2xx
after redirects. Cited URLs are extracted from markdown links,
reference definitions, HTML `href`s, autolinks and bare URLs;
only visible citations count — unused reference/footnote
definitions, HTML/markdown comments, hidden elements, image
embeds and URLs inside code fences/spans do not, and spelling
variants of one source (http/https, `www.`, trailing slash,
tracking parameters) count once toward `min`; more
than 50 unique citations FAILs closed rather than verifying a
prefix. Each URL is fetched through the `url` check itself, so
SSRF safe-mode (`--no-commands` blocks loopback/private targets),
the 512KB body cap and the total timeout are inherited. The object
form tunes it: `{"min": 3, "timeout": 10, "expect_status": "2xx",
"quotes": [{"url": "https://...", "quote": "exact text"}]}`.
`min` (1–50, default 1) is the fewest citations allowed — a
document citing fewer FAILs as unsourced. Each `quotes` entry
asserts the quoted text actually appears on that cited page
(HTML entities decoded, same search normalization as `contains`),
so a fabricated or paraphrased quote FAILs even when the link is
live; the quote's `url` must be cited in the document. A dead
link, wrong status, or blocked target FAILs naming the citation.
Reachable-only citations prove the links live, not that they
support the claims — lint warns until quotes pin the load-bearing
ones. Evidence records `citations: {found, min, verified, urls:
[{url, ok, status, final_url?, quotes?}], quotes_checked?}` with
URLs redacted like `url` evidence.
| `sections` | no | — | Required section headings, in order (markdown ATX/setext or standalone heading lines; numbering/case ignored), each with body text before the next claimed section — heading-only and table-of-contents entries FAIL. |
| `title` / `require_title` | no | — | Exact title (first title heading/opening line), or any real title present. |
| `min_words` | no | — | Minimum visible words outside fenced code blocks; repeated-token padding (under one distinct word per 20 claimed, floors ≥50) FAILs. Evidence: `word_count`, `unique_word_count`. |
| `no_placeholders` | no | — | No TODO/TBD/TBC/FIXME/REPLACE_ME/lorem/XXX/`[insert ...]`/`{{...}}`/fill-in blanks/`insert figure`/standalone `Coming soon` remains (lookalike spellings folded). |
| `allow_placeholders_in_code` | no | `false` | Exempt placeholders in fenced/inline code (quoted examples). Needs `no_placeholders`. |
| `min_tables` / `tables_non_empty` | no | — | At least N tables (markdown pipe or tab-separated); every table has a data row with a non-empty cell. |

```json
{"type": "text", "path": "reports/q4.md", "contains": "## Summary",
 "regex": "Revenue.*\\$[0-9]"}
```

```json
{"type": "document", "path": "reports/research.md",
 "title": "Measured rates in field trials",
 "sections": ["Findings", "Sources"],
 "contains": ["The measured rate doubled under treatment"],
 "min_length": 3000, "min_words": 800,
 "no_placeholders": true,
 "citations": {"min": 3, "quotes": [
   {"url": "https://REPLACE_ME_SOURCE_URL",
    "quote": "The measured rate was 42 units"}]}}
```

## `document`

Proves a document deliverable — PDF, DOCX, XLSX, Markdown, or plain
text — actually contains the claimed content. Text is extracted, never
matched against raw bytes: PDF via `pdftotext` when present, else a
minimal built-in parser (FlateDecode streams, Tj/TJ strings, page-tree
count); DOCX/XLSX via zip+XML; MD/TXT read directly. Recorded: bytes,
sha256, format, pages, extraction method, text length, excerpt, and a
bundle copy. XLSX also records sheet count.

| Field | Required | Default | Meaning |
|---|---|---|---|
| `path` | yes | — | Document path; format from extension (`.pdf`, `.docx`, `.xlsx`, `.md`, `.markdown`, `.txt`, `.text`). |
| `contains` | no | — | Text the extracted document text must contain. |
| `not_contains` | no | — | Forbidden text (e.g. `TODO`, `Lorem ipsum`). |
| `regex` | no | — | Regular expression over extracted text, multiline. |
| `pages` | no | — | Exact page count. |
| `min_pages` / `max_pages` | no | — | Page-count bounds. |
| `min_length` | no | — | Minimum extracted-text content characters (same grapheme-ish counting as `text`), over unique content: a repeated long sentence/line counts once, so copying one paragraph cannot pad a stub past the bound (evidence: `unique_content_length`, `duplicate_content_excluded`). Short repeated headings/labels still count each time. |
| `citations` | no | — | Citation proof over the extracted text: every cited URL must resolve, quotes must appear on their cited page (see `text`). |
| `consistent_values` | no | — | Numbers-consistency across files: a list (max 50) of `{label, files, pattern?, value?}`. The same named value must agree in this document and every file in `files` (max 20; document formats extract as above, other files read as capped plain text, so README/site/report sources work). Without `pattern`, the labelled number is extracted (`Price: $1,000`, `"price": 1000`, prose `Revenue was $128,400` / `Diameter (km): 139,820` / `Revenue — 128,400` / `approximately`, accounting negatives `(1,234)`, shorthand `128.4k` and exponent `1.284e5` scaled, a table row `| Price | 1000 |` or `| Jupiter | Diameter | 139,821 |`, and duplicate-format parentheticals `1000 km (1,001 km)` / `128400 (128,401)` — so hand-typed table drift and hidden second figures FAIL as ambiguous); `pattern` is a regex with exactly one capture group for the value, for dates/versions/text. `value` pins the expected figure. Formatting variants agree (`$1,000` = `1000` = `1 000` = `1000.00`, `50%` = `50`, `v1.2.3` = `1.2.3`), and a duplicate-format repeat must agree too (`139820 km (139,821 km)` FAILs as ambiguous); a large value shown ungrouped in a source (`139820`, `4495 km`) still passes but records a `formatting_warnings` entry in evidence naming the grouped display form, and lint warns on ungrouped large numbers in claim-pinned UI/report text (`contains`/`require_text`); a missing label, two different values in one file, a missing/binary source, or a mismatch FAILs with each file's value in the evidence. |
| `table_data` | no | — | Table-data consistency: a list (max 20) of `{data, key_column?, table_key?, columns?, ignore_columns?, tolerance?, relative_tolerance?, decimals?, allow_subset?, format?}`. Every numeric cell of the matching markdown pipe or tab-separated table (the extracted DOCX/PDF shape; `~139,820` and footnote-marked cells state their figure) must agree with the csv/json/jsonl `data` file row/column it shows. Rows match by `key_column` (default first data column; table key header is `table_key`, else a header matching the key column, else the first table column when its values are data keys). `columns` maps table headers to data columns; unmapped headers auto-match by normalized name with units ignored (`Orbital period (days)` = `orbital_period_days`). Rounding is stated in the claim: exact by default, `tolerance` absolute, `relative_tolerance` proportional, or `decimals` for values rounded to that many places (half a unit in the last place; not both `decimals` and `tolerance`). A cell beyond tolerance FAILs naming row, column, table value and data value; a numeric table column matching no data column FAILs unless listed in `ignore_columns`, a table row not in the data FAILs, omitted data rows FAIL unless `allow_subset: true`, and duplicate keys FAIL. Evidence records columns mapped, rows/cells checked, tolerance, and mismatches. |
| `sections` | no | — | Required section headings, in order (markdown ATX/setext or standalone heading lines; numbering/case ignored), each with body text before the next claimed section — heading-only and table-of-contents entries FAIL. |
| `title` / `require_title` | no | — | Exact title (first title heading/opening line), or any real title present. |
| `min_words` | no | — | Minimum visible words outside fenced code blocks; repeated-token padding (under one distinct word per 20 claimed, floors ≥50) FAILs. Evidence: `word_count`, `unique_word_count`. |
| `no_placeholders` | no | — | No TODO/TBD/TBC/FIXME/REPLACE_ME/lorem/XXX/`[insert ...]`/`{{...}}`/fill-in blanks/`insert figure`/standalone `Coming soon` remains (lookalike spellings folded). |
| `allow_placeholders_in_code` | no | `false` | Exempt placeholders in fenced/inline code (quoted examples). Needs `no_placeholders`. |
| `min_tables` / `tables_non_empty` | no | — | At least N tables (markdown pipe or tab-separated); every table has a data row with a non-empty cell. |
| `max_age_seconds` | no | — | Freshness limit; stale document FAILS. |

Page counts are only proven when actually known: PDF page tree, or
DOCX `docProps/app.xml` metadata. For XLSX/MD/TXT (and DOCX without
metadata) a page bound FAILS as unverifiable rather than guessing.
Note the DOCX count is Word's own metadata, not a rendered page
count — it can be stale or hand-edited, so treat DOCX `min_pages` as
weaker proof than PDF page bounds; two different `Pages` values in
`app.xml` are ambiguous metadata and count as unknown, as is a
count beyond a generous plausibility bound from the package's
text/paragraphs/breaks/drawings (a one-line DOCX declaring
`Pages=999999` proves nothing). Display transforms extract as
displayed: DOCX `w:caps`/`w:smallCaps` runs and DrawingML
`cap="all"`/`"small"` shape text read uppercase, and markdown
character references decode as a renderer shows them
(`&#83;ECRET` is `SECRET`; code spans/fences stay verbatim). An
XLSX workbook setting `fullCalcOnLoad` with formula cells is
refused by name: the reader recomputes on open, so cached values
are not the displayed text. Only the
extensions in the table are documents: `.odt`, `.rtf`, `.epub`, and
every other extension are refused by name. A fake document fails
too: a text
file renamed `.pdf`, a zip that is not really DOCX/XLSX (an archive,
ODT, or EPUB renamed `.docx`/`.xlsx` included), a corrupted zip
(truncated, bad CRC), corrupt XML,
or an empty document is rejected (a blank DOCX cannot prove page
bounds from metadata alone). A scanned-image PDF with no text
layer can still prove page bounds but fails `contains`, and
`not_contains` on it FAILs as unproven — absence from an empty text
layer is not absence from the page image. PDF metadata (`/Title`,
XMP) never counts as page text, and neither do deleted DOCX
revisions, unused XLSX shared strings, or hidden sheets. The same
rule covers the next layer of hidden text: superseded
incremental-update PDF revisions, fake objects planted inside
embedded-file streams, orphan streams no page references, streams
whose declared filter lies, vanish/hidden DOCX runs (direct, via
style/default style, or via `docDefaults`), orphan header/footnote
parts no section or body reference displays, first-page headers
without `w:titlePg` and even-page headers without
`w:evenAndOddHeaders` (Word never displays them), footnotes
referenced only from a deleted/hidden run, PDF optional-content
layers the default configuration turns off, decoy main parts next
to the package relationship target, foreign-namespace XML posing
as Word/Excel markup, a DOCTYPE in an Office XML part in any
encoding (UTF-16 included — entities never expand into the text),
hidden or manually collapsed (zero-height/zero-width) XLSX
rows/columns, phonetic-guide text, cells hidden by their
number-format section (`;;;`, `;;0`, `[<=100];0`, ...) or coloured
invisible by it (`[White]General`, `[Color 2]0`), and a binary
format (PDF/zip/image magic) wearing a `.md`/`.txt` extension.
Boolean XLSX cells read as `TRUE`/`FALSE`, and an error cell must
carry a real error code. Ambiguous packages — duplicate
relationship/style/note/sheet/cell identities or two
`officeDocument` parts — are refused rather than guessed. Only
the branch Word displays counts in DOCX `mc:AlternateContent`:
the first `mc:Choice` whose `Requires` namespaces Word
understands (resolved through the part's own prefix bindings),
else the `mc:Fallback`. When the PDF catalog page tree is
readable, only its leaves are pages — orphan `/Type /Page`
dictionaries outside the tree neither count toward page bounds
nor contribute text, and a page listed twice in `/Kids` is two
pages. PDF form XObjects resolve in the invoking page/form's own
`/Resources` scope — a same-named form on another page is not
displayed here, a form's own resources shadow the page's, and a
recursive form extracts once. DOCX textbox/shape text Word
displays (`w:txbxContent` under DrawingML/VML wrappers, DrawingML
`a:t` in a drawing) is extracted, displayed
`mc:AlternateContent` branch only, as is displayed SmartArt
node text and chart text from the part the drawing
references — chart titles plus the series-name/category/
data-label values the legend, category axis, or data labels
display from the chart caches (a deleted axis, an
auto-deleted chart title, and a series name with no legend
or data-label flag display nothing) (an orphan diagram/chart part, or one referenced
only from a deleted/vanish branch, proves nothing; a displayed
reference to a missing or wrong-type part is refused, and a
`cNvPr hidden="1"` shape displays nothing); headers/footers
extract after body text, then notes. XLSX cells extract in address order (row,
then column), not XML storage order, and sheets in workbook
order. Plain text is read as a terminal renders it: ANSI escape
sequences are removed (a colour code splitting a forbidden word
does not hide it, an OSC hyperlink target — C1 U+009D spelling
included — is not displayed text), SGR-concealed text (`ESC[8m`)
is excluded, and erase-in-line/display (`ESC[2K`, `ESC[2J`)
removes what it erases; cursor-motion overwriting is not
modelled. Markdown YAML/TOML front matter is metadata, not
body text, and hidden raw HTML in markdown (comments,
script/style/template, `hidden`/`display:none` elements
(inline style or a simple `<style>`-block class/id/tag rule;
`opacity:0%`, `scale(0)`, off-screen positioning, clipping,
and near-white/alpha-0 colours in any spelling count too),
closed `<details>` content beyond its summary, hidden
inputs, meta tags) is not rendered text — fenced and
inline code keep everything verbatim, and link targets stay
(the markdown source is the document). A whole HTML document
wearing a `.md`/`.txt` extension is refused, like RTF-in-`.txt`. DOCX runs
scaled to 0% width (`w:w`) or set in a symbol font
(Wingdings/Symbol/...), and XLSX cells/rich-text runs in a
symbol font, do not count as the letters stored in them;
`w:szCs` size 0 hides only complex-script characters and
`w:sz` size 0 only the rest. DOCX `w:altChunk` content (HTML/MHTML/text/nested
DOCX) extracts (HTML head/script/style/template/noscript,
comments, and provably hidden elements excluded); external
chunks are refused. Generated list labels extract as rendered:
DOCX numbering labels (`w:lvlText`, direct/style/`numStyleLink`
numbering, counters and restarts) and DrawingML shape bullets
(`a:buChar`/`a:buAutoNum`, `lstStyle` inheritance). A dirty
DOCX field or `w:updateFields` regenerates field results on
open, so a non-page-number field is refused by name (the
`fullCalcOnLoad` twin, which also refuses a formula-linked
chart cache); `INCLUDETEXT`/`LINK` fields display another
file and are refused like subdocuments. XLSX printed
header/footer text (first/even headers only when the sheet
enables them) and drawing textbox/chart (rich-text and linked
title cache)/SmartArt
text and legacy VML form-control captions extract, only from
parts the sheet/drawing actually references, as do PDF
annotation appearance, FreeText, and
generated field text on both extraction paths — as the reader
paints it: `NeedAppearances` regenerates widget appearances
from the field value instead of painting the stale stream, a
choice field paints its `/Opt` display strings rather than the
export `/V` (combo box: the selected one; list box: every
option), a password field paints asterisks, a pushbutton its
`/MK /CA` caption, and the AcroForm `/DA` is the inherited
default appearance (invisible/hidden/no-view annotations and
sticky-note/link contents do not count). DOCX notes referenced
from a displayed header/footer or another displayed note
extract like body-referenced ones, and a tracked-deleted
paragraph mark merges its paragraph with the next, as the
final revision view shows. A forbidden word hyphenated across
a line/page break is caught in its U+2010/U+2011/U+2212 and
soft-hyphen spellings too, blank lines and NBSP around the
break included, as is a compound broken at its own hyphen;
the minimal PDF parser decodes ToUnicode/CID/Differences
glyph codes in font scope and refuses visible text it
cannot decode provably. Not extracted (so `not_contains`
does not cover them): DOCX/XLSX comments, field codes and
hyperlink targets, image alt text, XLSX defined names and
data-validation messages, and formula results with no cached
value (cached values count). Sheet tab names are visible
text. Layout-positioned DOCX text (huge indent/position) still
counts; layout is not modelled. A macro/ActiveX part
(`vbaProject.bin`, an `activeX/` part) in a `.docx`/`.xlsx`,
a displayed DOCX subdocument reference or ActiveX control,
and a PDF whose text is generated at open time (an XFA form,
document-level JavaScript, or a JavaScript open action) are
refused by name: static extraction cannot prove what code or
an external file will display, and external relationships are
never fetched.
Invisible text is excluded the same way, but only when
invisibility is provable: a DOCX run or XLSX cell/rich-text run
whose foreground colour is near-identical to its effective
background (highlight, run/paragraph/cell shading, `w:background`
page colour, or the default white page; XLSX cell fill or the
default white grid), whose font size is 0, or whose XLSX font
colour is fully transparent. Theme/indexed colours resolve
through the theme part/palette when present; unresolvable or
automatic colours and unknown backgrounds (pattern shading, a
drawing in the paragraph, a table style that may shade the cell,
conditional formatting) count the text, so white-on-dark is never
failed on a guess. DrawingML shape/chart text coloured like
the explicit shape/chart fill behind it (white `a:t` on a
white-filled shape, a white textbox run likewise) and
symbol-font `a:t` are excluded the same way; an undeclared
shape fill is an unknown background and counts. PDF text is excluded on the same rule: render
mode 3/7, a fill/stroke colour near-identical to the background
painted under it (or the default white page), alpha 0, font size 0
or another singular text transform, a text box fully outside the
clip/CropBox, `/ActualText` wrapping only invisible glyphs, and
text fully covered by a later opaque rectangle, polygon fill,
unmasked image, extended shading, or form-XObject paint.
pdftotext prints
all of those (it has no colour/render-mode option), so its output
is cross-checked against a content-stream scan and invisible
strings are removed only when removal is provably safe — page
`/Contents` references visible, font encodings decodable (simple
ASCII or a parseable `/ToUnicode` map), and no visible chunk
containing the string. Object-stream and encrypted PDFs, fonts
without a provable encoding, pattern/shading/image backgrounds,
partial cover, and tiny-but-nonzero type (a vector PDF zooms)
count the text. Evidence records `invisible_text_excluded`
(characters) when nonzero. Extraction is size-capped (16MiB of text,
per-part and per-stream caps for Office/PDF internals): an oversized
or bomb-like document FAILs naming the cap instead of being
truncated, so `not_contains` never passes on cut-off text.

Document completeness (`sections`, `title`/`require_title`,
`min_words`, `no_placeholders`, `min_tables`/`tables_non_empty`)
works the same on `text` and `document`: headings must appear in
the claimed order, placeholders fail the check however they are
spelled (homoglyph/invisible splits fold like `not_contains`),
and a header-only table is an empty table. Placeholder handling
in code is explicit, never guessed: by default a TODO inside a
fenced code block or inline code span FAILs like prose, because
an unfinished example is still unfinished; set
`allow_placeholders_in_code: true` only when the document quotes
placeholders as examples, and then only fenced/inline code in
the source text is exempt — extracted PDF/DOCX text carries no
fence markers, so no exemption is invented for it. Tables are
markdown pipe tables and tab-separated blocks, the shapes
extracted text carries; a space-aligned PDF table is not guessed
at and `min_tables` on it FAILs honestly.

```json
{"type": "document", "path": "reports/q4.pdf", "min_pages": 3,
 "title": "Q4 Revenue Report",
 "sections": ["Summary", "Results", "Risks"],
 "min_words": 800, "no_placeholders": true,
 "min_tables": 1, "tables_non_empty": true}
```

## `data`

Proves a tabular dataset — CSV, JSON, JSONL, or a SQLite database —
actually has the claimed shape and state. The file is parsed, never grepped: CSV header + rows
(ragged rows fail), JSON list of objects (or an object with a
`rows`/`data`/`records` list), JSONL one object per line (bad lines
fail). Recorded: bytes, sha256, format, row count, column names, and
per-column null counts, plus a bundle copy.

| Field | Required | Default | Meaning |
|---|---|---|---|
| `path` | yes | — | Dataset path. |
| `format` | no | from extension | `csv`, `json`, `jsonl`, or `sqlite` (case/space-insensitive; `ndjson` and `.ndjson` count as jsonl; `.db`/`.sqlite`/`.sqlite3` count as sqlite). |
| `min_rows` | no | `1` | Minimum data rows (CSV header excluded). An empty export is not proof. |
| `columns` | no | — | Column names that must all be present. |
| `no_nulls_in` | no | — | Columns that must have zero nulls. Must be a subset of `columns` when both are given. |
| `column_types` | no | — | Map of column to `int`, `number`, `bool`, `string`, or `date` (ISO-8601). Every non-null value must match; a column with no non-null values fails as unproven. Keys must be a subset of `columns` when both are given. |
| `not_contains` | no | — | Forbidden substring(s) in the raw file text or any parsed cell value/key (unicode escapes cannot hide them). Scaffold sets the placeholder gate list (`REPLACE_ME` respellings plus `TODO`/`TBD`/`Lorem ipsum` casings), so filler content FAILs however it is spelled. |
| `max_rows` | no | — | Maximum rows (sqlite query result). |
| `query` | sqlite only | — | One read-only `SELECT`/`WITH` statement with a `FROM`. The database opens read-only with writes denied by authorizer; a claim can never mutate the evidence it judges. `SELECT 1` fails: it proves nothing about the database. |
| `params` | no | — | Bound parameters for `?` placeholders (scalars, max 100). Never spliced into the SQL. |
| `equals` | no | — | Expected first cell of the first row (sqlite). The migration/record proof: `select count(*) from users where email is null` equals `0`. |
| `max_age_seconds` | no | — | Freshness limit; stale dataset FAILS. |

Null means missing key, `null`, or an empty/null-ish string
(`""`, `"null"`, `"NA"`, `"n/a"`, `"nan"`), including a string with
no visible characters (zero-width/BOM/bidi padding, control bytes,
ANSI escapes alone), a null spelling padded with invisible
characters (`"N\u200bULL"`), and a lookalike respelling of one
(fullwidth/circled/math/small-caps `NULL`, fraction-slash `n⁄a`).
`0` and `false` are real values, never
nulls. An all-empty CSV row (`,,`) is a real row of nulls, not a
blank line. CSV quoting is strict (unclosed quotes fail), quoted
fields may contain commas and newlines, and a UTF-8/16/32 BOM
(Excel exports) is honoured; bytes that are not valid text in that
encoding fail instead of passing as mojibake, a CSV containing NUL
bytes fails as binary, not a dataset, and a lone surrogate in a
JSON string (`"\ud800"`, which consumers disagree on) is invalid.
For `column_types`, CSV values are parse-checked (`"42"` is an int,
`"4.2"` is not), while JSON/JSONL values must be natively typed (a
JSON string `"42"` does not prove an int column); `bool` is never an
`int`/`number`, and a CSV integer literal proves `number` however
many digits it has (decimal/exponent forms must fit a finite
float). There is no delimiter sniffing: a semicolon/TSV file
claimed as CSV proves only its one literal column (and
`init --from` refuses to scaffold one, rather than laundering
the delimiter lie into a one-column schema). Blank CSV lines
(empty, or a single field with no visible characters) are not rows,
but a quoted `""` is an explicit empty field; blank JSONL lines,
invisible-only ones included, are likewise skipped. CSV header names are
stripped (claims are stripped the same way) and case-sensitive;
JSON keys are exact, and an empty/invisible-only JSON key fails
like an empty CSV header. Claimed `columns` must resolve to
distinct actual columns: composed+decomposed spellings (or `id`
plus ` id ` in CSV) do not prove a two-column shape on a
one-column dataset, though a dataset really carrying both twins
proves both. Recorded column names escape non-printable
characters and lookalike twins (homoglyph/fullwidth) and
whitespace twins (`id` beside `id `) get a `#2` suffix, so no
twin reads as a second `id`; the column listing and the recorded
`column_types`/`type_mismatches` are each capped at the first
100 entries with `*_truncated` counts carrying the rest. `not_contains` scans
parsed values/keys with lookalike folding and ANSI/control
stripping — an escaped homoglyph (`"S\u0415CRET"`), a
colour- or erase-split needle, a bidi-override split in either
logical or displayed order, a tab/newline spelling of a
needle's space,
one in the CSV header of a header-only file, or one in a JSON
wrapper sibling beside `rows` still fails; it does not join
text across adjacent cells. CSV has no comment lines (`# ...`
is a data row), and a nested/empty-container JSON value is a
present value, not a null (a typed column still rejects it).
A directory/FIFO/broken symlink at the dataset path fails as
"not a regular file" with its kind recorded, not as missing. A `date` value needs a time if it carries an offset
(`2026-01-02Z` is not a date), and offset minutes/seconds run
00–59 (`+05:60` is not a timezone). Rows are streamed into the
stats, never retained, and a file over the 16MB cap is rejected on
size without hashing it. A type-mismatch example under a
credential-named column (`password`, `pwd`, `passcode`,
`pass_word`, `tokens`, `otp`, concatenated/digit-suffixed forms
like `passwordhash`/`secretkey`/`sessionid`/`password1`, `creds`,
`totp`, `recovery_code`, `database_url`, and
lookalike/invisible/leet respellings)
is masked, as is a credential-named value nested inside the
example cell and an exact duplicate of a credential value in
an innocent column (numeric, short, list-item, wrapper-sibling,
or past the scrub cap), and a secret-shaped value in an innocent
column (a `ghp_…`/`sk-…`/`AKIA…` token, a DSN password, a JWT, an
assignment like `password=…`/`client_secret=…`/`pwd=…`) masks in
the example, the recorded column names, and failures — before
any truncation, so a token near a repr cut leaves no usable
prefix. Splitter/lookalike respellings mask too (a token split
by a zero-width/ANSI/space/newline character or written
fullwidth renders as the token), as do PII shapes (SSN,
Luhn-valid payment card, email, IBAN) and telegram/Bearer/Basic
shapes, including glued to a word character
(`note_123-45-6789_x` as a header or cell) and a credential
duplicated as a substring of a header name past the scrub cap;
a huge mismatch example or header name masks a window covering
the shown cut instead of hanging the check; ordinary prose
(`author=…`, `secret recipe`), a Luhn-failing card number and
an unissued-area SSN stay readable; there is no `contains`,
uniqueness, or delimiter field — claiming one is a claim error,
duplicate rows count as rows, `min_rows` is a floor, and the
`max_rows` ceiling applies to the sqlite query result only
(claiming it on csv/json/jsonl is a claim error, never silently
unenforced).
Parquet/TSV/gz
datasets are refused by format name, not guessed.

```json
{"type": "data", "path": "out/revenue.csv", "min_rows": 1000,
 "columns": ["id", "name", "revenue"], "no_nulls_in": ["id", "revenue"],
 "column_types": {"id": "int", "name": "string", "revenue": "number"}}
```

## `archive`

Proves a packaged artifact — a zip or tar (`.tar`, `.tar.gz`/`.tgz`,
`.tar.bz2`, `.tar.xz`; zip also covers `.jar`/`.whl`/`.epub`/`.apk`/
`.nupkg`/`.vsix`
names) — actually contains the claimed members. A `file` check proves
the package exists; this proves what is inside it. Format is detected
from the bytes, not the name, and a known extension that lies about
the format FAILs. Nothing is ever extracted. Recorded: bytes, sha256
(skipped over 256MB unless pinned), format, file/directory member
counts, uncompressed total, and the first 100 members with sizes. The
archive itself is deliberately not copied into the bundle — it may be
huge, or carry exactly the secret `not_contains` caught; the member
list is the receipt.

| Field | Required | Default | Meaning |
|---|---|---|---|
| `path` | yes | — | Archive path. |
| `format` | no | detected | `zip` or `tar` (case/space-insensitive). |
| `contains` | no | — | Member-path glob(s) that must each match at least one file member. `*` crosses `/` (fnmatch); a bare directory pattern (`dist`) matches files under it, and a pattern ending in `/` (`dist/`) claims the directory itself. An empty directory entry never proves a claimed file. |
| `not_contains` | no | — | Member-path glob(s) that must match no member, e.g. `["*.env", "*.pem", ".git/*"]`. |
| `min_members` | no | `1` | Minimum file members. An empty or directory-only archive is not a deliverable. |
| `max_members` | no | — | Maximum file members. |
| `max_total_bytes` | no | — | Maximum total uncompressed member bytes. |
| `sha256` | no | — | Exact package hash pin. |
| `max_age_seconds` | no | — | Freshness limit; stale package FAILS. |

Safety is not opt-in: traversal (`../`), absolute, drive-letter, or
backslash member paths, symlink/hardlink/device/fifo/socket members,
setuid/setgid member modes, privilege-bearing pax capability/ACL/
xattr headers and `SCHILY.filemode`/`SCHILY.realsize` spellings that
disagree with the judged mode/size, duplicate member paths (case, unicode-normalization,
and lookalike twins included — extraction on a case-insensitive
filesystem would let order decide the file), a file member that is
another member's ancestor directory (`dist` beside `dist/app.py`:
both cannot extract), Windows-rewritten
spellings (trailing dot/space segments like `.env.` or a trailing
unicode space, `name:stream`
alternate data streams, reserved device names), control/bidi member
names (invisible format/tag characters, variation selectors,
fillers, C1 controls, and the braille blank included), directory entries
carrying payload bytes (the MS-DOS directory attribute counts, as
does a volume-label entry), Windows reparse-point/device
attribute members, root-shaped or
directory-shaped regular members, multi-volume zips (per-member
disk fields and zip64 end records included), encrypted
zip members, unsupported zip compression methods (directory
entries included), and stored members whose compressed size
disagrees with their contents always FAIL. Structure
beyond the member list is accounted too: a zip with a prepended
self-extracting stub, trailing bytes after its end record, an orphan
local entry the central directory does not list, local-header/
data-descriptor/end-record values that disagree with the central
directory, or extra fields that rename/retype a member past the
listed spelling (unicode-path renames, ASi symlink/setuid modes,
duplicate extra-field ids, zip64 size/offset/disk values that
disagree with the central record) FAILs; a tar with an unknown
pax `hdrcharset` (extractors honouring the named charset decode
a different member name than the one judged), an appended archive
or garbage after its last member (including the invalid header
block some readers eat as EOF), an extra compression stream, or a corrupt/truncated
compression trailer (gzip CRC included) FAILs — the stream is drained
to its end, not stopped at the last member.
The extension is part of the format promise: a gzip tar named
`.tar.bz2`, zip bytes named `.7z`/`.rar`/`.cab`/`.deb`/`.iso`, a tar
named `.tar.lz4`, and a tar named bare `.gz`
all FAIL as format lies (only zip/tar verify; other archive formats
are refused honestly, never passed on a prefix). Nested zip/tar members are
scanned in memory (bounded depth and size, nothing extracted) under
their outer path — `inner.zip/.env` matches `not_contains: ["*.env"]`,
an unsafe or empty nested archive FAILs like a top-level one, and a
nested non-zip/tar archive (7z/rar/cab/deb/rpm/iso/cpio/dmg), a
corrupt or partial nested compression stream, or an archive too
deep/large to scan FAILs as unverifiable (a valid single-file
`.gz`/`.bz2`/`.xz` log inside the package is a plain member).
Renaming does not hide a nested archive: a prepended-stub zip is
found by its end record, a v7 tar by its header checksum, and an
over-cap compressed/iso/dmg member by its head/tail magic. Every regular member is streamed and counted — zip
CRCs are checked and the member compression stream must end
exactly at the member data (truncated-after-output and
garbage-after-stream members FAIL), and tar member padding must
be zero — so a corrupt or truncated member FAILs instead
of passing on its header. The 1GiB verification budget is cumulative
across members (nested contents included, recorded as
`nested_total_bytes`); past 100,000 members (bare `./` root
entries included) or
that budget the check FAILs as unverifiable rather than passing on
a prefix. `contains` patterns are literal member paths
(case-sensitive); `not_contains` folds case and lookalike spellings
like every other forbidden gate, so `.ENV` or a homoglyph `.env`
cannot slip it. Patterns normalize like member names — `./`,
`//` and `/.` segments, invisible format characters, and
trailing dot/space segments drop out, so `./*.env` and
`*.env ` are the same gate as `*.env`, never a dead one
(`contains: ["a.txt "]` proves `a.txt` the same way).
Duplicate and contradictory patterns are judged under that same
normalization and folding: `contains: ["a.txt"]` with
`not_contains: ["./a.txt"]` or `["A.txt"]`, an exact member inside
a forbidden glob (`contains: ["x.whl"]`, `not_contains: ["*.whl"]`),
and respelled duplicates are claim errors, not claims no archive
can pass. Patterns are relative paths with `/` separators
(no `..`, no backslashes), and a bare-wildcard `contains` (`"*"`)
is rejected as trivial. `contains`/`not_contains` judge member
paths only — not member contents, zip/pax comments, member mtimes,
or executable bits; `max_age_seconds` judges the archive file and
`sha256` pins the whole archive (there is no per-member hash pin).
Evidence-of-evidence recursion always FAILs: `.git`/`.showproof`
members, nested `evidence/evidence/...` paths, and a prior showproof
bundle (`evidence/index.html` + `receipt.json`) inside the archive,
however `not_contains` is spelled — pack release archives before
the check (bundle last), excluding `evidence/` and `.git/`. The
bundle writer likewise refuses to copy prior-bundle evidence or an
archive carrying it. Safe mode (`--no-commands`) runs it: it
executes nothing, fetches nothing, and extracts nothing.

```json
{"type": "archive", "path": "dist/release.zip", "format": "zip",
 "contains": ["dist/*.whl", "README.md"],
 "not_contains": ["*.env", "*.pem"], "min_members": 2,
 "max_total_bytes": 50000000}
```

## YAML example

```yaml
task: Build the landing page
claim: Page exists with hero and CTA, tests pass
max_age_seconds: 3600
checks:
  - type: file
    path: index.html
    min_bytes: 2000
    contains:
      - Get started with your free trial
      - Pricing plans for every team
    not_contains: [TODO, Lorem ipsum]
  - type: command
    command: python3 -m unittest discover -s tests
    expect_exit: 0
    min_tests_passed: 42
    max_tests_skipped: 0
    stderr_contains: Ran 42 tests
  - type: image
    path: evidence/landing.png
    min_width: 1280
    min_height: 800
    not_blank: true
    no_edge_clipping: true
    safe_margin_px: 16
    max_empty_band_ratio: 0.2
```

## Verdicts and exit codes

- Every check passes: verdict `PASS`, exit `0` — unless the operator
  set `--min-strength N` (`check`/`verify-dir`/`lint`/`fix`/`badge`/
  `watch`, MCP `min_strength`) and the claim's proof strength
  scores below N: then the verdict is `FAIL`, exit `1` (`watch`
  reports FAIL, keeps watching, Ctrl-C exits `0`), even with
  every check passing, and the receipt records `strength_gate`.
  The claim itself cannot set or lower that gate. Strength is
  adversarially calibrated: exclusion filters deduct however
  spelled (`-k`/`-m 'not ...'`, addopts/`PYTEST_ADDOPTS`
  overrides, `--grep-invert`, `--exclude-group`, `--tag ~x`,
  `--filter !~`, `-Dtest=!X`, `-skip`), constant-derived
  inline prints and awk/sed printing the expected needle earn
  nothing, a url check on a non-http(s) scheme or a reserved
  example domain earns boilerplate credit, stock/short
  needles earn no size-only credit (padding earns nothing) (an unfilled
  `REPLACE_ME` needle beside a size bound is a lint error,
  not a stock needle; fill it short/stock and the size-only
  warning binds), a respelled needle
  is the same needle, an image + screenshot of one file is
  one visual group, a video spec stack without `not_static`
  and a stack of loose audio bounds cap, strong checks that
  never mention the claimed work's key terms cap at moderate
  (74, `cap.reason: claim terms not covered by checks`; check
  names, absence needles, and echo commands do not count as
  coverage), and `lint` names each of these shapes. `explain`
  labels execution risk up front (`execution_risk`) when
  `check` would run claim-supplied code or fetch claim URLs.
- Requirements declared but some `not_proven` (everything else
  passing): verdict `PARTIAL`, exit `1` — never a plain `PASS`,
  strength capped below the 80 gate (see Requirements coverage).
- Any check fails or errors: verdict `FAIL`, exit `1`. A check that
  crashes counts as failed, with the error as its failure reason.
- Claim file unreadable, invalid, or bad usage: exit `2`, no verdict.
- Output piped into a closed pipe (`| head`, POSIX): exit `141`
  (128+SIGPIPE), quietly, no traceback and no verdict implied.
  Windows has no `head`/SIGPIPE spelling; command-not-found
  there is cmd exit 9009, not 127.

`showproof check claim.json --json` prints the machine-readable
receipt: `receipt_version` (the receipt schema version, currently
`1`; additive keys keep it, a breaking shape change bumps it) and
`showproof_version` first, then task, verdict, `non_claims` (what
the verdict does not prove, derived from the claim shape: check
types present/absent, fields asserted, strength band, provenance;
the same list renders on the terminal, in `receipt.md`, the bundle
page and the GitHub summary), passed/total,
timestamp, claim hash, and every check with its evidence and
failures. One non-claim line auto-suggests checks for areas the
claim implies but never covered — code asserted only as a file
was never run, a page never rendered, a plain `video` check
never measured sound — naming the area, the artifact (basename
only), and the check that would cover it, e.g. `Not checked:
execution of app.py (add a command check)`. It is deterministic
from the claim shape, capped at three areas on one line, and
quieter on strong claims (at most two; excellent claims keep
hard areas only, not soft content ones like unasserted JSON
values). It also carries a silent `environment` fingerprint
(OS family, arch, Python version, and version tokens for only
the external tools the claim's check types implicate -- git,
ffmpeg/ffprobe, pdfinfo/pdftotext for PDF documents -- plus a
short `fp` hash of all of it; never a hostname, username, or
path), so two receipts can be told apart by judging
environment. Terminal and markdown output do not render it;
the compact payload carries the bare `env_fp`. When the token
saver engaged, a `cache` report (`hits`, `misses`, `eligible`,
`total`, `hit_rate`) counts cached checks against eligible
misses; ineligible checks always ran and are `total` minus
`eligible`. A plain receipt has no `cache` field. The bundle's `receipt.json` is the same receipt plus
`evidence_files`, `evidence_sha256`, and `evidence_missing`.
`claim_hash` is the SHA-256 of the canonical claim content only:
how the claim path was spelled (`claim.json` vs `./claim.json` vs
absolute), `source_path`/`includes` bookkeeping, internal
`_`-prefixed run state, and an operator `--max-age-seconds`
ceiling do not change it, so `compare`/`log --trend` do not report
an unedited claim as changed (hash values therefore differ from
receipts written before that canonicalisation). `compare` also
judges `receipt_version`: absent is a pre-versioning receipt, but
a present value that is not exactly `1` is inconsistent and its
gate exits 2 rather than diffing as a clean PASS. A different
`showproof_version` between the two receipts is disclosed
(`showproof_version_changed`, in text and `--json`) rather than
refused -- strength scoring may have moved with the tool, so a
strength delta across versions is not silently like-for-like --
while a present-but-malformed version is inconsistent like any
other hand-edited field. History entries record
`showproof_version` the same way, and `log --trend` discloses a
version change between runs.

`--bundle DIR` writes `DIR/index.html` (human evidence page),
`DIR/receipt.json` (machine-readable), `DIR/receipt.md` (paste-ready
markdown), and copies of file evidence under `DIR/evidence/`, so the
receipt stays valid after the originals move. A claim with very
many checks caps the HTML page's check cards (FAIL/ERROR cards
kept first, an omission note states the counts) so the page stays
openable; the verdict, counts and `receipt.json` stay complete. `receipt.json` records
`evidence_sha256` (the hash of each bundle copy's bytes); if a copy no
longer matches the check's own `sha256` — the evidence changed after
the check ran — the receipt says so on that check. Evidence that
could not be copied (missing, unreadable, a broken symlink, or not
a regular file) is listed in `evidence_missing` and flagged on the
check instead of silently absent; a directory (a git check's repo)
is present evidence, not missing. Copies are byte-for-byte the
judged files, embedded metadata included — a photo's EXIF (GPS
included) rides into the bundle, so strip metadata before the
check if the bundle will be shared. Destination names are made
portable (`<>:"/\|?*`, control/bidi characters and Windows-reserved
stems are replaced), so a bundle zips and unzips intact on Windows
and macOS. `--bundle .` is allowed (the bundle files land in the
current directory), but the default history file then sits inside
the bundle, so that shape needs `--no-history` or a
`--history-file` outside it, and report outputs inside the bundle
are refused except the canonical `junit.xml`/`showproof.sarif`
root slots.

Evidence identity is also re-verified at the end of the run, inside
the verdict: after every check completes, each passing file-backed
check's judged evidence (`file`, `image`, `screenshot` including its
`baseline`, `video`, `video-score`, `diff` both sides, `audio`,
`json`, `text`, `document`, `data`, `archive`) must still be the bytes that were
judged. A later check — typically a `command` — that rewrites or
deletes already-judged evidence flips that one check to FAIL
("evidence changed after it was checked"); the rewriting check keeps
its own verdict, and a check that judged the new bytes still passes.
So produce evidence before the check that judges it: `command` first,
then `file`, not the other way round. Identity is the content
`sha256` (recorded by the check, or recorded at judge time for types
that don't record one, up to 256MB; above that with no recorded hash
it is size+mtime+inode only, and the receipt's
`identity_reverified.method` says which was used — a same-size
rewrite that restores mtime evades stat-only, and a bare touch trips
it). With a hash, touching a file or replacing it with identical
bytes still passes, and freshness (`max_age_seconds`) is judged at
check time only, not re-judged at the end. Kernel pseudo-files
(`/proc`, `/sys`) are the one exception: their content is generated
on read and moves on its own, so identity re-verification there is
existence-only and the receipt method says `volatile`. `exists: false` is
re-verified as absence: a later check creating the file flips it.
This covers one claim run (including `--jobs` races), and
`verify-dir` re-verifies every claim's judged evidence again once
all claims have run: a later claim's command deleting/rewriting an
earlier claim's evidence (or creating a file an earlier
`exists: false` check judged absent) flips that earlier PASS to
FAIL in the combined receipt and exit code, with a corrective
history append. An earlier claim producing a later claim's
evidence is fine — produce before the check that judges it, across
claims as within one.

`showproof verify-dir DIR` checks every top-level file whose name
contains `claim` (case-insensitive) and ends in `.json`, `.yaml`, or
`.yml` in a directory (not recursive — claims in subfolders are not
run, and a directory holding only nested claims says so; the hint
scan is entry/depth-bounded, prunes VCS/tool internals, virtualenvs,
caches and `junks`, lists a symlinked subfolder one level deep, and
says when its budget truncated the count;
`*.schema.json`/`*.schema.yaml`/`*.schema.yml` files such as
`claim.schema.json` are schemas, not claims (a schema-shaped file
whose content is a claim — task + checks — is named in a stderr
note rather than silently unverified beside a PASS), and the same
claim file under symlink/hardlink aliases is verified once — an
alias of a verified claim appearing or disappearing mid-run, or a
verified claim renamed mid-run with its spec unchanged, is a note,
not an unverified claim; a claim renamed before its turn errors
once and is not counted again under the new name); all must PASS. Exit code is the
worst result:
`2` if any claim errored, else `1` if any failed, else `0`.
Claim specs are snapshotted at discovery: a claim (or included
suite) that is rewritten, deleted, or appears during the run —
typically an earlier claim's command mutating a later claim — is
an error (`2`, re-run), never judged as the weakened spec or
PASSed from a stale preload, whatever output flags are set; a
shared included suite changed mid-run errors every claim that
includes it, each with its own corrective history record. With
`--bundle`, each claim's bundle subdir is likewise snapshotted
after it runs: a later claim rewriting or deleting an earlier
claim's bundle evidence copy is an error, never a PASS bundle
listing tampered evidence. A symlinked claim's relative paths
resolve beside the link, not beside its target. The
combined receipt's proof strength is the weakest claim's (with
per-claim scores and scored/errored counts under
`proof_strength.aggregate`, whose `claims` counts every discovered
claim plus any that appeared mid-run); a claim that errored,
appeared, disappeared, or changed was not verified, so the
aggregate score is 0 and a `--min-strength` gate FAILs in every
combined report rather than scoring only the claims that loaded.
Errored claims are recorded in history as FAIL. Outputs
(`--bundle`/`--junit`/`--sarif`/`--history-file`) inside the
claims directory must not be claim-shaped at any depth
(`claims/x-claim.json/out.xml` would create a claim-shaped
directory the next run discovers as a claim), and the append
targets (`--history-file`, `$GITHUB_STEP_SUMMARY`) must not land on
a claim, an included suite, or named evidence.

Safe mode for untrusted claims: `showproof check claim.json
--dry-run` lists the checks that would run, executes and writes
nothing, and exits `0` with no verdict (not a PASS; `--json` gives
`{"dry_run": true, "executed": false, "verdict": null, ...}`).
`showproof check claim.json --no-commands` runs the other checks
but never executes a `command` check: each one FAILs as
`blocked by --no-commands` (not skipped), so the claim cannot PASS.
Screenshot `url` capture FAILs blocked the same way, and `url`
checks may fetch only public addresses (loopback/private/
link-local/cloud-metadata targets — literal, via DNS, or via
redirect — FAIL blocked). Other check types still read files,
and public URLs are still fetched — see SECURITY.md.

## Writing checks that can fail

- Prefer `contains` + `min_bytes` over bare existence.
- Run the command a user would run, and assert on its output.
- Visual work: `image` not-blank or `video` frame, then view the
  bundle yourself.
- One claim per task. Keep checks fast and local where possible.
- Never weaken a check to make it pass. Fix the work, or report FAIL.
- Pin the test files a runner runs (`input_lock` inputs or a
  `sha256` check per file, support files included), or strength
  caps at 79 beside any anchor. Wrappers are judged by their
  contents, not their names; `mvn package` and `gradle build`
  present tests by lifecycle.
- Prove code by behaviour, not by its text: file-`contains`/grep
  assertions on code with no test-run/entry/URL/screenshot check
  beside them cap at 79. Version/licence/generated-marker
  needles and docs/config checks are exempt.

## Editor autocomplete: `$schema`

[`claim.schema.json`](../claim.schema.json) at the repo root is a JSON
Schema (draft 2020-12) covering all 15 check types, their fields, and
required fields. Reference it from a claim and editors (VS Code etc.)
autocomplete check types and flag typos before you run:

```json
{
  "$schema": "../claim.schema.json",
  "task": "Ship the release notes",
  "claim": "Release notes written with upgrade steps and verified by the docs test",
  "max_age_seconds": 86400,
  "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
                 "manifest_sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
                 "inputs": ["tests/test_docs.py"]},
  "checks": [
    {"type": "document", "path": "docs/release-notes.md",
     "title": "Release notes 1.2.3",
     "sections": ["Upgrade steps", "Breaking changes"],
     "contains": ["Back up your database before upgrading"],
     "min_words": 400, "no_placeholders": true},
    {"type": "file", "path": "docs/release-notes.md",
     "min_bytes": 2000, "contains": ["## Upgrade steps"],
     "not_contains": ["TODO", "Lorem ipsum"]},
    {"type": "command",
     "command": "python3 -m pytest tests/test_docs.py -q",
     "expect_exit": 0, "min_tests_passed": 12,
     "max_tests_skipped": 0,
     "stdout_not_contains": ["FAILED", "Traceback"]}
  ]
}
```

Adjust the path to where the schema sits relative to your claim (or use
the raw GitHub URL once published). The engine ignores `$schema`; it is
for your editor. Schema and engine agree on purpose: unknown fields,
unknown check types, and missing required fields are errors in both.
Forbidden field combinations are encoded too (file/json
`exists: false` with content assertions, trivial diff max bounds
alone, `profile: "sfx"` with `captions_burned: true`, screenshot
`expect_status` on a `file:` url, framing headers), as are the
float-representable cap on numeric bounds and the git branch-name
rules. Rule families standard JSON Schema cannot express stay
engine-enforced, noted in the schema descriptions: cross-field
`min <= max` pairs
(bytes/duration/fps/mean-diff/changed-fraction/LUFS/silence/pages),
`data` column subsets (`no_nulls_in`/`column_types` within
`columns`), archive pattern normalize/fold contradictions,
required-and-forbidden needle contradictions (`contains` text that
necessarily trips `not_contains`), plus case-insensitive duplicate
header names.
