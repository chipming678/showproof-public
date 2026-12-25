# Scaffolding a claim from an artifact: `init --from`

[← README](../README.md) · [Install](install.md) · [Recipes](recipes.md) · [Claim format](claim-format.md) · [Reference](reference.md) · [A/B results](ab-results.md) · [Benefit results 2026-12-22](benefit-results-2026-12-22.md) · [Benefit held-out results 2026-12-25](benefit-heldout-results-2026-12-25.md) · [Benefit results template](benefit-results-template.md) · **Scaffold** · [Integrations](integrations.md) · [Completions](completions.md) · [Chain](chain.md) · [FAQ](faq.md) · [Architecture](architecture.md) · [Light mode](light-mode.md)

Templates (`init --template video`) start from the task type and FAIL
until every `REPLACE_ME` placeholder points at real evidence.
Scaffolding starts from the other end: the artifact already exists,
so measure it and write the claim it should keep satisfying.

```bash
showproof init claims/final.claim.json --from out/final.mp4 \
    --task "Rendered the final vertical short"
showproof lint claims/final.claim.json    # no warnings, strong proof
showproof check claims/final.claim.json   # PASS
```

## Picking a template: `init --suggest`

`showproof init claim.json --suggest` picks the starter template
deterministically from local repo signals (changed files weighted
most, then media/data/document/web/code files, tests, api/route
paths, research/citation/source files suggesting the document
template, visual UI/chart/screenshot files suggesting the web
template and animation/storyboard files the video template —
see [recipes.md](recipes.md)) and prints why. If a previous claim file exists in the
project, its check structure is reused with every value blanked to
`REPLACE_ME` -- experience reuse without carrying old paths or
needles into the new proof. No LLM, no network; the agent fills
blanks instead of composing a claim shape from scratch. Output is
one compact routing line (template, why, next commands). When a
template fits, routing is the first step, before building:
`init --suggest` -> fill -> `lint` -> `interrogate` -> `check`
(`doctor` before that only when tools are uncertain/first use;
known tools skip it). No template fits: hand-write from the spec
and say why. A hand-written
claim that matches a template's shape but omits its stronger
slots/fields lint-warns as
`template route: <name> template is stronger (missing ...)` with
the restart command, while template-strength and strong bespoke
claims (strength >= 90) are left alone.

### Pure-fill: the generated claim is edited, never replaced

`init` writes the claim; the agent's job is to fill it in place —
replace every `REPLACE_ME`, set numeric bounds to the real
artifact, and add checks the template lacks. Overwriting the
generated file with a hand-written claim (`cat > claim.json`, a
heredoc, a whole-file write, copying a composed claim over it)
discards the template's stronger checks and is routing skipped
after the fact, however strong the replacement looks. Deleting
template checks to simplify is the same move in miniature; the
only deletable checks are the ones named `OPT-IN`, exactly as
their names say. In-place edits are always fine: an editor,
`sed -i`, a script that loads the claim, fills blanks, and dumps
it back, or `jq ... claim.json > tmp && mv tmp claim.json`
(Windows: no `sed`/`mv`/`&&`-in-PowerShell-5.1 — use an editor
or a script run with the probed `python`/`py -3`; PowerShell
redirection also writes UTF-16 by default in 5.1, so never
`... > claim.json` there).

If the suggested template is incomplete for the task, keep its
checks and add the missing ones — a template is a floor, not a
ceiling. Only when `--suggest` picked the wrong type entirely
(a video template for a code change) re-route, once, before
filling: `showproof init claim.json --force --template code`,
saying why. Re-routing to another generated template keeps the
proof; replacing the file with a hand-written claim does not.
Once filling has started, add checks instead of re-routing.

The `template route:` lint warning means exactly that a claim
resembles a template but is weaker than it — routing was
skipped, or template checks were dropped. The action is to add
the named missing checks, keeping the checks already present,
or restart from the suggested template and pure-fill it. It is
not score padding to silence and not optional advice: delivering
the weaker claim anyway ships proof the template already knew
how to make stronger.

Check paths in the generated claim are relative to the claim file's
directory (where claim paths resolve), so the example above points
at `../out/final.mp4` and keeps working from any working directory.

## What gets measured

