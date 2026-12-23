# showproof recipe: writing good checks

With core SKILL.md; `python3` = sticky Python.

## Writing good checks

Cover the failure modes an agent would lie about by accident:

- Artifact exists, not empty/stub (`file` + `min_bytes`; add `sha256` to pin exact bytes, `not_contains` to prove junk gone).
- It contains what you claim (`contains`, `text`, `json`).
- The command a user would run works (`command`, exit 0). Command checks run in a fresh shell: venv activation, aliases,
  shell functions do not carry over — name the interpreter the way a fresh shell finds it, the sticky Python from the core,
  probed here: POSIX `python3` or `.venv/bin/python` (bare
  `python` copied from docs is `command not found` on python3-only boxes); Windows `python` or `py -3` or
  `".venv/Scripts/python.exe"` (forward slashes in claim JSON; `python3` there is often a Microsoft Store stub, `.venv/bin/...`
  does not exist). String commands run via `/bin/sh` on POSIX
  but `cmd.exe` on Windows — not PowerShell: single quotes do not quote there, `$VAR`/`export`/`FOO=bar cmd` do not work
  (`%VAR%`, `set FOO=bar`), `|| true` and `./run.sh` fail; prefer list form (`["python", "-m", "pytest", "-q"]`, sticky
  Python first) when no shell feature is needed — but a list-form `.bat`/`.cmd` shim (`npm`, `yarn`, `gradlew.bat`)
  cannot exec directly on Windows; those need string form or the real `.exe`. `stdout_contains` searches stdout only;
  `stderr_contains` for stderr — unittest's summary and most CLI errors live there, so a needle in the wrong stream FAILs even
  when the work is right. Forbid failure text too: `stdout_not_contains`/`stderr_not_contains` (`"Traceback"`,
  `"FAILED"`) FAIL on forbidden output, lookalikes included, and on output too large to search fully — absence from a prefix is not absence.
- Tests really ran: exit 0 passes with zero collected/all skipped, so a test command carries `min_tests_passed` at the
  suite's real size (not 1) and `max_tests_skipped`; counts come from the runner summary (pytest/unittest/jest/vitest/cargo/mocha/dotnet/phpunit/rspec/node/deno/surefire/nextest/playwright/exunit/minitest/crystal/flutter/testthat/scalatest/vstest/bun/junit-platform/go-test and more; full list `docs/claim-format.md`). Filtered-out tests (pytest deselected, cargo/deno filtered,
  nextest skipped) count as skipped — a filtered shard cannot claim the full suite. Summary provenance is verified: run the
  runner directly, or `make`/`npm` whose recipe/script resolves to a runner; a wrapper script needs `expect_runner` naming
  the runner it invokes live (`"unittest"`, or `"make"` for ci.sh -> make test); an unidentifiable custom runner needs
  `"expect_runner": "custom"` (declared trust, strength-capped). Undeclared wrappers, workspace-local runner programs
  (`./pytest`), and printed summary literals FAIL the bounds.
- Evidence fresh, not recycled: `max_age_seconds` (top-level, or per check on any file-backed type — every type except
  `command`, `git`, `url`) so an old screenshot/render FAILs stale. Operator `--max-age-seconds` (MCP `max_age_seconds`) is
  a ceiling tightening every file-backed check strictest-wins; a loose per-check value cannot out-vote it. Freshness proves
  the timestamp, not the file's birth — `touch` forges mtime, pair it with content checks. Order matters: judged evidence
  identity is re-verified at run end, so a later command rewriting evidence an earlier check passed flips it to FAIL —
  produce evidence first (`command`), then judge it (`file`).
- Visual work visible, not blank/black (`image` not-blank, `video` frame extraction, then look at the frame yourself). Corrupt/lying image structure FAILs: leading/trailing/polyglot data, format lie, corrupt PNG CRC, multi-page TIFF (only page 1 decodes — export the page you mean), colour-profile/pixel-aspect mismatch, (diff pair) EXIF/JFIF thumbnail mismatch (file managers show the preview), viewer-rejected APNG/WebP/PNG/GIF structure, truncated stream/missing terminator, over the 64MiB cap (image, diff sides, screenshot, baseline — ancillary padding is not proof). Re-export clean; exhaustive list `docs/claim-format.md`.
- Chart matches its data: `image` with `"chart": {"kind": "bar", "data": "data.csv", "label_column": "name", "value_column": "value", "spec": "chart.spec.json", "title": "..."}` (or inline `series: [{label, value}]`) measures bar ratios from pixels vs claimed values — wrong-height/reordered bars FAIL. Labels/title/value labels verify against spec/source text (no OCR); without `spec`, recorded unverified. Non-zero linear `baseline` warns (truncated axis) even when ratios pass. 20x+ range must declare `scale`: linear needs `value_labels: true` for tiny bars (<16px/5% warns; `min_bar_px` gates); log measured by log ratios from a positive baseline, must disclose `scale_label: "Log scale"` — undisclosed log FAILs. `min_label_px` gates label font size, `order: "descending"` sorted bars. Multi-colour/gradient bars auto-detect per colour cluster — never flatten a rich chart to one colour for the checker; name `bar_color`/per-bar `color` only when decoration shares the palette. Leave margins for labels (collisions FAIL), format large labels with commas (`139,820`). One series only; stacked/grouped/line/pie not measured.
- Served page answers, shows right content (`url`).
- Citations real: `text`/`document` with `"citations": true` requires ≥1 cited URL and every cited URL (markdown links,
  reference definitions, hrefs, bare URLs; not image embeds or code spans) resolving 2xx after redirects. Load-bearing
  claims: object form `{"min": 3, "quotes": [{"url": "https://...", "quote": "exact text on that page"}]}`
  — a fabricated quote FAILs even when the link is live. The quote's URL must be cited in the document. Reachable-only
  citations are weak proof; lint warns until quotes pin the claims that matter.
