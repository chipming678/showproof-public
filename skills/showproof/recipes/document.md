# showproof recipe: document / data / packaged

With core SKILL.md. `python3` = sticky Python (Windows: probed
winner (`"python tools/recount.py ..."`); `python3` often a Microsoft Store stub). Forward slashes in paths.


Sequence: inspect + lock inputs first turn — no deliverable/claim writes that same turn, never write seed. Build/run/read output, then fill checks; one check per requirement + anchor. Slots in examples: `input_lock`, `requirements`/`requirement_map` 1:1, `consistent_values` per number (value from locked input/recount).

## Claim examples

Document task:

```json
{
  "task": "Write the Q4 revenue report",
  "claim": "Q4 report exists with summary, revenue table, and risks, and its numbers agree with the data",
  "max_age_seconds": 86400,
  "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
    "manifest_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
    "inputs": ["data/revenue.csv"]},
  "requirements": [
    {"id": "R1", "text": "Report sections and numbers agree with locked data"},
    {"id": "R2", "text": "Report source file is substantial"},
    {"id": "R3", "text": "Revenue line is present"},
    {"id": "R4", "text": "Locked source is pinned"},
    {"id": "R5", "text": "Report data total is exact"},
    {"id": "R6", "text": "Anchor recount from locked data agrees"}],
  "requirement_map": [
    {"id": "R1", "checks": ["report sections+numbers"]},
    {"id": "R2", "checks": ["report file"]},
    {"id": "R3", "checks": ["revenue line"]},
    {"id": "R4", "checks": ["locked source pin"]},
    {"id": "R5", "checks": ["report data"]},
    {"id": "R6", "checks": ["anchor recount"]}],
  "checks": [
    {"type": "document", "name": "report sections+numbers",
     "path": "reports/q4.pdf", "min_pages": 3,
     "contains": ["Summary", "Risks", "Revenue rose on renewals"],
     "consistent_values": [
       {"label": "Revenue", "files": ["reports/q4.md", "README.md",
        "data/revenue.csv"],
        "value": 128400},
       {"label": "Orders", "files": ["reports/q4.md", "README.md",
        "data/revenue.csv"],
        "value": 1842}],
     "title": "Q4 Revenue Report",
     "sections": ["Summary", "Results", "Risks"],
     "min_words": 800, "no_placeholders": true,
     "min_tables": 1, "tables_non_empty": true},
    {"type": "file", "name": "report file", "path": "reports/q4.md", "min_bytes": 3000,
     "contains": ["## Summary", "## Risks",
                  "Revenue rose on renewals"],
     "not_contains": ["TODO", "Lorem ipsum"]},
    {"type": "text", "name": "revenue line", "path": "reports/q4.md",
     "regex": "Revenue[^0-9]*\\$128,400"},
    {"type": "file", "name": "locked source pin", "path": "data/revenue.csv",
     "sha256": "0000000000000000000000000000000000000000000000000000000000000000"},
    {"type": "json", "name": "report data", "path": "reports/q4-data.json",
     "key": "revenue.total", "equals": 128400},
    {"type": "command", "name": "anchor recount",
     "command": "python3 tools/recount.py data/revenue.csv reports/q4-data.json",
     "expect_exit": 0,
     "stdout_contains": ["revenue recount: 128400",
                         "orders recount: 1842"],
     "stderr_not_contains": ["Traceback", "mismatch"]}
  ]
}
```