| Artifact | Scaffolded checks |
|---|---|
| video (`.mp4`, `.mov`, `.webm`, …) | `video` exact dimensions + display aspect ratio + codec allowlists + fps window + duration range + `has_audio` + `not_static`; a stream-inventory recount when subtitle tracks, extra audio/video tracks, or HDR colour tags exist (dropping captions/a language track or an SDR re-export FAILs); `audio` (not silent or mostly silent, codec/channels/sample-rate) when a track exists; `file` size floor; independent `ffprobe` command |
| audio (`.mp3`, `.wav`, `.flac`, …) | `audio` not-silent (plus a mostly-silent ceiling on tracks ≥2s), duration range around the measured duration, exact codec/channels/sample-rate; `file`; `ffprobe` command |
| image (`.png`, `.jpg`, `.webp`, …) | `image` at exact dimensions + `screenshot` at minimum dimensions, both `not_blank`; animated gif/webp/apng get a container frame recount instead of the still-only screenshot check (a static first-frame export FAILs); `file`; size-recount command |
| data (`.csv`, `.jsonl`, `.ndjson`, list-of-objects `.json`) | `data` with every column, `column_types` where a type is inferable, `no_nulls_in` for the columns that are actually null-free, `min_rows` = measured count, placeholder `not_contains` gate; CSV header pinned verbatim when it is at least 8 characters; independent recount command flooring both row count and canonical distinct rows (80% of the scaffolded distinct count, so duplicating — or respelling, homoglyphs, grouped numerals (`1,000`), invisible/private-use padding and date/instant spellings included — one row to pad the count FAILs; high-precision decimals canonicalize exactly, never rounded) and pinning the scaffolded schema by digest (ordered columns for CSV, a set for JSON/JSONL, so adding or reordering a column FAILs even where no verbatim header pin applies); a semicolon/tab/pipe-delimited file renamed `.csv` is refused, not scaffolded as one literal column) |
| document (`.pdf`, `.docx`, `.xlsx`, `.md`, `.txt`) | `document` pinning up to three distinctive visible extracted lines (headings first) at 80% of the visible length, placeholder `not_contains` gate, `min_pages` when a real page count is known; `file`; recount command |
| json (other) | object: up to three scalar top-level values pinned with `equals` (strings over 120 chars and placeholder values are not copied; with no pinnable scalar, up to three non-empty keys pinned with `exists`), placeholder `not_contains` gate; scalar list: first element pinned with `contains`; literal dots/backslashes in keys are escaped in the dot-path; `file`; independent structure recount flooring the total key/item count (gutting unpinned keys and padding with whitespace FAILs; growth passes) |
| archive (`.zip`, `.jar`, `.whl`, `.epub`, `.apk`, `.tar`, `.tar.gz`/`.tgz`, `.tar.bz2`, `.tar.xz`) | `archive` with the detected format, up to five representative member paths pinned (manifest files first, glob-escaped, never secret-looking or placeholder members), a generic secret-shape `not_contains` gate (`*.env`, `*.pem`, `*.key`, `*id_rsa*`, `.git/*`, …), exact `min_members` floor with a +50% ceiling, `max_total_bytes` at 150% of the measured total, no sha256 pin; `file` size floor; independent member recount also flooring total and pinned-member uncompressed bytes at 80% (emptying members and padding the package with a comment or junk member FAILs) |
| anything else | `file` size floor + size-recount command, plus a `text` check (up to two distinctive lines — trivial repeated/tiled lines never pin, a long line pins a verbatim window, HTML pins text nodes — 80% length floor, placeholder `not_contains` gate) when the file is decodable text up to 16 MB. A known format by magic bytes under a generic extension (blank PNG or secret zip renamed `.bin`) is refused with the rename named, so its quality gates run; single-file compression (gzip/bzip2/xz/zstd/7z/rar by content) is refused like `.7z`; decodable text with no distinctive line is refused instead of size-only |

Bounds carry slack on purpose: duration ±10% (at least ±0.5s), fps
±10%, size floor at 80%, document length at 80%, `min_rows` as a
floor (growth passes, dropped rows fail). A legitimate re-export —
dead air cut, recompressed, a few rows appended — still passes. A
stub, a truncated copy, a wrong-size or wrong-codec export, or a
dataset that lost rows FAILS. There is deliberately **no `sha256`
pin**: any fix or re-export would break it, the same reason
templates never pin hashes.

## What is deliberately not fitted

Two things scaffolding refuses to learn from the artifact, so it
cannot launder junk into a PASS:

- **Quality gates are absolute.** Images get `not_blank`, audio gets
  `not_silent` plus a mostly-silent ceiling (a click padded with
  silence fails), video gets `not_static` on top of the blank-frame
  guard (one frozen textured frame looped is not a render), and
  text/data/json/document checks carry a placeholder
  `not_contains` gate (REPLACE_ME and its respellings —
  `replace_me`, `REPLACEME`, `REPLACE__ME`, `REPLACE.ME`,
  `replace--me`, invisible-splitter spellings — TODO/TBD
  casing variants, Lorem ipsum — the filler the templates
  forbid) so placeholder
  content cannot pass however well it parses, and filler
  lines/values are never pinned as needles, so fixing the
  artifact passes the same claim.
  Scaffold a black, frozen, or silent video, or a template dataset,
  and the generated claim FAILS until the artifact is fixed — the
  spec is measured, the quality bar is not. An all-null dataset, an
  all-empty JSON object, and a document with only hidden-markup,
  comment, or placeholder lines are refused outright: nothing real
  to pin. The gates are visible in the claim; a reviewer can remove
  one that does not fit (a legitimately static title card, a
  document *about* `REPLACE_ME`) — that review is the point.