- API returns claimed data, not just 200: `url` with `expect_status` (exact, `"2xx"`, or `[200, 204]`) + field needle (JSON `\u`/HTML entities searched decoded; charset as a browser reads the label, `iso-8859-1` means windows-1252; malformed header line fails closed), `expect_headers`/`not_expect_headers` (exact final-response values/absence), `json_assertions` (`[{"path": "user.name", "equals": "Ada"}, {"path": "user.id", "type": "integer"}, {"path": "user.roles", "contains": "admin"}]` — equals/contains/type/exists per dot path; 200 with wrong data FAILs), `headers_from_env` (`{"Authorization": "API_TOKEN"}` — secret headers by env reference, never literal; chunked trailers count as headers, framing fields in trailers fail closed), error path asserting its claimed status (catch-all 200 FAILs), saved response pinned by typed `json` `equals`, independent fetch `command` parsing the body — or `showproof init --template api`, replace every REPLACE_ME.

## Weak evidence: size and one needle are not proof

Ask what cheapest fake passes each check — padded stub, copied paragraph, heading-only document, `def f(): pass`, success banner. Fake passes → check is decoration; add the assertion it fails. Strengthen the check, never flatten the work.

- `min_bytes` is a truncation guard only. Never invent a round number (100/500/1000) or copy a template value: measure the finished artifact, floor about 80% of real size, paired with a content-bearing check on the same path (typed `document`/`data`/`json`/`archive`, or a `contains` list); padding with comments, whitespace, repeated lines, or junk bytes passes size alone and earns no strength. Nothing the size proves can be named → omit `min_bytes` (`min_bytes: 0` claims emptiness only). Same for every floor (`min_rows`, `min_words`, `min_pages`, `min_tests_passed`): measured, never a round guess.
- A single `contains` is the same trap: a generic needle (function name, heading, `"Summary"`, `"success"`) sits in a stub/comment/dead code/quoted example. Use a list of distinctive needles from different parts or behaviours + `not_contains` for placeholders/junk. Prefer the typed check over grepping (`json` `equals`, `data` columns/types, `document` sections/tables, `archive` members). `sha256` pins exact bytes only when exact bytes are the claim and stable.
- Stronger `command`: runs the entry point a user runs, on known input, specific output only correct work produces (derived count, total, filename, or row — not `".csv"`/`"done"`), with `expect_exit`, failure text in `stdout_not_contains`/`stderr_not_contains`, test counts near the measured suite. Never `echo`/`printf`/`grep` the needle into existence, mask with `|| true`, or assert output handed in as an argument.
- Independent recount: expected value derived by a second route from the source, never copied from the artifact, README, or program output it verifies. Recount reads source, recomputes, compares, exits non-zero on mismatch; claim runs it, asserts the derived result. `echo 128400`, hardcoded grep count, `stdout_contains` total read off the report = hardcoded echo, not a recount. Derive first, then pin: source sum → `value`/`equals`, fixture size → rows, runner summary → `min_tests_passed`.
- Independent anchor (own-checks guard): needles/`equals`/stdout copied from the deliverable pass by construction: no anchor caps at 79, fails `--min-strength 80`; lint/interrogate name. Anchor = runner with `min_tests_passed`, locked test files, derived recount/fetch re-reading the evidence, `consistent_values`/citations vs a source, baseline/pinned commit, compiler/linter/build judgement, or measured-spec bundle (video/audio/image/screenshot/data). Unlocked runner: own-checks. Template shape alone never anchors — fill its recount/locked-runner check, don't copy slots with copied needles. Writing tests? Locked runner alone caps at 89: add an acceptance-spec check (spec/requirements the tests were written against) or a second route. Summary `equals` + stdout total with no recount/source is self-referential; README/report exact summary numbers repeated as stdout are corroboration, not self-echo. Every named deliverable (README, sample, manifest, `report.md`) needs a real content check — unchecked, unmapped, or only a weakened size bound caps at 79; check names/needles elsewhere don't cover it. Provided/seed/input data named in the task must be pinned (sha256) and tied to sample + README/report totals with `consistent_values` or a recount from the seed; checking only a self-created sample's exact values caps at 79.

One claim per task; checks fast/local where possible. Reuse standard checks by including, not copying: `"include": ["shared/base.claim.json"]` (paths relative to each file; cycles error).
- Requirements coverage: when a person/separate process defined what the work must do (spec, ticket, acceptance list), declare it -- pinned manifest `"requirements": {"file": "requirements.json", "sha256": "<pin from whoever defined it>"}` (manifest = `[{id, text}]`; never re-pin an edited manifest yourself) or inline list (self-declared, caps 89) -- plus `requirement_map`: every requirement+deliverable mapped to named check(s), or `not_proven` + reason. Unmapped/duplicate/unknown mapping fails lint/check; any NOT PROVEN verdicts PARTIAL (exit 1, strength capped below 80), never PASS, however strong the rest. No requirements declared = receipt says not declared; that PASS covers only your checks, so do not present it as proving an unstated spec.