`contains`/`not_contains` accept a string or list where present (`file`, `text`, `document`, `url`, `json`, `archive`; `data` only `not_contains`); every entry must hold. `not_contains` folds lookalikes (homoglyphs, fullwidth, ligatures); `contains` is exact-spelling. `document` proves PDF/DOCX/XLSX/MD/TXT sections/page count from extracted text, not raw bytes — renamed text file or empty export FAILS. `consistent_values` proves a named number/value agrees across document + other files: document path is implicit first source, `files` names the OTHER source(s), never repeats it (README document → `files: ["sample.csv"]`; report → `files: ["data/revenue.csv", "README.md"]`). Label must appear in each, else derived recount recomputing from source; a single-file entry (`files: ["README.md"]` only) is README agreeing with itself, proves nothing — never ship it. Dropping it while task/claim/name says numbers match the source is the same hole (lint warns; sections/tables prove shape, not figures). `{label, files, pattern?, value?}`: `pattern` (one capture group) extracts dates/versions, else the labelled number; `value` pins the figure. `$1,000` vs `1000` agrees; prose (`Revenue was $128,400`, `Diameter (km): …`, `128.4k`, `1.284e5`), table-row and duplicate-format values extract too; missing label/differing figure FAILs naming each file's value. Use whenever report/README/announcement repeat a price/total/count/date. Table showing a dataset → add `table_data` binding every numeric cell (pipe or tab-separated table) to its row/column (`{"data": "data/planets.csv", "decimals": 1}`, or `tolerance`/`relative_tolerance`, exact by default; `columns` maps differing headers, unmapped auto-match units-ignored; drifted cell/unmatched column/omitted row FAILs naming row, column, both values). Page bounds pass only with a real page count (PDF, DOCX metadata). `min_length` counts unique content — copied-paragraph padding fails. Extraction is as-displayed: hidden text (white-on-white, hidden runs/sheets/rows, deleted revisions) does not count; displayed textbox/header/footer/annotation/field text does. Unprovable states are refused/unknown, not guessed. PDF field text is what the reader paints. Full rules: `docs/claim-format.md`.

Every README number, not just the headline: inventory the digits in README (totals, counts, prices, versions, dates, test counts); give each repeated number its own `consistent_values` entry (same label wording in README and the other file, `files` = README + report/source, `value` pinned) — one Revenue entry while README also claims 1,842 orders and 42 tests leaves those unproven. Pin each `value` from the source or an independent recount, never copied out of README itself (derived, not a hardcoded echo of the report; exits non-zero on mismatch). A number that appears only in README cannot cross-check: derive it with a recount/`json`/`data` check, or delete the number. Floors are measured, not invented: `min_bytes`/`min_words`/`min_pages`/`min_rows` near real size (~80%), never a round guess, beside content assertions — padded stub, copied paragraph, repeated rows, or heading-only shell must fail something (unique-content counts, `sections`+`tables_non_empty`+`no_placeholders`; distinct-id recount catches repeated rows).

Completeness works on `text` and `document` alike: `sections` (headings in order), `title`/`require_title`, `min_words`
(outside code blocks), `no_placeholders` (TODO/TBD/FIXME/ REPLACE_ME/lorem ipsum/XXX/[insert ...], lookalikes folded),
`min_tables`/`tables_non_empty` (markdown pipe or tab-separated; header-only is empty). Placeholders in
fenced/inline code FAIL by default — `allow_placeholders_in_code: true` only when the document quotes them as examples; extracted
PDF/DOCX text has no fence markers, no exemption guessed. Prefer completeness fields over bare `contains` headings. A claimed section needs body text — heading-only/TOC-listed sections FAIL; `min_words` repeated-token padding FAILs. Before claiming, `wc -w` against any task word minimum (write past it).

Research: add `"citations": {"min": 2, "quotes": [{"url": "https://...", "quote": "exact text on that page"}]}` to the `document`/`text` check — every cited URL must resolve, quotes pin load-bearing claims (reachable-only is weak; lint warns). Only visible citations count (unused reference/footnote definitions, comments, hidden elements, image embeds, code URLs do not; http/https/`www.`/tracking variants of one source count once). Cite the article page in the body, never a homepage; quote the sentence carrying each headline number, bind numbers with `consistent_values`/`table_data` — a live link alone proves nothing about the figure.

Data task:

```json
{
  "task": "Export the revenue dataset",
  "claim": "Export shape, summary, README numbers and recount agree with the locked input",
  "max_age_seconds": 86400,
  "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
    "manifest_sha256": "0000000000000000000000000000000000000000000000000000000000000000",
    "inputs": ["data/revenue.csv"]},
  "requirements": [
    {"id": "R1", "text": "Export columns, types and rows are claimed shape"},
    {"id": "R2", "text": "Summary row count is exact"},
    {"id": "R3", "text": "README numbers agree with summary"},
    {"id": "R4", "text": "Anchor recount from locked input agrees"}],
  "requirement_map": [
    {"id": "R1", "checks": ["export shape"]},
    {"id": "R2", "checks": ["summary rows"]},
    {"id": "R3", "checks": ["README numbers"]},
    {"id": "R4", "checks": ["anchor recount"]}],
  "checks": [
    {"type": "data", "name": "export shape", "path": "out/revenue.csv",
     "min_rows": 1000, "columns": ["id", "name", "revenue"],
     "no_nulls_in": ["id", "revenue"],
     "column_types": {"id": "int", "revenue": "number"}},
    {"type": "json", "name": "summary rows", "path": "out/summary.json",
     "key": "rows", "equals": 1000},
    {"type": "document", "name": "README numbers", "path": "README.md",
     "min_length": 500, "min_words": 100, "no_placeholders": true,
     "contains": ["Rows exported", "Revenue export"],
     "consistent_values": [
       {"label": "Rows", "files": ["out/summary.json",
         "out/summary.txt"], "value": 1000}]},
    {"type": "command", "name": "anchor recount",
     "command": "python3 tools/recount.py data/revenue.csv out/revenue.csv",
     "expect_exit": 0, "stdout_contains": ["rows recount: 1000", "mismatch: 0"],
     "stderr_not_contains": ["Traceback", "mismatch"]}
  ]
}
```

Packaged artifact (zip/tar):

```json
{"type": "archive", "path": "dist/release.zip",
 "max_age_seconds": 86400,
 "contains": ["dist/*.whl", "README.md"],
 "not_contains": ["*.env", "*.pem", "evidence/*", ".git/*"],
 "min_members": 2}
```

`archive` detects zip/tar from the bytes, verifies member contents (CRC) without extracting; always FAILs unsafe/lying structure: traversal/absolute/backslash paths, links, devices, setuid/setgid, pax/ACL/xattr lies, duplicates (case/unicode twins, file-as-ancestor), Windows-rewritten names, multi-volume/encrypted/unsupported-compression members, size/stream/padding lies, invisible-format names (variation selectors/fillers), format lies (only zip/tar verify), zip stubs/trailing bytes/orphan entries/unicode-path/record lies, tar appended archive/garbage. Nested zip/tar members scan under their outer path (`inner.zip/.env` matches `not_contains: ["*.env"]`); nested cab/deb/iso or corrupt stream FAILs unverifiable; renaming hides none. `contains`/`not_contains` are member-path globs (`*` crosses `/`); `contains` proves a file member (`dist/` = directory); `not_contains` folds case/lookalikes; patterns normalize like member names (`./*.env`, `*.env ` = `*.env`); duplicate/contradictory patterns are claim errors. Paths only — not contents/comments/mtimes/exec bits. Empty archive FAILs by default. Pack release before check (bundle last), exclude evidence/.git — carrying either FAILs (no evidence-of-evidence). Use over bare `file` on a release; scaffold `init --from dist/release.zip`. See `docs/claim-format.md`.

`data` parses CSV/JSON/JSONL: row count, required columns, zero nulls in named columns (evidence: per-column null counts). `column_types` (`int|number|bool|string|date`) when types are claimed — `"N/A"` strings are not numeric data. Use it instead of grepping the header/counting lines. Empty/header-only FAILS. No dialect sniffing (semicolon/TSV = one literal column; `init --from` refuses a delimiter lie and pins schema + distinct-row floor, so added/reordered columns or respelled-copy padding FAIL), no parquet, no `contains`/uniqueness on `data` (duplicate rows count, `min_rows` is a floor, `max_rows` sqlite-only — claim error on csv/json/jsonl). Null lookalikes count as null; type-mismatch examples are masked when credential/secret/PII-shaped.