- **Intent is not measured.** Without `--task`, the task text and
  the first check's name carry a `REPLACE_ME` placeholder, so
  `showproof lint` warns until someone states what the artifact was
  supposed to be and reviews the bounds. A scaffold proves "this
  file matches this spec", never "this spec was the assignment".
  Passing `--task "..."` states the intent up front (it also works
  with `--template` and the default starter claim). The task is
  claim metadata: one line, at most 4,096 characters, no
  bidi/invisible format controls (zero-width space, word joiner,
  tag characters — they forge verdict lines); ZWNJ/ZWJ and Arabic
  format signs stay legal, and a placeholder split by one of
  those still caps at 49 and lints.

Freshness is set like the templates: `max_age_seconds: 3600`. For a
regression baseline you intend to keep checking for weeks, raise or
remove it by hand — that is a decision, so the scaffold does not
make it for you.

## Safety and failure modes

- Archive scaffolding never pins a secret-looking member
  (`.env`, `.envrc`/`.npmrc`/`.netrc`, private keys, credential
  files, `.git/…`, labelled names like `api.key=<value>` or
  `token/<value>`, token/PII-shaped names, nested ones too) and
  never names one in the claim: the gate patterns are generic
  shapes, verified to trip on every secret member detected,
  and a package carrying such a member scaffolds a claim that
  FAILS until the member is removed — or scaffolding refuses
  when no generic pattern covers the shape without copying
  the secret. Measuring a package does not launder its
  secrets into a PASS. Member *contents* are not
  inspected for secrets (names only; the archive check verifies
  contents by streaming/CRC, and nested archives are scanned for
  member names). A corrupt, empty, unsafe-member, duplicate, or
  format-lying archive (including a nested one) is refused
  outright, as are `.7z`/`.rar` artifacts: only zip/tar verify,
  so there is no honest claim to scaffold.
- Secret-looking JSON keys (`api_key`, `token`, `password`, …) are
  never copied into the claim as `equals` needles, and neither is
  secret-looking content anywhere else it would be copied verbatim
  (document/generic needles, JSON string pins, the CSV header pin):
  assignment-shaped lines (`api_key = ...`), known token shapes
  (including AIza/npm_/hf_/pypi-/SG. keys), and URL passwords
  (`https://admin:<pw>@host`) are skipped, while prose *about*
  passwords still scaffolds (an invisible splitter inside the
  token, `sk-` + zero-width/Arabic format sign + `live-…`,
  counts as the token it renders as). A secret-shaped `--task`
  is refused
  in every init mode before any claim file is written, as is a
  credential-shaped artifact path or CSV column name (the claim
  must name both verbatim; the value is never echoed), and a
  package carrying a token-named member scaffolds a claim that
  FAILs until it is removed.
  Claims and evidence bundles get shared; still review the
  generated claim before sharing it if the artifact itself is
  private.
- A file that does not parse as its extension claims (text renamed
  `.mp4`, invalid JSON, header-only CSV, near-empty document) is an
  error, exit 2, and **no claim file is left behind**. So are a
  missing, empty, directory, FIFO/device, or URL artifact
  (scaffold measures a local file; the web template proves live
  pages), `--from` combined with
  `--template`, and pointing the claim path at the artifact itself.
- Media scaffolding needs `ffprobe` (`showproof doctor` tells you);
  everything else is standard library. Data/JSON artifacts over
  16 MB are refused (the verification cap) — scaffold from a sample
  or split the dataset.
- `--from` refuses to overwrite an existing claim without `--force`,
  exactly like plain `init`. Init never writes through a symlink
  claim path (even with `--force` — the target would be silently
  overwritten), refuses FIFO/device claim paths, and refuses the
  artifact itself under any alias (hardlink, symlinked parent
  directory). Writes are atomic via a same-directory temp file:
  `--force` replaces the directory entry, so a hardlinked twin
  keeps its content and no half-written claim is left behind.
- Init inside a git repo prints a tip to add a `git` check when
  the claim has none (the code template already carries one).

## Python API

```python
from showproof import scaffold_from_artifact, ScaffoldError

claim = scaffold_from_artifact(
    "out/final.mp4",
    claim_path="claims/final.claim.json",   # paths relative to here
    task="Rendered the final vertical short",
)
```

Raises `ScaffoldError` (a `ValueError`) when the artifact cannot be
measured. The returned dict is validated against the claim schema
before it is handed back.
