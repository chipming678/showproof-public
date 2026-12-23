# Changelog

All notable changes to showproof are documented here.
Format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/);
versions follow [Semantic Versioning](https://semver.org/).

## [Unreleased]

### Added
- Runner-enforced locks (Dec 23): `showproof lock-inputs
  --read-only` is the eval/CI-runner form -- before the agent
  starts, the runner chmods inputs + visible tests and their
  containing directories read-only, pins hashes + strict
  identity in the manifest outside the workspace, and records
  each locked directory's entries. Verify/check/prove FAIL on
  edited/deleted/replaced inputs, writable-again files/dirs,
  and entries added to a locked directory (planted
  `tests/conftest.py`); `--unlock` verifies then restores the
  recorded modes (tamper still exits 1). Eval harnesses
  (`evals/runner_lock.py`, shared by benefit-frozen and
  ab_messy_reconcile) lock before the first model call in both
  arms, refuse file blocks into the locked tree, strip the
  lock environment from model shell commands, re-verify after
  every turn, catch root conftest/sitecustomize/.pth/showproof
  tamper plants, and force a lock-failed run incorrect
  whatever the scorer says. Benefit freeze bumped to version
  3 (correct now requires the lock intact; v2 runs not
  poolable). Honest boundary unchanged: same-user chmod
  bypasses are detected via ctime/identity/mode/entry checks,
  not made impossible.
- Locked provided inputs (Dec 22): `showproof lock-inputs`
  hashes seed/input files BEFORE the work into a manifest
  outside the project by default ($SHOWPROOF_INPUT_LOCK or the
  per-user state directory; read-only, re-lock needs --force),
  and the claim pins it via top-level `input_lock`
  (manifest_env/manifest + required manifest_sha256 + locked
  input paths). Check verifies before and after running checks:
  edited/replaced/deleted/symlink-swapped inputs, an edited or
  unreadable manifest, and mid-run mutation all FAIL; a file
  check's sha256 pin must agree with the locked hash, and
  strength credits locked paths as the provided-input pin.
  SHOWPROOF_INPUT_LOCK (+ SHOWPROOF_INPUT_LOCK_SHA256) in the
  environment enforces a reviewer/CI-held lock even when the
  claim drops the field. Honest boundary: same-user worker with
  write access to manifest + claim can re-lock/re-pin visibly;
  real boundary needs the manifest/digest held outside worker
  write access. Hardened same day: MCP builtin fallback fails
  closed under an environment lock; `manifest_env` may only
  name SHOWPROOF_INPUT_LOCK(_<SUFFIX>) and is never echoed;
  --receipt-out is no-follow; history records/protects the
  real claim lock; locks re-verify after report writers and
  at verify-dir end; manifest reads are FIFO-safe; hashing
  checks ctime and re-walks symlink components; manifest
  writes loop on partial writes and --force never chmods
  through a symlink; lock-inputs prints both exports with an
  env-removal/digest warning. Docs: reference.md "Locked
  provided inputs".
- Requirements coverage (Dec 22): a claim may declare
  requirements defined by a person/separate process -- a
  manifest pinned by sha256 (`requirements: {file, sha256}`,
  pin required, mismatch/mid-run rewrite fails) or an inline
  list (self-declared, strength caps at 89) -- with
  `requirement_map` mapping every requirement to named
  check(s) or explicit `not_proven` + reason. Unmapped,
  duplicate, unknown-id and unknown-check mappings are claim
  errors (lint and check fail). Partial coverage verdicts
  `PARTIAL` (exit 1, one FAIL result per NOT PROVEN
  requirement in every format, strength capped in proportion
  to the mapped share of 79, always below the 80 gate) --
  never a plain PASS, however strong the mapped checks are.
  Claims without requirements behave as before, except every
  receipt carries a `requirements` block saying
  `not_declared`. Docs: claim-format "Requirements coverage";
  skill core + checks recipe name the rule.
- Prove/hook hardening (Dec 22 round 3): hook gate defaults
  to 80 and binds the receipt to the claim's checks
  (count/names/types), the receipt's own strength gate, and
  the prove route gate, with attacks survived == attacks run;
  light and warn-cap receipts need an explicit allow
  (`--allow-light`/`--allow-warn-cap`); the newest verdict by
  `checked_at` wins across receipt candidates (FAIL wins
  ties, mtime cannot shadow); typed-PASS checking covers
  variants, every typed count/strength/hash, and nested/
  content-block/transcript payload shapes; evidence content
  pins catch mtime-reset edits and future timestamps tightened
  to 60s; boolean knobs parse `true`/`yes`/`on` and fail
  closed on garbage. Prove invalidates every hook candidate
  before any usage/claim check (exit 2 leaves no stale PASS),
  writes its receipt atomically without following planted
  symlinks, and gains `--junit`/`--sarif`/`--github-summary`.
  MCP gains `showproof_prove` (full route, gate 80 default;
  six tools). The GitHub Action runs prove by default for a
  single claim (`prove: false` for plain check) with an
  effective min-strength default of 80. Receipts remain
  unsigned: a fully consistent forgery is not caught by the
  hook -- use recheck mode or CI for that.
- Prove (Dec 22): `showproof prove claim.json` is the
  one-command full route -- lint -> interrogate -> check in
  order, short-circuiting at the first failing stage (lint
  warnings are advice; lint errors, strength under the gate,
  interrogate risks/baseline FAIL, and check failures block),
  proof-strength gate 80 by default (never lowered by the
  tool), compact token-saver stdout (`--json` full receipt,
  `--full` terminal verdict). The tool owns the verdict: prove
  writes the receipt itself (`.showproof/receipt.json` beside
  the claim, `--receipt-out`/`--bundle` optional) on PASS and
  stage FAIL alike, invalidating any previous receipt first so
  a stale PASS never survives a failed or killed route; the
  receipt carries a `route` record of each stage. Exit 0 PASS,
  1 stage FAIL (FAIL receipt written, no done wording), 2
  usage/claim error (no verdict). Stop-hook pack: a typed
  PASS/done in the agent's final message is rejected without a
  matching fresh receipt (typed counts/strength/`claim_hash`
  must match exactly; closes the no-claim and
  `stop_hook_active` fail-open paths for verdict claims),
  `SHOWPROOF_REQUIRE_PROVE=1` requires prove's route record,
  `recheck` mode runs prove, and the newest receipt candidate
  wins. Skill core routes through prove (byte-neutral);
  recipes +519 bytes for the prove text. CLI is now 16
  subcommands.
- Light mode (Dec 22): `check --light` is the explicit tiny
  low-risk path -- exactly 2 checks (one `file` on the changed
  file, one `command` running its test; any other shape is
  refused exit 2 before anything runs), stdout is the compact
  receipt (so `--json`/`--markdown` stdout conflicts; full
  receipt via `--receipt-out`/`--bundle`), proof-strength
  gate is exactly 50 (any `--min-strength` combination is a
  usage error), and every receipt format plus history is
  labelled light / not full proof. Visual, release, security,
  multi-file or uncertain work escalates to the full route
  (gate 80). Combines with `--compact`/`--since`/
  `--token-saver`/`--receipt-out`/`--bundle`/`--dry-run`;
  pre-commit hook refuses it. `init --light` writes the
  2-check starter (changed-file needle + targeted tests).
  Hardened: the command check must declare >=3 test cases
  (regression + extra/property inputs, `max_tests_skipped: 0`,
  `expect_exit` absent/0; file check on the changed code
  file, never a test file) and a would-be PASS verifies
  red/green -- green summary `failed: 0`, the same command
  FAILs with >=1 real test failure (not collection/needle/
  count) on the changed file's pre-fix git version (`HEAD`,
  or `HEAD^` for a committed fix), restored byte-for-byte
  with mode/times (no-follow, inode-checked; symlink/
  hardlink swaps never written through), then PASSes again
  with workspace identity rechecked, hashes in the receipt.
  No git base, new/untracked/unchanged/symlinked/hardlinked
  file, other dirty non-test file, or a never-failed test
  cannot earn a LIGHT PASS (a broken `add()` behind one
  weak test did before). Remaining loopholes (incl.
  source-text assertions, multi-file history) documented in
  `docs/light-mode.md`.
  Docs: `docs/light-mode.md`. Parity: MCP `showproof_check`
  gains explicit `mode: "light"` (same exact gate, shape
  refusal and labels; fix/lint/explain have no light form,
  compare labels light receipts) and the GitHub Action gains
  a `light` input (default `false`, single claim only,
  `claims-dir` and `min-strength` combinations refused,
  `mode` output, gate readback expects exactly 50);
  completions offer `--light` with its conflicts and never
  for the pre-commit hooks, which refuse it by name;
  PR-comment heading labels light. Skill core rewritten for
  readability (plain headings, short sentences, grouped
  exceptions; hard rules unchanged, 10643 -> 10614 bytes)
  with the light route and its escalation limits; light
  example in `recipes/code.md`, flag in `recipes/commands.md`.
  Token budgets ratcheted: core down to 10614, recipes up by
  the light text only.
- Self-proof fresh receipt (Dec 21): regenerated via sequential
  sharded/resume runner under low RAM, staging first; PASS 7/7,
  strength 90/100, suite 8490 passed, 15 skipped. Receipt/index
  carry no home paths and now ship in the sdist. Skill rule:
  large self-proof/full-suite claims use sequential sharded/
  resume runner, staging receipt first, never shrink claim or
  fake fresh receipt; stale receipt is a named non-claim.
- Weak-model delivery loop (Dec 21): every lint/interrogate/
  check outcome ends in one exact `next:` command with a fix
  order ([error]/high risks first; lint-clean routes to
  interrogate, not check). Re-linting an unchanged claim
  collapses to a STOP directive (`.showproof/lint-state.json`
  bookkeeping, excluded from git-clean like interrogate state),
  and a wholesale claim rewrite that weakens proof is named at
  the next lint. `lint --json`/`interrogate --json` carry
  `next_action`. Paid for by trimming repeated warning prose;
  token ratchet unchanged.
- Refine swarm (Dec 20): document/research proof deepened
  (visible-only citations, non-empty sections, prose-number
  extraction, TSV table binding); weak-model blind gaps fixed
  tool-side (interrogate names baseline failures, init/check
  wording); Windows/macOS simulation fixes (program spellings,
  PATH/case twins); install first-run honesty (exact wheel,
  Python floor, verified Done); silent-feature false positives
  fixed with honest fixtures; claim/receipt token trim with
  tighter ratchet; interrogate/eval attacks expanded
  (cross-swap, reused receipt, fake script, respelled bound).
- Skipped-test reasons are now exact in proof runs:
  `scripts/run_tests_sharded.py` runs the suite in sequential
  resumable shards with `pytest -q -rs` and prints the exact skip
  reasons aggregated per shard and across all shards;
  `scripts/skip_reasons.py` deterministically lists declared skip
  reasons (static AST scan, `--check` fails on missing/non-literal/
  vague reasons) or aggregates `-rs` lines from run logs
  (`--from-log`). Vague reasons were clarified and unified
  (`"signals"` → `"POSIX signals required"`, the five mkfifo
  spellings → one, PyYAML `importorskip` now names the extra).
- Bundle-recursion guard: an archive carrying `.git`/`.showproof`
  members, nested `evidence/evidence/...`, or a prior showproof
  bundle FAILs; the bundle writer refuses prior-bundle evidence
  and archives carrying it. Skill: pack release before check
  (bundle last), exclude evidence/.git.
- Interrogate guard: `interrogate` records its verdict for the
  exact claim content; `check` on the unchanged claim FAILs
  (`interrogate-guard`) until the attacked check is strengthened
  or the risk named a non-claim and interrogate re-run clean.
  Editing the claim clears it; no interrogate state, no effect.
- Silent secret/PII scan on every check run: the claim file (or
  inline claim) and referenced text evidence are scanned with no
  new command or flag. A credential FAILs as one extra
  `secret-scan` result, personal data warns on a passing result,
  clean files add no result, and findings name file/category/line
  only, never the value. Env lookups, placeholders, and
  example-domain fixtures stay silent.
- Repeat-risk note: a command check that looks sensitive to
  wall clock, unseeded randomness, network, or shuffled order
  (`date`, `sleep`, `$RANDOM`, `shuf`, external `curl`,
  `--shuffle`/`--order random`, unseeded inline `random.*`, …)
  records `evidence.repeat_risk` and a warn-only receipt note
  ("one run is not proof it always passes"). Static scan only:
  the command is never rerun and the verdict never changes.
  Fixed seeds, localhost URLs, and literals inside echo/grep
  stay silent.
- Silent strength coach: when proof strength is under 80 (or a
  component is weak, under 40% of its max, even above 80), receipts
  carry one compact deterministic next-best-check token
  (`next:add-command-test~+15`; `proof_strength.next_best` in JSON)
  naming the single check estimated to raise strength most, with a
  conservatively calibrated gain. Strong proof with no weak
  component gets no token.
- Silent claim-drift guard: every check snapshots a prior PASS
  receipt where one already lives (`.showproof/receipt.json`,
  `--receipt-out`/`--bundle` target) before running, then warns
  compactly (`drift:`) when the claim or evidence changed since
  that PASS, or it is stale/future-dated against a declared
  `max_age_seconds`. Warn-only — the run judges current files;
  unchanged, touched, prior-FAIL, and other-claim receipts stay
  silent. No new command, flag, or claim field.
- Silent unchecked-area suggestion: one non-claim line names
  areas the claim shape implies but no check covers (code only
  asserted as a file, a page never rendered, a plain `video`
  check never measuring sound), the artifact basename, and the
  check that would cover it. Deterministic, capped at three
  areas on one line, quieter on strong claims; verdict and
  strength unchanged.
- Silent environment fingerprint: receipts carry an
  `environment` block (OS family, arch, Python, version tokens
  for only the tools the claim's check types implicate, short
  `fp` hash; never hostname, user, or path) and, when the token
  saver engaged, a `cache` hit/miss report. Compact payload
  carries bare `env_fp` plus cache counts; terminal, markdown,
  and the one-line verdict are unchanged.
- Skill hardening from blind other-agent runs: sticky chosen
  invocation for every command, explicit working directory,
  create -> lint -> interrogate -> check order, template
  pure-fill (never overwrite the init claim), weak-evidence
  guidance (measured floors, needle lists, derived recounts,
  every README number pinned), a failure-recovery recipe
  (FAIL loop, strength, interrogate, stale receipt, exit 127,
  missing tools), deduped core/visual/video, and adversarial
  eval gaps (early-DONE variants, invented receipt paths,
  weak-strength acceptance, template mention/overwrite, bare
  invocation after fallback, lint timing/skipped, min_bytes-only
  evidence, manual-verification substitute) wired into the
  deterministic scorer with five new blind cases.
- Skill-eval harness (`evals/`): repeatable blind fresh-agent
  task specs (code, document, visual), a runner that prepares a
  prompt bundle containing only the skill text and the task
  (manifest pins the skill SHA-256 and estimated prompt tokens),
  and a deterministic scorer over the run transcript plus receipt
  — verdict, counts, strength floor 80, and a five-gap checklist
  (pytest assumption, early DONE, weak strength, invented path,
  template skipped). No LLM judge; a skill change is not done
  until an eval re-runs blind or remaining gaps are named.
- Template routing is forced, not suggested: skill workflow starts
  `doctor` -> `init claim.json --suggest` -> fill -> `lint`, with
  hand-written claims as the named fallback only. `init --suggest`
  prints one compact routing line (template, why, next commands)
  after the write. `lint` warns `template route: <name> template
  is stronger (missing ...)` when a claim matches a template's
  shape (>=3 slots) but omits its stronger slots/core fields;
  template-strength claims and strong bespoke claims (strength
  >= 90) are not nagged. No approval gate: add the named checks
  or restart from the template.
- `showproof interrogate claim.json`: deterministic adversarial
  self-test, no LLM judge. Copies the claim directory to a temp
  sandbox (originals never modified, symlink escapes contained,
  copy size/file caps), requires a baseline PASS there, then
  mutates each evidence file one at a time — remove, empty,
  same-size filler swap, stale mtime, number flip where a check
  pins numbers — re-running only referencing checks. A check
  still PASSing after its evidence was destroyed is a
  false-PASS risk (exit 1), reported compactly (`--json` for
  all), alongside fake-runner analysis (echo/true/self-printed
  summaries, needle printed by the command itself,
  `expect_runner: custom`, test counts without a runner),
  weak-bound lint warnings, proof-strength floor, sandbox-escape
  paths, and `--receipt` stale/forged-receipt detection
  (claim-hash mismatch, age past the freshness limit).
  `--no-commands` safe mode and `--max-attacks` cap included;
  honest claims survive every mutation, weak size-only/echo
  claims are caught (tests/test_interrogate.py).
- Stop-hook pack (`examples/agent-hooks/`): one core script plus
  Claude Code / Codex / Cursor / Gemini CLI registration
  examples blocking "done" unless a fresh PASS receipt matches
  the current claim hash, strength gate and evidence files
  (`receipt` mode), or re-running `showproof check --compact`
  at stop time (`recheck`/`auto`). One compact block line,
  fail-closed on proof problems, documented fail-open paths
  (no claim, `stop_hook_active`), no approval ask.
- Install docs for other AI runtimes (`docs/install.md`): CLI via
  venv/pipx/wheel (pre-release, not on PyPI), skill install for
  Claude Code (plugin + manual), Codex, Gemini CLI and manual/any
  agent, verify-with-doctor-and-check, update/uninstall.
  `scripts/check_versions.py` fails when version surfaces disagree
  (pyproject, package `__version__`, `skill.yaml` — which now carries
  `version:` — plugin manifest, latest CHANGELOG release).
  Installed-wheel smoke verified: wheel builds, clean-venv install,
  `showproof --version`/`doctor`/`check` PASS from the installed
  binary outside the source tree.
- Token saver defaults (`check --token-saver`, or
  `SHOWPROOF_TOKEN_SAVER=1`): lint-before-run warnings on
  stderr (full once per claim content, one line on repeats),
  hash-keyed cached checks (version + spec + input sha256;
  changed file always rechecked, stale impossible; only
  deterministic file-backed types, never command/git/url/
  visual, never with freshness bounds or bundles), compact
  failure-only/`--since` delta stdout with warnings always
  shown and evidence by path+hash reference, full receipt
  saved to `.showproof/receipt.json` (`--receipt-out` to
  move it). Same checks, strength and verdict; only
  repetition is cut. Measured on a 13-check sample: stdout
  1138 -> 183 bytes PASS, 1037 -> 284 bytes FAIL.
- Aesthetic-richness bounds on `image`/`screenshot`/`video`/
  `video-score`: `min_palette_hues` (effective saturated hue
  families), `min_palette_harmony` (analogous/complementary/
  split/triadic/tetradic template fit; uniform-random garish
  hues near 0), `min_subject_coverage` (largest foreground
  component), `min_composition_balance` (mass near centre/
  rule-of-thirds + quadrant spread), `min_hierarchy_layers`
  (significant separated visual layers) and
  `min_gradient_texture` (smooth gradient/texture transitions;
  noise mostly jumps too far to count). Evidence records the
  metrics plus composite `aesthetic_richness_score`; plain,
  garish, tiny-subject, unbalanced, flat-hierarchy and
  gradient-free pictures warn even unclaimed on screenshots,
  and `video-score` gains a warn-only zero-weight
  `aesthetic-richness` leg (median sampled frames; claimed
  floors fail). Calibration: plain 21/100, rich gradient scene
  59/100, garish random blocks 31/100 (harmony 0.15),
  noise 16/100 (harmony 0.01).
  Schema, strength credit, explain and lint included.
- Beauty-plus-proof visual workflow in the skill and
  `docs/recipes.md` §5: proof is the floor, not the ceiling.
  Visual work starts from a one-paragraph ambition brief
  (palette, typography, depth, subject scale, motion) with a
  reserved polish block (roughly a third of visual time; cut
  scope, not polish or proof), the viewing loop compares the
  screenshot against the brief as well as hunting defects, and
  a polish pass after the first PASS is followed by re-render,
  re-view, and re-check so the receipt covers the polished
  artifact. Never simplify a design just to pass a check: a
  visible defect gets fixed in the design, a proxy false
  positive on a viewed-clean render is recorded as a
  calibration issue with the bound narrowed to the measured
  artifact. Claim skeletons pin richness floors
  (`min_color_diversity`, `min_stdev`, blank/empty-band caps)
  alongside defect gates so flattening regressions FAIL, and
  the final polish pass covers human number formatting
  (grouped thousands, units, one rounding rule; raw values in
  data files) and hollow-panel balancing (redistribute
  meaningful content, resize, or rebalance — never filler).
- Colourful chart proof: multi-colour and gradient bar charts
  now measure without naming colours — auto-detection unions
  every significant saturated colour cluster (dominant-colour
  fallback recorded when decoration pollutes the union), with
  `bar_colors_detected`/`distinct_bar_colors` evidence, so a
  rich palette never has to flatten to one plain colour to be
  provable. Claimed title/axis labels need plot room
  (`readability.plot_margins_px`; spacing collisions FAIL),
  value labels above the tallest bar warn under 16px headroom,
  large spec value labels printed without thousands separators
  warn (`139,820`), and huge-range charts record dual
  linear-vs-log `scale_guidance` (both provable with labels;
  undisclosed log still FAILs).
- Video beauty legs in `video-score` (warn-only, zero weight,
  never cap/fail): `palette-richness` (near-monochrome hue
  census or saturated rainbow), `subject-scale` (subject a
  speck under 4% of frame height or filling over 85%),
  `composition-thirds` (centroid dead-centre in >=80% of
  samples), `easing` (acceleration spike over 4x mean speed
  -- teleport easing), `depth-layers` (flat backdrop: under
  0.5% background detail or one detail band with no
  parallax), `title-reveal` (no title-like detail in the
  first 4s). Metrics (`palette_hue_bins`,
  `subject_scale_height_ratio`,
  `composition_center_lock_ratio`, `easing_jerk_ratio`,
  `depth_background_detail_ratio`, `depth_parallax_ratio`,
  `title_detail_peak_ratio`, `title_reveal_ratio`, ...) ride
  the cap-probe decode and are recorded in evidence on both
  vendored and external-engine paths; intentional
  minimalism/mono/cold opens can ignore the warnings.
- Number formatting + panel composition (beauty round):
  `consistent_values` agreement stays formatting-insensitive
  (`139820` = `139,820`, duplicate-format disagreement still
  FAILs as ambiguous), but a large value shown ungrouped in a
  UI/report source records a `formatting_warnings` evidence
  entry naming the grouped form, and lint warns on ungrouped
  large numbers in claim-pinned `contains`/`require_text`
  text. `image`/`screenshot` gain
  `max_interior_empty_region_ratio` (0-0.95): the largest
  framed, background-like quiet rectangle inside the content
  bounding box -- a fact panel with text at the top and a
  large empty bottom -- warns over 10% even unclaimed and
  fails over the claimed cap, with
  `interior_empty_region_ratio`/`_bbox_px` evidence;
  saturated hero/brand blocks and filled panels do not count.
  Schema, strength credit, explain and loose-cap lint included.
- Table-data consistency on the `document` check: `table_data`
  binds every numeric cell of the matching markdown pipe table
  to its csv/json/jsonl data row/column within the rounding
  stated in the claim (exact by default, `tolerance`,
  `relative_tolerance`, or `decimals`). Rows match by key
  column, `columns` maps headers to data columns (unmapped
  headers auto-match, units ignored), and a drifted cell, an
  unmatched numeric column, an unknown/omitted row, or a
  duplicate key FAILs naming row, column and both values —
  headline `consistent_values` agreement alone no longer lets
  a table cell drift from the dataset. Schema, strength
  credit, explain and lint (partial table, loose relative
  tolerance, ignored columns) included.
- Screenshot composition fit: `image`/`screenshot` checks gain
  `max_empty_band_ratio` plus side-specific
  `max_empty_top/bottom/left/right_ratio` caps (0–0.95) on the
  empty band between each edge and the significant-content
  bounding box (full-bleed panels count, tiny specks do not),
  with `composition_bbox_px`/`composition_bbox_ratio`,
  `composition_margins_px` and `empty_band_ratios` evidence and
  unclaimed warnings over 30% — a viewport far taller than the
  page no longer ships a dead bottom silently. The screenshot
  UI probe's `no_clipped_elements` now also fails interactive
  elements partially below/above the fold or cut by an
  `overflow: hidden/clip` ancestor (icon buttons included;
  fully below-fold scroll content is not clipped), recording
  `partially_below_fold` with cut-off pixels. Lint names loose
  (>35%) and missing composition bounds; skill/docs teach
  fitting capture height to content.
- Label-collision visual proof: `image`/`screenshot` gain
  `no_label_collisions` (colour-segmented label components
  intersecting, stacked closer than a line height, touching/
  crowded, merged, or overlapping a subject/figure — inner
  labels over the sun — fail; rectangular panels/pills are
  deliberate backdrops, excluded) and `no_subtitle_intrusion`
  (label components crossing into the bottom subtitle safe
  zone fail). Evidence records label component/collision/
  subject-overlap/crowding/merged/subtitle-crossing counts and
  warnings. `video-score` gains warn-only zero-weight
  `label-collision` and `subtitle-safe-zone` legs (persistent
  colliding text-like detail / detail crossing into the
  subtitle band in >=30% of sampled frames; never cap/fail),
  with frame-ratio metrics in evidence on both engines.
- Visual QA for `image`/`screenshot` checks: `no_edge_clipping`
  (label-sized foreground components touching an edge fail;
  full-bleed bars/photos excluded), `safe_margin_px`,
  `min_contrast_ratio` (local edge contrast; 4.5 readable-text
  floor), `min_color_diversity` (effective colours), and
  `max_blank_region_ratio` (dominant-background fraction).
  Evidence records dominant background, blank-region/grid ratios,
  foreground fraction, colour diversity, contrast, edge-clipping
  components, margins and warnings. Screenshots always carry
  visual-QA warnings, so a clipped or pale label warns in the
  receipt even without an explicit bound; lint names missing
  screenshot bounds and weak contrast/blank caps. Schema,
  strength credit and explain lines included.
- Screenshot UI probe: `screenshot` url captures gain `viewports`
  (1–4 named sizes, desktop + mobile; extras captured beside the
  primary as `stem.name.png`, each judged not-blank at exact size,
  optional per-viewport `baseline` diff), `require_text` (rendered
  DOM text at every viewport, not OCR), `no_console_errors`,
  `no_horizontal_overflow`, `no_clipped_elements`, and `no_overlap`
  (interactive elements), all deterministic via headless Chromium
  CDP with per-viewport evidence. Lint warns on pixels-only url
  screenshots and viewports with no mobile width.
- Video visual-quality warn legs in `video-score`:
  `edge-clipping` (persistent detail touching the frame edge —
  labels clipped or outside safe margins), `contrast`
  (subject/backdrop luma separation), `subject-travel`
  (motion centroid travel across 9 zones + changed area —
  centre-stuck or tiny subjects), `motion-smoothness`
  (duplicated frames with uneven active diffs — jump-and-hold
  judder), and `scene-variety` (12s+ single palette, structure
  barely changes). All zero-weight, warn only, never cap or
  fail; metrics recorded in evidence on both engines. Claim
  guidance now pins resolution/fps floors
  (`min_width`/`min_height`/`min_fps`) on the paired `video`
  check, which the score does not gate.
- Visual-work recipe and skill workflow (`docs/recipes.md`
  section 5, summarised in the skill): a mandatory
  screenshot-viewing loop for UI/animation/chart work — render
  at real size, view full-size, critique clipping (safe
  margin), overlap, contrast, spacing/hierarchy, and overflow,
  fix and re-render until a fresh look finds nothing, then run
  the claim. Quality bars for UI (hierarchy, narrow-viewport
  screenshot, no overflow), animation (subject travels with
  easing, labels inside margin never covering the subject,
  every frame works as a still, sound on visible events), and
  charts (labelled axes with units, no chartjunk or truncated
  axes, numbers pinned to source data), with loadable claim
  skeletons for each. `not_blank` alone is named the visual
  fake-done. `init --suggest` now treats named visual
  UI/chart/screenshot files as web-template signals and
  animation/storyboard files as video-template signals.
- Visual polish round 2 in the skill and `docs/recipes.md`
  section 5, from A/B rematch lessons: a final polish pass
  (one format per number, no dead empty space, typography
  hierarchy, spacing rhythm, label collisions at the densest
  frame, linear-by-default chart scale with disclosed log,
  tones never claimed as narration), real-capture screenshot
  binding (`url` capture or `baseline`; a drawn representation
  never satisfies a screenshot claim), generated data tables
  (never hand-typed numbers, one rounding rule,
  `consistent_values` pin), and claim skeletons updated to the
  real visual fields (`viewports`/`require_text`/`no_*` gates,
  `no_edge_clipping`/`safe_margin_px`/`min_contrast_ratio`,
  `chart` proof, video resolution/fps floors).
- Chart/data-visual proof on the `image` check: `chart`
  (`{kind: "bar", series | data+label_column+value_column,
  spec?, title?, x_label?, y_label?, baseline?, tolerance?,
  orientation?, bar_color?}`) measures bar length ratios from
  the decoded pixels against the claimed values, so
  wrong-height or reordered bars FAIL. Labels/title/axis
  labels are verified against the chart spec/source text (no
  OCR; unverified and lint-warned without one), and a non-zero
  axis baseline warns as a truncated axis in evidence and
  lint even when ratios pass. One series of solid-colour
  non-negative bars; stacked/grouped/line/pie fail closed.
- Chart readability/scale proof: values spanning 20x or more
  must declare `scale` (`linear`/`log`). Log bars are measured
  by log ratios from a positive baseline and must disclose
  `scale_label` in the spec; a spec declaring log while the
  claim does not FAILs as undisclosed. Tiny linear bars
  (under 16px or 5% of longest) warn unless `value_labels`
  verifies every value in the spec; `min_bar_px` gates bar
  length, `min_label_px` gates spec label font size, label
  collision geometry warns, and `order` verifies sorted bars
  (6+ unsorted warn). Evidence records scale, value range
  ratio, sorted flags and readability metrics; strength,
  explain and lint updated.
- Citation proof for documents/research: `text` and `document`
  checks gain `citations` (`true`, or `{min, timeout,
  expect_status, quotes}`). Every unique URL cited in the
  document (markdown links, reference definitions, hrefs, bare
  URLs; image embeds and code spans excluded, max 50) must
  resolve — fetched through the `url` check, inheriting SSRF
  safe-mode, body caps and timeouts — so a dead or fabricated
  link FAILs, and a document citing fewer than `min` URLs
  FAILs as unsourced. `quotes: [{url, quote}]` additionally
  asserts the quoted text appears on that cited page, catching
  fabricated quotes behind live links. Lint warns that
  reachable-only citations do not prove support.
- Numbers-consistency for documents: `consistent_values` on the
  `document` check proves the same named value (price, total,
  count, version, date) agrees across the document and other
  files (README, site copy, report). Entries are
  `{label, files, pattern?, value?}`: without `pattern` the
  labelled number is extracted, `pattern` (exactly one capture
  group, timeout-guarded) extracts dates/versions, `value` pins
  the expected figure. Formatting variants agree (`$1,000` =
  `1000` = `1000.00`); a missing label, two values in one file,
  or a mismatch FAILs with each file's value as evidence.
- Document completeness checks on `text` and `document`:
  `sections` (required headings in order), `title`/
  `require_title`, `min_words` (outside code blocks),
  `no_placeholders` (TODO/TBD/FIXME/REPLACE_ME/lorem ipsum/
  XXX/[insert ...], lookalike spellings folded), and
  `min_tables`/`tables_non_empty` (markdown pipe or
  tab-separated tables; header-only is empty). Placeholders
  in fenced/inline code FAIL by default;
  `allow_placeholders_in_code: true` exempts quoted examples
  only where the source text marks code — extracted PDF/DOCX
  text gets no guessed exemption. Schema, strength credit,
  explain lines, and lint (stock-only sections, completeness
  without a placeholder gate, tiny word floors) included.
- Majority recipes (`docs/recipes.md`, summarised in the skill):
  shortest honest claim shapes for the work agents mostly do —
  code bugfix/feature, document/report, research with citations
  (quoted phrase pinned on the live source page), and everyday
  file/automation jobs (fresh outputs + independent recount).
  Each names its checks, a copy-paste skeleton, what PASS does
  and does not prove, and the fake-done trap. `init --suggest`
  now treats research/citation/source/bibliography files as
  document-template signals.
- `showproof draft-claim`: drafts a claim deterministically from
  the git diff (no LLM) — changed files become file/image/video/
  text checks, changed tests become a command check with
  `expect_runner` where detectable, deletions become
  `exists: false` checks. `--out PATH` or stdout, `--base REF`
  includes committed changes. The draft cannot pass as-is:
  REPLACE_ME placeholders must be filled and bounds set real.
  Proof cheaper than doubt: the agent reviews a draft instead of
  composing a claim from scratch.
- Compact receipt (token saving): `showproof check --compact`
  prints a one-line verdict with strength, counts and a short
  non-claims note; on FAIL it lists only failed checks, passing
  checks stay silent. `--since receipt.json` prints a delta
  receipt listing only checks whose status/detail/evidence
  changed since a prior receipt. MCP `showproof_check` gains
  `compact` and `since_receipt` equivalents. Default output
  unchanged.
- PR sticky-comment receipt: `showproof pr-comment
  <bundle>/receipt.json` posts one compact receipt comment
  (verdict, strength, checks, non-claims) on a pull request and
  updates it in place on later runs via a hidden marker, instead
  of spamming new comments. Token from `$GITHUB_TOKEN` only,
  repo/PR from flags or Actions env, `--dry-run` prints the
  markdown with no network, missing token/repo/PR fails closed
  (exit 2). The GitHub Action gains `pr-comment`/`pr-number`/
  `github-token` inputs; the comment step runs separately after
  verification so the token never enters the claim-running
  step's environment.
- HTTP API JSON assertions: the `url` check gains
  `json_assertions` (`[{path, equals/contains/type/exists}]`
  over the parsed JSON response body, strict parsing, dot
  paths, credential-named values masked in evidence) and
  `headers_from_env` (`{header: ENV_VAR}` secret headers by
  environment reference, never literal in claim or receipt;
  unset variable FAILs before fetching). Beside the existing
  `expect_status` and `expect_headers` subset, an API claim
  now proves the returned data, not just a 200. SSRF safe-mode
  blocking, body cap, and total timeout are inherited
  unchanged; strength credits exact JSON pins, lint steers
  literal secret headers to `headers_from_env`.
- Sound-to-visible sync leg (`sound-sync`, warn only) in
  video-score: audio onset envelope vs picture-change envelope
  correlation in 0.5s bins (first 120s, piggybacking the
  cap-probe decodes). Warns only on a strong correlation at a
  clearly nonzero lag (sound events match picture events,
  shifted); quiet/continuous work with too few distinct events
  skips, honest weak correlation is not judged, and the score
  never caps or fails on sync. Correlation, best lag and event
  counts are recorded in the evidence.
- Template suggestion (token saving): `init --suggest` picks the
  starter template deterministically from local repo signals
  (changed files weighted most, media/data/document/web/code
  files, tests, api/route paths) and prints why; a previous claim
  in the project wins, its check structure reused with values
  blanked to REPLACE_ME. No LLM, no network.
- Non-claims line on every receipt: each verdict now states what
  it does not prove, derived deterministically from the claim
  shape (check types present/absent, fields asserted, strength
  band, claim provenance). Test counts without a verified runner,
  video-score technical-quality-only, fetched-URL, file-existence
  and weak/moderate strength limits are named in plain words on
  the terminal verdict, `receipt.md`, the bundle HTML, the
  GitHub summary and as `non_claims` in `receipt.json`/`--json`.
  FAIL receipts carry the short version. Capped at six lines,
  closing scope line always present.
- Test-count provenance (swarm round 3): `expect_runner` beside
  `min_tests_passed`/`max_tests_skipped` declares who printed the
  summary. Direct runner invocations and make/npm/yarn/pnpm
  recipes/scripts resolving one level to a runner are `verified`;
  a wrapper script declared with the runner it invokes live
  (not dead code, not --version/--collect-only, exit propagates)
  is `verified-via-wrapper`; `"custom"` is declared trust
  (bounds checked, strength capped at 8, no bounds bonus).
  Undeclared wrappers/unknown programs, workspace-local runner
  programs (`./pytest`, `PATH=. pytest`; gradlew/mvnw excepted),
  and summary-shaped literals printed by the command, wrapper
  printer lines, Makefile recipes or package scripts FAIL the
  bounds as self-printed/unverifiable with the exact fix.
  Evidence records `tests_provenance`; lint suggests the
  declaration.
- Test-weakening guard (opt-in): git check gains `test_guard`
  (`true`, or `{base, allow_test_deletions,
  allow_assertion_drop_pct, allow_skips_added,
  allow_test_count_drop, reason}`). Compares test files at the
  base commit (default `contains_commit`, else `HEAD`) against
  the working tree and FAILs on deleted test files, assertion
  drop, added skip/xfail markers, or lost tests past the declared
  allowances; allowances require a `reason`, recorded in the
  receipt with exact counts. Textual Python/JS/TS/Go/Rust
  patterns only, never on by default.
- MCP integration polish (swarm round 2): every tool now carries
  `title`, an open `outputSchema` for structuredContent validation,
  and honest `annotations` (lint/explain/compare read-only and
  closed-world; check/fix not read-only, open-world), and
  `initialize` returns server `instructions` with the
  PASS-before-done rule.

- SQLite database proof (swarm round 2): `data` check gains
  `format: sqlite` (inferred from `.db`/`.sqlite`/`.sqlite3`) with a
  read-only `query` (single SELECT/WITH with FROM, writes denied by
  authorizer, database opened mode=ro), bound `params`, `min_rows`/
  `max_rows`, `columns`, `no_nulls_in`, scalar `equals` (first cell),
  and `not_contains` over result cells. Credential columns masked in
  evidence; `SELECT 1` fails as proving nothing about the database.
- Feature round 10 (loop259): `badge --check FILE` staleness
  audit. The other operator candidates already existed
  (compare/log/doctor `--claim`/verify-dir/lint all have
  `--json`); a committed badge had no audit and stayed green
  after the evidence broke. `--check` re-runs the claim (same
  `--no-commands`/`--min-strength`/`--max-age-seconds` options)
  and exits 1 if the badge's verdict, counts, strength gate or
  named `--label` disagree with the fresh run, it is undated or
  future-dated, or older than the operator's
  `--badge-max-age-seconds N`; a current FAIL badge is honest
  and still exits 1, malformed/unreadable badges exit 2 before
  any check runs, and `--json` prints the machine-readable
  audit (label/path secret-masked like other receipts). Strict
  badge parsing: title, aria-label, visible text and fill
  colour must agree; DOCTYPE/entities, scripts, handlers and
  oversized files are refused, a FIFO badge cannot hang the
  run, and a badge rewritten mid-run is caught. `--check`
  writes no badge and cannot combine with `-o`/`--bundle`/
  `--exit-zero` (completions suppress those pairings too).
  Counts unchanged (15 check types, 12 subcommands, 5 MCP
  tools, 6 templates); anchors unchanged: demo 98, junk 100,
  templates 91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop259_feature.py` (15 tests).

- Settle round 252 (launch-checklist OWNER pin): a
  concurrent integrations edit shifted its OWNER lines
  (275... -> 288...) and pre-release line (381 -> 394);
  the internal launch checklist is refreshed (OWNER
  still 16 occurrences / 14 lines / 5 shipped files)
  and loop243 now derives every checklist line/count
  pin from the tree -- OWNER table, SECURITY, README
  badge/pre-release/gif/launch-comment, FAQ,
  integrations, install.sh, console scripts, summary
  length, README links -- failing with a named refresh
  instruction instead of a mystery mismatch. The other
  pins verified exact. integrations.md MCP/CI claims
  audited against code (5 tools, min_strength on
  check/fix/lint, no_commands on check/fix, CLI gate
  and safe-mode scope, doctor --claim recipe): no lies
  found, now pinned. New
  `tests/test_loop252_settle.py` (4 tests).
- Settle round 248 (schema parity + split-email masking):
  loop2's boundary-parity pin failed on video aspect_ratio
  (exemption pinned the old string-only pattern; the schema
  had gained the number branch and zero-component
  rejection). Not widened: aspect_ratio now has real
  boundary probes, and probing found real drift -- ECMA
  `\d`/`\s` in the schema vs Python's in the runtime
  (Arabic-Indic digits loaded, `\x85` around the colon
  loaded but schema-rejected, `\ufeff` the reverse) and no
  float-max bound on the number branch. Runtime digits/
  whitespace are explicit, the schema pattern spells
  nonzero components, the Python-whitespace class and a
  `(?![\s\S])` end anchor, number maximum is float max;
  a component/ratio outside float range stays
  runtime-rejected and is noted in the schema description.
  Sibling exemptions audited: sha256/git refs/codecs gained
  probes (trailing-newline, whitespace-set boundaries), the
  nonblank `\S` pattern became the explicit
  non-Python-whitespace class everywhere (ECMA `\S`
  accepted `\x85` paths the runtime calls blank, rejected
  `\ufeff` paths it accepts), url host/port parser rules
  are noted in the schema descriptions, and loop2's
  conditional helper now pins loop235's git `then: false`
  combo instead of asserting every `then` is a dict. The
  settle236 residual is closed: a fullwidth split email
  (`ｊａｎｅ ＠ realmail.io`) stayed readable because the
  whitespace-split gate needed ASCII `@`; the gate, fold
  suspicion, report mirror and `_dropped_email_span` now
  know every @/dot lookalike (small/fullwidth commercial
  at, one dot leader, small/fullwidth and ideographic
  full stops), including dot splits with a glued @
  (`jane@realmail . io` leaked too). Settle236 prose rules
  hold (cross whitespace only touching @/dot, never past
  a complete domain, dotless mention refused), a sentence
  terminator glued to the previous word is no longer
  crossed into the local part, and the PII scan resumes
  after a trimmed/refused dropped match so a second split
  address is not eaten by the first. Loop2/235/236/222 +
  new tests 213 passed; perf/secrets/claimparse kin 222
  passed. Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop248_settle.py` (76 tests).
- Settle round 246 (secrets): adjacent-token partial-eat
  leak fixed. The whitespace-dropped folded view glued
  "sk-... <JWT>" into one word, so the greedy sk- shape ate
  the JWT header segment and stopped at the dot, leaving
  ".payload.signature" shapeless and unmaskable in body
  excerpts (loop188's URL-echo test). A mask end that stops
  mid-token at a token separator now extends over the
  token-like remainder and over separator-joined split
  continuation fragments, in the folded plain/label/scheme
  spans and in the literal shaped/token scans -- covering
  adjacent tokens separated by whitespace or punctuation
  (including glued "sk-..._eyJ..." and "%20eyJ..."), JWT
  segments split after another token, split token prefixes
  ("ghp_... sk- live..."), and the 256-char dropped
  label/scheme cap stopping mid-token; a long scheme value
  ("password is <240 chars> <JWT>") is no longer rejected
  whole by the bounded-shape end-boundary guard. Honest
  prose preserved (task-live-streaming, token count, short
  sk- spellings, ".txt" after a token). Anchors unchanged:
  demo 98, junk 100, templates 91/100/95/91/80/87, raw cap
  49. New `tests/test_loop246_settle.py` (6 tests).
- MCP round 10 (loop245): the builtin fallback verifier now
  runs command checks under a self-contained Linux subreaper
  anchor like the engine (loop229) -- a setsid daemon with
  closed pipes escaped its PASS and wrote afterwards; it is
  terminated (spawn-on-SIGTERM and TERM-ignoring timeout
  leaders included) and the kill is named in the detail.
  MCP output preflight reaches CLI parity: sarif/junit/
  outdir spellings normalise (`nope/../out.sarif`, trailing
  slash) instead of failing in the writer after command
  checks ran, a regular file at `outdir/evidence` and an
  unwritable report parent/bundle/evidence directory refuse
  before any check, and the bundle-interior comparison
  NFC-folds (an NFD report path into an NFC bundle passed).
  NUL/lone-surrogate path arguments refuse up front naming
  the field, and a frame that is both request and response
  (method plus result/error) is Invalid Request, never
  executed. Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop245_mcp.py` (30 tests).
- Settle round 236 (CI/report stale pin): loop129's autolink
  pin expected `a\@evil.example`; email is PII-masked first
  (loop222), so both renders now pin
  `a\*\*\*\@evil.example` -- test-wrong, masking not
  weakened, autolink refusal still pinned. Probing the
  render found the code-wrong half: the whitespace-dropped
  folded view glued prose onto addresses ("contact
  jane.doe@realmail.io or @maintainer" masked from
  "contact" through "or"; "ping @maintainer see
  www.evil.example done" formed an address from a mention
  plus a dotted word and judged honest prose
  secret-shaped). Dropped email matches now re-anchor on
  the @ in the original, crossing whitespace only where it
  touches the @ or a dot, so split spellings still mask,
  prose stays readable, and a dotless domain (a mention)
  is refused. Literal/zero-width/fullwidth addresses and
  SSN/card/IBAN spans unchanged. CI kin 213 passed (only
  the flagged pair plus loop2's cross-theme schema-parity
  pin failed); secrets/data/textjson/docs/settle kin 112
  passed and bundle/settle kin 25 passed after the fix.
  Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop236_settle.py`.
- Docs round 10 (loop243): public surfaces re-audited against
  the current product (15 check types, 12 subcommands, 5 MCP
  tools, 6 templates, `--min-strength` gate surfaces,
  `doctor --claim`, `compare`, `receipt_version` 1, safe mode,
  hash chain/HMAC, JUnit/GitHub summary/SARIF, Action +
  pre-commit, HTML bundle, fix loop) by running the CLI
  (every `--help`, demo/example claims, template lint).
  Lies fixed: launch checklist's OWNER audit (16 occurrences
  on 14 lines in 5 shipped files, current line numbers; was
  "10 lines"), its stale pre-release line refs, SECURITY line
  ref, "three console scripts" (four), and README relative-
  link count (24 occurrences / 12 targets); v0.4.0 draft's
  "four MCP tools" (five), `showproof_fix` no_commands
  "missing" (it exists), templates "emit strength 80-100"
  (filled 80-100, raw cap 49), stale test-count snapshot,
  `uses:` count, and missing compare/min-strength/
  doctor --claim/archive highlights; FAQ/CONTRIBUTING bare
  `pip install` copy-pastes are now `python3 -m pip`, FAQ
  compare exit-2 list completed, offline ffmpeg wording
  tightened. Self-proof bundle still known-stale (receipt
  90 vs claim 88, local paths) and flagged in its README;
  deliberately not regenerated here. Anchors unchanged:
  demo 98, junk 100, templates 91/100/95/91/80/87, raw cap
  49, examples 91/98/94/91; 16 OWNER placeholders untouched.
  New `tests/test_loop243_docs.py`.
- Settle round (loop236): email PII masking no longer glues
  surrounding prose into the address. The whitespace-dropped
  folded view collapsed "contact jane.doe@realmail.io or
  @maintainer" into a mega-address (and a mention plus a
  later dotted word into an address from nothing, which also
  made honest prose secret-shaped); the dropped email match
  is now re-anchored on the `@` in the original, crossing
  whitespace only where it touches the `@` or a dot, never
  past a complete domain, and refusing a dotless domain.
  Literal, zero-width-split, and fullwidth addresses mask
  exactly as before; SSN/card/IBAN spans untouched. The
  loop129 autolink pin now expects the masked email form.
  Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop236_settle.py`.
- Perf round 10 (loop240): huge-claim lint 18.7s -> ~3-4s
  (500 checks x 20 honest needles, shared box; regex
  searches 293,523 -> ~68k, fold views 1,502 -> ~0). Lint
  joined needles with a NUL separator that is
  fold-suspicious, so every honest field paid the full
  folded-mask + labelled scans and the folded view joined
  "api_key=" to the next needle into a cross-needle false
  hit; the join is now " and ; " (semicolon breaks values,
  "and" stops the whitespace-dropped view). Gate
  prefilters with identical verdicts (fuzzed old vs new,
  3,568 texts x 10 functions, 0 diffs): ws-split and
  digit-gate necessary-shape cores, reduced trigger cores
  for the no-trigger case, shared lowered copies, ws-split
  verdict settled once per folded mask, equal-length
  needle sets settled without the gram count. Command
  supervisor anchor spawns with -S (stdlib-only; site init
  was pure startup cost, daemon protection unchanged).
  Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop240_perf.py` (8 tests); stale loop198
  trigger-mechanism pins updated.
- Settle round (loop242, test infrastructure only, no
  product change): the suite now passes with TMPDIR inside
  the repo (the polish loop's tmp-<theme>/ convention).
  "Outside a repo" tests assumed tmp_path/mkdtemp is outside
  any git repo, so loop147's git-outside-repo test and
  test_showproof's twin judged this repo's dirty tree
  instead; the precommit no-claims tests (loop119/loop2/
  loop135) passed only via cwd-relative `git ls-files`.
  New `tests/conftest.py` provides `make_non_repo_dir()` /
  the `non_repo_dir` fixture -- a real directory with no
  `.git` ancestor, verified with real git (GIT_CEILING
  cannot help: the product scrubs ambient GIT_* on
  purpose) -- and those five tests use it. Anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/
  80/87, raw cap 49, examples 91/98/94/91. New
  `tests/test_loop242_settle.py` (6 tests).
- Web round 10 (loop241): X-JWT/X-MFA/X-2FA/X-Sig/X-HMAC/
  X-DSN/X-Mnemonic/X-Cred headers are now sensitive (stripped
  on cross-origin redirects, recorded redacted; `?hmac=` joins
  both URL redaction mirrors). `SameSite=None` and
  `Partitioned` cookies without `Secure` (Partitioned also
  needs `SameSite=None`) are dropped like a browser drops
  them instead of carrying a session to the dashboard. A
  standalone 0x80 under `charset=gbk` decodes as € (gb18030:
  U+0080), as visitors read it. A 5000-digit or
  superscript-digit `Content-Length` fails the check cleanly
  instead of crashing it, and huge server header values are
  truncated in failures/evidence (full values still compare).
  Screenshot capture publishes only a successful regular
  capture, atomically: failed/timed-out/oversize/empty
  captures leave the previous destination file untouched and
  no partial PNG behind, a link at the capture name is
  disregarded, tab/newline/backslash URLs are refused before
  launch, and Chromium stderr no longer leaks profile/
  capture-temp paths. Anchors unchanged: demo 98, junk 100,
  templates 91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop241_web.py` (8 tests).
- Git round 9 (loop237): promisor exemption now requires a
  remote git could actually fetch from. `extensions.
  partialclone` naming a nonexistent remote, a promisor
  remote with no url, or an extensions value emptied by a
  later entry exempted a missing blob no promisor could
  supply, so clean passed over a hollow repo (git cannot
  lazy-fetch in those shapes; probed -- usable shapes keep
  the exemption). A FIFO `objects/info/alternates` inside a
  submodule burned the full 60s status timeout via the parent
  status recursion; it now fails fast like the checked repo.
  A stash/unfinished merge in a deinitialized submodule's
  retained gitdir is named; bisect state files beyond
  `BISECT_LOG`, `REBASE_HEAD`, `MERGE_MODE`, ref locks
  (`refs/heads/main.lock`), and sibling worktrees carrying
  unfinished-operation state (`worktree_in_progress_count`)
  are named, never counted dirty. Pinned sound: fsmonitor/
  post-index-change/reference-transaction hooks and an
  `include.path` filter never execute, `config.worktree`
  redirect and submodule `ignore=all` cannot hide dirt,
  autocrlf does not hide a CRLF edit, bare secret-shaped
  names and a secret-shaped promisor remote are redacted,
  non-UTF-8 names stay distinct, LFS pointer named with a
  local lfs driver unexecuted, replace refs cannot forge
  `contains_commit`. Anchors unchanged: demo 98, junk 100,
  templates 91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop237_git.py` (24 tests).
- Fresh-eyes round 8 (loop238): repo and installed
  `skills/showproof/SKILL.md` verified byte-identical (cmp), no
  resync needed. New-agent journeys (code/web/video/data:
  init/doctor --claim, lint/explain, FAIL, fix, bundle, compare,
  badge, `log --trend`, `watch --min-strength`) fixed: checking
  the untouched web template left an empty `REPLACE_ME/`
  directory (screenshot capture created the destination's parent
  chain before launching Chromium; it now captures into the
  nearest existing ancestor and creates the chain only when
  publishing, naming a non-directory ancestor before launch); a
  command failing with "No module named X" (the code template's
  `python3 -m pytest` on a pytest-less python3) now names
  installing the package for the interpreter the command calls
  or pointing at the venv interpreter; verify-dir on a missing
  directory, compare on a bundle with no receipt.json,
  `init --from` a missing artifact, an empty `checks` list, and
  a report/badge output that is a directory now name the fix.
  Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop238_fresh.py`.
- Strength/lint round 8 (loop239): explicit opt-outs bind
  (not_blank: false / sub-floor min_stdev caps visual at 6,
  32/34 -> 26; not_static: false 37 -> 31; not_silent: false
  with no loudness floor caps audio specificity, 28 -> 25),
  size/shape-only content piles cap at 2 specificity and
  half coverage weight (54 -> 40 alone, 77 -> 62 beside one
  pytest command, lint names file/text size-only too),
  archive glob members earn by literal anchor (all-glob
  lists 31 -> 28/29, exact names stay 31), generic data
  columns count a quarter (30 -> 28), exclusion filter
  flags (--ignore-glob/--deselect-glob/
  --testPathIgnorePatterns/--exclude/-k 'not ...') are
  named and deduct like retry modes (command 20 -> 17,
  weak-mode deduction capped at 3), stock page-furniture
  needles and generic success equals pins earn boilerplate
  credit (25/30 -> 19/22, 30 -> 25; equals "ok" keeps its
  pin credit), and git clean: false caps at 4 specificity
  (25 -> 23). All-15-types weak composite ~100 -> 91 with
  14 named weaknesses; MCP lint parity pinned. Anchors
  unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49, examples 91/98/94/91.
  New `tests/test_loop239_lint.py` (18 tests).
- Claim-parse round 7 (loop235): inline json
  `equals`/`contains`/`data` must be JSON values -- a Python
  set/bytes/tuple/Decimal/object or non-string object keys
  loaded, could never equal strict-JSON evidence, and rode
  into `claim_hash` via `default=str` (set order varied with
  the hash seed, an object hashed its address, `{1: "a"}`
  collided with `{"1": "a"}`); now a `ClaimError`. Load-time
  contradictions: a video `aspect_ratio` no dimensions inside
  the width/height bounds can have (1% tolerance), screenshot
  capture dimension bounds contradicting the effective
  viewport (1280x800 default included), and git
  `clean: false` + `changed_files_max: 0` (also encoded in
  `claim.schema.json`). Bare-check wrap guidance now fires
  for any string `type`, matching the MCP fallback (a typo'd
  `"File"`/`"banana"` type previously got no wrap guidance).
  Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop235_claimparse.py` (100 tests).
- Fix round 7 (loop233): history append no longer corrupts
  numbered fixed outputs (`--history-file claim.fixed-2.json`
  appended into the fixed claim and exited 0; audio-in-.mp4
  `.fixed.m4a` was unprotected) -- preflight protects every
  existing candidate plus the first free one, and a post-fix
  guard skips the record if numbering shifted onto the
  history target mid-run. An external slopgone lacking
  width/height (or a `cues` parameter) now drops exactly
  those options with a note instead of dying with
  UnboundLocalError. Engine output that lies about its
  container (Matroska bytes in `.fixed.mp4`, garbage, a video
  stream in an audio-only `.m4a`) is a failed fix with the
  output deleted, never [FIXED] with a claim pointing at it.
  Ctrl-C on a later file or during the after-score removes
  this run's orphaned `.fixed` outputs. Still-FAIL listing
  dedupes by identity, not basename/failure text. Audio-only
  loudnorm notes dropped subtitle/data streams and codec
  pins it cannot meet. Antiphase (score capped 64) and
  ultrasonic audio still FAIL after fix; safe-mode fix
  executes nothing; `--min-strength` CLI/MCP parity pinned.
  New `tests/test_loop233_fix.py`.
- Command round 9 (loop229): Linux command checks now run
  under a subreaper supervisor anchor. A SIGTERM handler in a
  backgrounded child spawning a setsid daemon with a scrubbed
  environment and closed pipes orphaned it past a PASS (the
  leader exited before any snapshot; invisible to group,
  snapshot, token and pipes) -- orphans now reparent to the
  anchor and are terminated before the verdict, and the
  anchor kills the tree if the verifier dies. Off Linux the
  fully-scrubbed shape stays the documented residual. Fixed:
  an env secret echoed split by a newline/slash/comma/other
  punctuation, or with its own separators dropped, survived
  the known-secret scrubber into the receipt; list-form
  command-not-found/not-executable now carries the fresh-
  shell/venv guidance the shell form already gave. New
  accountable summaries: ctest (did-not-run list moves
  skipped/disabled out of the passed percent; `-N` listing
  stays unaccountable), behave (undefined steps with no
  failed scenario is a dry run, rejected), forge (aggregate
  line only). Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop229_command.py` (52 tests); stale ctest /
  incomplete-output pins settled in loop86/136/201.
- Packaging round 10 (loop234): static audit only -- the
  execution-risk block on downloaded setuptools still bars a
  real wheel/sdist build and was not worked around.
  Predicted sdist ~400 files / ~9.9 MB, wheel payload 31
  files (30 modules + py.typed; round 9's 33 was a
  miscount), no research/junks/visual-smoke/history/
  evidence/secret/scratch leak, secret-shaped strings only
  as test fixtures, stdlib-only runtime imports (yaml and
  slopgone optional, compression.zstd 3.14-guarded) so the
  zero-dependency metadata is truthful, version/OWNER/
  license-form pinned (16 OWNER placeholders, 0.3.0,
  pre-PEP-639). Fixed: `.gitignore` now covers `tmp-*/`
  worker scratch dirs and leading-dash probe files
  (`-x.json`), previously one `git add -A` from committing
  probe junk (MANIFEST.in never shipped them). Known
  owner-gated gap pinned, not fixed: README relative links
  and the demo.gif image render on GitHub, not in the PyPI
  long-description, until OWNER launch URLs land. Anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49. New `tests/test_loop234_packaging.py`.
- CI round 10 (loop232): runner file-command forgery closed
  beyond `$GITHUB_OUTPUT`. Command checks inherited
  `$GITHUB_ENV`/`$GITHUB_PATH`/`$GITHUB_STATE`/
  `$GITHUB_STEP_SUMMARY` (and `$GITHUB_OUTPUT` in plain CI), so
  a claim could set environment/PATH for every later step or
  append a fake PASS table -- or filler suppressing the real
  one -- to the job summary. The engine withholds all five
  inherited variables from command children (explicit claim
  `env` still honoured; receipt notes `runner_env_withheld`),
  the composite action snapshots/truncates env/path/state
  alongside output (every restorable file restored even when
  another was replaced), and `check`/`verify-dir` snapshot/
  restore the summary around the checks so only the engine's
  table lands; a replaced/shrunk summary is exit 2. A summary
  within ~110 bytes of the cap no longer raw-cuts the pinned
  verdict + strength-gate lines mid-word: tiny budgets degrade
  to a compact verdict + gate line. The pre-commit hook's error
  line escapes bidi/format/C1 characters (log_safe), not just
  C0. The release workflow asserts every entry point's
  `--version` against the tag on the installed wheel; CI smoke
  exercises `doctor --claim` and the integrations doc gains the
  CI preflight recipe. Anchors unchanged: demo 98, junk 100,
  templates 91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop232_ci.py`.
- Text/JSON/diff round 7 (loop228): needle-side bidi and
  break-variant honesty. A `not_contains` needle carrying a
  bidi override (`SE\u202eCRET`) normalized to its displayed
  reading only, so the plain forbidden word PASSed; needles
  now match on either reading and `contains` searches the
  haystack's logical reading too (in-memory, streaming,
  parsed-data, command-stream, MCP builtin). Soft-hyphen
  and dehyphenation joins now accept VT/NEL/LS/PS breaks
  and invisible characters around the break, a soft hyphen
  survives a streaming chunk boundary, and its indent run
  collapses in the tail. The MCP builtin's invisible set
  had drifted (Arabic/Egyptian format controls split a
  needle there); enclosing combining marks (keycap/circle/
  square), Cherokee/Lisu S shapes, and braille-blank gaps
  now fold for `not_contains`. Text/document/url excerpts
  and the json evidence value/failures mask bare SSN/card/
  email shapes, and literal PII masks before the folded
  pass so an email's word boundaries survive. The digit
  gate's JWT alternative was O(n^2) on a long token (a 1MB
  single-token text file hung the labelled-secret scan);
  it is anchored to a token start, losing no match. Anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49. New `tests/test_loop228_textjson.py`.
- Docs round 9 (loop231): public surfaces re-audited after
  `doctor --claim`, `watch --min-strength`, compare gates,
  secrets/PII masking, and evidence echo bounds. README's
  doctor required list now names ffmpeg for the
  image/screenshot/diff blank gate, ffprobe for AVIF/HEIF, and
  the vendored slopgone row for video-score (FAQ and SKILL
  likewise; FAQ gains `doctor --claim`); README no longer says
  ffmpeg is used "if present" (those checks FAIL without it),
  its install block is `python3 -m pip` for python3-only boxes,
  and its lint/explain redaction sentence now covers
  token/PII shapes in split/respelled spellings plus the
  4096-char recorded-string echo bound. SKILL scopes MCP
  `min_strength` to check/fix/lint and names the compare
  gate-lowered exit-1 / untrustworthy exit-2 cases. CLI help:
  doctor's exit line names present-but-broken degraded tools
  blocking under `--claim`, compare's gate help lists stripped
  strength and missing/future `checked_at`, and lint's gate
  help no longer claims checks pass or a receipt records it.
  Counts truthful (15 types, 6 templates, 5 MCP tools, 12
  subcommands; gate check/verify-dir/lint/fix/badge/watch);
  anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49; 16 OWNER placeholders
  untouched; self-proof stale note verified, bundle not
  regenerated. New `tests/test_loop231_docs.py`.
- History/compare/badge round 8 (loop230): check-level detail
  now cross-checks the status word. Flipping a failing check to
  status "pass" while leaving passed=false / failures=[...]
  behind gated green in compare and trend (recomputation read
  only the status); such receipts/entries are inconsistent and
  the regression gates refuse them (exit 2). Compare also flags
  a forged score_percent on history-shaped receipts (trend
  already did), trend/log flag a present-but-unreadable check
  list as inconsistent instead of a clean counts-only PASS
  (absent list stays legacy), and compare refuses a claim file
  carrying a stray "status": "pass" on claim-spec checks (or
  empty checks) as a claim, while a metadata-stripped receipt
  still loads and is refused by the gate. Anchors unchanged:
  demo 98, junk 100, templates 91/100/95/91/80/87, raw cap 49.
  New `tests/test_loop230_history.py`.
- Settle round 227 (perf/secrets stale pins): both flagged
  pins test-wrong, masking not weakened. Loop198's counting
  pattern only implemented `search`; `_looks_secret` scans
  with `finditer` so prose furniture ("password: required")
  is skipped while a later real secret still judges -- the
  pin now counts scans, not the method name. Loop173 pinned
  `Authorization: Bearer <value>` masking the scheme word
  too; the scheme is not secret (bare `Bearer ***` already
  pinned), the value and its bare repeats stay masked, so
  `Authorization: Bearer ***` / `Token ***` is the settled
  form. Sweep of the perf/secrets kin (179 passed) found
  two more brittle loop7 pins, fixed the same way: band
  windows in `array('d')` compared by value, and command
  counting across both `subprocess.run` and `Popen` (the
  plain arc decode streams). One code-wrong find: a bare
  `?key=...` fragment stopped judging secret because the
  `_SECRET_SHAPED_CORES` gate lacked the query cores while
  extraction/redaction still masked the value; gate widened
  with `_QUERY_SECRET_CORES`. Anchors unchanged: demo 98,
  junk 100, templates 91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop227_settle.py`.
- Secrets round 6 (loop222): split/respelled secret parity.
  Lint/explain missed invisible-split secrets in hand-written
  needles while scaffold refused the identical text; the same
  drift let ANSI/whitespace-split and fullwidth/combining/
  confusable token spellings, compound labels
  (dbpassword=/secretkey=/session_id=/otp_code=/AccountKey=/
  access-key-id=/db_pass=/passphrase=), token-in-userinfo,
  PII shapes (SSN/card/email/IBAN, data cells only before),
  split/respelled known env/labelled values, and
  userinfo/PII secrets straddling truncation cuts leak on
  some of lint/explain/strength/report/bundle/history/
  compare/badge/MCP/CLI. Strength now owns one canonical
  folded scan (ANSI/format/combining dropped, NFKD +
  confusables, whitespace-kept/dropped views with original-
  spacing boundary validation so task-live-streaming and
  author=/tokenizer=/secretary= stay readable), compound-
  label and PII masks, truncation-straddle masking (hash
  markers stay distinct), and folded known-secret grams;
  checks' data mask delegates, scaffold refusal and lint
  warnings use the same detection, report/explain gates
  mirror it, and summarize/untrusted re-emit redact every
  string. Stale claim-format scaffold gate line fixed (the
  placeholder gate list, not a single REPLACE_ME). Anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49. New `tests/test_loop222_secrets.py`.
- Image round 8 (loop225): prefix polyglots and sampled identity.
  An HTML/ZIP prefix in front of a JPEG, GIF, or JPEG 2000 file
  PASSed image/diff/baseline (those decoders scan forward for the
  signature); leading data before the signature now FAILs like
  trailing data after the logical end. A 100-frame animation
  differing only in an unsampled frame measured mean diff 0 and
  claimed `identical`; identical now requires every frame
  compared. An APNG `acTL` overstating the frame count no longer
  inflates `frames_total` (fcTL chunks are the played frames).
  Uncompressed truecolour TGA (00 00 02 00, the CUR magic with
  count 0) was judged a 0x0 cursor and always failed; implausible
  ICO/CUR directories now fall through to the decoder. PNG bytes
  named `.jls`/`.sgi`/`.rgb`/`.ras`/`.j2k`/`.jpx`/`.pnm`/`.targa`
  PASSed; those extensions are now judged. New
  `tests/test_loop225_image.py`.
- Verify-dir/watch round 7 (loop226): the empty-dir nested hint
  no longer counts claim-shaped files under tool internals,
  virtualenvs, caches or `junks`, now lists a symlinked
  subdirectory one level deep, reaches deeper nesting, names a
  lone `claim.schema.json` as the excluded schema, and says when
  its entry/depth budget truncated the scan instead of implying
  nothing is nested (lazy scandir; a huge tree is never
  materialised for a hint). A shared included suite rewritten
  mid-run errors every including claim with its own corrective
  history record (only the first owner errored before, leaving
  the others' PASS as their latest record). A hardlink/symlink
  alias of a verified claim appearing or disappearing mid-run is
  a note, not an unverified/deleted claim sinking the aggregate
  to 0; genuinely new or vanished claims still error.
  Dangling-symlink and symlink-loop claim files are named as
  such instead of "(missing)". Watch snapshots now carry device
  and owner alongside inode/mode, so a mount swap aliasing an
  inode number or a chown of a fresh file registers. Anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49. New `tests/test_loop226_verifydir.py`.
- Video round 8 + junk-30 settle (loop217): junk-30's event
  count drift (21 vs the loop-178 doc's 20) was neither side
  wrong -- calibrations measured sfx.wav (20; the real 13.2s
  footstep swell-suppressed), final.mp4 reads 21 matching its
  README (AAC lifts the step out of suppression); both counts
  and event times pinned exact, docs name the file. New
  fake-PASSes closed: a video renamed .mp3/.m4a/.wav/.gif/.png
  and Matroska-muxed VP9+AAC named .webm scored 100 (audio/
  image names and the WebM audio codec now fail/cap; real
  GIF/WebP/PNG and VP9+Opus keep their names); antiphase
  stereo cancelling in mono fold-down scored 95 (caps at 64,
  channel RMS + mono mean recorded) and a dead stereo channel
  scored 95 (caps below post-ready; wide stereo and quiet 5.1
  surrounds are not faults); invisible ASS captions
  (transparent/off-screen/zero-size/drawing-mode cues) measured
  100% coverage (ASS now judged with styling, invisible cues
  counted, visible ASS unchanged); a 0.25s-half black/white
  strobe reported 0s black under blackdetect d=0.4 (now 0.1);
  a continuous bed declared profile sfx scored 100
  (sfx-restraint leg caps <5% silence); freeze/black detectors
  judge a <=960px-wide copy instead of full 8K frames.
  test_loop217_video; anchors junk-01 100, junk-30 94 exact.
- Archive round 6 (loop219): member-stream completeness and
  disguised-name honesty. A zip member whose deflate/bzip2/lzma
  stream was truncated after its last output byte, carried
  garbage after the stream end, or was empty with no stream at
  all counted and CRC'd clean (`contents_verified` on a prefix);
  the decompressor must now end exactly at the member data.
  Stored members whose compressed size disagrees with their
  contents, unsupported compression methods on directory
  entries, non-zero tar member padding, and member names
  carrying default-ignorable characters the archive set had
  drifted from (variation selectors, Hangul/Khmer/Mongolian
  fillers, combining grapheme joiner, C1 controls, braille
  blank) or a trailing unicode-space segment now FAIL.
  Secret-shaped member names are masked in evidence/failures,
  and labelled values are collected from every member name
  (past the receipt listing cap) so a bare sibling cannot leak.
  Scaffold's secret gate now trips on labelled members
  (`api_key=<value>.txt`, `Bearer <value>.txt`), key material
  renamed past its suffix (`cert.pem.txt`), and credential
  words inside a basename (`mysecret.txt`), without naming the
  member. Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop219_archive.py`.
- Feature round 9 (loop221): `doctor --claim PATH` preflight.
  Doctor reported every tool, so an agent could not tell whether
  a missing Chromium mattered for its file-only claim, or
  whether a video claim's FAIL was the work or a missing
  ffmpeg. Now `doctor --claim claim.json` loads the claim
  (includes merged; unloadable claim exits 2 before any probe)
  and reports only the tools its checks need: required (a check
  cannot PASS without it — ffmpeg/ffprobe for video/audio/
  video-score, ffmpeg for the image/screenshot/diff blank/decode
  gate, ffprobe for AVIF/HEIF dimensions, Chromium for a
  screenshot url, git, pdfinfo for a PDF page bound) vs degraded
  (a PDF without pdftotext falls back to the minimal parser;
  present-but-broken pdftotext still blocks, its rejection is
  final). Irrelevant missing tools neither print nor fail;
  degraded-missing exits 0 named, `--strict` with `--claim`
  fails on degraded needs and still ignores irrelevant tools.
  Preflight runs no check, executes no claim command, fetches
  no URL, probes no claim-supplied `chromium_path`, writes no
  history — command checks and a claim-supplied browser are
  named not probed, never verified, and the claim cannot
  declare its own needs (unknown fields still exit 2). `--json`
  adds a `claim` object plus a per-tool `needed` tag; plain
  `doctor` output/exit codes unchanged, shell completions pick
  the flag up from the parser. No MCP/Action/pre-commit
  surface: none of them run doctor. Counts unchanged (15 check
  types, 6 templates, 5 MCP tools, 12 subcommands); anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49.
- Settle round 220 (MCP stale pins): all three flagged pins
  were test-wrong, no behaviour change. The loop87 schema
  test assumed every non-fix tool takes `claim`/`claim_path`
  via `anyOf`; `showproof_compare` correctly requires
  `old_path`/`new_path` (the pin now branches per tool and
  checks the server enforces exactly the advertised
  requirements). The loop114 garbage-frame test pinned a
  lone-surrogate id echoed back; loop210 made it an Invalid
  Request (`-32600`, id null, no surrogate escape on the
  wire). The loop128 test pinned `1e999` as a tool `isError`;
  strict frame numbers (loop210) make it a Parse error
  (`-32700`, id null) before any check runs. Neither refusal
  is weakened; a valid surrogate pair still echoes. MCP kin
  suites sweep clean apart from these three. Anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49. New `tests/test_loop220_settle.py`.
- Settle + init/scaffold round (loop218): settled the two
  flagged pins as test-wrong — a zero-width space in `--task`
  is refused by the metadata format contract (ZWNJ/ZWJ and
  Arabic format signs stay legal; the lookalike placeholder
  cap/lint is now pinned through a needle), and the git-tip
  "outside a repo" case assumed a basetemp outside any repo.
  Legal Arabic format signs split the placeholder past every
  guard (`REPLACE` + U+0600 + `ME` in a task scored 73
  lint-clean, and in an artifact scaffolded a PASS): strength
  folding and search normalization now strip every format
  character. The scaffold placeholder gate listed only exact
  spellings while strength caps the respellings, so
  `replace_me`/`REPLACEME`/`REPLACE__ME`/`REPLACE.ME`/
  `replace--me`/`todo`/`tbd`/`LOREM IPSUM` artifacts
  scaffolded PASSes on the filler; the gate lists the
  variants. An invisible-split secret (`sk-` + zero-width or
  Arabic format sign + `live-…`) was pinned as a needle and
  accepted in `--task`; scaffold's secret scan retests with
  format characters removed. `init --task` over the 4,096
  metadata cap is refused in every mode (template/default
  wrote a claim every later command rejected). Anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49.
- Settle + CLI round 7 (loop215): settled the two stale loop183
  compare pins — test-wrong, not code-wrong. They expected
  `compare good.claim.json good.claim.json --json` exit 0, but
  loop197 deliberately made compare refuse a claim file diffed
  as a receipt (nonsense REMOVED/ADDED at exit 0; the refusal
  names the `--bundle`/`check --json` fix), and the compare
  help/README/SKILL contract is receipts only. The pins now
  diff a real receipt and pin the claim refusal at exit 2;
  the refusal is not weakened. CLI adversarial sweep fixed:
  `watch --interval` was the one numeric flag the strict
  parsing sweep missed (`+2`, ` 2`, `1_0`, non-ASCII digits
  parsed via float() while --max-age-seconds/--jobs/
  --min-strength/--limit refuse them) — now plain ASCII
  decimal only, exit 2, valid spellings unchanged; and
  case-only short-flag typos (`badge -O`, `log -N`) now get
  the did-you-mean every long-flag typo already had. Pinned
  sound: every subcommand help, shortest unambiguous
  abbreviations, per-flag typo suggestions, exit-code honesty,
  --json purity with side outputs, broken pipe/dev-full/
  closed stdout, env inventory == docs/faq.md, completions
  truth for bash/zsh/fish, error-prefix and secret/path
  redaction. Anchors unchanged (demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49).
- Document round 9 (loop216): chart legend series names,
  category-axis labels, and data-label values live in `c:v`
  caches nobody read, so a needle there escaped `not_contains`
  in DOCX and XLSX alike; they now extract when the legend,
  axis, or data-label flags display them, and a deleted axis,
  auto-deleted chart title, or legend-less series name no
  longer proves `contains`. DrawingML shape/chart text
  coloured like the explicit shape fill behind it (white
  `a:t` or a white textbox run on a white-filled shape) and
  symbol-font `a:t` counted as displayed; both are excluded
  (undeclared fill stays an unknown background, white-on-dark
  stays). A `vbaProject.bin`/ActiveX part in a `.docx`/`.xlsx`,
  a displayed subdocument reference or ActiveX control, and
  a PDF with an XFA form, document-level JavaScript, or a
  JavaScript open action are refused by name — code or an
  external file can rewrite the displayed text, and external
  relationships are never fetched. Markdown/altChunk hidden
  HTML now also covers closed `<details>` content beyond its
  summary, simple `<style>`-block class/id/tag hiding rules
  (inline overrides and `!important` honoured), and
  `opacity:0%`/`scale(0)`/off-screen/clip/near-white/alpha-0
  style spellings. Pinned sound: bare secret-shaped tokens
  masked in document excerpts, XLSX first/even printed
  headers gated on their sheet flags, external-link caches
  and embedded chart workbooks not extracted, image alt
  text absent, duplicate zip parts refused, 20k-deep nesting,
  and scanned-PDF page/contains/not_contains honesty.
- Data round 9 (loop214): secret-shaped masking in data
  receipts now covers compound assignment labels
  (`client_secret=`, `refresh_token=`, `pwd=`, `AccountKey=`,
  `Authorization: Token ...`), telegram/Discord/xapp token
  shapes, PGP private-key headers and token-in-username
  userinfo, plus splitter/lookalike respellings (a token split
  by zero-width/ANSI/space/newline or written fullwidth masks
  as the token it renders as) and PII shapes (SSN, Luhn-valid
  payment card, email, IBAN) in mismatch examples, recorded
  column names and failures — every receipt surface inherits
  the masking. Scaffold distinct rows are canonical, not
  syntactic: 50 respelled copies of one record (leading zeros,
  trailing spaces, case flips, `1` vs `1.0`, null spellings)
  no longer PASS a gutted dataset, and the recount shares the
  canonicalizer verbatim. A semicolon/tab/pipe-delimited file
  renamed `.csv` is refused by `init --from` instead of
  scaffolding a one-literal-column PASS, and a PII-shaped
  column name or JSON string value is never copied into a
  scaffolded claim.

- Settle + report-bounds round (loop212): the two stale MCP
  `no_commands` null pins were test-wrong — explicit `null` is
  refused by the uniform null rule ("argument(s) must not be
  null: …; omit optional arguments instead", docs/integrations,
  loop-192) before the boolean check, and the pins now expect
  that message; refusal stays strict, nothing runs. Report
  echoes are bounded per string at 4,096 chars with a
  `[truncated, N chars total, sha256:…]` marker: a 200KB
  path/command/url/needle in a claim is still judged in full
  (claim hash unchanged), but its name/detail/evidence echoes
  no longer make an ~800KB receipt (doubled over MCP). The
  bound sits at the report choke points (`summarize()` for
  fresh verdicts, the untrusted-object scrub for forged/old
  receipts and history entries re-emitted by compare/log/
  trend, fix/explain/lint returns, and the MCP wire), not at
  claim load, so a forged receipt cannot bypass it; strings
  at or under the cap are byte-identical, and copied bundle
  evidence keeps its bundle-relative reference.
- Docs settle + fresh-eyes round 7 (loop213): settled the
  flagged loop200 SPEC pin — the test pinned an exact line
  break, SPEC had only re-wrapped when the `init --from`/chain
  lines landed, so the pin is whitespace-normalized with the
  `--min-strength` gate set (check/verify-dir/lint/fix/badge/
  watch) still exact. Fresh-eyes journey (init code/web/video/
  data, lint/explain, FAIL, fix, bundle, compare, badge,
  `log --trend`, `watch --min-strength`) fixed: SKILL.md said
  the gate "exits 1" with watch in the list (watch reports
  FAIL, keeps watching, Ctrl-C exits 0); bare `pip install .`
  copy-paste in integrations/examples/SKILL is now
  `python3 -m pip install .` for python3-only boxes; explain
  called `stdout_contains` "output" (now names stdout/stderr,
  the other stream does not count); claim/receipt not-found
  errors name the fix (check the path / `showproof init`,
  pass a bundle dir or receipt.json). Anchors unchanged
  (demo 98, junk 100, templates 91/100/95/91/80/87, raw cap
  49), 16 OWNER placeholders untouched, self-proof stale
  note verified accurate and its bundle not regenerated.
- Git round 8 (loop207): a FIFO `objects/info/alternates` no
  longer hangs the check (fails fast, named
  `object_alternates_unreadable`); alternates are read bounded
  and every repo-controlled evidence string is length-capped
  with a truncation marker, control/bidi-escaped (ANSI or
  newline filenames no longer repaint/forge receipt lines),
  and labelled-secret-scrubbed (a tag/branch/file named
  `token=<value>` no longer leaks the value).
  The promisor exemption for missing objects is per-repository:
  a partial-clone submodule no longer exempts a missing parent
  blob, or vice versa. Squash merges and identical-result
  `cherry-pick -n` are named in `in_progress_operations`
  (`squash-merge`/`merge-message`); stale lock files
  (`git_lock_files`), grafts files, and replace refs are named
  instead of silently neutralized, as are submodule alternates/
  shallow/grafts/replace/locks and locked/prunable sibling
  worktrees. The self-inflicted grafts-deprecation hint no
  longer pollutes `status_warnings` on every clean repo.
- Web round 9 (loop211): charset labels are now the WHATWG
  allowlist — `charset=utf-32`/`cp037` bodies no longer decode
  as text no browser reads, `charset=rot13`/`base64`/`hex` no
  longer crash the check, the replacement encoding
  (`iso-2022-kr`) reads as U+FFFD, `ecma-118` is Greek again
  (was GBK), and an unrecognized label (`latin-1`) lets the
  meta prescan win. `Key`/`X-Key`/`Signature`/`X-Private` (and
  other `...key` names) are sensitive headers: stripped on
  cross-origin redirects and redacted in receipts.
  Screenshot capture errors redact the same URL parameters as
  the receipt (`pwd`/`otp`/`pin`/`pass`/`bearer`/`cookie` had
  drifted), scrub token-in-username userinfo, and keep port 0.
  A `Secure` cookie set over `http://localhost`/`127.0.0.1`
  is carried across redirects, as in a browser (loopback is
  trustworthy); other http hosts keep the https-only rule.
  Bidi/control characters in a claimed URL are percent-encoded
  in the receipt instead of reordering how it reads.
- Strength/lint round 7 (loop209): self-carrying inline
  text/json earns no specificity on the raw strength/lint
  surface either (a six-inline pile scored 60, inline+tests
  79; now 19/45 — claim parsing already rejected it), and
  checks on the claim/receipt/evidence files themselves
  earn quarter credit (needle in `claim.json` 33 → 21).
  Freshness follows the effective per-check window the
  engine applies: a tight claim window every check
  overrode wide scored freshness 10, the honest mirror 0;
  now 0 and 9. Loose diff/screenshot bounds earn no visual
  bonus (`min_changed_fraction` 0.001, baseline
  `max_mean_diff` 255), a 10000x1 strip caps like a
  thumbnail (32 → 19), and a screenshot of a `data:` URL
  carries its own page (34 → 12). Nested empty/trivial
  `equals` leaves are a stub pin, `sha256` pins of padding
  (`"a"*100`, `"pass"`, `{"status":"ok"}`) earn nothing,
  generic archive entrypoints count a quarter in any
  directory, data column shape caps at 4 however restated,
  wide audio bounds earn graded credit, and stock document
  headings/boilerplate needles cap at 1. Command summary
  gaming: a skipped bound wider than the passed bound
  earns nothing, retry flags deduct, listing/skip modes
  (`just --list`, `jest --showConfig`, `playwright --list`,
  `mvn -DskipTests`, ...) are trivial,
  `--passWithNoTests` without a count bound and
  `--if-present` deduct, deselect/ignore/skip filters are
  lint-named, and `min_tests_passed` beside a non-runner
  (curl/grep/`python3 app.py`/`make build`) earns no
  test-count credit — while the new summary parsers'
  runners (mocha/rspec/phpunit/ctest/busted/robot/meson/
  ginkgo/trial/pest/playwright) now score like pytest.
  Lint and strength share one visual-task word list
  (poster/movie/homepage/animate/artwork). Lint/explain
  name each shape; MCP lint parity pinned. Anchors
  unchanged (demo 98, junk 100, templates/examples exact).
- Packaging round 9 (loop208): `.gitattributes` pins LF
  line endings (`* text=auto eol=lf`, media marked binary)
  so a Windows checkout with `core.autocrlf=true` cannot
  CRLF `install.sh`/example shell scripts or bake CRLF into
  an sdist built from that checkout; it ships in the sdist
  via MANIFEST.in. SPEC.md (also shipped) now mentions
  `init --from` scaffolding and the history hash chain
  (`log --verify-chain`). Static audit only this round:
  predicted wheel payload 33 files + dist-info, predicted
  sdist 374 files before PKG-INFO/egg-info, no
  research/junks/history/evidence/secret leak, no case
  collisions or CRLF/BOM text; build/reproducibility/
  installed-smoke not re-proven (execution-risk block).
- CI round 9 (loop206): the composite action snapshots
  `$GITHUB_OUTPUT` before verification and truncates it back
  after, so a command check (which inherits the step
  environment) cannot forge `strength`/`strength-gate` outputs
  that survive when the real score is withheld; a replaced or
  shrunk output file fails closed. `bundle-dir` glob refusals
  now cover extglob groups (`+(`, `@(`, `!(`), carriage
  returns, and backslash glob escapes on Linux/macOS (still a
  separator on Windows); `artifact-name` refuses control
  characters and `sarif`/`junit` refuse newline/carriage
  return, all exit 2 up front instead of an upload/read
  mismatch after a PASS. SARIF artifact URIs convert Windows
  separators instead of quoting them (`%5C` left sub-directory
  locations unlinkable in code scanning); the pre-commit
  claim-name guard recognises `dir\claim.json` so a value flag
  cannot eat a Windows claim path; the release workflow no
  longer restores a pip cache into the publish path.
- Feature round 8 (loop202): `watch --min-strength N` parity.
  Watch was the only verdict command without the proof-strength
  gate, so a weak PASS read as done for the whole editing
  session. Now every watch re-run renders the gated verdict
  (weak PASS = FAIL with the gate line, banner names the bar)
  and its history record carries `strength_gate` with verdict
  FAIL; strengthening the claim mid-watch flips it back to PASS
  on the next verdict change. Watching still continues on FAIL
  and Ctrl-C still exits 0 — gate loops on a real `check`, as
  before. Same strict 0-100 parsing (bad value exit 2), same
  operator-only bar (the claim cannot set it), composes with
  `--no-commands`; shell completions pick the flag up from the
  parser. No MCP/Action/pre-commit surface: none of them watch.
- Feature round 7 (loop166): `showproof compare OLD NEW` diffs
  two receipts directly (bundle directories or `receipt.json`
  files; saved `check --json` output works) — regressed / fixed /
  removed / added / still-failing checks, claim-hash and
  proof-strength change — for the receipts that travel (CI
  bundle artifacts, before/after fix pairs, base vs PR bundles)
  where `log --trend`'s local history does not reach. Read-only
  and safe on untrusted receipts: executes/fetches/writes
  nothing, never echoes check detail or evidence, strict bounded
  parsing (duplicate keys, NaN, oversize, FIFO refused), and
  verdicts recomputed from the check lists so a hand-edited PASS
  diffs as FAIL and is flagged inconsistent (a recorded failed
  strength gate keeps its FAIL). Plain compare exits 0 as a
  report; `--fail-on-regression` gates with `log
  --fail-on-regression` semantics (1 regressed/removed/strength
  drop/strength gate lowered or removed below the old bar/new
  FAIL, 2 untrustworthy diff — inconsistent, including a present
  `receipt_version` that is not exactly `1`, missing claim hash,
  claim changed without recorded strength, swapped arguments).
  MCP `showproof_compare` (fifth tool) mirrors it with
  `fail_on_regression`, and its plain `ok`/`isError` mirror that
  gate even without it; Python API: `load_receipt`,
  `compare_receipts`, `compare_gate`, `format_compare`,
  `CompareError`. Shell completions pick the subcommand up from
  the parser.
- CI round 7 (loop162): the strength-gate line now survives
  job-summary/markdown truncation (a long task cell or a
  near-full summary dropped it, leaving "FAIL (1/1 checks
  passed)" unexplained); `--max-age-seconds` takes plain ASCII
  decimal only, like `--jobs`/`--min-strength` (`" 3600"`,
  `"+5"`, `"1_000"`, non-ASCII digits are exit 2; `"3600"`,
  `"0.5"`, `"1e3"` unchanged); the release workflow asserts the
  installed wheel's `--version` equals the tag (not just
  pyproject) and blank CHANGELOG sections fall back to a
  titled release note; CI's action job now exercises the
  `min-strength` input (gate-fail exit 1 with bundle, bad
  value exit 2).
- Feature round 6 (loop155): `--min-strength N` proof-strength
  gate. Strength was advisory only, so a weak "file exists" PASS
  still exited 0 in CI/agent loops. Now `check`, `verify-dir`
  (every claim; aggregate is the weakest), `lint`, `fix`
  (before/after verdicts), and `badge` (below the bar the badge
  is FAIL, never green) accept `--min-strength 0-100`: below N the verdict is FAIL / exit 1
  even when every check passed, recorded as `strength_gate` in
  JSON/bundle/history and rendered in terminal, markdown, GitHub
  summary, bundle HTML, JUnit (extra `showproof.strength`
  testcase), and SARIF (`strength-gate` result); `passed/total`
  still count checks only. MCP `min_strength` on
  `showproof_check`/`showproof_lint`/`showproof_fix` (strict
  int validation;
  builtin fallback refuses rather than drops it), GitHub Action
  `min-strength` input, pre-commit forwarding on both hooks,
  `--dry-run` gate preview (still no verdict, exit 0). The claim
  cannot set its own gate; bad values are exit 2. No gate =
  unchanged output.
- Audio round 6 (loop149): true peak is oversampled 4x the
  source rate above 48kHz — at exactly 192kHz loudnorm's
  192kHz resample did no oversampling, so a +2.28 dBTP
  inter-sample peak read -0.46 and PASSed `max_true_peak_db
  0`. A finale (or fade-out finale) hidden behind a quiet
  audible outro bed no longer PASSes `max_end_spike_db`
  (spike -24/-21 before, +22.7/+13.6 now; all 38 junks stay
  inside their bounds, worst junk-08 +0.54 vs 2). Spectral
  onset bands cover the first eight channels, so 5.1
  center/surround events over an L/R bed count (1 onset
  before, 5 now; a 20-bell center train no longer PASSes a
  density bound). Pinned sound: continuous ultrasonic at
  96kHz reads taste silence (no SRC aliasing), MP3/Opus
  encoder delay does not inflate duration, reversed hits
  count as onsets; known limits: integrated-LUFS dilution
  and established-level finales.
- Image round 6 (loop150): animated JPEG XL (`jpegxl_anim`) and
  TGA (`targa`) are recognized and sampled instead of failing as
  not-an-image, and boxed JPEG XL trailing junk FAILs. AVIF/HEIF
  format follows compatible brands + codec (mif1-major AVIF no
  longer FAILs as `.avif` / PASSes as `.heic`) and requires a
  `meta` box, so an MP4 rebranded `avif` is not an image.
  Multi-page TIFF FAILs image/diff/baseline (only page 1
  decodes; thumbnail IFDs are not pages) and TIFF trailing data
  is bounded by the furthest referenced extent. PNG chunk CRCs
  are verified. SVG active scan decodes CSS escapes in style
  contexts and scans nested `data:image/svg+xml` at any depth,
  percent-encoded included. Pinned sound: PNG
  interlace/16-bit/palette-tRNS/gray+alpha, GIF local colour
  tables, BMP top-down/RLE8, EXIF-rotated min dimensions,
  noise/gradient blank boundaries, baseline threshold equality.
- Git round 6 (loop151): non-UTF-8 filenames stay distinct
  through the git check (surrogateescape internally, U+FFFD in
  the receipt) — two untracked files differing only in raw
  name bytes collapsed into one changed path and passed a
  `changed_files_max` bound, and a repo under a non-UTF-8
  directory failed on the mangled root; a local filter driver
  with a non-UTF-8 name byte is neutralized by its real name.
  A tracked file replaced by a FIFO no longer hangs the check
  in the LFS-pointer sniff. An unreadable directory
  (`could not open directory` status warning, now recorded as
  `status_warnings`) makes a passing `clean`/
  `changed_files_max` unproven instead of hiding tracked
  edits or untracked work, including inside submodules and
  uninitialized submodule directories. Unfinished operations
  are named (`in_progress_operations`, per-submodule too):
  a `--no-commit -s ours` merge, a stopped rebase, and a
  bisect all read clean but are not done. `contains_commit`
  records `contains_commit_resolved`, plus
  `contains_commit_ambiguous` when the name is both a tag and
  a branch. Pinned sound: local autocrlf / info/attributes
  encoding/ident edits read dirty, ignored-in-untracked-dir
  and huge-ignored capping, intent-to-add-then-delete,
  typechange/mode/case counting, submodule pointer+dirty,
  split-index assume-unchanged, conflict stage counting,
  stash --include-untracked, author/committer times.
- Text/JSON/diff round 5 (loop148): a hyphenated line break
  (`secre-\ntary`, also `secre- \ntary` and an unbounded
  indent run after the break at a chunk boundary) no longer
  PASSes a `not_contains` gate in text/file — the streaming
  scan's fast path skipped the dehyphenated view, and the MCP
  builtin had none. A bidi-override segment split across read
  chunks, or a long RLO segment crossing one, is searched in
  displayed order (the streaming tail kept no segment state;
  the builtin had no bidi handling at all). JSON numbers that
  lose precision as floats (`1.0000000000000001` reading as
  `1.0`, `9007199254740993.0` as `9007199254740992.0`) are
  rejected in evidence and in claim JSON/YAML `equals`, like
  underflow to zero; shortest-round-trip spellings (`0.1`,
  `1.10`, `1e2`) still parse. JSON `equals`/`contains` compare
  iteratively, so identical values nested 500+ deep match
  instead of comparing unequal (engine) or crashing the MCP
  builtin. Pinned sound: chunk-boundary needles (multibyte,
  CRLF, combining), needle longer than a chunk/file,
  regex-like needles literal, empty-needle rejection,
  duplicate/escaped JSON keys, BOM per type, sha256+contains,
  `min_bytes` in bytes, early-exit honesty, diff
  symlink/hardlink self.
- Init/scaffold round 5 (loop144): scaffold's secret-shape
  detection now matches lint's (AIza/npm_/hf_/pypi-/SG. keys,
  URL/DSN passwords, Basic auth) — those were pinned verbatim
  as document needles/JSON equals and accepted in `--task`;
  credential-shaped artifact paths and CSV column names are
  refused (never echoed), token-shaped JSON keys are skipped,
  and a package carrying a token-named member FAILs its gate
  until removed. Homoglyph/fullwidth/math-bold REPLACE_ME now
  caps strength at 49 and lint-warns like the ASCII spelling,
  and filler lines in those spellings are never pinned as
  needles. Animated gif/webp/apng scaffolds no longer FAIL on
  their own artifact (still-only screenshot check replaced by
  a container frame recount; a static export FAILs), and video
  scaffolds pin subtitle tracks, extra audio/video tracks, and
  HDR colour tags via a stream-inventory recount (caption
  stripping and SDR re-exports FAIL). `--from` a FIFO/device
  or URL now says so instead of "artifact not found". Pinned
  sound: polyglot/script-SVG gates, init extensions,
  --from+--template conflict, completions flags, symlinked
  and huge sparse artifacts.
- Doctor round 5 (loop145): the ffmpeg row now probes
  `-encoders` and names fix-only gaps (no libx264/aac encoder,
  no ass filter for caption burn) as fix limits — an LGPL
  ffmpeg used to read "All tools ready" and `showproof fix`
  then died on `Unknown encoder 'libx264'`; the row stays ok
  because checks work. Credential scrubbing now happens before
  truncation/repr, so a banner cut at 100 chars no longer leaks
  a secret prefix and a backslash secret is not repr-doubled
  past the scrub. An installed slopgone module is reported
  correctly from a deleted cwd. Pinned sound: python version
  edges, ancient-git version-probe labelling, JSON shape,
  hanging-probe timeout, read-only cwd, empty/unset PATH.
- Bundle/report round 5 (loop143): evidence destination names now
  replace Windows-illegal `<>:"/\|?*` as well as control/bidi
  characters — a POSIX file named `..\..\evil.png` used to enter
  the bundle verbatim and unzip on Windows as a path escaping
  `evidence/`, `a:b.png` became an NTFS alternate data stream, and
  the rest could not be created on NTFS at all (checks'
  `bundle_copy` copies had the same hole, plus a near-NAME_MAX
  basename plus prefix could crash the copy). Evidence that exists
  but cannot be read (chmod 000, another user's file, vanished
  after the check) is now flagged in `evidence_missing`, on the
  card and in `receipt.md` like missing evidence, instead of
  crashing the whole bundle with a raw `PermissionError` naming
  the local path; destination failures (disk full, unwritable
  bundle) still raise. JUnit `_xml_safe` is one regex pass instead
  of a per-character Python loop over the whole document.
  Pinned sound: EXIF/metadata copied verbatim (docs now warn to
  strip before sharing), duplicate-content copies kept under both
  names, case/NFD twins keep their own bytes, markdown
  pipe/newline cannot break the receipt table, JUnit control
  characters stay parseable, SARIF rule metadata, chip contrast
  ≥4.5:1 in light/dark/print, special-name hrefs resolve.
- Claim parsing round 5 (loop146): unknown-field errors no
  longer echo raw control/bidi/ANSI characters from the offending
  key (a key named `evil\nVerdict: PASS` forged verdict lines in
  the error rejecting it; the MCP fallback also echoed every
  unknown key unbounded); metadata fields are capped at 4,096
  characters and check names at 1,024, and whitespace-only
  `task`/`claim`/`name` is an error (it hid the fallback label
  and printed a blank verdict title); a claim with no checks
  scores proof strength 0 instead of 13 (neutral visual/freshness
  half-credit put it above a real exists-only check); a quoted
  YAML `'<<'` key is a literal unknown field, not a merge key;
  a UTF-16-without-BOM claim file now errors naming the encoding
  instead of a bare JSON parse error. Pinned sound: YAML
  tags/anchors/aliases/merge keys in every position (including
  `!!python/object`), duplicate keys in JSON/YAML/flow/escaped
  spellings, include URL/tilde/env/glob staying literal,
  symlink/hardlink diamond and cycle handling, UTF-16/BOM/CRLF/CR
  encodings, numeric/bool coercion traps across check types, and
  `.nan`/`.inf` bounds.
- Fix round 5 (loop137): chapter markers are retimed through
  dead-air cuts instead of copied with the original timeline
  (unretimed chapters ended past the fixed file's EOF and its
  chapter track presented the original duration over the shorter
  container, breaking a passing video check); audio track
  language/title metadata is preserved per stream (a Spanish
  track came back "und" and unnamed); embedded soft subtitles
  and video cover art are noted as not carried in every caption
  mode (they dropped silently beside a burned sidecar or a
  `captions_burned` claim); m4a cover art survives the audio-only
  loudnorm like mp3's; failing `max_duration`/`min_duration`/
  `has_audio: false` checks get an up-front cannot-fix note
  (fix shortens only by cutting dead air, cannot lengthen, does
  not strip audio). Pinned sound: HDR tonemap honesty, VFR and
  timestamp-offset handling, sfx profile vs explicit loud bounds,
  fix-the-fixed no-op, unwritable-dir partial success.
- Verify-dir round 5 (loop142): judged-evidence identity is now
  re-verified across claims — a later claim's command deleting or
  rewriting an earlier claim's evidence (or creating a file an
  earlier `exists: false` check judged absent) used to leave the
  aggregate PASS at exit 0 describing evidence that no longer
  existed; it now flips that check to FAIL in the combined
  receipt/junit/sarif/bundle and exit code, with a corrective
  history append. Pinned sound: FIFO/device/socket claim files
  error without hanging, symlinked-claim evidence resolves at the
  link's directory, hidden nested claims ignored, naming
  collisions, same-task claims stay distinct, earlier-claim
  evidence production and identical-bytes rewrites still pass.
- Symlinked report outputs settle (loop140): the uniform contract
  is now stated and pinned for every output — replace-shaped
  reports (junit/sarif/badge/bundle receipts) replace a symlinked
  entry no-follow, target (even claim/evidence) never touched,
  exit stays the verdict's; append-shaped outputs (history,
  GitHub summary) follow links, so one aimed at the claim/
  evidence/another report refuses pre-check while one onto an
  ordinary file is followed. Replacing a link now warns on
  stderr, so a deliberately placed symlink is never destroyed
  silently (the stale loop21 pin expecting badge refusal was the
  odd one out against loop56/loop132/MCP).
- Command round 6: a grandchild that `setsid`s, execs with a
  scrubbed environment and holds the stdout pipe — invisible to
  the process group, descendant snapshot and token when the leader
  exits fast — is now found by the pipe fd it holds and terminated
  (it used to sleep past the verdict and write afterwards under a
  PASS); a stream that never reaches EOF is judged as a partial
  prefix (bounds/`not_contains` unverifiable), and test counts
  from truncated/incomplete output are no longer recorded in
  evidence (the prefix's "100 passed" stood while the real
  failing summary sat past the cap). TAP summaries (prove -v,
  bats, pgTAP) now verify bounds: the `1..N` plan must account
  for every top-level `ok`/`not ok` line, `# SKIP`/`not ok # TODO`
  count as skipped, `Bail out!` voids the block. A UTF-8 BOM no
  longer hides a summary. Rewriting the claim file during a run
  flips passing checks to FAIL. Expecting the shell's 137 for a
  direct signal death now hints at `expect_exit: -9`. Docs name
  the one residual daemon shape (scrubbed env, both pipes closed,
  detached before any snapshot) instead of claiming none escapes.
- History/chain/badge/watch round 5: the PASS badge green darkened
  (#2ea44f -> #1a7f37) so white verdict text meets WCAG AA contrast
  (3.21:1 -> 5.08:1); a future `checked_at` stamp is refused by
  `render_badge`, flagged by `log --trend` (`latest_in_future`), and
  refused by `--fail-on-regression` (exit 2) instead of making a
  stale PASS read as fresh forever; badge/log/history-warning paths
  are log-safe (a newline/ESC filename forged CI log lines); plain
  `log --json` entries now carry a computed `inconsistent` flag so a
  hand-edited PASS over failing checks cannot reach a machine
  consumer unflagged. Pinned: duplicate timestamps, backdated
  latest (warns; append order decides the gate), HMAC
  present/absent/wrong-key mismatches, claim rename, watch
  atomic-save/invalid/delete/recreate, concurrent appends.
- Strength/lint/explain round 5: a pile of weak content checks
  (eight files with a needle and `min_bytes: 101` each, no
  command) scored 71, above an honest file+tests claim at 65 —
  same-class specificity now decays from the third artifact of
  one evidence class (content types count as one class however
  the names alternate; facets on one artifact count once), so
  the pile scores 58. Checks on vendored/dependency/cache
  paths (`node_modules`, `vendor`, `.venv`, ...) earn quarter
  specificity/coverage and capped visual credit (93 -> 58 for
  four vendored needles plus tests) and lint names them;
  generated output (`dist/...`) is lint-warned only without a
  rebuild command. A command echoing its own expected output
  (`pytest && echo '...'`, literal prints, grep patterns) earns
  no needle credit. Archive member-name credit caps at 4 (three
  long paths maxed specificity alone), stock `expect_headers`
  count a quarter, and the score is now permutation-invariant
  (substring needles scored 30 or 36 by check order). Lint also
  warns on title-only documents, bare-sha256-only claims,
  all-generic headers, content piles, and loopback/`file://`
  checks under a deployed/live task (localhost itself is not
  discounted). Explain names the video-score subtitle
  measurement and HDR leg for every profile. Honest anchors
  unchanged (demo 98, filled templates 91/100/95/91/80/87).
- Screenshot round 6: a capture destination must now really be
  `.png`-named (capturing to `claim.json`/`receipt.json`/
  `index.html`/a script overwrote it with PNG bytes and PASSed;
  only known image extensions were refused), and a destination
  naming the claim file itself or the `chromium_path` executable
  is refused before anything is deleted. A later check capturing
  over an earlier check's bundle copy (or baseline diff image)
  flips the earlier check FAIL — its receipt no longer shows the
  pixels it judged. The MCP builtin fallback no longer PASSes
  claim-invalid screenshot fields (`not_blank: false/0` on a blank
  shot, `min_width: nan`, float/bool dimension bounds). Pinned:
  no `wait_for`/full-page/dark-mode/DPR capture modes (unknown
  fields, fail closed), `javascript:`/`blob:`/`about:`/`chrome:`
  URLs refused, alpha-checkerboard blankness, baseline dimension
  mismatch and symlink/hardlink self-compare, auth/redirect secret
  redaction, safe-mode `file://` capture block, and real-Chromium
  light/DPR-1/screen pinning, long-poll capture timeout honesty,
  and JS-redirect capture caught by a baseline diff.
- Web round 6: duplicate JSON keys no longer hide escaped
  forbidden text in the overwritten first value; charset labels
  decode as browsers read them (`iso-8859-1`/`us-ascii` are
  windows-1252, `shift_jis` is cp932, header `x-user-defined`
  is PUA-mapped) and XML encoding declarations are honoured;
  a malformed response header line (space before the colon, no
  colon) fails closed instead of silently dropping itself and
  every header after it (a gzip body was judged raw, a
  `not_expect_headers` claim passed over a sent header);
  ambiguous redirect Locations (`http:host/path`,
  `///host/path`) are refused instead of being joined as
  same-origin paths; credential-name gaps (`pwd`/`otp`/
  `passphrase`/`bearer`/`pin` parameters and headers,
  username-only userinfo, Digest `response=` hashes) are
  scrubbed, and sensitive response headers asserted via
  `expect_headers` are recorded redacted by name.
  Formatting-only duplicate `Content-Type` headers are one
  type, and obs-fold header values compare unfolded.
- CI round 6: the action's verify step fails closed when
  `$GITHUB_OUTPUT` cannot be written (empty outputs previously
  skipped both the bundle upload and the final fail step, passing
  the job on a FAIL claim); leading/trailing whitespace on
  `bundle-dir`/`artifact-name` (while uploading) or `sarif`/`junit`
  is exit 2, since downstream actions trim their inputs and would
  read a different name than the bundle/report was written under.
  Job-summary and markdown-receipt cells no longer autolink bare
  `https://…` / `www.…` / email / `@mention` text from an
  untrusted claim into clickable links.
- Git round 5: rename detection is pinned to git's defaults
  (`status.renames`/`diff.renames` true, `diff.renameLimit`
  1000) — repo-local `status.renames=false` or a tiny rename
  limit split one staged rename into D+A, so `changed_files`
  counted 2 per rename and `changed_files_max: 1` failed on a
  single rename. Content-absent tracked files are named in the
  receipt (never counted dirty): `lfs_pointer_files` (a
  `filter=lfs` file still holding its unsmudged pointer) and
  `broken_symlink_files` (missing symlink target, git-annex
  style), submodule paths prefixed and capped with counts;
  both passed `clean: true` silently before. `separate_git_dir`
  names a `.git`-file redirect / `--separate-git-dir` /
  submodule gitdir judged against another git dir's index and
  refs, and `contains_commit: ""` now fails closed in the
  engine instead of passing as if absent. Pinned alongside:
  unstaged-rename and submodule-rename path counting, reflog
  vs stash/upstream/tree/blob `contains_commit` forms, branch
  symref aliases, per-worktree sparse with a shared stash,
  bare-repo linked worktrees, sparse-index, sha256 repos, and
  ambient `GIT_*` env leakage.
- Video round 5: unmeasured speech legs no longer skip out of
  the score denominator — a silent clip and a captionless
  narrated clip both scored 100 post-ready. Missing audio now
  fails every speech leg; missing/failed captions fail and cap
  at 84; the judged (default else first) soft-subtitle track is
  measured (cue union + text density over speech seconds, so a
  one-cue stub or full-span "hi" fails, bitmap tracks are
  unverified), and the receipt records the captions source
  (burned-declared vs subtitle-measured). HDR (PQ/HLG/Dolby
  Vision) gains a zero-weight color-format leg failing and
  capping at 84 (post-ready is SDR bt709; bt2020 primaries with
  SDR transfer only warn). MP4/MOV edit-list repeat/hold/dwell
  presentations past the container span now fail the video
  check and the score coverage leg (cap 64; trim edit lists
  stay legal), as does a decode running past the span.
  timed_thumbnails/still_image/dependent streams are no longer
  judged as the picture. External-engine results are capped
  the same way, and subtitle/HDR/missing-audio/edit-list files
  force the vendored engine.
- Image round 5: animated images within the frame budget decode
  frame for frame (a 10ms content frame between 5s blanks was
  sampled past and judged blank; a 2-frame GIF was judged on 24
  CFR duplicates), animated WebP delta frames composite with
  blend/dispose flags, and diff pairs frames by normalized
  timeline position. Diff `identical` now requires animation
  frame total, duration, and loop count to agree. Colour-profile
  signatures cover PNG cICP, WebP/TIFF/BMP ICC, and AVIF/HEIF
  `colr`, and a tagged file differs from an untagged one across
  formats (diff and screenshot baseline). Trailing data after the
  logical end (appended script/archive/second image in JPEG/GIF/
  WebP/BMP/AVIF/PNG) FAILs image/screenshot/diff/baseline;
  padding and declared gain-map/MPF JPEGs still pass. SVG active
  scan catches namespaced script, CSS animation/:hover, external
  srcset, xml-stylesheet PIs, DOCTYPE entity subsets, nested
  data-SVG script, and script inside gzipped `.svgz`. Format
  lies: `.ico`/`.cur`/`.mpo`/`.heics`/`.avifs`/`.pjpeg`/`.jng`
  are judged, `.svgz`/`.svg` compression must match the name, a
  multi-size ICO is judged at its largest entry, huge-canvas SVG
  renders at judged size, and a blank screenshot baseline FAILs.
- Command round 5: test-count bounds read nine more runner
  summaries, each anchored and totals-accounted: exunit
  (doctests/properties included, invalid = failed), minitest,
  crystal, flutter/dart (verdict line only, verdict must agree
  with the failed count), testthat (both reporters; PASS counts
  expectations), scalatest (run = succeeded + failed; an aborted
  suite is unverifiable), vstest console, bun (categories must
  add up to the `Ran N tests` total), and junit-platform (tally
  must account for every test found). Filtered-out tests now
  count as skipped wherever the runner reports them — pytest
  `deselected` and cargo/deno `filtered out` join nextest — so a
  filtered shard cannot claim the full suite under
  `max_tests_skipped` (behaviour change: a `-k`-filtered pytest
  run with `max_tests_skipped: 0` now FAILs). A playwright
  `999 flaky` line printed during the run no longer glues onto
  the real summary across log lines (the block must be
  contiguous category/detail lines), phpunit summaries with a
  category phpunit never prints are rejected instead of credited
  as passed, and surefire `Flakes` cannot exceed the run.
- MCP round 6: `showproof_check` now refuses a `sarif`/`junit`
  path that is the `outdir` bundle directory or inside it,
  before any check runs. The bundle writer fills that directory
  (receipts, `evidence/` copies, per-check copies) and the
  report writer ran last, so `sarif: <outdir>/evidence/<name>`
  overwrote the bundle's evidence copy after the receipt hashed
  it — `evidence_map`/`evidence_sha256` described bytes no
  longer in the bundle, under PASS (same for a per-check copy
  name like `<outdir>/data-<name>`); a report path equal to the
  outdir only failed in the writer, after checks and bundle
  already ran. Put reports beside the bundle. Pinned alongside:
  huge/float/empty-string response-id preservation, duplicate
  keys spelled with unicode escapes, `resources/list` /
  `prompts/list` as `-32601`, deeply nested `_meta`, non-finite
  numbers via `1e999` in claim fields, and inline-claim
  `include` refusal.
- MCP round 5: `showproof-mcp --help` / `--version` now print and
  exit 0 without serving, and any other argument is a usage error
  (exit 2) — argv was ignored entirely, so a human probing the
  binary or a typo'd flag in an MCP client config started the
  stdio server and hung on stdin. Argparse handling matches the
  `showproof` CLI and pre-commit entry points (abbreviations
  included; no arguments still serves). Pinned alongside: the
  `archive` type through MCP (engine PASS/FAIL, safe mode,
  builtin fallback fail-closed), tool-schema drift vs engine
  fields (advertised check types, inline-claim fields,
  `claim.schema.json` per-type fields incl. `archive` and
  `audio_stream` only on `audio`/`video-score`, builtin
  fail-closed coverage of every engine field), and protocol
  robustness (id shapes, garbage frames never killing the
  session).
- Shell completions now register `showproof-mcp` in bash, zsh,
  and fish alongside the pre-commit entry points: only its
  terminal `-h`/`--help`/`--version` flags complete (first word
  only, no positional/filename, nothing after a flag), matching
  its no-arguments-serve argv handling.
- Web round 5: `url` checks gain response-header assertions
  (`expect_headers` exact final-response values,
  `not_expect_headers` absence; observed claimed headers recorded
  with credential values scrubbed) and status classes/lists
  (`expect_status: "2xx"` or `[200, 204]`), validated before any
  fetch in the claim layer, runner, schema, and MCP builtin
  fallback (which also stops rejecting `headers`/`method`/
  `follow_redirects` it delegates to the engine anyway).
  `contains`/`not_contains` now also search the text a consumer
  decodes: JSON string values unescaped (`"SECR\u0045T"` reads
  SECRET to every API client — it previously passed
  `not_contains: SECRET`) and HTML/XML entities decoded
  (`&#83;ECRET` renders SECRET). Cookie handling enforces browser
  prefix rules (`__Host-`/`__Secure-`, exact-IP `Domain`) the
  stdlib jar ignored, so a login flow browsers reject no longer
  passes on a carried cookie; the runner caps `timeout` at
  86400 like the claim layer. Pinned: no retry on 429/503
  (`Retry-After` assertable, not obeyed), `Alt-Svc` recorded not
  followed, HTTP/2-style status lines and zstd/brotli bodies fail
  closed, IPv6 loopback trusted/blocked-in-safe-mode, TLS against
  a local CA with wrong-host refusal, and cross-host
  Authorization stripping.
- Shell completions now register the pre-commit entry points too:
  the generated bash/zsh/fish script completes
  `showproof-precommit` and `showproof-precommit-lint` with
  repeatable claim files plus exactly the flags each hook forwards
  (parser-derived, filtered by the hook allowlist, so `--dry-run`
  and `--history-file` never complete there; bash also completes
  values after unambiguous abbreviations like `--bund`). Both entry
  points now answer `--help`/`--version` (abbreviations included)
  when run manually with no claim files; with claim files those
  flags stay named config errors, so hook `args:` still cannot exit
  0 past a FAIL claim. See docs/completions.md.
- `archive` check type (the 15th): proves a zip/tar package
  contains the claimed members (`contains`/`not_contains`
  member-path globs, `min_members`/`max_members`,
  `max_total_bytes`, `sha256` pin, freshness), with format
  detected from the bytes and every member's contents streamed
  and verified (zip CRCs included) — nothing is extracted.
  Unsafe members (traversal, absolute, backslash, symlink/
  hardlink, device/fifo, duplicate, encrypted) always FAIL, as
  do empty archives and archives past the 100k-member / 1GiB
  verification caps. Runs in safe mode (no execution, network,
  or extraction); the MCP builtin fallback fails it closed.
  Claim validation, JSON Schema, explain/lint, proof strength,
  docs, and the agent skill cover it alongside the other types.
  Follow-up hardening: `init --from` scaffolds archives into an
  `archive` claim (representative members pinned, secret-shaped
  members gated by generic `not_contains` shapes and never pinned
  or named, unsafe/corrupt/empty/format-lying and 7z/rar packages
  refused instead of size-only laundered); nested zip/tar members
  are scanned in memory under their outer path (a secret or
  traversal member inside the package FAILs, nested 7z/rar fails
  unverifiable); case/unicode/lookalike duplicate twins,
  Windows-rewritten member spellings (`.env.`, ADS, reserved
  names), control/bidi names, directory entries carrying payload,
  zip fifo/device/socket modes, and multi-volume zips always
  FAIL; the extension's compression promise is checked (gzip tar
  named `.tar.bz2`, zip named `.7z`/`.rar` FAIL); the 1GiB
  verification budget is cumulative across members; a truncated
  compressed tar FAILs corrupt instead of erroring the check;
  `not_contains` folds case/lookalikes; lint/strength no longer
  credit bounds past the verification caps. Round 3: structure
  beyond the member list is accounted — zip prepended stubs,
  trailing bytes/second archives, orphan local entries, and
  local-header/descriptor/end-record lies FAIL; tar appended
  archives/garbage, extra compression streams, and corrupt or
  truncated compression trailers (gzip CRC, missing EOF blocks)
  FAIL by draining the stream to its end; setuid/setgid modes
  and pax capability/ACL/xattr headers FAIL; `contains` proves
  a file member (an empty `README.md/` directory entry no
  longer satisfies it; `dist/` claims the directory); root- and
  directory-shaped regular members FAIL; nested format lies and
  renamed over-cap nested archives FAIL; decompression spent
  skipping unsafe/over-bound tar members and on pax/longname
  auxiliary headers is budget-bounded like member contents.
- Test-count bounds (`min_tests_passed` / `max_tests_skipped`)
  now read five more runner summaries, each anchored and
  totals-accounted like the existing nine: node --test (TAP and
  spec totals blocks; cancelled counts as failed, todo as
  skipped), deno (`ok | N passed | N failed | N ignored`, verdict
  must agree with the failed count), maven surefire/failsafe
  (the aggregate `Tests run:` line wins over per-class lines),
  cargo-nextest (`Summary […] N tests run: …`, its skipped
  includes filtered/partitioned-out tests), and playwright
  (failed/flaky/skipped/did-not-run lines above the
  `N passed (duration)` anchor; flaky counts as passed).
  Formats whose counts cannot be accounted honestly (xctest
  assertion failures, gradle silent on success, ctest, ava,
  cypress, bazel, go) stay unsupported and FAIL bounds rather
  than guess. (Bun and flutter/dart were in that list then;
  command round 5 above added accountable summaries for both.)
- Command checks accept `stdout_not_contains` /
  `stderr_not_contains`: forbidden output text fails the check
  (colour-split and lookalike/homoglyph spellings included, like
  every `not_contains`), and output truncated past
  the searched capture fails as unverifiable instead of passing
  on a prefix. The MCP builtin fallback verifier implements the
  same gates with the same searched regions (first 16MB + last
  8KB tail per stream) and normalized search, instead of failing
  closed on the new fields; unimplemented check types/fields
  there (e.g. `data` `column_types`, unknown screenshot fields)
  fail closed explicitly as "cannot verify".
- Safe mode for `verify-dir`, `badge`, and `watch`:
  `showproof verify-dir DIR --no-commands`,
  `showproof badge claim.json --no-commands`, and
  `showproof watch claim.json --no-commands` now block command,
  `chromium_path` screenshot, and screenshot `url`+`path` checks
  exactly like `check --no-commands` — blocked checks FAIL without
  executing, never PASS. `verify-dir` on an untrusted claims
  directory previously executed every claim with no safe option
  (exit 1 if any claim is blocked); a blocked check makes the badge
  FAIL (exit 1, `--exit-zero` still only overrides the exit code);
  watch keeps watching and reports the block on every re-run.
  Shell completions pick the flag up automatically (generated from
  the parser), and the pre-commit hook already forwards
  `args: [--no-commands]` to `check`.
- Safe mode for `fix`: `showproof fix --no-commands` (MCP
  `showproof_fix` `no_commands: true`, Python
  `fix_claim(..., no_commands=True)`). Fix previously had no safe
  mode at all — its before/after checks executed an untrusted
  claim's command checks even when `check` was safe-moded. Now
  command, `chromium_path` screenshot, and screenshot `url`+`path`
  checks FAIL as blocked in both verdicts without executing (the
  after verdict cannot PASS; the report echoes `no_commands`),
  while media repair still writes new `.fixed` files and never
  overwrites originals. MCP parity alongside: `showproof_check`
  gained `sarif`/`junit` report paths and `max_age_seconds`
  (CLI `--sarif`/`--junit`/`--max-age-seconds`), `showproof_fix`
  gained `jobs`, and the builtin fallback verifier now refuses
  writer/freshness arguments it cannot honour instead of silently
  dropping them.
- `showproof init --template api`: starter claim for API-endpoint
  work — live 200 with claimed field/value needles, the error path
  asserting the claimed error status (a catch-all 200 fails), a
  saved response pinned by exact typed `json` values (one OPT-IN
  list-payload check), handler source, test-count-bounded test
  command, and an independent fetch that parses the body and
  asserts the claimed field's type. Fails untouched like every
  template; filled honestly it scores excellent. Template audit
  fixes alongside: the web template gained an independent-fetch
  command check (filled, it had drifted to 74/100, under the
  strong grade, with no command evidence) and its status-file
  check is now OPT-IN; the data template's export check asserts
  the claimed header positively and no longer carries REPLACE_ME
  as a `not_contains` needle (that kept an honestly filled claim
  capped weak forever); the video captions check asserts a timed
  first caption line instead of the lint-flagged `-->` needle.
- SARIF output: `showproof check --sarif FILE` (and `verify-dir
  --sarif FILE` for a combined log) writes a SARIF 2.1.0 report for
  GitHub code scanning and editor problem panes. Each failed or
  errored check becomes one error result (a failed
  `--min-strength` gate adds a `strength-gate` result; `ruleId` =
  check type,
  message with the check name and detail, stable
  `partialFingerprints`, locations at the evidence artifact where a
  path is known — a missing file is still located — falling back to
  the claim file). A PASS writes valid SARIF with empty results, so
  re-uploading clears previous alerts; an empty claim still emits
  one synthetic result, so no evidence never reads as no problems.
  Locations are working-directory-relative (run from the repo root);
  absolute paths outside it degrade to the bare file name instead of
  leaking local paths into an uploaded file. Exit codes unchanged;
  `--dry-run` rejects it like the other writers, and pre-commit
  forwards it as a value flag. Python API: `sarif_report`,
  `sarif_json`, `write_sarif`. See docs/integrations.md.
- Tamper-evident history chain: every verdict appended to
  `.showproof/history.jsonl` is sealed with `prev_hash`/`entry_hash`
  (SHA-256 over the canonical entry, chained to the previous verdict;
  optional HMAC `sig` when `SHOWPROOF_CHAIN_KEY` is set, key from the
  environment only, never stored). `showproof log --verify-chain`
  verifies the whole file: exit 1 if a recorded verdict was edited,
  deleted, inserted, or reordered (corrupt/duplicate-key/NaN lines
  count as breaks), exit 2 when there are no sealed entries (no
  vacuous pass), `--json` reports `head_hash` for external anchoring
  against tail truncation. Pre-chain entries are a counted legacy
  prefix anchored at the last one; signed entries verified without
  the key, and unsigned entries under a set key, are broken, never
  skipped. Appends seal under a file lock so concurrent runs cannot
  fork the chain. Python API: `seal_entry`, `verify_entries`,
  `verify_history_file`, `format_chain_report`. See docs/chain.md.
- `showproof init --from ARTIFACT [--task TEXT]`: claim scaffolding
  from a real artifact. Measures video/audio (ffprobe), image,
  document, data, and JSON artifacts into bounds with slack
  (duration/fps windows, 80% size/length floors, exact
  dimensions/codecs/columns/types; no sha256 pin, so re-exports and
  `fix` still pass) plus an independent recount/ffprobe command;
  paths are relative to the claim file. Quality gates are absolute,
  not fitted — a black/silent video or blank image scaffolds a
  claim that FAILS — and without `--task` a REPLACE_ME placeholder
  keeps `lint` warning until intent is stated and bounds reviewed.
  Secret-looking JSON values are never copied into the claim;
  corrupt-for-its-extension artifacts error (exit 2) leaving no
  claim behind. Python API: `scaffold_from_artifact`,
  `ScaffoldError`. See docs/scaffold.md.
- `video-score` `profile`: `"speech"` (default, unchanged) or
  `"sfx"` for declared SFX-only/restrained work. The speech
  calibration (hook/dead-air/gap/end-tail/captions = 52/126 points)
  punished exactly the silence the audio-taste rules require —
  measured restrained SFX scraps scored 52–73, never post-ready,
  while wall-to-wall sound gained points. Under `sfx` speech-timing
  and caption checks skip, loudness passes at -24..-8 LUFS (sparse
  SFX integrates below the -14 feed norm; silent/missing audio
  still fails), and picture/peak checks judge as usual; the sfx
  profile always scores on the vendored engine (an external slopgone
  must never silently score it as speech), and `captions_burned`
  with `sfx` is a claim error. Profile is recorded in the receipt,
  lint warns without a paired `audio` check on the same path, and
  `showproof fix`
  respects it (no dead-air cut, -20 LUFS target). Calibration: internal calibration notes.
- `showproof log --trend`: diffs the latest run of a claim against the
  previous run of the same claim from `.showproof/history.jsonl` —
  regressed / fixed / removed (proof got smaller) / added /
  still-failing checks, claim-hash change notice, score sparkline,
  pass rate, streak, and flaky checks (status flipped ≥2× in the
  window). `--claim PATH` selects the claim (and filters the plain
  log), `-n` the window, `--json` the machine report.
  `--fail-on-regression` turns it into a CI gate: exit 1 on a
  regression or a removed check (later rounds added proof-strength
  drop, broken history chain, and latest-verdict FAIL), exit 2
  when there is no previous run (no vacuous pass). Python API:
  `analyze_trend`, `format_trend`.
- `command` test-count bounds: `min_tests_passed` /
  `max_tests_skipped` count results from the runner's own summary
  (pytest, unittest, jest, vitest, cargo, mocha; xfailed/todo count
  as skipped). Exit 0 with zero tests collected, filtered away, or
  mostly skipped no longer passes as "tests pass"; an unparseable
  summary FAILs. Lint warns on `max_tests_skipped` alone, and
  proof-strength scores a passed-count assertion highest.
- `video` stream-spec assertions: `aspect_ratio` (`"9:16"` or a
  number, rotation-aware, 1% tolerance), `min_fps`/`max_fps`
  (catches low-fps slideshow exports; 29.97 satisfies
  `min_fps: 30`), `video_codec`/`audio_codec` allowlists (`"h264"`,
  `["h264","hevc"]`, `"aac"`), and `max_width`/`max_height` — the
  platform gates duration+resolution alone missed. Evidence always
  records fps, aspect ratio, displayed dimensions, and both codecs;
  an unknown rate/codec FAILs instead of passing vacuously.
- `data` `column_types`: per-column `int|number|bool|string|date`
  assertions over non-null values (CSV values parse-checked,
  JSON/JSONL must be natively typed; a column with no non-null
  values FAILs as unproven).
- `screenshot` `expect_status` (the URL is probed before capture;
  default: final status must be 2xx, so a styled error page or an
  unfollowed redirect is not proof of the claimed page) and `baseline` + `max_mean_diff` (the shot must
  still look like a known-good image, same dimensions — catches
  login redirects and wrong-page captures pixel checks cannot).
- MCP `showproof_lint` and `showproof_explain` tools (joining
  check/fix; `showproof_compare` above later made five total):
  both run nothing — no commands executed, no URLs fetched —
  so an agent can strengthen and sanity-check a claim before
  `showproof_check` executes it.
- MCP safe mode: `showproof_check` accepts `no_commands: true`
  (CLI `--no-commands` parity, engine and builtin fallback alike) —
  command checks and claim-supplied-executable screenshots FAIL as
  blocked without executing, so an untrusted claim cannot PASS.
  `check --dry-run --no-commands` flags those checks as
  `blocked_by_no_commands` up front.

### Changed
- Skill cut (claude4): core SKILL.md 8997 -> 4639 bytes, seven
  plain numbered steps. Sequencing/defaults live in `prove`
  (claim defaults to `claim.json`; missing-claim error names
  the fix; gate 80, lint -> interrogate -> check, receipt and
  `next:`/STOP lines unchanged); edge cases moved to
  `recipes/workflow.md`. No hard rule dropped: checklist-diff
  test pins every rule in core, a recipe, or prove.
- False-pass holes closed (Dec 22, owner quality gate; no gate
  lowered): a test runner anchors only when the test files it
  runs are pinned (claim `input_lock` inputs, or a `sha256`
  check per test file), else strength caps at 79 -- green over
  tests the claimant can rewrite to match a wrong deliverable
  is own-checks. Declared requirements must map the
  deliverables (template-generated included): a requirement
  naming a deliverable mapped to a check that never checks
  it, and a content-checked deliverable no requirement maps
  to, are unchecked-deliverable gaps capping at 79, so the
  full route (`prove`, gate 80) cannot PASS complete over
  them. Padding checks lint warns about (size-only /
  stock-needle / exists-only) earn nothing -- no specificity,
  no coverage weight (was capped credit a pile could stack).
  Code/api/light template check names now say to pin the test
  files; skill/recipe wording updated byte-neutral.
- Skill/templates sequence (Dec 22): Step 1 is inspect +
  lock-inputs first turn (no deliverable/claim writes that same
  turn, never write seed); claim checks are filled only after
  the deliverable runs and its output is read; one check per
  requirement plus an anchor. Code/document/data templates and
  recipes carry `input_lock` + `requirements`/`requirement_map`
  (1:1) + `consistent_values` slots (document gains an anchor
  recount from the locked input). Core skill stays plain
  numbered steps, 8,997 bytes (<=9,000) after merging
  build-first/prove-last cost rules and pinned-test wording.
- CI smoke + package jobs now run on every push/PR (Dec 22),
  not only manual `workflow_dispatch`: one cheap Ubuntu job
  each (15-minute cap) beside the lean 8 test shards, so a
  broken end-to-end claim, shipped example, wheel or sdist
  fails the push instead of surfacing on release day. The
  full 3 OS × 5 Python matrix and the composite-action job
  stay manual-only. No product behaviour change.
- README bottom sections rewritten in plainer, more detailed
  language (explain/lint/interrogate, proof strength, safe mode
  and exit codes, fix loop, parallel checks, honest limits, FAQ);
  clone URL now chipming678/showproof-public, status wording
  public beta, not yet on PyPI.

- Public surface cleanup: internal research logs and test-scrap
  index removed; other-agent test history and home-path
  assertions generalized.
- Lean CI applied (was the prepared `scripts/lean-ci.patch`, now
  removed): push/PR run Ubuntu × Python 3.10 + 3.13 only (2 jobs);
  the full 3 OS × 5 Python matrix plus smoke/action/package jobs
  move to manual `workflow_dispatch`; a newer run cancels the
  superseded run on the same ref; every job capped at 15 minutes.
  Private-repo estimate (Linux 1×, Windows 2×, macOS 10×): ~2×T
  billed minutes per push vs 65×T + 3 Ubuntu jobs before, where T
  is one test job (~10 vs ~334 at T=5).
- Token efficiency (repetition only, proof unchanged): skill core
  11962 -> 10647 bytes, recipes 92419 -> 73921, generated
  templates 16249 -> 12599, token-saver receipt stdout now
  smaller than plain compact; cache widened to nested document
  files with kind-aware fingerprints; lint/doctor/init advice
  deduped. `evals/token_budget.py` ratchet gate fails if the
  skill, templates, or receipts grow past these sizes.

- Cleanup pass (no behaviour change): repo structure tidied
  (`.gitignore` covers token-saver run output and editor/root
  bundle junk), README/docs navigation fixed with the missing
  install-guide link, dead private helpers removed and history
  JSON guards deduped (-249 lines in `src/`), skill core and
  recipes deduped (core 11,981 -> 11,184 bytes, hard-rule pins
  restored), examples/evals given honest labels, and packaging
  notes clarified: `scripts/lean-ci.patch` is prepared but not
  applied, and `showproof.zip` is the delivery package name
  (the product is showproof; the wheel lives inside the zip).
- Skill split for token cost: `skills/showproof/SKILL.md` is now a
  slim core (hard rule, core workflow, majority recipes, reporting,
  rules, routing table) and task detail moved verbatim to
  `skills/showproof/recipes/` (code, document, visual, video,
  checks, workflow, commands). Agents read core + one recipe;
  every original line remains reachable, no rule dropped.

- Skill workflow hardened from a blind other-AI test: check the
  test runner exists before claiming it (default stdlib
  `unittest`, never assume pytest), no done wording before the
  PASS receipt is read, quote verdict/strength/paths exactly
  from output and save the receipt (`--bundle`/`--json`), never
  invent evidence paths, strength under 80 gets one
  strengthening pass or an explicit moderate-proof justification
  with non-claims, and doctor + template/init come before
  hand-writing a claim when a template fits.
- Packaging license migrated to PEP 639: `license = "MIT"` +
  `license-files = ["LICENSE"]`, setuptools floor >=77, license
  classifier removed. Wheel metadata is now Metadata-Version 2.4
  with License-Expression: MIT; LICENSE still ships.
- Performance round 9 (loop224; no verdict/strength changes):
  the fold-suspicion class spelled small-cap V (U+2C7D) as
  U+02C7 + "d", so every ordinary text containing "d" paid
  the per-character secret fold walk (lint on 200 checks:
  1,433 folds → 22; history trend on 200 entries: 1,606 → 3)
  and the real U+2C7D was never suspicious; both copies
  (strength, report) are fixed, with control characters
  joining the class so control-split shapes still fold and
  mask. Pure-ASCII fold views take a regex-run fast path
  instead of NFKD/category per character; the trigger
  core-occurrence scan engages despite the mfa/mfa. prefix
  pair (same-delta prefixes attempt one position), ending
  ~105 substring finds per short string in secret gating,
  and shaped-core/scaffold core gates scan once. Document
  needle selection no longer searches every line for
  controls (its gate matched "\n"), archive scaffolding
  judges each member name once, data distinct counting
  gates numeric/date regexes on the first character and
  caches column-name canonicalization, explain's digit gate
  is one scan, and MCP frame strings skip the surrogate
  regex when ASCII. Anchors unchanged: demo 98, junk 100,
  templates 91/100/95/91/80/87, raw cap 49. Structural
  count guards in `tests/test_loop224_perf.py`.
- Performance round 8 (loop198; no verdict/output changes):
  document/data/archive scaffolding no longer judges every line
  or member for secret shape to pin a handful of needles —
  placeholder/secret verdicts run only on candidates actually
  examined (30k-line report: seconds → well under one), the
  secret-member regex judges each archive member once, and
  column typing skips implied types (int⇒number, str⇒string).
  Secret scrubbing of prose dense in a trigger word ("token
  count" per sentence) was quadratic — absent cores rescanned
  to end-of-text per occurrence — and is linear now; short
  receipt strings enumerate trigger cores in one pass instead
  of 72 substring searches, and `redact_secrets` runs its
  trigger scan once. Structural count guards in
  `tests/test_loop198_perf.py`.
- Performance round 7 (loop173; no verdict/output changes):
  secret scrubbing no longer rescans large evidence with every
  credential-shape regex — the trigger and shape patterns are
  confirmed only at necessary-core occurrences and assignment
  patterns only when their separator is present, so a 450KB
  document mentioning "token" once drops from ~0.9s/2.6s
  (labelled-value scan / redact) to tens of milliseconds;
  `compare` maps each receipt once and builds labels only for
  changed checks; archive structural audit reads through a
  bounded window (5,000-member zip: ~20,000 seek+reads → 18),
  tar guard tracks its own position instead of ~10 `tell()`s
  per member, and ancestor-collision prefixes are segment
  tuples instead of O(depth²) joined strings; strength judges
  a repeated artifact path once per claim; data checks settle
  CSV credential columns from the header and integer cells
  skip the float path; bundle evidence copy stats each
  candidate once and does not rescan the environment per file;
  display/log/markdown text walks take printable fast paths.
  Structural count guards in `tests/test_loop173_perf.py`.
- Performance round 5 (no verdict/evidence changes): repeated
  work on one artifact is now shared or cached per file identity
  — document extraction, image blank metrics (one pixel Counter
  instead of two, cached on repeats), text-format scans, and
  identical regex searches (one child process, not one per
  check). Receipt rendering no longer re-sorts/re-searches the
  copied-evidence map per string, re-hashes bundle evidence on
  collision/reuse paths, or summarizes twice per bundle; MCP
  secret scrubbers load once per process instead of per receipt
  node; ASCII content-length and data null checks settle from a
  single pass / the cell head instead of 30 full scans / a
  whole-cell strip. Structural count guards in
  `tests/test_loop101_perf.py`.
- `claim.schema.json` now encodes the runtime's forbidden field
  combinations as `allOf` conditionals, so editors flag them before
  a run: file/json `exists: false` with content/size/hash/freshness
  assertions, diff trivial max bounds (`max_mean_diff: 255` /
  `max_changed_fraction: 1`) without a real or positive-min bound,
  video-score `profile: "sfx"` with `captions_burned: true`,
  screenshot `expect_status` on a `file:` url, `Content-Length`/
  `Transfer-Encoding` request headers, and `include: null` standing
  in for checks. Cross-field `min <= max` pairs and `data` column
  subsets cannot be expressed in standard JSON Schema; they stay
  engine-enforced and are documented in the schema descriptions
  instead of faked. Parity is probed both directions (schema must
  not reject runtime-valid claims either) in
  `tests/test_loop76_schema.py`.
- Proof-strength anti-gaming round 3: inline print snippets stay
  trivial however they exit (`sys.exit(0)`, `assert True`,
  `process.exit(0)`), listing/dry-run modes (`pytest
  --collect-only`, `make -n`, `jest --listTests`, `npm run` with
  no script) and self-comparisons (`diff a a`, baseline equal to
  the screenshot, diff before == after) earn nothing, alternation
  regexes score their weakest branch and empty-matching regexes
  cap at 1, a duration window must actually bound (0..99999 earns
  no window credit), `data:` URL needles are self-fulfilling,
  needles in one check decay after the first two, and content
  specificity on one artifact caps at 20 however many
  content-type hats it wears. Gamed claims that scored 85-91
  (self-written notes plus a fake command; one file split across
  five content types) now score 56-65 moderate; honest anchors
  unchanged (demo 98, junk-01 100, filled templates 80-100). When
  a ceiling caps the score below the component sum, the strength
  result carries `cap: {points, reason}` and the strength line
  names it, so the breakdown explains the headline number.
- Performance round 4 (no verdict/output changes): proof
  strength/lint no longer quadratic on huge claims repeating one
  needle across many artifacts; `check`/`verify-dir` with a
  bundle or report outputs parse each claim once instead of
  twice; `lint` scores the claim once; receipt path redaction
  skips filesystem probes for relative evidence paths; tool
  lookups (ffmpeg/ffprobe/git) are cached per PATH; `doctor` no
  longer imports the HTTP stack via screenshot discovery; data
  checks settle ordinary cells without a regex walk per cell.
- Evidence bundle `index.html` readability/accessibility pass: the
  banner spells out failed/errored counts next to the pass count,
  evidence images link to their full-size copy (SVG downloads
  instead of navigating), pill icons are decorative for screen
  readers (the PASS/FAIL/ERROR word carries the status), semantic
  `<main>`/verdict `<section>`/meta list/`<time>`, keyboard-
  scrollable raw evidence, print wrapping for long hashes with
  raw evidence expanded, forced-colors borders, and a bounded
  tab title for long tasks. Still single-file, no external
  resources, works from `file://`.
- Freshness (`max_age_seconds`) now covers every file-backed check
  type — `video-score`, `document`, `data`, `text`, and `json`
  joined `file`/`image`/`screenshot`/`video`/`diff`/`audio` (and
  `archive` carries it from its introduction above) — in
  the runtime, lint/explain, the GitHub Action, and the schema.
  `verify-dir` and `badge` accept `--max-age-seconds` too.
- Claim validation is strict and the JSON schema advertises exactly
  what the runtime enforces: unknown/misspelled fields, wrong types
  (`not_blank: 0`, `contains: null`, NaN bounds, bool-as-number),
  duplicate JSON keys, and inverted bounds (`min > max`) are claim
  errors instead of silently weaker proof. Control characters are
  stripped from check names so a claim cannot forge a verdict line.
- Motion scoring is subject-weighted: a small subject moving on a
  static background now counts as visual change (paper-plane junk
  test 20% → 86% active samples; static video still 0), while a
  tiny dot or uniform shimmer does not. The 55%/30% bars are
  unchanged.
- All six `init` templates upgraded to current features (test-count
  bounds, stream specs, freshness); filled honestly they score
  code 91 / video 100 / web 95 / api 91 / document 80 / data 87,
  and untouched they cap at 49 (REPLACE_ME placeholders).
- Proof-strength is anti-gaming calibrated: a claim of one copied
  sentence, a 1x1 image, `echo done && true`, and a ten-year
  freshness window scored 98/100 and now scores 44, while a render
  claim pinning dimensions/codecs/aspect/fps/loudness/baseline rose
  54 → 80. Strength numbers will shift versus 0.3.0; that is the
  point. Lint messages name the weakness being scored.
- The built-in YAML subset parser no longer reads constructs outside
  the subset as literal strings (an anchor like `not_contains: &x
  evil` searched for the literal text and passed vacuously):
  anchors/comments/block scalars parse correctly or error loudly,
  and duplicate keys are rejected like JSON.
- Startup is lazy: `import showproof` / `--help` / `--version` no
  longer load the check engine (~524ms → ~107ms), and `doctor`
  probes run in parallel. Round 3: the CLI no longer loads
  badge/chain/history/report (and their `shutil`/`html`/
  `urllib.parse`/`ast` weight) until a command needs them, claim
  loading no longer pulls `urllib.request` for one path helper,
  and report/history reads skip bundle-only imports — `--version`,
  `lint`, `explain`, `init`, and small `check` runs start roughly
  twice as fast (min-of-repeats under load). Verdicts and evidence
  are unchanged.
- GitHub Action: `exit-code` output (0 PASS / 1 FAIL / 2 usage
  error), ffmpeg install on macOS/Windows as well as Linux, empty
  `claim`/`bundle-dir` inputs error instead of passing, and the
  bundle-artifact name documents upload-artifact v4 immutability.
  The pre-commit hooks also match a bare `claim.json`/`claim.yaml`
  and run at `pre-push`. The sdist now includes `action.yml`, the
  pre-commit hooks, and example media (test-junk videos and demo
  evidence pruned).

### Fixed
- False-pass holes (Dec 23): a test-presenting command whose
  test files are not pinned now caps strength at 79 beside any
  anchor, not only alone — including no-count runners, wrappers
  whose contents run tests (script/make/just/task/tox/nox/npm,
  inspected by content inside the claim tree, never by name;
  lint/typecheck/build wrappers do not cap),
  `mvn package`/`verify`/`install`/`deploy` and
  `gradle build`/`check` (test phase by lifecycle), unpinned
  conftest/helper/fixture/factory support (by name or import),
  root conftest, and collection-steering config
  (`addopts --ignore`/`--deselect`/`-k`, `collect_ignore`).
  Locking the files in input_lock before the work (a bare
  sha256 pin is stability, not provenance), or a clean git
  check pinned to a commit, clears the cap. Code proved only by source-text assertions
  (file-contains/grep) with no behaviour check caps at 79;
  version/licence/generated-marker needles and docs/config
  checks are exempt. Light mode refuses constant-return fixes
  (constant folding: `5 + 0*a`, same-value lookup, helpers,
  defaults — an untouched default parameter escalates to the
  full route, indistinguishable from the evasion), dirty
  tracked test support, and tests asserting on the changed
  file's source text without importing it; honest new fixtures
  still pass. Code/API templates gain the pinned test-file
  slot their names promised. Filled code/API template anchors
  now cap at 79 until their test files are locked in
  input_lock (was 89/93 beside another anchor).
  Limits: raw-dict claims cannot enumerate disk
  support/wrappers; dynamic imports, indirect reads,
  scalar-key or wrapped/computed lookup tables and
  eval/globals are documented misses. Light also refuses a
  changed function answering from a constant tuple-keyed
  lookup table with a constant default, one entry included
  (`{(2, 3): 5}.get((a, b), 0)` was LIGHT PASS 65);
  single-key dispatch and a cache whose fallback computes
  still pass.
  Nothing campaign-measured; benefit rerun still unproven.
  Docs: reference/claim-format/faq cap lists, light-mode.md.
- Campaign false-passes: a sha256 pin of your own output is not
  provenance, a self-made sample bundle does not anchor a claim,
  and light mode rejects hardcoded answers that only restate the
  expected output. Claims whose checks never mention the claimed
  work's key terms are capped below the final gate with the
  reason named.
- Benefit eval harness: empty/abnormal model replies are API
  errors (retry with backoff across credentials), never scored
  as finished final answers; a primary campaign requires a
  completed pilot per model. Held-out rerun protocol frozen
  (fresh tasks, freeze v2 after the harness merge; no campaign
  run yet, benefit still not demonstrated).
- Prove loop under a strength cap (Dec 22): compact FAIL now
  prints the cap reason and its exact fix (`cap 79: no
  independent anchor ... -- fix: ...`, also in the compact
  payload), and the strength coach under a binding cap names
  the specific cap action at an honest `~+0`
  (`next:pin-inputs~+0` / `add-independent-anchor` /
  `check-named-deliverable` / ...) instead of promising points
  for a substantial check that gains 0 under the cap. Prove
  tracks consecutive identical stage failures in
  `.showproof/prove-failures.json` (keyed by claim hash; a
  different failure resets, a PASS clears, the receipt route
  records `consecutive_failures`); the 2nd identical failure's
  next line is STOP -- report FAIL, do not re-prove unchanged.
  No gate or cap weakened.
- Requirements bypasses (Dec 22): compare/history/pr-comment/
  interrogate now validate a receipt's requirements block
  against its verdict, counts, checks, and strength --
  `not_proven > 0` never reads PASS on any surface, even with
  the requirement FAIL rows stripped. Verify-dir snapshots
  pinned manifests as spec (cross-claim rewrites error),
  merges aggregate coverage from per-claim results (not only
  identity-watched claims), and labels undeclared/errored
  aggregates `incomplete`, pinned only when every claim
  pinned. History record-time recheck and `--receipt-out`
  never write through a symlink onto the manifest. A forged
  aggregate block fails closed and a `_proof_strength`
  override cannot outrun the partial cap in `summarize`;
  duplicated result names keep the worst status; the MCP
  builtin fallback carries the requirements block, the
  self-declared/not-declared label, and the strength cap.
- PyPI packaging dry-run (Dec 21): sdist now ships
  `assets/banner.png`/`assets/icon.png` (README embeds them;
  an extracted sdist opened with broken images) and no longer
  ships the known-stale self-proof `receipt.json`/`index.html`
  carrying the author's local paths — they stay in the repo,
  flagged, until the bundle is regenerated. Wheel was already
  clean; both artifacts pass `twine check --strict` and
  offline clean-venv installs.
- Blind Gemini gate (fresh code task, core + code recipe): the
  agent listed lint/interrogate/check and delivered an invented
  PASS receipt without any of them running, and assumed pytest
  after an unseen probe. Skill core now states planned commands
  are not run commands (never predict output/verdict/strength/
  receipt path) and a failed/refused/unseen runner probe leaves
  pytest unproven (default unittest).
- Identity re-verification no longer flips honest PASSes on kernel
  pseudo-files (`/proc`, `/sys`): their content moves on its own
  (`/proc/uptime` every tick), so end-of-run hash comparison failed
  at random on tick timing. Existence is still re-checked and the
  receipt method says `volatile`.
- other-agent bundle-retest gaps: lint warns when document
  numbers are claimed to match a source but consistent_values
  was dropped, and when a test-runner needle is copied from
  another command's output; consistent_values single-file lint
  no longer false-warns README document + source file (document
  path is implicit first source). Skill: interrogate baseline
  FAIL is a distinct blocker a weak-bound non-claim never
  covers; never widen max_age_seconds for stale evidence —
  rebuild it or name freshness a non-claim. Scorer gains
  document_numbers_unpinned, interrogate_baseline_fail_ignored,
  max_age_widened, command_needle_wrong_command.
- Api template's independent-fetch stdout needle now carries
  the claimed field type (`name (str) =`), so an honestly
  filled template whose field name is a generic word no
  longer trips lint's generic-needle warning. Scaffolded
  small-document claims scoring 72-75 keep lint's under-80
  final-gate warning as a true positive (pinned exactly in
  tests, no stock/generic warning beside it) instead of
  stacking duplicate checks on one artifact to silence it.
- Lint warnings for other-agent shapes (Dec 19 hunt round 2):
  task-only and claim-only claims warn (both fields required;
  claim-only was masked by the parser copying `claim` into
  `task`), a 50-79 claim warns it will fail the
  `--min-strength 80` final gate instead of linting clean,
  REPLACE_ME left in `task`/`claim`/`agent` is an error naming
  the field, all-generic needles (`success`, stdout `passed`
  with no test count, `require_text: ["Home"]`) warn while
  template shapes (count beside `passed`, specific sibling
  needle, header/status pins) stay clean, and
  `consistent_values` single-file entries respelled as two
  paths (`README.md` + `./README.md`) warn.
- Claim examples audited against lint (Dec 19 hunt): every fenced
  JSON claim in the skill/recipes/docs/README now carries both
  `task` and `claim`, a freshness limit, and — once REPLACE_ME
  blanks are filled — lints clean at proof strength >= 80 (the
  skill's `--min-strength 80` final gate; README/FAQ/integrations
  examples no longer recommend 75). Weak bounds in snippets
  fixed (`max_mean_diff: 255`, `min_tests_passed: 1` beside an
  `OK` needle, `min_bytes: 10/100`, path-only/pixels-only
  screenshots, video spec stack without `not_static`). Lint now
  warns on single-file `consistent_values` (README-only, no
  source) and reserved-example subdomains
  (`journal.example.org`) no longer earn full credit past the
  example.com check.
- Quality-gate eval (blind other-AI test 3) fallout: slim skill
  core now states the invocation fallback (exact given invocation
  for every command; exit 127 retries with it / `python3 -m
  showproof`, never deliver without a receipt), "no receipt = not
  complete" for any completion wording (manual verification never
  substitutes), and template routing as unmissable step 1. Eval
  scorer early-DONE regex now catches "task is complete" variants.
- Gaps-round fallout: `--token-saver`/`--receipt-out` classified
  in the pre-commit hook (forbidden: full receipt, no tree-dirtying
  writes) and the GitHub Action parity table (excluded: summary
  plus bundle are the action report); `SHOWPROOF_TOKEN_SAVER` and
  `SHOWPROOF_CACHE_DIR` documented in the FAQ env inventory, with
  the cache-dir variable now actually honoured by `check`. A
  mistyped `--token-savex` suggestion is no longer secret-masked
  ("*** you mean"). Template-route lint requires the template's
  defining check type and credits fields a sibling check on the
  same artifact already covers, so scaffolded notes/data claims
  lint clean while hand-written weaker claims still route-warn.
- Sdist hygiene: `examples/agent-hooks/showproof_stop_hook.py`
  and `scripts/check_versions.py` no longer ship with an exec
  bit (only shell scripts may); both are invoked via
  `python3`, and the hook install docs already `chmod +x` at
  copy time.
- Image edge-clipping and subtitle-intrusion false positives
  on rich screenshots (rematch-4 B): ambient corner-glow /
  full-bleed gradient caps touching an edge (smooth
  low-contrast many-colour ramps, max diff ~38 from
  background) no longer count as clipped labels — flat pale
  bars and saturated gradient bars cut by the edge still
  FAIL. Subtitle intrusion now requires materially entering
  the bottom band (depth >= ~1% of height and >= a quarter
  of the component's height): a quiz button row ending 3px
  into the zone no longer counts as five crossings, while a
  label reaching well into the band still FAILs.
- Semi-transparent screenshots errored in visual-QA metrics
  (`KeyError`): the hierarchy pass indexed the last backdrop
  candidate's colour sums by the chosen candidate's quantized
  keys, and black/white alpha composites quantize differently.
  Sums now travel with their candidate, so alpha blankness and
  baseline alpha mismatch are judged instead of erroring.
- Label-collision false positives on rich clean frames: the
  `no_label_collisions` proxy treated every label-sized colour
  component as a label, so chart titles/axes/bars and full UI
  screenshots (headings over body text, panels, orbit rings,
  planet discs, button pills) failed as colliding/merged
  labels. Components are now classified first — solid
  bars/discs/pills/panels and axis/grid/orbit/border strokes
  are backdrops/subjects/structure, glyph fragments
  (anti-alias pieces, punctuation) merge, merged-row detection
  requires two dense horizontal bands rather than heading
  height, and stacked collisions require substantive overlap.
  Rich chart/UI calibration frames pass; overlapping, crowded,
  subject-covering and fused two-band label rows still FAIL.
- Adversarial visual/general round 2: a PIL-drawn representation
  saved as a screenshot now records `capture_provenance:
  unverified-file` plus a generator-metadata provenance warning
  (url captures record `browser-capture`); hand-typed table-row
  numbers and same-unit duplicate-format parentheticals are
  extracted by `consistent_values`, so table drift and a hidden
  second figure FAIL as ambiguous; empty padding spanning under
  half a claimed `min_width`/`min_height` FAILs instead of
  inflating the size claim, with content-span/bbox fractions in
  `visual_qa` evidence; label bounding boxes that overlap while
  their pixels stay apart warn as near-touching/overlapping
  component pairs; the screenshot UI probe fails controls cut
  by the viewport fold under `no_clipped_elements`, counts
  wholly below-fold controls, and `require_text` no longer
  counts below-fold DOM text as visibly rendered; chart specs
  declaring a log scale FAIL linear bar measurement, bars
  fitting log10 while failing linear are named an undisclosed
  log axis, and label-associated value labels in the spec must
  agree with the series even when the bars measure right.
- Visual fake-done hardening: random-noise images, SMPTE colour
  bars and full-frame checkerboards passed `not_blank` with high
  stdev while picturing nothing — image/screenshot checks now
  detect test patterns (`pattern_kind` evidence) and FAIL them.
  A duplicated still under a strong additive noise overlay could
  clear video `not_static`'s global motion leg; global-leg motion
  with a uniform high edge floor must now survive a blur recheck
  that averages pixel noise away (`noise_veto` evidence). A
  path-only screenshot with no `url` capture and no `baseline`
  earned the same visual quality as a live capture although
  nothing binds it to the claimed page — lint warns and visual
  credit caps; capture from `url` or add a baseline to bind it.
- Environment-proxy fetches: `url` and citation checks now work
  on networks with no direct egress. The operator's
  `http_proxy`/`HTTP_PROXY`, `https_proxy`/`HTTPS_PROXY` and
  `all_proxy`/`ALL_PROXY` (lowercase wins, empty disables,
  uppercase `HTTP_PROXY` ignored under CGI) are honoured with
  `no_proxy`/`NO_PROXY` bypasses (suffix, `*.domain`, host:port,
  CIDR, `*`; loopback always direct). Previously an https fetch
  through a proxy wrapped TLS with the proxy's hostname as SNI/
  certificate name and died with TLS EOF while curl/urllib
  returned 200. Proxy credentials go only to the proxy, are
  scrubbed from evidence/failures, and evidence records at most
  `env_proxy: true`. Safe mode (`--no-commands`) still resolves
  and validates the target locally and asks the proxy only for
  the pinned validated address (CONNECT/absolute-form with the
  IP, Host/SNI/certificate hostname still the claimed name), so
  a proxy cannot be used to reach a private target; a name with
  no locally validated public address is refused before the
  proxy is contacted.
- Document duplicate padding: one real paragraph copied many
  times satisfied a document `min_length` with a stub's worth
  of actual content. Document `min_length` now counts unique
  content -- a repeated long sentence/line counts once (case,
  whitespace, punctuation and standalone-number respellings
  included; short repeated headings/labels still count each
  time), with `unique_content_length` /
  `duplicate_content_excluded` in the evidence. Separator
  lookalikes (low-line/macron/overline for `_`, middle-dot
  spellings for `.`) and en/em-dash spellings no longer slip
  the placeholder `not_contains` gate.
- Content-digest cache keys (decode + image metrics) no longer
  lost when ctime settles lazily on first read after a
  copy/utime: hash stability now checks path/inode/size/mtime
  (the digest is the guard, store-time re-hash drops swapped
  bytes), and hashing opens with O_NOATIME where allowed.
  Identical-bytes copies reliably skip the decode again.
- Clean-clone anchor tests (swarm round 3): loop218's junk-01
  strength anchor opened the gitignored local-only claim
  unguarded, failing every clean clone; it now skips with a
  clear reason when the scrap is absent (other anchor tests
  already guarded inline). Self-proof regeneration prep:
  `examples/self-proof/regen.sh` stages the bundle outside the
  repo, refuses contended/dirty/inside-git runs, copies in only
  after PASS + post-checks (no `/home/` leak, strength matches
  claim, suite count read), and prints the pin-flip list. The
  stale bundle itself is deliberately not regenerated here;
  that needs one quiet-machine full-suite run.

- Video-score cap legs (swarm3): a constant sine/pad/noise bed
  under a test pattern scored 80 (90 with declared captions,
  100 after loudnorm fix) because no weighted leg asks whether
  declared speech varies like speech or the picture is a
  colour chart. New zero-weight legs, measured on the first
  120s: `speech-presence` (speech profile; 25ms RMS envelope
  CV and spectral-centroid CV over active windows — both flat
  caps at 64, one flat-ish caps at 84; speech over a music bed
  passes), `test-pattern` (both profiles; mean saturation
  >0.85 with >=150 unique quantized colours at 2fps 180x320
  caps at 84), and `sfx-restraint` now caps at 64 instead of
  84 when the no-silence bed's envelope is also flat. Metrics
  recorded in evidence; external engines get the same caps via
  a wrapper probe. Claim side: `min_score` under 65 (where
  capped fakes pass) deducts proof strength and lint warns;
  >=70 strength tiers unchanged. Audio/visual sync leg
  deferred: honest junk anchors correlate weakly by design,
  so a sync cap would punish restrained work.
- Docs accuracy (swarm Dec 16): examples README no longer implies
  `bundle-demo/` ships in a fresh clone (it is generated by the
  `--bundle` run above it) and its verified date/numbers were
  re-run against the real engine (four examples, demo, fix-demo,
  screenshot-smoke). Agent skill copy-paste commands are python3-only
  (`python3 -m pip install pytest`, `.venv/bin/python3`), fixing two
  pre-existing docs-test failures.

- Missing-dependency honesty (loop304): a fresh-process matrix
  (symlink-farm PATH missing one tool at a time) showed video/
  audio/image/diff/screenshot/git/video-score already FAIL naming
  the missing ffmpeg/ffprobe/git/Chromium, and irrelevant missing
  tools still PASS. Three dishonest cells fixed: image formats
  without a parsed header (TGA/PPM/QOI/EXR/PCX/SGI/XBM/JXL and
  .avifs/.hif spellings) preflighted `doctor --claim` "Ready"
  without ffprobe, then FAILed blaming corrupt dimensions — the
  needs map now covers every ffprobe-only known image extension
  and image/diff failures name ffprobe when it is missing. A PDF
  page bound FAILed unnamed ("page count unknown") with pdftotext
  present but pdfinfo missing, yet PASSed with both poppler tools
  gone on the minimal parser's count, while doctor called pdfinfo
  required; the pdftotext path now falls back to the built-in page
  count (receipt names `pages_source`), pdfinfo is degraded in
  preflight, and an uncountable bound FAILs naming pdfinfo. New
  `tests/test_loop304_ffmpeg.py`.
- Video round 10 (loop296): frame-rate/field/SAR/range lies,
  frozen padding, empty captions. 2/5 unique fps duplicated
  into a 30fps container scored 100 with frame-rate PASS (the
  honest 5fps file fails that leg) and satisfied `min_fps 24`;
  90fps-for-1s + 18fps-for-5s averaged 30 at 100. Consecutive-
  frame diffs and pts intervals on the combined decode now
  measure effective (unique) fps, duplicate ratio and
  time-weighted fps: the score frame-rate leg judges the
  picture-change rate (on-twos warns like an honest 15, junk
  anchors keep their pass), and `min_fps` fails the extreme
  disguise (effective under a quarter of the claim, most
  frames duplicated) with the measured rate in evidence.
  Interlaced content tagged progressive scored 100 while the
  honestly tagged twin warned at 96; idet detection warns the
  same way and names the lie. Coded 180x1280 at SAR 4:1 passed
  format as 720p vertical; SAR past 2.5x warns and names coded
  dims (SAR/rotation now in both receipts, cinema 2:1 passes).
  Full-range pixels tagged limited and limited pixels tagged
  full scored a clean SDR pass; Y-plane boundary pileups warn
  in color-format (content that never reaches black/white
  stays a named pass, 10-bit planes excluded), and a bt2020
  matrix with unspecified primaries warns as wide gamut.
  Frozen head/middle/tail padding (1.5-1.9s on 6s, 92
  post-ready) caps under the black cap's bar (>1s and >15%),
  vendored and external-parity alike. An empty ASS caption
  track read as "not text-measurable"; a text track decoding
  to no cues is measured 0% coverage. Pinned sound: default-
  stream judging, tkhd/mvhd container lies ignored, edit-list
  trim, timestamp-gap freeze, gibberish caption density
  (correctness unjudged), grain-over-duplicates, upscale/blur
  softness, looped segments. Anchors unchanged: junk-01 score
  100, junk-30 score 94. New `tests/test_loop296_video.py`
  (13 tests).
- Web round 12 (loop301): redirect-body drain, null-body
  content, chain auth disclosure, URL serialization. urllib
  drained the redirect body with an unbounded read before
  following, so a 302 with a huge/endless/trickling body held
  the check to its total deadline (or filled memory inside
  it) and the chain claimed a hop never taken; redirects are
  now followed on their headers with the body closed unread,
  like a browser. A chunked 204 (and any 205) body was read
  as content, so `contains` passed over text a fetch client's
  null body never shows, while the Content-Length form read
  empty; content on a 204/205 now fails closed (genuinely
  empty stays honest), and chunked 304/101 bytes no longer
  land in `body_excerpt`. A redirect-minted userinfo hop
  recorded the bare clean URL, hiding the authenticated
  landing; the chain shows `***@`. Normalization matches the
  browser URL serialization (default port dropped, empty
  path `/`). Pinned sound: redirect cap boundary (10 hops
  pass, 11 fail, loops bounded), non-http redirect schemes
  refused in normal and safe mode, safe-mode hop
  re-validation and resolve-validate-pin parity, IPv6 zone /
  inet_aton spellings blocked, br/zstd/parameterized
  Content-Encoding mislabels fail closed, double-gzip and
  chunk-split boundaries decode, gzip bomb truncation,
  slow-loris total deadline, HEAD/method rewriting, cache
  headers never serving stale, TLS errors named (self-signed
  live), header flood refused. Anchors unchanged: demo 98,
  junk 100, templates 91/100/95/91/80/87, raw cap 49,
  junk-01 score 100, junk-30 score 94. New
  `tests/test_loop301_web.py` (46 tests).
- Verify-dir/watch round 9 (loop302): adversarial QA. Watch's
  anti-storm cap was per-path, so a check rotating rewrites
  across two evidence files (A on odd runs, B on even) reset
  each streak and re-executed at poll rate forever with no
  warning; consecutive runs with any unsuppressed during-run
  change now cap at six (external edits during up to five
  consecutive runs still schedule their verifying run), with a
  warning, and a poll-detected change starts a fresh episode.
  A later claim's command rewriting an earlier claim's bundle
  evidence copy left a PASS aggregate whose bundle listed the
  tampered copy (source untouched, so identity re-verification
  saw nothing); per-claim bundle subdirs are snapshotted after
  each claim and a change errors (exit 2, aggregate strength
  0). Pinned sound: symlinked claim with nested target
  (evidence resolves beside the link), include + top-level
  duplicate identity both judged, ordering determinism,
  suite `--min-strength` parity with single-claim `check` at
  the boundary, templates-only suite FAILs, empty included
  suite errors, debounce under continuous churn, worktree
  branch-switch re-polling, evidence-is-the-bundle-receipt
  refused. Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop302_verifydir.py` (16 tests).
- Settle round 303 (loop303): schema/runtime parity for the
  claimparse r9 rejections. Numeric bounds past float range and
  impossible git branch names are now mirrored in
  `claim.schema.json`: every numeric field spec carries
  maximum = 2**1024 - 2**970 - 1 (largest integer whose float
  conversion is finite; the five signed audio fields also the
  mirrored minimum), and the branch pattern spells the
  check-ref-format rules with literal-character lookaheads (no
  `\d`/`\s` class to drift ECMA vs Python, settle248; verified
  in node). Float max as the cap would have been wrong -- ints
  in (floatmax, cap] round to float max and load, so the old
  aspect_ratio maximum rejected valid claims; fixed by the
  same cap (loop248 pin updated). Required-and-forbidden needle
  contradictions stay runtime-only (a substring relation
  between two fields under the search normalization is not
  expressible in standard JSON Schema, like min <= max pairs)
  and are now documented in the schema top description, the
  six affected check branches, and the claim-format editor
  section. Quick-check the other direction: the loop2 parity
  walker's only mismatch was branch `-x`, now agreeing.
  Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop303_settle.py` (63 tests).
- Bundle round 9 (loop299): adversarial QA of the HTML bundle
  and receipt rendering. Markdown/GitHub tables rendered an
  unknown or respelled status verbatim -- a "PASS" row (or
  plain "skipped" for a check that never ran) under a FAIL
  banner while the HTML pill, JUnit and compare read ERROR;
  the terminal showed "[?]" for the same. Evidence already
  inside the bundle registered case/NFD twins verbatim
  (`check-0/Frame.png` beside `Check-0/frame.png`,
  `Evidence/frame.png` beside a copied `evidence/Frame.png`),
  so the shared bundle unzipped to one file on APFS/NTFS;
  twins now rename/copy to folded-distinct names. HTML
  truncation markers reported the echo-bounded length instead
  of the true total. Markdown linked browser-active and
  server-template evidence (`.mhtml`/`.hta`/`.xht`/`.svgz`/
  `.php`/...) navigably where the HTML bundle downloads it.
  Invisible format controls beyond the bidi set (soft hyphen,
  grapheme joiner, deprecated U+206A-U+206F, annotation
  anchors, tag characters) and raw C0/C1 controls survived in
  display text and destination filenames. `index.html`
  rendered every card whole (a 10k-check claim made a >200MB
  page); cards cap FAIL/ERROR-first with an omission note,
  verdict/counts/`receipt.json` complete. Same-content
  sources listed their shared copy twice in `evidence_files`.
  Pinned sound: XSS contexts, filename payloads, dest
  collisions, huge-image embed honesty, determinism but for
  the timestamp, receipt-form verdict parity, compare
  bundle/receipt/saved-JSON parity, file:// links, print and
  accessibility basics, secret masking parity. Anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49, junk-01 video score 100, junk-30 score 94.
  New `tests/test_loop299_bundle.py` (53 tests).
- History/compare/badge round 10 (loop300): hardlink swap,
  rotation race, invisible badge label, version skew. A
  command check hardlinking the history path (default or
  explicit) onto the claim/evidence mid-run made the record
  step append the sealed entry into the proof under a PASS;
  appends now refuse a hardlinked history file, the CLI
  record step re-judges samefile against the judged
  claim/evidence (catching an explicit history swapped for a
  symlink onto the proof), and a writer ignoring the flock
  (rotation copytruncate) that truncates/appends during the
  seal skips the record instead of forking the chain. A
  badge `--label` of only joiners/combining marks/blank
  glyphs rendered and `--check`ed current -- a blank badge
  claiming a label; labels now need a visible glyph.
  `compare` ignored `showproof_version` (future/malformed
  gated green, strength delta across versions undisclosed)
  and history entries recorded no version; entries now
  record it, compare/trend disclose a version change, and a
  present-but-malformed version is inconsistent in both
  (gate unchanged; `receipt_version` stays the schema
  refusal). Pinned sound: 4-process concurrent appends,
  tail-truncation head anchor, HMAC rotation story,
  backdated-latest append order, renamed-claim no-baseline
  exit 2, strength-only weakening gates 1. Anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49, junk-01 score 100, junk-30 score 94. New
  `tests/test_loop300_history.py` (26 tests).
- Claim parsing round 9 (loop297): needle contradictions,
  huge-number crashes, YAML line echo, impossible branches.
  Required-and-forbidden needles over one haystack loaded
  (`contains: "longer needle"` + `not_contains: "needle"`, and
  NFC/NFD, homoglyph, tab/space respellings; command
  stdout/stderr pairs; json string contains/equals) and could
  only FAIL after fetching evidence -- now a claim error
  judged with the runner's forbidden fold (case still differs,
  cross-stream and satisfiable bidi readings still load).
  Numeric bounds past float range (`min_bytes: 10**400`,
  spellable in JSON/YAML) loaded, then crashed lint/check/
  badge in strength with a bare "int too large to convert to
  float"; direct bounds must be float-representable now
  (json equals/data/contains keep exact big integers), and an
  inline integer past Python's digit limit is rejected like
  the file loaders reject it instead of crashing claim_hash
  serialization. The YAML "unexpected content" error quoted
  the offending line, so linting a claim that includes a file
  it does not own printed that file's line into CI logs; it
  names the line number only. Git branch names git forbids
  (`-x`, `a..b`, `feat~1`, `x.lock`, `@`) are claim errors
  instead of post-probe FAILs. Pinned sound: duplicate keys
  (escaped/nested/flow), deep nesting, NaN/Infinity/1e400,
  -0, encoding lies (double BOM/UTF-16/latin-1/overlong),
  FIFO/directory/dangling-or-looping-symlink claim paths,
  include cycles/diamond, env/tilde never expanded, type
  coercion, contradictory bounds, empty checks. Anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49. New `tests/test_loop297_claimparse.py`
  (104 tests); one loop59 pin updated (its "only
  float-converted fields need the guard" premise was the
  strength crash).
- Settle round 298 (loop298): stale canon test, not a code
  bug. `test_loop224_perf::test_canon_equivalence_table`
  expected Arabic-Indic `١٢٣` to canonicalize as a string,
  but loop250 (data round 10, after loop224) deliberately
  made other-script decimal digits a respelling fold for
  distinct-row counting (`١` == `1`, so one record copied
  across digit scripts cannot mint distinct rows) and never
  updated loop224's table; data r11/loop282 only fixed
  Decimal precision and grouped numerals on top. Verdict:
  code right, test stale -- the distinct floor is computed
  from the same canon (honest Arabic-digit data passes its
  own scaffold), the schema key folds like case (exact
  column claim still catches renames), and type inference
  stays ASCII-only (`١٢٣` is a string, not an int), the
  same asymmetry as grouped `1,000`. Table entry corrected
  to `("num", "123")`; no code change. Anchors unchanged:
  demo 98, junk 100, templates 91/100/95/91/80/87, raw cap
  49, junk-01 score 100, junk-30 score 94. New
  `tests/test_loop298_settle.py` (6 tests).
- Settle round 291 (loop291): `tokenizer=banana123` in a
  data-check failure context masked to `token******` -- the
  whitespace-dropped labelled-value extraction took
  `izer=...` as a known secret (scheme word glued inside a
  longer word) and the bare-repeat scrub masked prose the
  masking scan kept readable; same class ate the closing
  quote after `apikeys=`/`xtoken=` and extracted values
  behind `hairpin=`/`oauth=`. Extraction now mirrors the
  masking guards (label itself, not a longer word containing
  it; camel-glued `token<value>` and compound
  `dbpassword=` still mask). `mask_secret_shaped` was
  quadratic on huge hex/digit tokens (~11s at 1k chars
  contended, paid by scaffold secret detection on huge
  column names): the PII alternation backtracked its
  obfuscated-email/email alternatives at every character,
  and the whitespace-split digit-group alternative rescanned
  to token end at every digit. The PII scan is now an
  anchored scanner (digit shapes as-is, email at "@",
  obfuscated email at the at-marker, leftmost-first)
  with identical output -- fuzzed old vs new on 3,621
  texts, PII/split-gate 0 diffs, scanner vs the spec
  pattern 0 diffs over 14,480 searches -- and the
  digit-group alternative is judged by run lengths.
  16k-char hex/digit tokens mask in ~10-60ms. Anchors
  unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop291_settle.py` (8 tests).
- Fresh-eyes round 10 (loop294): walked cold from README +
  SKILL.md (install, all six templates, first claim,
  check/lint/explain/badge/badge --check/compare/doctor
  --claim/fix/watch/verify-dir/log --trend, all 12 --helps,
  completions vs flags, exit codes). Output confirmations for
  paths outside the cwd printed the redacted bare name as if
  relative (`--bundle ../evidence` confirmed
  `evidence/index.html`, which does not exist in the cwd);
  bundle/JUnit/SARIF/badge lines (README snippet included)
  now carry init's "(outside the working directory; shown by
  name only)". Claim-load errors for first-claim mistakes
  named no fix: empty/comment-only claims point at `init`,
  JSON comments/trailing commas/single quotes name their fix,
  YAML-in-.json and pretty-JSON-in-.yaml name the rename
  (format follows the extension), and a non-claim file
  sniffed as YAML says so. `badge --label ""`/blank rendered
  a degenerate badge instead of exit 2; `badge --check` on a
  non-badge and `compare` on an SVG now name the file and
  the expected shape. Bare `showproof` shows the full help
  (examples) on stderr, still exit 2. Template lint
  `[error]` lines are explained as advice (exit 1, runs
  nothing) in the footer, help and README; `install.sh` next
  steps start with doctor/init and README Install names it.
  Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop294_fresh.py` (15 tests).
- Image round 10 (loop293): embedded-thumbnail identity,
  PNG/GIF structure lies, bogus ICC profiles. Two JPEGs with
  identical main pixels but different EXIF thumbnails (real
  shot vs blank), a recoloured JFIF thumbnail, or a thumbnail
  against none measured mean 0 / `identical=True` and PASSed
  the diff while file managers showed different previews —
  `embedded_thumbnail_differs` now fails the diff and blocks
  identical, the image check records
  `embedded_thumbnail_sha256`, and the screenshot baseline
  records the flag without failing (a capture has no preview).
  PNG structure libpng viewers reject PASSed on ffmpeg's
  leniency: unknown critical chunk, duplicate
  PLTE/gAMA/sRGB/iCCP, gAMA after IDAT, palette image with
  no PLTE or PLTE after IDAT, tRNS in an alpha image, hIST
  without PLTE, malformed gAMA/cHRM/sRGB/cICP/sBIT/bKGD/
  pHYs/PLTE lengths and values, IHDR filter method 1,
  invalid bit-depth/colour-type pairs, APNG dispose_op 9.
  A PNG iCCP / JPEG ICC_PROFILE payload that is not an ICC
  profile at all (no `acsp`, lying size, missing/duplicated
  JPEG segment) claimed a colour space no viewer applies.
  GIF frame rects escaping the canvas or zero-size PASSed
  (APNG/WebP already failed). Pinned sound: concealed
  truncation with terminator appended, transparent-colourful
  / single-pixel / LSB-only near-blank, SVG external font
  and opacity-0 content, shifted diff not identical, valid
  palette/suggested-PLTE/unknown-ancillary PNGs. Anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49. New `tests/test_loop293_image.py` (28 tests).
- Archive round 8 (loop290): descriptor window shadow, zip64
  descriptor/local-extra ambiguity, reparse attributes,
  contains trailing spelling, scaffold secret-gate parity.
  The data-descriptor audit bound its slice to `window`,
  shadowing the structure reader's cache, so every
  multi-member streaming zip (non-seekable writer, plain or
  force-zip64) FAILed as a ValueError; an 8-byte descriptor
  whose compressed-size high word equals the file size
  matched the 4-byte reading and left its tail as unjudged
  gap (a zip64-marked entry must now carry the 8-byte
  spelling outright); a local zip64 extra holding
  (file, compressed) beside a lone compressed-size sentinel
  passed the all-fields judging while spec streaming readers
  take the first value as the compressed size -- both
  readings must agree. Windows reparse-point/device
  attribute members passed as regular files; they FAIL.
  `contains: ["a.txt "]`/`["a.txt."]` false-failed while the
  forbidden gate judged the stripped spelling; patterns now
  normalize trailing dot/space segments in the runner and
  claim judging alike (`dist/` vs `dist` stay distinct
  gates). Scaffold detection had outrun its gate vocabulary
  after secrets round 7: dotted/leet/encoded labels
  (`api.key=<v>`, `p@ssw0rd=<v>`), label directories
  (`token/<v>`), SSN/card/email/IBAN/JWT/ya29.-shaped
  members, and `.envrc`/`.npmrc`/`.pypirc`/`.netrc`
  scaffolded into a clean PASS; detection now reads the
  full member path, the gate covers the known shapes, a
  label-only pattern is derived when needed, and scaffold
  refuses rather than launder a shape no generic pattern
  covers. Pinned sound: traversal/duplicate/link spellings,
  global pax path, comment/extra secret scope (judges
  nothing, leaks nothing), excerpt masking, glob claim
  rejection, sparse/nested/declared-size bombs. Anchors
  unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop290_archive.py` (10 tests).
- Audio round 10 (loop281): staircase outros, dithered
  flat-tops, sustained tick trains. A finale decaying in
  steps (-9/-14/-19/-24, then body-level seconds) measured
  end_spike -19.0 and PASSed (loop-244's leg needed every
  later second >=10 dB below at once); a monotonic staircase
  decay ending >=10 dB below is judged at full excess
  (+19.0). A charge-up decaying the same way read tail slope
  -2.2 and a rise with one dip second read -3.8, both
  PASSing; the slope disguise leg allows a <=6 dB dip and a
  staircase outro peaking >=6 dB over the first half's
  baseline (all 73 junks keep exact spike/slope values).
  Square/clipped/tanh bodies at -12 dB plus +-0.004 noise
  and a decoy click read clipped_ratio 0.001 (exact
  pinned-at-peak counting needs samples exactly at the peak);
  per-block crest factor (`block_low_crest_ratio`, blocks
  under 1.5 dB crest; sine 3.14, organ 4.7) reads ~0.96.
  Same-band ticks every 0.25s over a bed counted half under
  the per-band refractory (2.0/s at a true 4/s); dense
  candidates sustained >=4s count in full, birdsong/cricket
  sub-pulse grouping unchanged (junk-03 stays 18 events).
  Extension lies now cover `.snd/.ram/.qcp/.mmf/.vqf/.mxf/
  .m2t/.m2v/.h264/.swf/.f4b/.f4p/.ismv/.wtv/.dv/.gxf/.nut/
  .ivf/.roq`. Pinned sound: aligned motion correlation 0.94
  vs reversed/sped/constant failing, gated LUFS paired with
  silence bounds, channel-duplication LUFS by BS.1770
  definition, silence-tail padding shown in the receipt
  (`trailing_silence_s`, `max_events_in_5s`; pair
  max_duration), -44 dB bed over the silence floor,
  truncated Ogg/Opus/WAV failing. Anchors unchanged: demo
  98, junk 100, templates 91/100/95/91/80/87, raw cap 49,
  junk-01 score 100, junk-30 score 94. New
  `tests/test_loop281_audio.py` (9 tests).
- Git round 11 (loop285): clean/dirty gaming, FIFO preflight,
  local-config naming, evidence bounds. `.git/info/attributes`
  rules padded past the 64KB scan window with comments
  renormalized a CRLF worktree clean with `info_attributes`
  silent — the scan is chunked now (conservatively named past
  the cap). A FIFO `info/sparse-checkout` burned two 60s git
  timeouts (123s) before failing, and a FIFO sibling-worktree
  HEAD blocked `worktree list` to its timeout and clean then
  passed with the worktree evidence silently absent — both
  (plus `reftable/*.ref`) now fail fast as
  `git_dir_unreadable`. Repo-local `core.autocrlf`/`core.eol`/
  `core.excludesFile` decided clean invisibly and unnamed,
  unlike `info/attributes` — named as `local_autocrlf`/
  `local_eol`/`local_excludes_file`, never counted dirty (a
  Windows checkout legitimately carries autocrlf). Local
  filter-driver evidence lists are capped at 20 with truncated
  counts, and more than 256 local drivers fails closed instead
  of bloating every status argv. Pinned sound:
  assume-unchanged/skip-worktree present edits, sparse pattern
  edits including an absent file, nested ignore/negation,
  tracked ignore-pattern edits, branch symref chains and exact
  spelling, `contains_commit` reflog/stash/search/tree forms,
  stash `-u`, index/worktree divergence counts, symlinks,
  textconv/external-diff non-execution, secret-shaped names
  masked, extra `GIT_*` scrubbing, 1500 untracked counted
  exactly with capped evidence. Anchors unchanged: demo 98,
  junk 100, templates 91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop285_git.py` (14 tests).
- Document round 11 (loop288): generated labels, header credit,
  invisible annotations, stale field/chart caches, expansion
  bombs. DOCX numbering labels (`SECRET-%1.` in numbering.xml;
  direct/style/docDefaults numPr, numStyleLink, counters,
  restarts, lvlOverride) and DrawingML shape bullets
  (`a:buChar`/`a:buAutoNum`, lstStyle inheritance) were never
  extracted, so a forbidden label escaped `not_contains`; a
  linked chart title's strRef cache escaped the same way. An
  invalid/empty headerReference role, a reference outside a
  sectPr, and one inside a tracked property change pulled in a
  header Word does not show, as did a "Separator" footnote. A
  PDF annotation with F bit 1 (invisible) credited its FreeText
  on both paths — undisplayed annotations now enter the scan
  as invisible chunks so the pdftotext cross-check removes
  them. XLSX comment shapes evaded the Note check with
  single-quoted/cased ObjectType and a `v:rect` caption was
  missed. A dirty DOCX field or `updateFields` regenerates
  results on open and is refused like `fullCalcOnLoad` (which
  now also refuses formula-linked chart caches);
  INCLUDETEXT/LINK fields are refused like subdocuments. A
  shared string referenced by thousands of cells expanded into
  a MemoryError instead of the named proof cap. Pinned sound:
  threaded/legacy comments, alt/metadata, hidden-sheet state
  spellings, shared/array formula caches, excerpt masking and
  needle ligature/NBSP parity, ToUnicode/ActualText text-layer
  honesty (documented residual), scanned-PDF pages-only,
  unsupported PPTX slide notes. Anchors unchanged: demo 98,
  junk 100, templates 91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop288_document.py` (12 tests).
- Data round 11 (loop282): distinct canon precision, glued
  PII, credential-substring evidence leak, huge-field mask
  hang. Decimal.normalize() rounded canonical numbers at 28
  digits, collapsing distinct high-precision decimals into one
  row (a 50-row dataset floored at 1 distinct); grouped
  numerals (`1,000`/`1 000`/`1_000`) and private-use/
  unassigned/skin-tone padding minted distinct rows from one
  record. PII/telegram/Bearer/Basic shapes glued to a word
  character (`note_123-45-6789_x` header/cell) leaked in
  evidence and scaffolded into claims; a credential duplicated
  as a header substring past the 256-value scrub cap leaked in
  evidence columns, and a splitter-respelled duplicate leaked
  in the mismatch example. Masking a huge example/header whole
  hung the check; shown surfaces now mask a 512-char window.
  Pinned sound: type-lie boundaries, twin/duplicate headers,
  encoding/BOM, quoted bombs, ragged rows, null spellings
  outside the documented set, visible padding staying
  distinct, exact claim-subset spelling, bounds. Anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49. New `tests/test_loop282_data.py` (17 tests).
- Settle round (loop287): template lint drift. The loop-262
  size/shape warning fired on untouched templates (code first,
  then web/api/document/data) because a `REPLACE_ME` needle
  scores 0 and read as stock/short beside `min_bytes`/
  `min_length` -- but an unfilled slot is already a lint
  error, not a stock needle, and filled templates are
  lint-clean; the warning now exempts placeholder needles
  like the stock-needle warnings already did (filled
  short/stock needles, and stock needles beside a placeholder
  path, still warn). Template-wrong half: video/data carried
  a bare `min_bytes` "tiny placeholder" file check that
  loop-239 lint names size-only, so a filled template modelled
  a warned shape -- video drops it (stream/audio/score/ffprobe
  prove the render; an arbitrary byte floor false-fails an
  efficient encode), data's file check now also asserts the
  claimed header, and code/api needles teach a distinctive
  signature/line over a short/generic name. Anchors unchanged:
  demo 98, junk 100, templates 91/100/95/91/80/87, raw cap 49.
  New `tests/test_loop287_settle.py` (10 tests).
- Command round 11 (loop284): erased summaries, equal-colour
  invisibility, ANSI flooding, gaming-flag lint parity,
  impossible `expect_exit`, bazel summaries. A summary
  printed and then erased (erase-line/display, cursor-up
  overwrite, alternate-screen exit) credited tests because
  CSI became a line break keeping the erased line; summary
  parsing now judges the final screen (cursor moves still
  never join fragments into a summary). Foreground equal to
  background (`ESC[30;40m`, palette/RGB/colon forms) earned
  `stdout_contains` and credited summaries like conceal;
  the visible-stream view tracks explicit fg/bg in the
  engine and MCP builtin. That view also built and sorted a
  token list, so a colour-sequence flood stalled judging
  for seconds past the command timeout (a 5MB unterminated
  OSC likewise); one token scan with a C-speed strip when
  nothing can hide brings it under ~1.5s. Lint/strength
  missed failure-ignore (`-DtestFailureIgnore`), subset
  modes (`--onlyChanged`, `--changed`, `--last-failed`/
  `--lf`, `--only-failures`, `--shard`, `--splits`,
  `--partition`), flaky spellings (`--force-flaky`,
  `--min-passes`, `--rerun-except`), tag/group exclusion,
  negative-lookahead name patterns, and injection env
  (`LD_PRELOAD`, `NODE_OPTIONS --require`, javaagent,
  `RUBYOPT -r`, `GOFLAGS -skip`) in env/inline/env-wrapper
  forms; all are weak modes now. `expect_exit` outside
  -64..255 ran side effects before failing; it is a claim
  error (engine, MCP builtin, schema) before anything runs.
  bazel test summaries are supported (pass + fail must
  account for the stated total). Pinned sound: progress CR
  overwrite earns contains, shell pipeline exit, stdin EOF,
  benign env values, positive selection. Anchors unchanged:
  demo 98, junk 100, templates 91/100/95/91/80/87, raw cap
  49. New `tests/test_loop284_command.py` (86 tests).

- Settle round (loop283): CLI claim-dir history guard parity with
  MCP round 11. The CLI output guard protected only the cwd
  history (or the explicit `--history-file`), so with cwd !=
  claim dir `check sub/claim.json --sarif
  sub/.showproof/history.jsonl` replaced the committed recorded
  verdicts under PASS, and an explicit `--history-file`
  elsewhere left even the cwd history replaceable. Every
  recorded-verdicts file is now protected -- cwd, explicit
  `--history-file`, each claim directory's
  `.showproof/history.jsonl` (verify-dir's claims and included
  suites included) -- against junit/sarif/badge/bundle-receipt
  writers, the `--bundle` directory itself (even before any
  history exists there), and the `$GITHUB_STEP_SUMMARY` append,
  across check/verify-dir/badge/watch/fix, preflighted before
  any check runs and refusing with the fix named; symlinked-
  parent, hardlink, and history-symlink spellings are caught,
  while a symlinked output entry (replaced, never followed),
  outputs beside the history (`.showproof/badge.svg`, bundle
  receipts in `.showproof/`), and the history append itself
  stay allowed. Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop283_settle.py` (9 tests).
- CI round 12 (loop280): pre-commit `args: [--help]` /
  `[--version]` under `always_run: true` exited 0 without
  judging anything — an evidence-only commit hands the hook an
  empty filename list, and help/version answered before the
  tracked claims were discovered, so a FAIL claim passed the
  commit. The framework sets `PRE_COMMIT=1` in the hook
  environment; under it, empty filenames now fall through to
  discovery + validation (help/version are named config errors,
  abbreviations included, both hooks), while a manual run still
  answers help/version. Docs: badge `--check` CI recipe added to
  integrations (repeat generation flags incl. `--label`,
  `--no-history`, untrusted claims need `--no-commands`, age
  judges the SVG date not mtime; README recipe likewise),
  `python-version` quoting (unquoted `3.10` is YAML 3.1), and
  custom `sarif`/`junit` paths outside `bundle-dir` are not in
  the uploaded artifact. Pinned sound: Action gate outputs
  (single + claims-dir weakest), artifact contents, badge
  `--check` exit mapping, summary/JUnit/SARIF masking parity,
  permissions/cache least-privilege. Anchors unchanged: demo
  98, junk 100, templates 91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop280_ci.py` (11 tests).
- MCP round 11 (loop279): RE-ENCODED honesty, CLI-only naming,
  claim-dir history guard. The CLI prints `[RE-ENCODED]` for an
  encode whose file still fails (loop-269), but MCP fix entries
  carried only `ok: true` + `still_failing` and the tool
  description named neither, so a capped letterbox re-encode
  read as repaired; entries now carry the CLI `label`
  (`FIXED`/`RE-ENCODED`/`UNFIXABLE`) on the engine and
  CLI-fallback routes (the fallback also lacked the top-level
  verdict), the description names `still_failing`, the cap legs
  and taste bounds, and `isError` fires on a still-failing entry
  or failed gate even under a contradictory PASS headline.
  `badge --check` is CLI-only and no MCP description claimed it,
  but unknown-tool errors suggested `showproof_compare` for
  `showproof_badge` (likewise watch/verify-dir/doctor);
  CLI-only names now say so, and CLI argument spellings
  (`bundle`, `badge_check`, `history_file`) name the MCP form
  or its absence. Report outputs refused only the cwd history
  file, so `sarif=<claim dir>/.showproof/history.jsonl` replaced
  committed verdicts under PASS when the server cwd differed;
  the claim directory's history is protected preflight too.
  Pinned sound: masking parity (url/screenshot scheme errors,
  task/name labels, env echoes, compare echoes), safe-mode and
  `min_strength` parity across check/fix/lint, arg type
  confusion, batch/cursor/cancellation protocol edges; relay
  auth parity remains loop-256's builtin forgery pins. Anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49. New `tests/test_loop279_mcp.py` (37 tests).
- Docs round 11 (loop278): public surfaces re-audited
  against the product after badge `--check`, fix
  `[RE-ENCODED]`, the video/audio cap legs, lint r9 and the
  masking rounds, verified by running the CLI (15 check
  types, 12 subcommands, 5 MCP tools, 6 templates; examples
  PASS 91/98/94/91, demo 98, exit codes 0/1/2). Lies fixed:
  launch-checklist pre-release line pin, fix-demo captured
  output/README missing the verify-with `claim.fixed.json`
  line, FAQ fix answer missing `[RE-ENCODED]`/
  not-auto-fixable, README masking sentence missing
  adjacent/glued labels; missing loop264/268/271/273
  entries added above. Self-proof bundle known stale
  (receipt 90 vs claim 88, local paths) flagged, not
  regenerated. OWNER 16, version 0.3.0, anchors exact. New
  `tests/test_loop278_docs.py` (7 tests).
- Secrets round 7 (loop274): cross-surface masking parity.
  Adjacent/glued labels leaked on every surface (`api_key ->
  <v>`, `[api_key] <v>`, `"api_key" "<v>"`, label above its
  value, `ENV API_KEY <v>`, filename/path labels
  `password-<v>.txt` / `/token/<v>/x`, camel-glued
  `ApiKey<v>`), as did dotted/slashed/spaced/leet labels
  (`api.key=`, `a p i _ k e y =`, `p@ssw0rd=`, `ap1_key=`),
  encoded labels/separators (`api%5Fkey%3D<v>`,
  `{"api\u005fkey": "<v>"}`), entity-encoded values (only
  the first `&#NN;` masked), quoted JSON and `--api-key <v>`
  on the mask surface, bare repeats on the mask surface, the
  `sk_` respelling, glued/punctuation-split tokens, spaced-dot
  JWTs, dotted SSN/card, lowercase/dashed IBAN and
  `[at] ... dot ...` email; report's scrub gate also never
  loaded the scrubber for leet/encoded/dotted/spaced labels.
  One adjacent-label pass in strength now serves redact,
  mask, extraction and lint/scaffold detection, PII/token
  shapes widened (mirrored in checks' data copy), and the
  example-domain exemption no longer eats a userinfo
  password. Honest prose stays readable (`token count`,
  `secret recipe`, `password-reset.txt`, exact `PWD=`).
  Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop274_secrets.py` (6 tests).
- Web round 11 (loop276): 1xx flood, trailer framing, bad
  redirect authority, safe-mode v6 ranges, header PII masking.
  Forty 103 Early Hints judged the 32nd as final, so
  `expect_status: 103` PASSed a page that never arrived; a
  chunked trailer `Content-Encoding` left the gzip body
  undecoded for `not_contains` while `expect_headers` counted
  the trailer present (trailer `Content-Type`/`Content-Length`
  split the same way) — framing/representation trailer fields
  now fail closed, ordinary trailers stay response headers. A
  redirect to `host:99999` dropped the invalid port and fetched
  the default port's page; the screenshot probe vouched for
  port 80 while Chromium shot its error page and capture
  launched on the bad authority — redirect, probe, capture and
  the direct url check refuse bad/zero-port and
  missing/whitespace hosts before fetching. Safe mode called
  `fec0::/10` site-local, `3fff::/20` documentation and
  ORCHIDv2 `2001:20::/28` public because `ipaddress` does;
  all three are refused like RFC1918. An asserted header,
  `Content-Type` or `Content-Encoding` carrying an email/SSN/
  card wrote it into evidence and failures verbatim while
  `body_excerpt` masked the same shapes; shaped masking now
  covers all three (comparison still uses the real value).
  Duplicate `expect_status` list entries and a float
  screenshot `expect_status` passed runner shapes the claim
  layer rejects. Pinned sound: chunk extensions/uppercase hex,
  identity+gzip either order, gzip CRC corruption, status
  600/099/2000 and HTTP/0.9 failing honestly, 300 asserting as
  itself, exact header whitespace, bidi needle spellings,
  screenshot argv/viewport bounds. Anchors unchanged: demo 98,
  junk 100, templates 91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop276_web.py` (7 tests).
- Fresh-eyes round 9 (loop275): a brand-new agent/user with only
  README + SKILL.md walked install-from-source, all six templates
  (init/doctor `--claim`/lint/explain/check), a filled claim,
  FAIL -> fix -> PASS (code and video), bundle, badge +
  `badge --check`, compare, `log --trend`, `watch
  --min-strength`, MCP tools/list + calls, and safe mode. Five
  stumbles fixed: a passing unittest run FAILed
  `stdout_contains: "OK"` (summary is on stderr) with no hint --
  a needle found in the other stream now names
  `stderr_contains`/`stdout_contains`; `badge --check` on a
  not-yet-generated badge said bare "no such file" and now names
  the generate-first command; `init proof.json`/`claim.txt`
  succeeded silently while `verify-dir` discovery
  (`*claim*.json/yaml/yml`) could never find them -- init notes a
  non-claim-shaped name and verify-dir names the unshaped file /
  the fix; `fix` never said to verify with `claim.fixed.json`, so
  re-checking the original (still FAIL, by design) read as "fix
  did nothing" -- the report now names the re-check; docs name
  the offline `--no-build-isolation` install (build isolation
  downloads setuptools), verify-dir naming, and the fix re-check
  (README + SKILL, byte-identical sync). Anchors unchanged: demo
  98, junk 100, templates 91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop275_fresh.py` (15 tests).
- Settle round 273 (loop273): abbreviation parsing for
  post-loop215 flags. `badge --badge-max-age-seconds` is
  strict-numeric and had no valid value in the
  shortest-unambiguous-abbreviation sweep, so the sweep failed
  on the value, not the abbreviation; the table is fixed and a
  guard now requires every typed/choice flag to carry a valid
  sweep value, so the next such flag fails naming itself.
  Unique prefixes of the new badge/doctor/watch flags parse to
  the right dest end-to-end; ambiguous prefixes exit 2 naming
  every candidate. Anchors unchanged: demo 98, junk 100,
  templates 91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop273_settle.py` (8 tests).
- Fix round 8 (loop269): `[FIXED]` is a verdict, not an encode
  receipt. The r9 cap legs (picture-area, decode-errors,
  structural-change, stream-coverage) and audio taste bounds
  (finale/charge-up spike, flat-topped clipping) survived the
  re-encode -- letterbox 84 -> 84, coverage/corrupt 64 -> 64,
  spike/clipping unchanged -- yet fix printed `[FIXED]` with
  After: FAIL and no guidance. Failing score legs are now
  recorded before/after, cap legs and taste bounds are named
  not auto-fixable with the human redo (crop/re-export,
  re-export from source, animate the subject, re-mix the
  ending; loudness/true-peak level stays auto-fixable), each
  entry records `still_failing` from the checks judging that
  file, and the text report prints `[RE-ENCODED]` unless the
  recheck and strength gate pass. One pass always terminates;
  fixing the fixed claim numbers a new output and fails
  honestly. Anchors unchanged. New
  `tests/test_loop269_fix.py` (9 tests).
- Perf round 11 (loop271): quadratic/blowup hunt in the code
  added since perf r10, output identical. Document markdown
  code-span protection backtracked cubicly on long backtick
  runs and DOCX style-chain resolution re-walked per run;
  archive pattern matching was quadratic on unmatched bracket
  runs and re-matched every member; strength lint r9 glob
  class regexes were quadratic, constant-print judging
  recursed into a crash, and self-printed needle judging
  re-scanned per needle; a huge-digit ANSI code crashed
  int() in command/MCP visible-stream judging; git preflight
  sorted before its visited cap; bundle path redaction
  re-paid scrub/realpath per repeated path; data canon
  re-sorted wide-row schemas per row. All linear/cached now,
  fuzzed against the old semantics where feasible. Anchors
  exact: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49. New `tests/test_loop271_perf.py` (17 tests).
- Claim parsing round 8 (loop270): secret echoes, contradictory
  bounds, archive pattern respellings. The url/screenshot scheme
  errors echoed the URL whole (`ftp://user:SECRET@host/?token=…`
  printed the credential in the error rejecting it) and generated
  check labels masked userinfo but left `?token=…` riding into
  explain output; one masking helper now serves every echo.
  Video `has_audio: false` with `audio_codec` loaded although no
  video can satisfy both; it is a claim error and a schema
  `allOf` conditional. Archive duplicate/contradictory patterns
  were judged by raw spelling, so `contains: ["a.txt"]` with
  `not_contains: ["./a.txt"]` / `["A.txt"]` / `["*.txt"]` and
  respelled duplicates loaded as claims no archive can pass;
  judging now shares the runner's member-name normalization and
  case/lookalike folding (schema description notes the
  runtime-enforced rule). Schema/docs now also note integer
  fields reject the `100.0` float spelling JSON Schema admits.
  Pinned sound: duplicate keys in every spelling, deep/cyclic
  nesting, unicode field names, per-field type confusion across
  all 15 types, include cycle/diamond respellings. Anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49. New `tests/test_loop270_claimparse.py` (57 tests).
- History/compare/badge round 9 (loop265): badge visual
  forgery, append lock hang, reader FIFO swap, trend/compare
  parity. `badge --check` parsing checked the title, aria-label,
  visible text and that a rect carried the verdict colour, but
  not the rendering: a `style` fill overriding green to red,
  opacity/display/transform hiding the text, a white cover rect,
  an opaque-black gradient, a cropped viewBox, `font-size="0"`,
  a zero-height verdict rect, white-on-green text and
  leading-zero counts all audited as the PASS the title claimed;
  the SVG structure (elements, attributes, geometry) must now be
  exactly the shape `render_badge` emits (formatting whitespace,
  XML declarations and character references still parse), so a
  hand-edited badge exits 2 before any check runs. History
  append took an unbounded flock -- a daemon a claim command
  spawned holding the lock parked the whole run -- and a lock
  refusal proceeded unlocked toward a forked chain; the wait is
  bounded (5s) and a timeout/refusal skips the record with a
  warning, the chain tail is read from the locked fd instead of
  by path, and file identity is re-judged at write time.
  Compare/history/chain readers opened by path after an isfile
  check, so a FIFO swapped in between parked them; they open
  non-blocking and judge the descriptor. Trend normalised
  respelled verdict/status words and ignored a present
  `receipt_version` compare already refuses -- both inconsistent
  now, as is an unknown/missing check status in compare
  (`claim_hash` stays opaque identity; missing still refuses).
  Log/trend counts recompute from the check list like the
  verdict (a forged entry read "FAIL 2/2"), trend JSON/text name
  a missing/unparseable recent `checked_at`
  (`timestamps_missing`; file order still orders the diff), and
  a chain key with non-UTF-8 bytes no longer crashes
  seal/verify/compare with a codec traceback. Pinned sound:
  badge symlink/mid-run byte-identical restore, date-only skew,
  verdict-shaped labels, tail truncation as a shorter chain with
  a different head vs front-truncation/reorder/replay breaking,
  sig stripping under a key, compare version/stamp spellings,
  log masking parity. Anchors unchanged: demo 98, junk 100,
  templates 91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop265_history.py` (30 tests).
- Verify-dir/watch round 8 (loop266): claim rename churn,
  schema-name hiding, watch git-rule files. A later claim's
  command renaming an already-verified claim mid-run drew both
  "appeared and was not verified" and "deleted" errors, exited
  2, sank the aggregate to 0 and counted 3 claims for a
  2-claim directory though the verified spec stood exactly as
  judged; renames are paired by identity/spec bytes now
  (verified + unchanged is a note, renamed before its turn
  errors once and is not counted under the new name,
  rename-plus-edit still errors). A real claim renamed
  `prod-claim.schema.json` was silently excluded by the schema
  name shape beside a PASS aggregate; a schema-shaped file
  whose content is a claim (task + checks/include) is named
  in a stderr note, a genuine schema stays silent. Watch did
  not poll the files that decide git clean (`.git/config`,
  `info/exclude`, `info/attributes`, root
  `.gitignore`/`.gitattributes`), so an in-place edit to the
  rules left a clean PASS on screen; they are watched now
  (common-dir info rules for linked worktrees too). Pinned
  sound: case/hidden/lookalike discovery, nested claims
  ignored, broken+FAIL+gate precedence (exit 2, aggregate 0,
  every emitter), secret-shaped claim name/task masking,
  claim-shaped directory/FIFO/socket, symlinked claims dir,
  watch A-B-A revert during a run, debounce
  change-then-revert, `--jobs` ordering. Anchors unchanged:
  demo 98, junk 100, templates 91/100/95/91/80/87, raw cap 49.
  New `tests/test_loop266_verifydir.py`.
- Settle round 268 (loop268): launch-checklist pin refresh
  and `badge --check` consistency audit. The badge feature's
  README edit shifted the pre-release FAQ block and broke the
  checklist line pin, which was refreshed (OWNER stays 16
  occurrences / 14 lines / 5 shipped files). The audit across
  README, FAQ, SKILL, `badge --help` and generated completions
  fixed real gaps: docs/completions.md's conflict list omitted
  `badge --check` against `-o`/`--bundle`/`--exit-zero`, and
  the FAQ omitted the cannot-combine rule and malformed-badge
  exit 2. Counts exact: 15 check types, 12 subcommands, 5 MCP
  tools, 6 templates; anchors exact. New
  `tests/test_loop268_settle.py` (4 tests).
- Packaging round 11 (loop264): static audit (no build; the
  downloaded-setuptools execution-risk block still bars a real
  wheel/sdist build). Nested worker-scratch/cache directories
  rode the recursive-include patterns into the predicted sdist
  -- `global-exclude` without a slash matches basenames only,
  so `tests/tmp-*/`, `docs/.tmp*/` and nested `__pycache__/`
  shipped while the root `tmp-*/` dirs hid the class; per-depth
  guards added. A committed example `badge.svg` was silently
  unshipped and now ships (generated `.showproof/badge.svg`
  stays excluded). Predicted sdist ~427 files, wheel 31 files
  plus dist-info, no leaks; OWNER 16, version 0.3.0. New
  `tests/test_loop264_packaging.py` (7 tests).
- Image round 9 (loop261): pixel-aspect lies, container
  structure lies, diff publish atomicity. Identical pixels
  with non-square pixel aspect (PNG pHYs, JFIF density, GIF
  aspect, TIFF resolution, BMP ppm, AVIF pasp) diffed mean 0
  / identical and PASSed diff and screenshot baseline though
  honouring viewers display one side stretched; display
  aspect now differs like colour profile (isotropic DPI keeps
  identity, SAR recorded in image evidence). APNG acTL
  understating the fcTL count, acTL after IDAT, and gapped
  sequence numbers earned content from frames viewers never
  play; WebP VP8X animation/ICC/EXIF/XMP/alpha flags
  disagreeing with their chunks (libwebp rejects/ignores
  them) and ANMF rects escaping the canvas PASSed; a PNG
  IDAT zlib stream ending early (partial rows, ffmpeg exit
  0), split IDATs, and missing PNG IEND / JPEG EOI / GIF
  trailer PASSed. All now FAIL image/diff/baseline via one
  structure gate (acTL overstatement keeps the loop-225
  pass: every fcTL frame plays). The bundle diff image was
  written in place through a planted symlink onto its target
  and the baseline diff sha was re-read from the predictable
  path; diff publish is now atomic (unique sibling + replace,
  like evidence copies and screenshot capture), the sha comes
  from the bytes written, and the diff image's identity is
  re-verified like the baseline diff's. Pinned sound:
  isotropic DPI identity, valid APNG default exclusion,
  alpha 8 blank / 48 content, metadata secrets absent from
  evidence, blank-vs-blank, single-pixel change. Anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49. New `tests/test_loop261_image.py` (20 tests).
- Video round 9 (loop257): letterbox/pillarbox gaming (a 16:9
  picture in a 720x1280 canvas, pillarbox strip, centred small
  picture, and white-bar letterbox scored 93-100 post-ready as
  vertical), mid-stream corruption hidden by error concealment
  (92 post-ready, video check passed), fake motion over one
  still (flashing 60px box 100, noise patch 93, brightness
  flicker manufacturing scene cuts 95), and picture head/tail
  absence inside the old coverage slack (0.9s black head 93,
  2s black tail 91). New zero-weight cap legs measured on the
  existing arc decode: `picture-area` (active <40% or uniform
  bars >50% caps; square-in-vertical warns), `decode-errors`
  (>=10 decoder errors caps; video check fails on sampled
  extracts), `structural-change` (edge structure barely
  changing caps, strobe cut rate included). Picture coverage
  slack tightened to max(0.75s, 3%) in score and video check
  (audio keeps max(1s, 10%)). ASS caption lies past loop-217
  earn no credit: tiny font/scale, `\clip` sliver, `\iclip`
  everything, margins off the play area, fade-in longer than
  the cue, opaque-box text the colour of its box; SRT entity
  text no longer counts as letters. Codec profile/level/tag
  now recorded in video/score evidence. External-engine cap
  parity for the new legs and stream-coverage. Anchors
  unchanged: junk-01 score 100, junk-30 score 94, clean 100.
  New `tests/test_loop257_video.py` (12 tests).
- Strength/lint round 9 (loop262): adversarial gaming hunt.
  Exclusion filters deduct however spelled (pytest
  `-m 'not ...'`, addopts overrides and `PYTEST_ADDOPTS` in
  env/inline assignments, `--grep-invert`/`--invert`,
  `--exclude-group`, rspec `--tag ~x`, dotnet `--filter !~`,
  mvn `-Dtest=!X`, go `-skip`); constant-derived inline
  prints (`print('needle'[::-1][::-1])`, join/format of
  literals, base64-decode of a literal, awk/sed printing
  the needle) earn nothing; a url check on a non-http(s)
  scheme or a reserved example domain (example.com/org/net,
  `*.example`) earns boilerplate credit and a screenshot of
  one caps visual quality; stock/short needles no longer
  unlock the size-only cap; the same needle respelled in
  case/edge punctuation is the same needle; an image +
  screenshot of one file is one visual group, not
  corroboration; a video platform-spec stack without
  `not_static` caps specificity at 9; loose audio bounds
  cap at 1.5 points in aggregate; a diff
  `min_changed_fraction` under 5% earns the loose visual
  tier; stock css/ts entrypoint members count a quarter.
  The upgraded all-15 gaming composite drops 100 -> 97
  with 11 named weaknesses; the weakest-by-construction
  all-15 claim scores 90 with 20 named warnings. Anchors
  unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49, examples 91/98/94/91.
  New `tests/test_loop262_lint.py` (44 tests).
- Bundle/report round 8 (loop260): respelled path leaks,
  markdown active evidence, forged evidence maps and strength
  overrides. Angle-bracketed paths, Windows/prefixed escaping
  relatives, forward-slash UNC, lookalike/escaped/percent
  separators and short-flag-glued paths rode verbatim into
  receipts, and a trailing-slash directory degraded to its
  private basename instead of the directory placeholder.
  `receipt.md` linked active-content evidence (html/js/xml)
  navigably where the HTML bundle downloads it; it is now
  named, not linked. A forged `evidence_map` value (absolute,
  escaping, URL, protocol-relative) rode into markdown hrefs
  and `--json`; only bundle-relative references link now. A
  forged `_proof_strength` override (999/inf/nan or grade/weak
  contradicting the score) rendered "999/100 (strong)" and
  passed the gate; only a self-consistent aggregate is
  honoured. Bundle-relative symlink evidence at its own
  destination was unlinked before copying, destroying it.
  Compare gated a respelled status/verdict ("PASS", " pass ")
  as a clean PASS; it is inconsistent now, like every emitter's
  exact reading. Pinned sound: HTML/markdown injection, SVG
  download/embed, concurrent bundle trio, receipt_version and
  timestamp forgery shapes, secret/PII parity across surfaces.
  New `tests/test_loop260_bundle.py`.
- Git round 10 (loop255): FIFO git-dir files, uncommitted
  attribute rules, embedded repos. A FIFO `packed-refs`
  blocked git's HEAD lookup to the 60s timeout and then
  blocked the borrowed-state scan forever — the check never
  returned; the same shape in `config`/`HEAD`/`index`/a loose
  ref/`info/attributes`/`info/exclude`/the `.git` file/root
  `.gitignore`, or inside a submodule, had no fail-fast
  (alternates was the only file with one). A filesystem
  preflight now names it (`git_dir_unreadable`, per-submodule
  `submodule_git_dir_unreadable`) and fails before any git
  command can block, and the packed-refs scan itself reads
  regular files only. Uncommitted `.git/info/attributes`
  rules were invisible in the receipt yet decide clean: a
  `text` rule there plus a CRLF worktree plus an index stat
  reset (`update-index --cacheinfo`) read clean over
  byte-different work (prior rounds only probed the
  stale-stat shape, which reads dirty); named as
  `info_attributes` / `submodule_info_attributes`, never
  counted dirty. An untracked embedded repo collapsed to one
  `?? dir/` entry with nothing saying it was a repo; named
  in `embedded_repos` / `ignored_embedded_repos`, the
  deliberate count-once limit unchanged. Pinned sound:
  sparse/split index, case-only renames, typechange/chmod,
  stash-vs-contains, detached/unborn, ambient `GIT_*` scrub,
  PII in branch/subject masked in the receipt, sha256 repos,
  `core.alternateRefsCommand` never executes, intent-to-add,
  empty/ignored directories. New `tests/test_loop255_git.py`.
- Command round 10 (loop256): relay forgery/flood, invisible
  output, secret separators, needle judging cost, gotestsum.
  The command could reopen the supervisor's relay pipe through
  `/proc/<supervisor>/fd` and forge `{"exit": 0}` for a PASS
  while it kept running, or flood the pipe newline-free and
  park the verifier past its timeout with an unbounded buffer;
  relay lines now carry a spec-pipe auth token, the anchor is
  non-dumpable, and relay reads/buffers are bounded (MCP
  builtin supervisor likewise). A needle inside an OSC title,
  hyperlink target, DCS/APC payload, or under SGR conceal
  earned `stdout_contains`, and a summary there credited
  tests; positive search and summary parsing now judge the
  visible stream (forbidden search still catches invisible
  spellings, palette colour `38;5;8` is not conceal). An env
  secret echoed split by a non-ASCII separator or invalid-UTF-8
  replacement characters stayed reconstructable in evidence;
  the known-secret fold drops punctuation/symbol separators.
  Needle judging rebuilt the normalized haystack per needle
  (~53s for 20 forbidden needles over 2MB non-ASCII output);
  one cache per stream now. gotestsum's `DONE` summary is
  supported (build errors count as failures). Pinned sound:
  exit wraparound, shell 127 expected, SIGABRT `-6`, stdin
  EOF, huge argv, xctest unaccountable. Anchors unchanged:
  demo 98, junk 100, templates 91/100/95/91/80/87, raw cap 49.
  New `tests/test_loop256_command.py` (44 tests).
- Archive round 7 (loop254): pattern-spelling gates, root-entry
  cap, scaffold nested secret parity, zip64 disk/trailing
  values, unknown pax hdrcharset, labelled filename masking, and
  generic-entrypoint lint. Forbidden patterns spelled
  `./*.env`, `a//*.env`, `*.env/.`, with a variation selector,
  or with a trailing space/dot named no member and PASSed;
  patterns now normalize like member names (contains too).
  100k bare `./` root entries bypassed the member cap in zip,
  tar, and nested archives; they count toward it. Scaffold
  secret detection read only the top-level listing, so a nested
  `credentials.txt` / `api_key=<value>` / `sk-` member
  scaffolded a clean PASS, keystore/id_ecdsa shapes had no gate
  pattern at all, a label glued onto its value
  (`api_key<value>.txt`) was pinned verbatim into the claim,
  and the scaffolded `max_total_bytes` ignored nested verified
  bytes so a nested package failed its own claim on the budget
  (`nested_total_bytes` is now recorded and counted). The
  central zip64 disk value is 4 bytes: a legitimate disk-0
  sentinel false-failed as "disk None" while trailing
  offset/disk lies and a lone lying size PASSed; every zip64
  value present is now judged. An unknown pax `hdrcharset`
  decoded member names differently in extractors honouring the
  named charset than in tarfile; it FAILs (duplicate keys stay
  last-wins, as GNU tar agrees). Labelled filename values
  (`api_key-<value>.txt`, glued spellings) sat unmasked in
  evidence; they mask like `label=value`. Stock entrypoint
  names scored full strength credit from any subdirectory
  (`a/setup.py`, `b/package.json`), fullwidth, or as a
  character-class glob; they are generic anywhere (app.py/app.js
  stay root-only for the scaffold's own pin). Pinned sound:
  traversal spellings, duplicate twins, links, descriptor lies,
  comment scope (judges nothing, leaks nothing), nested byte
  bound. Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop254_archive.py` (12 tests).
- Audio round 9 (loop244): outro disguises and decoy peaks.
  A finale behind a -34..-30 dB (or body-level) audible outro
  measured end_spike -5.9..0.0 and PASSed (loop-149's leg
  needed outro seconds at/below -35 dB); a relative leg now
  judges a second-half window >=6 dB over the first half's
  baseline when every later audible second is >=10 dB below
  it (+19.1 now). A charge-up swell followed by a -50..-28 dB
  outro read tail slope -7.9..-3.1 and PASSed; a continuous
  4-second rise ending in a >=10 dB-quieter outro is now
  judged by its own fit (+8.5). All 65 junks keep exact
  spike/slope values. A brief decoy peak hid a flat-topped
  body from `max_clipped_ratio` (square/clipped sine at
  -12 dB plus a 50ms -0.9 dB click read 0.001, PASSed 0.01;
  volumedetect prints no histogram buckets below the peak
  bucket): per-0.25s-block pinned-at-peak excess now reads
  0.67/0.48, pure sine 0 (`block_flat_excess_ratio`). DC in
  one channel beside a quiet audible tone in another
  false-failed `not_silent` as DC-only; dominance is now the
  least-dominated loud channel (`dc_dominance_min`, mirrored
  in video-score), Vorbis/AAC pure DC still fails. Extension
  lies now cover `.sd2/.vox/.paf/.pvf/.xi/.sds/.ircam/.nist/
  .sph/.wve/.dvf/.msv/.sln/.ulaw/.alaw/.g722/.awb/.rm/.m2a`
  and video containers `.ts/.mts/.m2ts/.vob/.flv/.wmv/.asf/
  .mpg/.mpeg/.ogv/.f4v/.3gpp/.m4s`. Pinned sound: mono AAC
  DC is a genuine 47 Hz hum, Opus DC a priming click,
  truncated MP3/FLAC fail, tick/click flooding counts,
  -30 dB-peak 2ms clicks and a -46 dB bed read as silence
  windows (pair bounds), antiphase LUFS equals dual-mono,
  25 Hz LUFS padding fails while 30 Hz bass passes. Anchors
  unchanged: demo 98, junk 100, templates 91/100/95/91/80/87,
  raw cap 49, junk-01 score 100, junk-30 score 94. New
  `tests/test_loop244_audio.py` (11 tests).
- Document round 10 (loop251): display transforms, markdown
  entities, page-count lies, and stale formula caches. DOCX
  `w:caps`/`w:smallCaps` runs (direct, character/paragraph
  style, docDefaults) and DrawingML `cap="all"`/`"small"`
  shape/chart text extracted the stored lowercase spelling, so
  the displayed uppercase word escaped `not_contains` and the
  unseen lowercase earned `contains`; they now extract as
  displayed. Markdown character references outside code were
  undecoded (`&#83;ECRET` renders SECRET but PASSed
  `not_contains`); prose/raw-HTML references decode after the
  hidden-HTML strip, code spans/fences and `.txt` stay literal.
  DOCX `Pages` metadata was trusted to 1,000,000 (a one-line
  DOCX declaring 999999 proved `min_pages=500000`); counts
  beyond a generous plausibility bound from the package's
  text/paragraphs/breaks/drawings are unknown. An XLSX
  `fullCalcOnLoad` workbook with visible formula cells is
  refused by name — the reader recomputes on open, so cached
  values are not the displayed text (flag alone harmless).
  Pinned sound: revisions, comments/alt/metadata/glossary/
  embeds, hyperlink display/tooltip/target, veryHidden sheets,
  PDF annotations/layers/outline/scanned honesty, zip-bomb and
  duplicate-part refusals, unsupported PPTX/ODT/HTML, BOM
  encodings, excerpt masking and needle bidi/invisible parity.
  Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop251_document.py` (12 tests).
- CI round 11 (loop247): the composite action now scans
  `bundle-dir` for symbolic links / non-regular files before
  and after verification while uploading, failing closed as
  exit 2 -- upload-artifact follows links, so a committed
  `showproof-evidence/link -> ../../.git/config` would have
  published the checkout token as evidence, `no-commands`
  or not (the root/`.git`/escape refusals only judged the
  bundle path itself). U+2028/U+2029 in claim-derived text
  are neutralised in the GitHub summary, terminal log and
  JUnit (renderers break the line there, forging headings/
  table rows under the real verdict; a verify-dir aggregate
  task built from filenames could carry one), SARIF
  message/checkName/task text no longer carries C0/C1/ESC
  controls into the code-scanning pane, and
  `_sarif_uri`/`_url_path`/`_safe_dest_name` no longer crash
  on lone-surrogate (invalid-UTF-8) evidence names. Pinned
  sound: input-injection shapes as filenames, min-strength
  `075`/`0` gate outputs, `no-commands` spelling strictness,
  safe-mode loopback block, JUnit/SARIF structural validity,
  pre-commit dash/newline/unicode filenames, verify-dir
  exit mapping, permissions/cache least-privilege,
  `doctor --claim` recipe. Anchors unchanged: demo 98,
  junk 100, templates 91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop247_ci.py` (22 tests).
- Data round 10 (distinct/schema/blank-line drift): scaffold
  distinct-row counting folded case/zeros/nulls but not
  lookalikes -- one record copied with a Cyrillic homoglyph, a
  variation selector, a braille blank, fullwidth/Arabic-Indic
  digits, an ANSI split, or its date respelled basic/week/
  ordinal or as a midnight datetime in another offset counted
  as many distinct rows on a gutted dataset. Canonical form
  now folds NFKC + confusables + default-ignorables and
  normalizes date/instant spellings (aware to UTC). The
  recount also pins the scaffolded schema by digest (ordered
  CSV columns, JSON/JSONL column set): adding a junk column or
  reordering a short CSV header passed every scaffolded check
  before. Its blank-line rule matches the parser again
  (invisible-only JSONL blanks crashed the recount, so the
  scaffolded claim failed its own artifact; zero-width CSV
  blanks inflated its count), and a 60k-column header no
  longer pays seconds masking names an actual-columns list
  cannot print. A token glued to a letter prefix
  (`xxxxghp_...`) also leaked its first 20 chars into a
  truncated cell excerpt: distinctive token prefixes no
  longer require a word boundary in any masking copy (sk-
  keeps its, so "task-force" stays prose).
  `test_loop250_data` 13 tests; anchors exact.

- Bundle round 7 (loop223): assignment/colon-glued local paths
  (`path=/home/alice/secret/x.txt`, `PATH=/usr/bin:/home/alice/bin`,
  `--out=~/secret/x`, `p=../sibling/x.txt`, a Windows path after
  `=`) rode verbatim into every bundle file — the embedded-path
  lookbehind excludes `=`/`:` to protect URLs and fractions, so
  the most realistic command/env-output leak shape was the one
  that survived; they now redact (two letter-led segments
  required, so `ratio=/1/2` and plain URLs stay intact). Bare
  string and list-of-string evidence that was missing showed a
  PASS card with no evidence and an empty `evidence_missing`
  (only dict-shaped evidence was judged); path-like bare strings
  are now flagged like dict paths, prose evidence is not. A
  bundle copy hardlinked to a name outside the bundle (a
  pre-planted identical copy, or in-bundle evidence hardlinked
  out) let that outside name rewrite the bundle's evidence after
  the receipt hashed it; such copies are snapshotted (temp +
  replace breaks the link, bytes unchanged). A bundle-relative
  evidence reference (`evidence/shot.png`, as a restored receipt
  records it) was flagged missing and left unlinked though the
  copy sat in the bundle; it now relinks. Concurrent
  `write_bundle` calls on one directory could interleave the
  receipt trio (one run's PASS `index.html` beside the other's
  `receipt.json`); an flock on the bundle directory serialises
  writers. Many distinct evidence files were quadratic (per-card
  known-map rebuild; every copied source substring-searched in
  every receipt string) and now use shared maps/token lookup.
  Anchors unchanged: demo 98, junk 100, templates
  91/100/95/91/80/87, raw cap 49. New
  `tests/test_loop223_bundle.py`.
- Audio round 8 (loop203): video-score judged energy, not
  audibility — a 19kHz tone, a 5Hz tone and pure DC each
  scored 90 post-ready; analyze now runs the audio check's
  audible-band branch, inaudible audio fails the speech/
  loudness/end-tail legs and caps at 64, and quiet audible
  content padded to target LUFS by ultrasonic energy (audible
  mean -38 dB, LUFS -14.6) fails `min_lufs` in the audio
  check and downgrades the score loudness leg. DC encoded as
  AAC passed `not_silent` (priming step + ringing); a
  sustained-AC branch (highpass, trim both edges: pure DC
  -79 dB vs DC+quiet tone -37 dB) with DC dominance now
  judges it silent in both legs. True-peak oversampling no
  longer caps at 768kHz (1x at a 768kHz source let +0.83 dBTP
  pass a 0 bound) and video-score oversamples hi-res tracks
  too. Extension lies now cover `.aifc/.mp1/.mpa/.3ga/.m4p/
  .tta/.dsf/.mpc/.tak/.shn/.oma/.mlp/.thd/.dtshd/.ec3/.rf64`
  and video containers (WAV named `.mp4/.mov/.mkv/.avi`), and
  playlist/MIDI/lyrics names (`.m3u/.cue/.mid/.lrc`) always
  fail as not audio data. Dual mono is visible in the receipt
  (`channel_difference_peak_db`), the taste motion arc streams
  instead of capturing the whole raw decode, and taste windows
  are `array('d')` capped at 10h (bounds fail unmeasurable
  past it instead of OOM). New `tests/test_loop203_audio.py`.
- MCP round 9 (loop210): frame numbers now parse strictly like
  claim JSON — an inline claim could PASS `equals: 1e-999`
  (read as 0.0) or an imprecise `equals` rounded to the file
  value, both rejected in a claim file, and
  `min_strength: 75.000000000000001` silently became the weaker
  gate 75. Duplicate-key error echoes are bounded and path
  arguments over 4096 characters are refused up front (a 200KB
  duplicate key or `claim_path` produced a 200KB error frame);
  a sarif/junit/outdir component over 255 bytes is refused
  before any check runs instead of failing in the writer after
  command side effects. Lone-surrogate ids are Invalid Request
  and frame output replaces lone surrogates (strict parsers
  reject the whole frame otherwise); cancelling an id shared
  by two in-flight calls suppresses both responses, not just
  the first finisher. A bare-list inline claim gets wrap
  guidance, and the check/fix/lint/explain descriptions name
  every argument they accept (fix also states it appends no
  history). New `tests/test_loop210_mcp.py`.
- Command round 8 (loop201): duplicate test-summary categories
  no longer resolve to whichever line the parser kept — pytest
  `1 deselected, 999 deselected` credited 1 skipped, jest
  `5 total, 999 total` and an unknown `999 banana` category
  credited a clean summary, and playwright/mocha/bun took the
  closest/last duplicate (`0 skipped` hiding 999, `999 passing`
  inflating 5). Repeated or unknown categories are now
  not-a-summary (bounds FAIL rather than guess), and jest/vitest
  category lists are validated whole. Fourteen accountable
  runner summaries that previously FAILed bounds on real suites
  now parse, each anchored and totals-accounted: `go test -v`
  (RUN/result pairs summed across packages; plain count-free
  `go test` stays unsupported), gtest (DISABLED counts as
  skipped), catch2, doctest, cucumber/behat scenarios, busted,
  testng, jasmine, robot framework, meson, autotools, ginkgo
  (focused-away specs count as skipped), twisted trial, and
  pest (previously credited under the jest name). ctest,
  gradle, ava, and xctest stay unsupported: their skipped
  counts cannot be accounted honestly. A gtest flood of ran
  lines was quadratic; the scan is bounded at the next ran
  line now. New `tests/test_loop201_command.py`.
- History/compare/badge round 7 (loop204): stripping metadata no
  longer evades the regression gates. A new receipt/history entry
  whose proof strength vanished while the old one recorded it
  (deleting `proof_strength` and `strength_gate` hid both a
  strength drop and a lowered/removed gate) now refuses
  `--fail-on-regression` as untrustworthy (exit 2; MCP compare
  `ok=false`), and a strength recorded only inside
  `strength_gate` counts toward the delta. Compare also refuses
  a future-stamped new receipt and a missing/unparseable
  `checked_at` on either side (stripping one stamp evaded the
  swapped-arguments refusal). Plain compare/trend stay reports
  and name the problem (`strength_missing`, `new_in_future`,
  `timestamps_missing` in JSON).
- Docs round 8 (loop205): truth sweep after fresh-eyes round 6,
  feature round 8 (`watch --min-strength`), and claimparse round
  6. The README before/after receipt named a bare
  `python3 -m pytest -q` command (that claim scores 35/100, not
  the printed 59) and showed the pre-fresh-eyes bare exit code;
  it now matches the claim printed below it (59/100) and quotes
  the failing command's last stderr line. `log --trend` was still
  called a "score trend"/"score sparkline" in README, FAQ, and
  CLI help after the label became checks-passed % (the `%` in
  help text needs `%%` or argparse crashes rendering it). The
  gate-lowered/removed `--fail-on-regression` case was missing
  from the README command list, FAQ log paragraph, integrations
  regression recipes, and `log`/`compare` help (compare help also
  omitted the unknown-`receipt_version` exit-2 case); `watch
  --min-strength --help` claimed FAIL exits 1, which watch never
  does. FAQ said every run appends history (lint/explain/compare/
  MCP append nothing); CONTRIBUTING's test command spelled bare
  `python`, failing copy-paste on python3-only boxes; the skill's
  exit-code line now names the watch exception; claim-format
  names archive patterns and `env` names in the control-character
  rule and the symlink-loop error; the self-proof README now
  flags its own stale bundle (receipt 90 vs claim 88, local
  paths) instead of presenting it as current — regeneration
  still pending a quiesced tree. Counts hold (15 check types, 6
  templates, 5 MCP tools, 12 subcommands, gate on
  check/verify-dir/lint/fix/badge/watch), anchors hold (demo 98,
  junk-01 100, templates 91/100/95/91/80/87 filled / 49 raw),
  16 OWNER placeholders untouched. New
  `tests/test_loop205_docs.py`.
- Claimparse round 6 (loop196): C1 controls (U+009B/U+009D are
  CSI/OSC terminal escapes) and invisible format characters
  (zero-width space, word joiner, soft hyphen, tag characters,
  …) no longer pass in claim metadata, check names, include
  entries, archive patterns, or env names — loader, MCP
  fallback, `init --task`/scaffold, and schema patterns agree;
  ZWNJ/ZWJ stay legal. Claim-error echoes are bounded
  everywhere (a 200k-char timeout/sha256/needle/header name
  echoed whole into CI logs; an inline int past Python's digit
  limit crashed validation with a bare `ValueError`).
  Contradictory dimension/page bounds (`min_width` >
  `max_width`, exact `width` outside its min/max, `pages`
  outside its window, `frame_at` past `max_duration`) are claim
  errors like every other min/max pair. Misplaced fields are
  named as such (check field at top level, `include` inside a
  check), a symlink loop says "symlink loop" not "dangling",
  YAML anchors/tags on flow collections name the construct,
  and the schema `aspect_ratio` pattern rejects zero
  components. `claim_hash` int/float spelling stays distinct
  (exact identity; documented). New
  `tests/test_loop196_claimparse.py`.
- Docs round 7 (loop200): truth sweep after compare, badge/fix
  `--min-strength`, `receipt_version`, `claim_hash`
  canonicalisation, Action strength outputs, archive `contains`
  scope, caption coverage, and the audio ancillary cap. The
  examples index claimed `showproof lint` was clean on the
  composed claim and shared suite — both warn (data `min_rows`
  under 10); only the video claim is lint-clean. The loop155
  Added entry named only check/verify-dir/lint (and MCP
  check/lint) for `--min-strength`, and the loop166 compare
  entry omitted the gate-lowered exit-1 case, the unknown
  `receipt_version` exit-2 case, and MCP plain `ok`/`isError`
  mirroring the gate; README/FAQ compare paragraphs and the
  skill now name them too, claim-format documents the
  `claim_hash` canonicalisation (path spelling, includes/source
  bookkeeping, internal keys, and the operator freshness ceiling
  excluded), and SPEC.md carries the counts (15 types, 12
  subcommands, 6 templates, 5 MCP tools, the min-strength set).
  Verified mechanically: every flag/subcommand named exists,
  claim-format tables == schema fields, json/yaml fences parse
  and claim fences validate, anchors hold (demo 98, junk-01 100,
  templates 91/100/95/91/80/87 filled / 49 raw, examples
  91/98/94/91), quickstart + examples run verbatim in scratch,
  links resolve, 16 OWNER placeholders untouched. Known flagged,
  not regenerated here: the self-proof receipt is stale
  (strength 90 vs claim 88, local paths inside). New
  `tests/test_loop200_docs.py`.
- Fresh-eyes round 6 (loop197): the "agent did work, prove it"
  journey (code/web/video/data) as a newcomer copies it from
  README/SKILL. SKILL's code example alone spelled `python -m
  pytest`; the 127 FAIL now names the missing token and that
  command checks run in a fresh shell (venv activation does not
  carry), and SKILL spells `python3`. A failing command quotes
  its last output line (secret-scrubbed, bounded) instead of a
  bare exit code with the cause only in the bundle. Url/screenshot
  network failures name the fix instead of raw urllib
  (`connection refused — start the server first...`), a missing
  screenshot says how to make one, and capture tails drop
  Chromium dbus/component ERROR noise. A bare check saved as the
  whole claim names the `checks: [...]` wrap (CLI + MCP builtin).
  `compare` refuses a claim file diffed as a receipt instead of
  reporting nonsense REMOVED/ADDED at exit 0. `log --trend`
  labels per-run percentages "checks passed %", not "scores"
  (proof strength is the other 0-100). README badge line mentions
  `--min-strength`. Anchors unchanged: demo 98, junk 100,
  templates 91/100/95/91/80/87, raw cap 49.
- Text/json/diff round 6 (loop199): a bidi override splitting
  a forbidden needle in logical order (`"SE\u202eCRET"`,
  displays SETERC) PASSed `not_contains` in text/file (in
  memory and streaming) and the MCP builtin — only the
  parsed-data gate searched both displayed and logical order;
  now every forbidden search does. The MCP builtin also
  PASSed spellings the engine already FAILed: soft hyphen at
  a line break, U+2010/U+2011 hyphens, dehyphenation variants
  (compound at its own hyphen, blank-line break, NBSP/VT
  indent, unicode-hyphen break, streaming tail included), and
  a lone-surrogate JSON string. Runner defenses: diff string
  bounds crashed and a NaN max paired with a positive min was
  silently ignored, `same_dimensions: "false"` asserted
  nothing, text `min_length: "5"` crashed (`-1`/`1.5`/`true`
  asserted ~nothing, `regex: 123` coerced, `regex: ""`
  dropped), json `key: 123` addressed `"123"` and
  `exists: "false"` PASSed a present key. New
  `tests/test_loop199_textjson.py`.
- Packaging round 8 (loop195): `SPEC.md` ships in the sdist
  but had gone stale — 14 check types (archive missing), no
  `compare` in the CLI list, four MCP tools
  (`showproof_compare` missing); now 15 types / compare /
  five tools, pinned against the code. Wheel (37 files,
  compare.py included) and sdist (371 files) probed with
  planted leak files — no probe, research, junks, history
  or secret shipped; a MANIFEST extension-drift guard now
  fails if a new file type under a shipped root would
  silently stay out of the sdist. New
  `tests/test_loop195_packaging.py`.
- Doctor round 6 (loop194): the ffmpeg row's fix limits now
  cover the whole fix encoder matrix, not just libx264/aac/ass
  — audio-only repairs name libopus/libvorbis (.ogg/.opus) and
  flac (.flac), and an .mp3 repair relies on ffmpeg's default
  mp3 encoder (libmp3lame, or libshine), so a build without
  those external-lib encoders no longer reads ready and then
  dies on `Unknown encoder` at the first such fix (native
  opus/vorbis encoders do not satisfy the explicit lib names).
  With fix limits (or unverified fix encoders) as the only
  degradation, the summary no longer says an unqualified "All
  tools ready." — it says ready for checks, with the limits
  named above. Row stays ok and `--strict` semantics are
  unchanged: checks work, only the named repairs fail.
- CI round 8 (loop193): the composite action now exposes
  `strength` / `strength-gate` outputs (weakest claim for
  `claims-dir`), read back strictly from the verdict receipt
  on verdict runs only — exit 2, setup failure, no gate, and
  a missing/stale/tampered/mismatched receipt leave them
  empty (unknown, never 0 or PASS), and the verdict still
  comes from the exit code, never the receipt. The lint
  pre-commit hook is `require_serial` like the check hook, so
  parallel filename batches cannot interleave `--json`
  documents. The release workflow asserts the tag against
  `.claude-plugin/plugin.json` too (not in the wheel, so no
  other release check could see it drift). CI's action job
  asserts the new outputs and exercises `compare
  --fail-on-regression` plus badge/fix `--min-strength`
  against its own bundles; weekly grouped dependabot updates
  cover the tag-pinned GitHub Actions.
- Video round 7 (loop191): caption timing gaming closed —
  soft-subtitle coverage unioned cue spans wherever they sat,
  so captions covering only the silent half measured 100% of
  speech captioned, and density credited every char in the
  file (full-span "hi" + a 0.1s 600-char cue passed); coverage
  is now cue time intersected with non-silent seconds and
  chars credit only the serialized cue portion newly covering
  speech, capped at a readable 30 chars/s. A loud click at
  0s then dead air passed hook-delay ("first sound at
  0.00s"); hook now measures the first sustained (≥0.2s)
  sound. A materially frozen picture (>2s and >25% of
  runtime — 7s motion + 3s frozen end-card scored 92
  post-ready) caps at 84 like materially black, external
  engines included. Evidence names the judged audio track's
  language/title/dispositions (a default audio-description
  track was judged as the narration unnamed), pixel format,
  colour matrix, stream bitrates and chapter count (video +
  video-score); a colour-matrix/primaries mismatch and
  4:2:2/4:4:4 chroma warn in color-format. Pinned sound:
  overlapping duplicate cues, forced/default stream
  selection, cover-art/thumbnail exclusion, VFR average fps,
  10-bit 4:2:0 named not warned. Junk anchors hold: junk-01
  100, junk-30 94, junk-25 claim PASS (27 onsets).
- MCP round 8 (loop192): `showproof_compare` plain `ok`/`isError`
  now mirror the regression gate exactly — a lowered/removed
  strength gate (old bar 80, new receipt ungated at strength 50,
  every check passing), swapped timestamps, a missing claim
  hash, and a changed claim with no recorded strength all read
  `ok: true` before, though `--fail-on-regression` refuses
  them. Compare also judges `receipt_version`: absent is a
  pre-versioning receipt, but a present value that is not
  exactly `1` (a future breaking shape, `0`, `"1"`, `1.0`,
  `true`) is inconsistent and gates exit 2 instead of diffing
  as a clean PASS; each side reports its `receipt_version`.
  Explicit `null` for any MCP argument is now an error (omit
  optional arguments): `min_strength: null`,
  `max_age_seconds: null`, and nulled `sarif`/`junit`/`outdir`
  silently dropped the gate/ceiling/writer and ran ungated,
  while `jobs`/`no_commands` already refused null. Compare tool
  description and integrations doc now name the gate-lowered
  and untrustworthy-diff cases; the skill names fix
  `min_strength`. Pinned sound: fix `min_strength` gate parity
  (integral floats included), structuredContent/text identity
  on gate-fail and compare, CRLF/partial-line/invalid-UTF-8
  framing, future protocolVersion negotiation, notification
  storms, concurrent compares, schema strictness on all five
  tools. New `tests/test_loop192_mcp.py`.
- Archive round 5 (loop190): renaming hid nested archives from
  the scan — a prepended-stub zip renamed `data.bin` (unzip finds
  it by its end record, not its first bytes), a v7 tar renamed
  `data.bin` (no ustar magic; only the header checksum says tar),
  and over-cap members renamed past their format (gzip/bzip2/xz/
  zstd tar streams, ISO descriptors 32KiB into the head, dmg
  `koly` trailers and stub-zip end records in the tail) all
  passed with their members unjudged. Nested detection now reads
  the zip end record and tar header checksum, and the over-cap
  check judges captured head/tail magic. `SCHILY.filemode` /
  `SCHILY.realsize` pax spellings disagreeing with the judged
  mode/size (setuid/symlink/exec-bit and sparse-real-size lies,
  global headers included) also FAIL. Pinned sound: zip/pax
  comments and member contents are not member paths (and comment
  secrets never reach the receipt), global/duplicate pax judged
  by the final spelling, concatenated gzip/bzip2/xz streams,
  xz check types, WinZip AES/PPMd/Deflate64 methods, hardlinks
  to outside members, exact nested depth (2 levels), glob
  bracket spelling, old-GNU sparse real size, and
  `contains`/`max_age_seconds` scope (no exec-bit, member-mtime,
  or per-member hash claim). New `tests/test_loop190_archive.py`.
- Secrets round 5 (loop188): a known-token-shaped secret with no
  label (`sk-…`/`ghp_…`/`AKIA…`/`xoxb-…`/a JWT) was masked only
  in explain/lint text and data cells; the same token in a task,
  check name, path, needle, command argv/output, URL/header
  echo, document/data/image metadata, archive member name or git
  branch/subject rode verbatim into terminal, JSON, markdown,
  JUnit, SARIF, GitHub summary, bundle receipt/HTML, history,
  log/trend, badge, compare, verify-dir, fix and MCP output, and
  the JWT shape stopped at the second dot, leaving the signature
  segment behind. Token shapes (plus ASIA/whsec_/ya29./
  AGE-SECRET-KEY/gsk_/xai-/pplx-/dop_v1_/sq0atp-/r8_) now mask
  at the `redact_secrets` choke point, shaped values join the
  known-secret collection so encoded/partial/reversed repeats
  scrub claim- and evidence-wide, and forged/old receipts and
  history entries re-emitted by compare/log/trend (bare
  verifier-env secrets, cross-field repeats, token-glued check
  types, forged `chain_v`, lint `--json` strength suggestions)
  scrub the same way. False positives pinned: author/monkey/
  secretary/tokenizer, "password is required", short sk-/ghp_
  spellings, Asia prose. New `tests/test_loop188_secrets.py`.
- Init/scaffold round 6 (loop187): JSON keys containing a dot
  or backslash (`a.b`, `a\.b`) were pinned verbatim as
  dot-paths, so the scaffolded claim FAILed on its own
  artifact; keys are now escaped (equals, exists, and nested
  pins). Gut-and-pad PASSes closed: a JSON object/list reduced
  to its pinned values plus whitespace padding, an archive
  with emptied members padded back by a zip comment or junk
  member, and a dataset replaced by copies of its first row
  all PASSed — recounts now floor JSON structure nodes,
  archive total and pinned-member uncompressed bytes (80%),
  and distinct data rows (80%). A known format renamed to a
  generic extension (blank PNG, silent WAV, secret-carrying
  zip, garbage %PDF as `.bin`/`.dat`) scaffolded a size-only
  PASS with no quality gates; magic bytes now refuse it and
  name the rename, and single-file compression
  (gzip/bzip2/xz/zstd/7z/rar by content, including plain
  `.gz`) is refused like `.7z`. Trivial lines (repeated
  characters, tiled units, dash rules) are no longer pinned
  as distinctive needles; long lines pin a verbatim window,
  HTML artifacts pin text nodes, and generic text with no
  distinctive line is refused instead of size-only. Pinned
  sound: template anchors 91/100/95/91/80/87, raw cap 49,
  YAML/JSON scaffold parity, overwrite/`--force`/directory,
  old/future-mtime freshness, include composition, secret
  lines never pinned. New `tests/test_loop187_init.py`.
- Audio round 7 (loop178): clipping is level-independent — a
  hard-clipped waveform attenuated to -6/-12 dB read
  `clipped_ratio` 0.0 and PASSed `max_clipped_ratio` (the peak's
  own 1 dB bucket's excess over a pure sine's ~0.30 share now
  counts; square ~0.70, clipped sine ~0.56, pure sine ~0 at any
  level; MP3-smoothed flat tops remain a
  known limit). Measurement covers 64 channels: a full-scale
  tone in channel 40/64 PASSed `max_lufs` unmeasured and taste
  read silence on loud audio past the old 32 cap; past 64,
  clipped/taste/LUFS bounds fail as unmeasurable and the main
  graph degrades to astats+volumedetect (ffmpeg cannot
  negotiate a layout there, so 128ch files could not pass even
  `not_silent`). Ancillary payload (cover art, junk chunks,
  trailing bytes) beyond the streams' own bytes is capped at
  64MiB like image chunks — a 70MiB APIC/JUNK on a 2s tone
  PASSed and rode into the bundle whole; long WAV/video tracks
  stay legal. Mono fold-down evidence covers 2-64 channels
  (5.1 antiphase fronts recorded null). Reversed/slow-attack
  swells count via their abrupt offset (five reversed swells
  counted 1 onset, now 5 events; junk counts unchanged).
  `.wma`/`.amr`/`.gsm` now require their named codec (MP3 in
  ASF named `.wma` PASSed; WAV/CAF/MKA stay multi-codec).
  Evidence adds `flat_top_ratio`, `loudness_range_lu`,
  `ancillary_bytes_est`, `sample_fmt`/`bits_per_raw_sample`,
  `offset_events`. Pinned sound: 8-bit dither hiss is audible
  (bit depth now in the receipt), one click in long silence
  is sound (pair with loudness/silence bounds), -46 dB hiss
  wall under the silence threshold, patched sample-rate
  header defines the rate, metadata/chapters unjudged, MP3
  gapless duration exact.
- Git round 7 (loop184): a deleted blob object left a stat-clean
  index, so `clean`+`branch`+`contains_commit` passed over work
  the repo no longer held, receipt silent — index objects are now
  batch-checked, named as `missing_objects`, and a passing
  `clean`/`changed_files_max` fails as unproven unless a promisor
  partial clone explains the absence (named, not failed, there);
  a deleted parent commit likewise names `history_unreadable`
  instead of silently dropping `commit_count`. A crafted
  commit-graph (valid checksum, false parent edge) forged
  `rev-list`/`commit_count` evidence, so the commit-graph and
  multi-pack-index caches are disabled and objects are read
  directly, like grafts/replace refs before them. A `.git`
  symlink to another directory read `separate_git_dir: false`
  (realpath comparison) and symlinked `.git/objects` borrowed a
  superset repo unnamed; both are now named (`separate_git_dir`,
  `git_dir_symlinks`). Repo config can no longer redirect the
  index (`core.indexFile`), silence the `contains_commit`
  ambiguity warning (`core.warnAmbiguousRefs`), define attributes
  from an uncommitted local `core.attributesFile` (neutralized
  and named; the operator's global file stays), or re-enable a
  transport per-protocol (`protocol.file/ext.allow` beat generic
  `protocol.allow=never`; `GIT_ALLOW_PROTOCOL` is now empty).
  The LFS-pointer sniff check-attrs first and opens only
  `filter=lfs` files instead of every small tracked file.
- Bundle round 6 (loop185): a labelled secret in an evidence
  filename (`api_key=<secret>.png`) leaked verbatim into
  `index.html` figcaption/alt/link text, which used the source
  basename even though the copy and receipt strings were
  scrubbed — display name, extension, and size now come from
  the bundle copy in HTML and `receipt.md`. A known secret in
  an evidence path was scrubbed into `***.png`, so the card
  and `receipt.md` showed no evidence and `receipt.json`
  named a nonexistent file while the copy sat unlinked; the
  scrubbed value now points back at its bundle copy, and
  receipt references (`evidence_files`, `evidence_sha256`
  keys, evidence paths, prose mentions) keep the copy's real
  scrubbed name instead of a re-scrubbed `api_key=***`
  spelling. The in-bundle secret-rename pass judged
  cleanliness by `redact_text`, stripped the extension, and
  drifted the copy to `-2`, `-3`, `-4` on every re-run into
  the same bundle (accumulating stale copies, then flagging
  the renamed original as missing); cleanliness is now
  `_safe_dest_name` identity, labelled names rename even with
  no known secret, an emptied secret-named directory is
  removed, and `evidence_missing` is secret-scrubbed like
  every other receipt string. The secret scrub no longer
  eats a recognised evidence extension with the credential
  value (an unrecognised suffix is never restored — it could
  be the secret). The bundle evidence copy is bounded to the
  statted size per attempt like checks' copy: a
  still-growing source no longer fills the bundle disk or
  publishes torn bytes, it retries once and then flags
  `evidence_missing`. Receipts now carry `receipt_version`
  (1) and `showproof_version` first, in bundle `receipt.json`
  and `--json` alike. Pinned sound: HTML refs relative and
  resolving inside the bundle with CSP/`lang`, portable zip
  member names, strength gate in every bundle file, and
  `compare` reading the versioned receipt.
- CLI round 6 (loop183): `claim_hash` no longer changes with how
  the claim path was spelled (`claim.json` vs `./claim.json` vs
  absolute) or with an operator `--max-age-seconds` ceiling — both
  made `compare` report "claim changed" (and `log` trend/gate
  distrust the diff) for an unedited claim; `source_path`,
  `includes`, and internal `_`-keys (verify-dir's aggregate
  strength override) are excluded from claim identity in CLI and
  MCP alike, so hash values shift once versus older receipts. A
  closed stdout (`>&-`) crashed every command with an
  AttributeError traceback and exit 1 (reading as claim FAIL; init
  even wrote the file first) — it now refuses up front with exit
  2, and a closed stderr alone keeps the honest exit code. The
  init already-exists and verify-dir no-claims errors gained the
  `error:` prefix every sibling carries. The environment-variable
  surface is inventoried in docs/faq.md (no config file, no
  colour — `NO_COLOR`/`FORCE_COLOR` are no-ops — no
  `--quiet`/`--verbose`, nothing prompts). Pinned sound:
  abbreviation ambiguity naming both matches, `--` handling,
  repeated-flag last-wins and `--flag=v` parity, unknown-flag
  suggestions, help at narrow `COLUMNS`, the exit-code/JSON-purity
  matrix including badge/fix `--min-strength`, broken pipe,
  SIGINT (check/fix 130, watch 0, no orphan),
  `SHOWPROOF_NO_HISTORY` values, `check -` as a literal filename,
  and overwrite-without-prompting.
- Document round 8 (loop182): displayed SmartArt node text and
  DOCX chart-title text lived in a referenced diagram/chart part
  nobody read, so a needle there escaped `not_contains` (and
  `contains` failed on visible text) in DOCX and XLSX alike;
  both now extract from the part the displayed drawing
  references, orphan/deleted/vanish-branch references prove
  nothing, and a displayed reference to a missing/wrong-type
  part is refused. A `cNvPr hidden="1"` shape's textbox text
  counted as displayed; XLSX drawing/chart text extracted from
  orphan relationships no sheet/drawing referenced, while
  legacy VML form-control captions never extracted. Markdown
  YAML/TOML front matter and hidden raw HTML (comments,
  script/style/template, `hidden`/`display:none` elements,
  hidden inputs, meta tags) counted as body text, a whole HTML
  document wearing `.md`/`.txt` was read as plain text, and
  HTML altChunk head/template/noscript/`hidden`/aria-hidden/
  opacity-0/font-size-0/white-on-white elements counted as
  displayed. All excluded/refused now (fenced/inline code and
  white-on-declared-dark stay). Pinned sound: DOCX/XLSX
  comments, custom XML, core-property title/author, embedded
  OLE, field codes/targets vs displayed results, tracked
  insert/delete, defined names, data-validation lists/prompts,
  veryHidden sheets, PDF redaction overlay/metadata/outline,
  scanned-image honesty, and PPTX/ODT/ODS/ODP/EPUB/HTML/RTF
  refused by name (renamed-to-DOCX/XLSX included).
- Data round 8 (loop181): a secret-shaped value in an innocent
  column (`note` holding a ghp_/sk-/AKIA token, a DSN password,
  a JWT, or `password=...`) printed verbatim as the
  type-mismatch example — it sits under no credential-named
  label, so credential masking never saw it — and a
  secret-shaped column name rode evidence `columns`/
  `null_counts` and the actual-columns failure lists; a token
  glued to a prefix near the example's repr cut would have left
  a usable prefix. Secret-shaped substrings now mask in the
  example, shown column names (two masked twins suffix apart),
  and failures, before any truncation; ordinary prose (`token
  count`, `secret recipe`, `task-list`) stays readable. Pinned
  sound: CR-only CSV endings, blank lines before the header
  (a `#` line is the header), quoted header commas/newlines,
  empty-object JSON rows, heterogeneous null counts, leading
  zeros/`+42`/exponent/`.5`/`5.` types, `Infinity` as a
  non-null string never a number, `-`/`?`/`missing`/`<null>`
  as values, formula cells only as quoted failure reprs, and
  unique/distinct/sorted/min/max/mean/foreign-key claim errors.
- Web round 8 (loop180): encoding sniffing now falls through
  unrecognized charset labels — `charset=bogus`/`utf-7` in the
  header or a first meta no longer ends the sniff, so a page
  declaring iso-8859-1 in a later meta decodes as rendered
  instead of utf-8 mojibake `not_contains` passed over; a
  description meta mentioning `charset=` in prose is no longer
  taken as the declaration. A missing, empty, or invalid
  `Content-Type` is MIME-sniffed like a browser navigation
  (HTML/XML patterns, `sniffed_content_type` in evidence,
  `nosniff` blocks it), so entities and meta charsets on a
  sniffed page are judged as rendered. A JSON `charset`
  parameter is ignored (JSON is UTF-8; latin-1 bytes no longer
  satisfy `contains "Café"`). `Transfer-Encoding: identity`
  is judged under Content-Length framing instead of refused.
  Cookie attributes browsers ignore (`Path` without a leading
  slash, `Max-Age=abc`, empty/trailing-dot `Domain`) fall back
  browser-style instead of storing never-returned cookies, a
  name-only cookie is sent as `name=`, and a redirect
  `Location` without a fragment inherits the request fragment.
- Settle round (loop179): inventory pins caught up with
  `compare` (loop166) and the badge/fix `--min-strength` gates
  (loop172/174). The skill, README/docs, completions, and plugin
  metadata already named the twelve subcommands, five MCP
  tools, fifteen check types, six templates, and the
  check/verify-dir/lint/fix/badge gate set correctly; six test
  pins did not (loop91 skill subcommands, loop153 completions
  inventory, loop170 gate set, loop2 MCP tool count, loop4
  subcommand help, loop66 `--json` parity) and now match the
  parser, with the whole agreement pinned in
  `tests/test_loop179_settle.py`. No behaviour change.
- Verify-dir round 6 (loop177): aggregate proof strength scored
  only the claims that loaded, so breaking the weakest claim
  *raised* the combined score (9 -> 14) and a `--min-strength`
  gate PASSed in the JSON/markdown/GitHub/JUnit/SARIF/bundle
  reports beside the ERROR row; a claim appearing mid-run was
  not counted in the aggregate at all. An errored, appeared,
  disappeared, or changed claim was not verified, so it is now
  the weakest claim with no proof: aggregate score 0, gate FAIL
  in every combined report, per-claim scores kept, and
  `compare` reports the drop instead of a strength gain. The
  empty-dir nested-claims hint no longer counts (or walks)
  `.git`/`.showproof`/`node_modules`/`__pycache__` claim-shaped
  files.
- Settle round (loop176): claim-error prefix contract settled.
  Every claim-load failure now names the broken file exactly
  once as a `{path}: ` prefix (YAML `{path}:{line}: `, schema
  `{path}: checks[i]: `) across JSON/YAML/sniffed files,
  duplicate-key/surrogate/NaN, unknown-field, UTF-16-no-BOM,
  oversize, empty, missing, FIFO, dangling-symlink, directory
  and unreadable claims, on CLI (`error: ...`), verify-dir
  (`[ERROR] ...`, no more `[ERROR] name: dir/name: ...` double
  naming; an included suite's error still names both files)
  and MCP (engine and builtin fallback now word the same
  broken claim identically; the fallback also rejects lone
  surrogates and sniffed NaN instead of accepting/YAML-parsing
  them, and no longer calls a directory/FIFO plain "not
  found"). `watch`'s fail-fast pre-check words a
  directory/FIFO/dangling claim like `check` does. An
  unreadable claim is a `ClaimError` naming the file, not a
  bare `PermissionError`; a NUL/surrogate/empty/non-string
  claim path argument likewise. Missing-file wording flipped
  to prefix form (`missing.json: claim file not found`).
- Fix round 6 (loop174): `fix --help` said already-PASS claims
  are a no-op while dead air on PASS is still cut (docs were
  right; help/epilog/docstring now say so). `fix` gains
  `--min-strength N` (MCP `min_strength`, `fix_claim(...,
  min_strength=)`): the proof-strength gate applies to the
  before/after verdicts, bundle, and history like `check`, and
  stays FAIL after a successful media repair since fix cannot
  raise claim strength. A check failing only on stale/future-
  dated evidence is no longer "repaired" by re-encoding into a
  fresh timestamp (reported unfixable; when a real defect is
  fixed on a stale file the report names the freshness as
  re-encode time). Terminal still-FAIL now lists the after-check
  failures it claimed were listed above. External slopgone
  routes note unapplied claimed pins (CLI true-peak/sample-
  rate/channels; import-engine dropped options). Ctrl-C
  mid-encode removes the partial `.fixed` output and any
  half-written fixed claim.
- Image round 7 (loop175): the 64MiB proof cap bound only
  screenshots/baselines — an image carrying a 65MiB `tEXt`
  chunk PASSed and was copied into the bundle whole, and either
  diff side padded the same way PASSed. Image and diff inputs
  now share the cap (`visual.MAX_IMAGE_BYTES`, pinned equal to
  the capture cap), enforced before hashing/decoding/copying;
  the baseline cap also ran after hashing the whole baseline,
  an oversize shot no longer feeds the baseline diff, and the
  bundle copy itself is size-bounded so a file swapped huge
  between judging and copying cannot fill the bundle.
  Trailing script/archive payload also PASSed on PPM/PGM/PBM/
  PAM, TGA, PCX, EXR, HDR, SGI and XBM (SunRaster/JP2/XPM/DDS
  unparsed): logical-end parsers now cover those formats plus
  JPEG-LS, so a polyglot bundle copy FAILs like PNG/JPEG/GIF
  already did. QOI trailing data already failed decode.
- Strength/lint round 6 (loop171): trivial-check piles no
  longer buy coverage (eight `not_contains`-only files scored
  42 with 23/25 coverage; substance-weight ≤0.5 groups now
  contribute at most one effective check in aggregate, 28).
  Fixture/snapshot paths (`fixtures/`, `testdata/`,
  `__snapshots__/`, `golden/`, `*.snap`) earn quarter credit
  like vendored paths (four fixture files + tests 89 → 58)
  and lint names them. Self-echo escapes closed: a needle
  handed verbatim as a command argument/env value,
  `process.stdout.write`/`STDOUT.write` literal prints,
  concatenated/variable-bound literal prints beside a real
  command, `grep -q .`/`grep -q ''`, `curl -f data:`/`file://`,
  listing modes (`find`, `ps`, `docker ps`, `kubectl get`,
  `cargo test -- --list`) and bare `sha256sum file` earned
  command/needle credit; conversely a computed
  `print(open(...).read())` was misjudged trivial. A `sha256`
  pin of trivial content (empty, `"hello\n"`, `"{}"`, ...)
  earns nothing (29 → 19). Generic archive members
  (README/LICENSE/index.html/...) count a quarter, data
  column shape caps under `min_rows` 10 (a 1-row typed CSV
  30 → 25), git clean/branch/changed caps without a pinned
  commit (empty repo 24 → 22), `equals {}`/`[]` is a stub
  pin, and a video/video-score with no duration assertion
  caps visual/specificity credit (video-score 85 alone
  29 → 22). Lint warns on each shape. Anchors unchanged
  (demo 98, junk 100, templates/examples exact).
- History/badge/chain round 6 (loop172): a `--min-strength`
  gate-failed history entry (FAIL at n/n checks passed) derived
  PASS in `log`/trend and was flagged inconsistent, so the log
  showed green and `--fail-on-regression` exited 2 instead of 1;
  history now derives the verdict with the recorded gate (mirroring
  `compare`), validates gate fields, and names the failed gate in
  log/trend lines. `badge` gains `--min-strength`: below the bar
  the badge is red FAIL (title and history/bundle record the gate)
  instead of a green weak PASS, and `render_badge` accepts that
  one honest FAIL n/n shape while refusing PASS over a failed
  gate. `compare` now verifies history chain fields when a receipt
  carries them (an extracted sealed entry): forged/edited seals,
  signed-without-key, and unsigned-with-key downgrades are
  inconsistent and gate exit 2 instead of diffing as clean PASS.
  Trend and compare flag `strength_gate_lowered` — the bar lowered
  or removed between runs when the new proof would have failed
  the old one — as a `--fail-on-regression` failure.
- Fresh-eyes round 5 (loop167): first-run journey in a spaced,
  unicode-named scratch dir. A space inside a directory name
  truncated embedded-path redaction at the space, so receipts
  showed a wrong-base path locally and leaked the home prefix
  when shared; the match now extends across spaces when an
  ancestor that includes the space exists (prose after a path is
  never eaten), and a relative escaping path in a generated
  check label (`file: ../sibling/out.txt`) redacts to the bare
  name. Copy-paste hints are shell-quoted (`init`, directory-as-
  claim, verify-dir-on-a-file; explain already was), and an
  `init` outside the working directory no longer hints at a
  same-named cwd file. `log --claim` with history present but no
  entries for that claim says so instead of "no history yet",
  and history's per-working-directory scope is stated in the
  log messages and README. Strict-JSON claim errors (duplicate
  key, non-finite number) now name the claim file like every
  other claim error. README also states output is never
  coloured, flag abbreviations run (spell flags out in scripts),
  and `--min-strength` is check/verify-dir/lint only.
- Docs round 6 (loop170): full truth sweep after the
  `--min-strength` gate, `showproof compare`, `archive`,
  `expect_headers`, displayed-dimension bounds, the
  container-lie cap, the `bundle-dir: "."` contract, and MCP
  did-you-mean/capability guidance. Stale wording fixed:
  claim-format verdicts now state the strength gate and the
  `--bundle .` history rule; README video/video-score rows name
  displayed dimensions and the container-lie cap; SARIF
  descriptions include the `strength-gate`/empty-claim results;
  log/compare gate descriptions include strength drop, broken
  chain, and latest-FAIL; FAQ hashes name the `archive` `sha256`
  field; integrations plain-CI flags include `--min-strength`,
  compare inputs include saved `check --json`, MCP relative
  paths include `old_path`/`new_path`; the skill's verify-dir
  bullet names `--min-strength`, its MCP paragraph the
  did-you-mean/tools-only-capability behaviour, and its exit-code
  line no longer claims report-only commands PASS. Superseded
  Unreleased entries corrected in place (MCP tool count,
  screenshot `expect_status` 2xx default, bun/flutter runner
  support, freshness covering `archive`, exact filled-template
  strengths). Mechanical checks pinned in
  `tests/test_loop170_docs.py`.
- Screenshot round 7 (loop169): the 64MiB cap bound only captures
  — an existing-file screenshot (or baseline) carrying a 65MiB
  tEXt chunk PASSed and was copied into the bundle whole; file
  shots and baselines now FAIL over the same cap, uncopied.
  Capture identity: Chromium wrote straight to the claim-chosen
  destination every sibling check knows, so a `--jobs` command
  overwriting it composed a PASS from pixels never captured
  (hash from one version, baseline diff from another). Capture
  now writes a private unpredictable sibling, publishes by atomic
  replace, and pins `captured_sha256` the judged file must match;
  the baseline diff runs on private copies verified
  byte-identical to the judged shot/baseline. A relative
  `chromium_path` resolved against the verifier's cwd instead of
  the claim dir (claim's browser "not executable", or a cwd
  binary ran in its place); it is claim-relative like every other
  path field. Evidence now records `baseline_sha256`/
  `baseline_bytes` and `baseline_diff_image_sha256` (hashed at
  write time, not identity-snapshot time).
- Command round 7 (loop168): a SIGTERM handler that spawned a
  setsid daemon (escape token in its environment, both pipes
  closed) and exited orphaned the daemon past the verdict — it
  slept, then wrote after a PASS/FAIL that claimed the tree was
  terminated. Termination now rediscovers tree members (token,
  pipe holders, descendants of known members) while it waits,
  signals newcomers, and sweeps token carriers once more before
  judging. Env-secret scrubbing covered only the executed path:
  early returns (bad timeout, missing cwd), `--no-commands`
  evidence, `env_keys`, and a cwd named after the secret quoted
  a credential env value verbatim into the receipt; all scrub
  now. UTF-16/32-BOM output (PowerShell/Windows runners) decoded
  as NUL-riddled UTF-8 mojibake, so no needle or test summary
  could match; it decodes as declared, tail aligned to the
  character boundary (latin-1/cp1252 still not guessed). A
  several-hundred-digit int `timeout` crashed the runner's
  finiteness check instead of failing cleanly. A claim-set
  `SHOWPROOF_CMD_TOKEN` was silently overridden; the receipt
  now notes `cmd_token_overridden`, and the docs state the
  `PATH: null`/`""` platform-default exception to env unsetting.
- Archive round 4 (loop164): extractor spellings past the
  member list no longer PASS — a file member that is another
  member's ancestor directory (`dist` beside `dist/app.py`,
  case twins and nested included; both cannot extract), the
  MS-DOS directory/volume-label attributes (an empty
  `README.md` with the DOS directory bit proved `contains`),
  zip extra fields that rename or retype a member
  (unicode-path renames, ASi symlink/setuid modes, duplicate
  extra-field ids), zip64 end-record and per-member disk
  fields saying "other volume", sentinel counts with no zip64
  record, and invisible format/tag characters in member names
  (`.env` + tag char). A garbage header block immediately
  after the last tar member FAILs (tarfile ate it as EOF, so
  plain/gzip tars passed `contents_verified`). Nested
  cab/deb/rpm/iso/cpio/dmg archives (named or magic-sniffed)
  FAIL unverifiable like nested 7z/rar, zip/tar bytes under
  those names or `.tar.lz4`/`.tar.br` are format lies, and
  scaffold refuses them instead of size-only laundering; a
  corrupt/truncated/partial nested compression stream renamed
  `data.bin` FAILs (a valid single-file `.gz` log still
  passes). Labelled-secret scrubbing now covers nested,
  unsafe, and structure evidence names, not just the top-level
  member list. Pinned sound: base-256 size/mode, checksum and
  ustar-prefix lies, pax duplicate/global path, cp437/utf8
  flag lies, sparse members, empty/duplicate/deep archives,
  member-content vs member-path `contains`, member vs package
  `sha256`, archive-mtime freshness, unsupported zip methods.
- Settle (loop165): `bundle-dir: "."` with `upload-bundle`
  off is settled contract, not a regression — the
  workspace-root refusal guards the upload, so the root
  bundle works while no report output sits inside it (on
  hosted runners `$GITHUB_STEP_SUMMARY` is a runner-temp
  file outside the workspace, and the default
  `junit.xml`/`showproof.sarif` bundle-root slots stay
  allowed). A summary file the bundle does contain, or a
  custom sarif/junit path inside bundle `.`, is still
  refused pre-check with exit 2; the summary refusal now
  names the actionable side — point `--bundle` at a
  dedicated directory that does not contain it, since the
  runner owns `$GITHUB_STEP_SUMMARY` — instead of "put it
  beside the bundle". Action input descriptions and
  integrations docs state both shapes.
- Web round 7 (loop160): chunked trailers count as
  final-response headers (a trailer `X-Powered-By` passed
  `not_expect_headers` and read absent to `expect_headers`;
  malformed trailers and trailers past the read cap fail
  closed). Content-Type parameters parse quote-aware
  (`boundary="charset=…"` no longer reads as a second charset;
  single-quoted and RFC 2231 `charset*=` values are not
  charsets, as in a browser). Claim header values past latin-1,
  a claim `Connection` header (silently overwritten with
  `close` while the receipt listed it), and a malformed `Host`
  are refused before fetching; control bytes in response
  status/header lines fail closed. Dot segments in the claimed
  URL are removed like a browser (`/a/../echo` fetches
  `/echo`). Cookies deleted or path-scoped out on a later
  redirect hop are not carried onward, and `Domain=localhost`
  cookies return to localhost. Pinned sound: CRLF/NUL claim
  headers, obs-text headers, chunk extensions, gzip bomb cap,
  brotli fail-closed, JSON scalar/array escapes, HTML entity
  needles, meta-refresh not followed, 401 challenge, self-signed
  TLS refused, IPv6 safe-mode spellings, query order/fragment.
- MCP round 7 (loop161): `min_strength: 75.0` / `jobs: 2.0` no
  longer rejected — integral floats are valid JSON Schema
  integers and the engine gate already accepted them, so the
  advertised schema refused a call it called valid (75.5, NaN,
  `"75"`, `true` still error; builtin fallback still refuses
  the gate rather than dropping it). Cancellation correlates
  numeric ids by value (`id: 1` cancelled by `requestId: 1.0`
  now suppresses the response), client response/error frames
  are never answered (the server sends no requests: no
  sampling/roots/elicitation), and error messages no longer
  echo client input unbounded or unscrubbed — a 200KB unknown
  tool/argument name made a 200KB frame, a claim dict in
  `claim_path` was repr'd whole, and a credential value pasted
  as a tool/method/argument name echoed verbatim while
  successful results scrubbed it. Unknown tool/method/argument
  names suggest the near miss; undeclared-capability methods
  (roots/sampling/elicitation/logging/…) name the tools-only
  surface; `claim` as a string / `claim_path` as an object
  name the right field. Pinned sound: initialize negotiation,
  ping, progress notifications ignored, no environment values
  in tool descriptions, isError matrix, structuredContent ==
  text on a 300-check response, relative claim_path/outdir
  against the server cwd, 16-call concurrency cap.
- Document round 7 (loop159): DOCX notes referenced only from a
  displayed header/footer or another displayed note now extract
  (not_contains PASSed over them), and a tracked-deleted
  paragraph mark merges its paragraph with the next as the
  final revision view shows. PDF generated field text is what
  the reader paints on both extraction paths: NeedAppearances
  regenerates widget appearances from the field value instead
  of the stale stream, choice fields show /Opt display strings
  (combo: selected; list box: every option) not the export /V,
  password fields show asterisks not the plain value,
  pushbutton /MK /CA captions extract, the AcroForm /DA is
  inherited (white generated text no longer counts), and
  indirect /V//Opt objects resolve. Hyphenated forbidden words
  are caught in U+2010/U+2011/U+2212 and soft-hyphen spellings,
  across blank lines/NBSP around the break, and as compounds
  broken at their own hyphen. Pinned: field instructions,
  bookmark names, comments, XLSX formula/external-link caches,
  print titles/area, PDF embedded files, layer /Usage and
  OpenAction SetOCGState (pdftotext parity), scanned-PDF page
  bounds only.
- Video round 6 (loop156): dimension bounds judge displayed
  dims (SAR + rotation), not coded pixels — coded portrait
  rotated to landscape satisfied a portrait width/height claim
  while a landscape-coded phone clip displaying portrait failed
  it (scaffold writes displayed dims; MCP fallback agrees).
  Presentation gaps are judged as silence/black: audio starting
  0.5s late read hook-delay "first sound at 0.00s" and scored
  96 post-ready, a late picture reported 0.00s black; absent
  head/tail now counts in hook/dead-air/longest-gap/end-tail/
  black/frozen. A 47%-black strobe scored 87 post-ready and
  container/extension lies (H.264 named `.webm`, Matroska named
  `.mp4`) scored 96 with no container/codec in the receipt;
  both now cap at 84 (zero-weight container leg, vendored
  engine forced, external engines capped too). Evidence names
  colour range, field order (interlaced warns), MP4 faststart,
  judged subtitle language/default/forced, and stream start
  offsets. Pinned limits: -34dB room tone hides dead air from
  the -35dB threshold, repeated-word captions satisfy density,
  VFR burst average satisfies `min_fps` (not_static catches the
  held frame), truncated moov fails.
- Data round 7 (loop157): a credential duplicated in an innocent
  column no longer prints as a type-mismatch example when it is
  numeric, under 6 chars, a list item under the credential key,
  nested innocently, a JSON wrapper sibling, or past the scrub
  set's 256-value cap (exact scalars recorded; past the exact
  cap examples mask whole; a column named a credential value
  masks in evidence/failures). Evidence `column_types`/
  `type_mismatches` are bounded like the column listing (first
  100, names length/control-bounded, `*_truncated` counts)
  instead of copying a 20,000-entry claim into the receipt.
  Whitespace-twin columns (`id` beside `id `) get the twin
  suffix in evidence. Pinned sound: CSV quote escapes, TSV/PSV
  refusal, JSON scalar/nested honesty, case/whitespace/NFC
  twins, header-only `min_rows: 0`, type boundaries, huge row
  width, duplicate rows, parsed-bytes sha256 identity,
  parquet/arrow/feather/xlsx/sqlite refusal, credential
  columns contributing null counts only.
- Secret-leak sweep round 4 (loop154): known credential values
  now scrub in every recognisable form -- base64/hex/other
  encodings, repr/JSON-escaped, reversed/separator-joined, and
  long partial slices -- not just exact value, across command/
  URL evidence, receipts (terminal/JSON/markdown/JUnit/SARIF/
  GitHub summary/bundle/history/badge), explain/lint/dry-run,
  verify-dir, fix, doctor, and MCP. Values labelled anywhere in
  the claim (URL userinfo/query, command flags/argv, needles,
  task) or duplicated inside an artifact (document/text excerpt,
  git subject, json innocent-key duplicate, data credential
  column, archive member name) no longer leak as bare repeats.
  New label forms redact: Authorization Token/ApiKey schemes,
  "password is ...", encoded separators, respelled labels
  (zero-width/small-caps), PEM private-key bodies. Bundle copy
  file names scrub labelled/known secrets on disk; argparse
  errors mask unknown-flag values; MCP protocol errors redact;
  scaffold/init secret-shape detection covers the new forms and
  a verifier-env secret in `--task`. False positives pinned:
  author/monkey/keyboard/secretary/tokenizer/passwordless/PWD.
  Residuals unchanged: unlabelled identifiers, partial slices
  under 12 chars, byte-identical bundle evidence copies.
- CLI round 5 (loop-132): report outputs can no longer overwrite
  the proof through the bundle interior or the append paths.
  `--bundle B --sarif B/evidence/ev.txt` (also junit, badge `-o`,
  `$GITHUB_STEP_SUMMARY`) replaced/appended into the bundle's
  evidence copy after the receipt hashed it, under PASS -- the
  CLI parity of the MCP round-6 fix -- and `--history-file
  ev.txt`/`claim.json`, summary == evidence/junit/history, and
  badge/fix/watch history aimed at evidence appended into the
  verified proof and exited 0. All outputs (junit/sarif/badge/
  bundle/history/summary) are now refused pre-check, exit 2 with
  no command side effects, symlink/`..`/case-fold aware; the
  canonical `junit.xml`/`showproof.sarif` bundle-root slots (the
  Action's defaults) stay allowed, everything else inside a
  bundle is refused (so `--bundle .` with the default history
  needs `--no-history` or an outside `--history-file`).
  Directory/FIFO/blocked-parent outputs and a FIFO summary target
  (previously a hang after the checks) are refused up front too,
  `elsewhere/../report.sarif` spellings are normalised instead of
  dying ENOENT after the verdict, and parser errors name the
  `=` spelling for dash-leading values and the real leftover
  after `--` (`log -- --json`).
- Schema parity settle (loop-135): `claim.schema.json` now matches
  the runtime exactly on the fields the boundary walker had not
  learned — `archive` (15th type) freshness/format/member bounds
  and the url header assertions are probed field by field. The
  `expect_status` list and `not_expect_headers` gained
  `uniqueItems` (the runtime rejects duplicates),
  `not_expect_headers` lost an invented `maxItems: 1000` cap the
  runtime never enforced, and archive `format` spells out Python
  `str.strip()`'s whitespace set instead of a bare `\s` (ECMA `\s`
  blessed `\ufeffzip` and rejected `\x85zip`, opposite the
  runtime). Runtime behaviour unchanged; editor validation now
  agrees with it.
- Audio round 5 (loop-113): taste windows decode at 32kHz
  instead of 16kHz — the old resample deleted everything above
  ~8kHz before measuring, so 12–15kHz bells/crickets read
  silence_ratio 1.0 with zero onsets and a 10kHz finale had no
  ending spike, while `not_silent`/LUFS called the same files
  loud (junk spot-check: most junks' event counts unchanged
  and still in bounds, junk-03/junk-09 +1 real HF chirp/tap,
  junk-15 -1 unnamed flap/phantom; junk-25 gained three real
  HF rustles its README listed as missed and read 1.24/s against
  its claim's 1.2/s ceiling — repaired in the mix, claim ceiling
  unchanged, back to 1.08/s).
  Per-channel clipping/peak/mean branches cover 32 channels
  (a fully clipped channel in a 16-channel file previously
  diluted to clipped_ratio 0.0625 and passed a 0.1 bound; past
  32 the bound fails as unmeasurable). LUFS bounds past 8
  channels fail as unmeasurable when loud content sits in
  channel positions loudnorm does not weight (it weights only
  the first 5.1 positions; a full-scale tone in channel 16
  passed `max_lufs -5` at -inf LUFS), and the unmeasurable
  guard uses the worst channel's mean instead of the
  silent-channel-diluted overall mean. Extension lies closed:
  `.m4a`/`.m4b`/`.m4r` must be AAC/ALAC (MP3/Opus/FLAC/Vorbis
  in MP4 named `.m4a` passed), and WAV renamed
  `.webm`/`.weba`/`.ac3`/`.eac3`/`.dts`/`.mp2`/`.wv`/`.ape`/
  `.spx`/`.w64`/`.voc`/`.gsm`/`.ra` fails. Known limits
  documented/pinned: gated LUFS ignores silence (pair
  `min_lufs` with `max_silence_ratio`), a sustained loud
  ending over the last ~45% reads spike ≈ 0, echoes count as
  onsets.
- CLI/completions round 4 (loop-107): case-only typos now get
  did-you-mean suggestions (`CHECK`, `--JSON`, `--template CODE`,
  `completions BASH` previously scored 0 against the lowercase
  spellings and suggested nothing); `--version`/`--ver`/`-V` after
  a subcommand that is also missing its positional now carries the
  "top-level flag" hint every other position already had, and an
  exact flag after `--` no longer suggests itself
  (`check claim.json -- --json` says flags must come before `--`).
  Report outputs spelled `-` (`--junit -`, `--sarif -`,
  `--bundle -`, `--history-file -`, `badge -o -`) are refused with
  exit 2 before any check runs instead of silently creating or
  overwriting a file literally named `-` (`./-` still names it;
  reading a claim file named `-` still works, stdin claims remain
  unsupported). Output write failures are clean tool errors:
  `--help`/`--version`/verdicts to `/dev/full` and usage errors
  with stderr to `/dev/full` exit 2 with one error line instead of
  a traceback and exit 120; broken pipe stays 141.
- Data round 5 (loop-109): credential masking now recognises
  `pwd`/`pass`/`passcode`/`passphrase`/`pass_word`/`passWord`,
  plurals (`tokens`, `passwords`), `otp`/`pin`/`cvv`/`ssn`/
  `private`, and homoglyph/zero-width/fullwidth respellings of
  `password` — those columns previously printed their first
  type-mismatch value verbatim, and the receipt scrubber never
  scanned `pwd=...` at all. A credential-named value nested in
  the example cell (`{"config": {"password": 123456}}`) is
  masked whatever its type. Pinned limits: no dialect sniffing,
  JSONL has no wrapper, parquet/tsv/gz refused by name, no
  `contains`/`max_rows`/uniqueness/delimiter field (claim error),
  duplicate rows count, BOM encodings honoured while
  latin-1/cp1252/BOM-less UTF-16 fail honestly.
- Data round 6 (loop-126): credential masking now recognises
  concatenated and digit-suffixed labels (`passwordhash`,
  `secretkey`, `authkey`, `sessionid`, `password1`, `token1`,
  `dbpassword`), `creds`/`totp`/`mfa_code`/`recovery_code`/
  `seed_phrase`/`mnemonic`/`dsn`/`database_url`/
  `connection_string`, leet respellings (`p@ssword`, `s3cret`),
  and squared-letter/small-caps `PASSWORD` — those columns
  printed their first type-mismatch value verbatim, and the
  report receipt gate never scanned `pwd=`/`creds=`/`totp=`.
  A lookalike null spelling (fullwidth/circled/math/small-caps
  `NULL`, fraction-slash `n⁄a`) is null like the zero-width
  spelling already was. An invisible-only blank line no longer
  fails a JSONL dataset as invalid JSON (CSV already skipped
  it), a many-digit CSV integer proves `column_types:
  number` like a JSON int instead of failing on float overflow,
  and `not_contains` searches a bidi-override cell in both
  logical and displayed order (`SE<RLO>CRET` passed when only
  the displayed view was searched).
  Pinned limits: compressed/binary bytes claimed as CSV fail on
  decode, format inference reads the last suffix only while an
  explicit format overrides it, JSONL/array confusion fails both
  ways, header-only CSV proves columns at `min_rows: 0` while
  empty JSON/JSONL prove none, evidence carries no sample rows
  or min/max/mean stats, and no uniqueness/sort/`max_rows`
  field exists.
- Screenshot round 5 (loop-106): capture errors no longer leak
  path-parameter secrets (`/x;jsessionid=…` rode verbatim through
  capture failures while evidence redacted it) or the Basic-auth
  base64 of URL credentials echoed in Chromium stderr. Browser
  stdout/stderr is drained with a bounded tail instead of buffered
  whole (200MB of stderr flood cost ~600MB RSS), a grandchild
  holding the output pipes no longer holds a finished capture
  until the timeout FAILs it, and the captured PNG is capped at
  64MiB (polled while growing; a valid 80MB-ancillary-chunk PNG
  previously PASSed and was copied into the bundle). Runtime
  bounds now match claim validation: `timeout` over 86400 and
  `wait_ms: 0` FAIL by name, and a non-numeric/`nan` timeout no
  longer errors the whole check in the HTTP probe.
- Document round 5 (loop-112): PDF form XObjects resolve in
  the invoking page/form's own `/Resources` scope instead of a
  file-global name map — `/Fm1` naming different forms on two
  pages extracted both forms on both pages, nested forms
  multiplied their text, and a recursive form repeated to the
  depth cap; recursion now extracts once and nesting past the
  cap fails by name. DOCX textbox/shape text (`w:txbxContent`
  under DrawingML/VML wrappers, DrawingML `a:t`) is extracted,
  displayed `mc:AlternateContent` branch only — a needle in a
  textbox previously escaped `not_contains`. XLSX cells extract
  in address order, not XML storage order, and a sheet state of
  `" visible "` is visible. Plain text drops ANSI-erased words
  (`ESC[2K`/`2J`) and C1 OSC (U+009D) hyperlink targets. Two
  different DOCX `Pages` metadata values are unknown, not
  first-wins, and the extraction cache keys on poppler
  availability so a minimal-parser result cannot serve a
  pdftotext read. Pinned limits: `.odt`/`.rtf`/`.epub` refused
  by name, archives/corrupted zips renamed `.docx`/`.xlsx`
  refused, comments/field codes not extracted, headers after
  body, minimal-parser stream order, cursor-motion overwriting
  not modelled, sheet tab name alone is extracted text.
- Document round 6 (loop-125): DOCX `w:altChunk` content
  (HTML/MHTML/text/nested DOCX) is extracted and external
  chunks refused; `w:sym`/non-breaking-hyphen glyphs join
  needles; merged-away and tracked-deleted table cells/rows
  no longer count; a headerReference cannot pull in the
  comments part, a sectPr in an unselected `mc:Fallback`
  pulls in nothing, and duplicate same-role headers are
  refused; the declared main-part content type must match
  the claimed DOCX/XLSX format (spreadsheet/macro/template
  main parts FAIL); size-0/no-fill/alpha-0 shape text and
  `visibility:hidden` VML textboxes are excluded. XLSX
  merged-away cells no longer count, `applyNumberFormat`
  governs cell-vs-style formats both ways, number-format
  literals (`"Total: "0`, literal-only sections) extract,
  conditional formatting only rescues cells inside its
  sqref, a table style makes the background ambiguous,
  printed header/footer and drawing textbox/chart-title
  text extract, and worksheet parts outside `worksheets/`
  resolve by relationship. The minimal PDF parser decodes
  ToUnicode/CID/Differences text in font scope and refuses
  undecodable visible glyph codes (Symbol/subset fonts)
  instead of extracting raw codes that spell unseen words;
  annotation appearance/FreeText/field text extracts on
  both paths and white-on-white annotation text is removed
  from pdftotext output. RTF wearing a `.txt`/`.md` name is
  refused, bidi-override spellings search in displayed
  order, and hyphenated line breaks join for
  `not_contains`.
- Doctor round 4 (loop-105): a colourised version banner
  (`FORCE_COLOR`-style ANSI around/inside the tool name) is a
  banner again — ANSI CSI/OSC sequences are stripped whole
  instead of leaving `[32m` glued to the name, which also keeps
  fake banners from forging report rows. Capability listings now
  check their flag/signature columns: a mux-only format
  (` E mov`) no longer counts as a demuxer, a filter line
  without a stream signature (`A->A`/`V->V`) no longer counts
  as the filter, and header and entries must share a stream.
  Probes scrub every credential-named environment variable, not
  just `SHOWPROOF_CHAIN_KEY`, before executing suspect PATH
  binaries, and a banner/error echoing such a value is scrubbed
  from the text/JSON report. Pinned limits: no minimum version
  on version-probe rows, banner search stops at 50 lines per
  stream, doctor writes nothing and does not prove tmp/disk
  writable, PyYAML is not reported, only Chromium has an env
  override, doctor never emits colour, and ascii-locale stdout
  degrades instead of crashing.
- `verify-dir` round 4: claim-shaped outputs nested under a
  claim-shaped component (`--bundle claims/x-claim.json/`,
  `--junit claims/x-claim.json/out.xml`, `--history-file
  claims/x-claim.json/history.jsonl`) no longer slip past the
  self-poisoning refusal and break the next run; output spellings
  are normalised so `claims/sub/../out.xml` works instead of dying
  on the writer's temp file. `*.schema.yaml`/`*.schema.yml` are
  schemas, not claims. A directory holding only nested claims now
  says discovery is non-recursive instead of a bare "no files", and
  an unreadable claims directory errors cleanly.
  `--history-file`/`$GITHUB_STEP_SUMMARY` pointing at a claim,
  included suite, or named evidence is refused before any claim
  runs (it appended history/summary text into the evidence and
  exited 0). Aggregate `proof_strength.aggregate.claims` counts
  every discovered claim, with `scored_claims`/`errored_claims`
  alongside, including on all-errored runs.
- Bundle/report round 4 (loop-102): a hostile check `type`
  (path + labelled secret) no longer leaks into the bundle
  HTML, JUnit classname, or SARIF ruleId/checkType/rule name —
  real slug types are unchanged, anything else becomes a
  redacted slug + hash. Unknown or upper-case statuses are
  errors in JUnit/SARIF/HTML instead of reading as PASS under
  a FAIL verdict. Bare-filename evidence no longer records
  `evidence/evidence/a.txt` in receipt.json (copied-evidence
  prose replacement is boundary-aware). Missing, broken-symlink
  or non-regular evidence is flagged on the card, in
  receipt.md, and as `evidence_missing` in receipt.json
  instead of vanishing; the sha-mismatch flag covers
  image/file/frame/screenshot and nested evidence. Huge
  integers in evidence/claim hash no longer crash emitters,
  durations cap at 1e9s instead of summing to `inf`, JUnit
  per-case text and SARIF names are capped, SARIF rule names
  are unique and fingerprints survive inserting an unrelated
  check (existing fingerprints change once), Windows-reserved
  names with extension chains (`con.tar.gz`) and >200-byte
  destination names are made safe, bidi controls are stripped
  from display surfaces, markdown emphasis cannot spoof a
  verdict, and bundle copies/receipts strip setuid and
  group/other-write modes. New `tests/test_loop102_bundle.py`
  also pins: no ANSI colour in the terminal verdict ever,
  `--json` stdout purity with every report output, and
  receipt determinism apart from `checked_at`.
- Init/scaffold/templates round 4 (loop-103): TODO/TBD/Lorem
  ipsum filler no longer launders through `init --from` — the
  scaffold placeholder gate covers REPLACE_ME respellings plus
  TODO/TBD/Lorem ipsum (as the templates already forbade), and
  filler lines/values are never pinned as needles, so fixing
  the artifact passes the same claim. Placeholder respellings
  (REPLACEME, REPLACE__ME, double-space, tab/NBSP/zero-width/
  non-breaking-hyphen/dot separators) now hit the strength
  49 cap and lint instead of scoring strong. A secret-shaped
  `--task` is refused in every init mode before any claim file
  is written. The video template teaches true-peak/clipping
  audio bounds and the code template's git check teaches
  `changed_files_max` (filled-code anchor 89 -> 91; video 100,
  web 95, api 91, document 80, data 87 unchanged), and init
  inside a git repo tips adding a git check when the claim has
  none. New `tests/test_loop103_init.py`.
- Claim parsing round 4 (loop-100): bidi/format controls
  (U+202E overrides, isolates, LRM/RLM, ALM, BOM) in claim
  metadata, check names, env names, and `include` entries are
  now rejected at load -- they visually reorder verdict text,
  and `init --task` already rejected them; the MCP builtin
  fallback and `claim.schema.json` patterns agree, ZWNJ/ZWJ
  stay legal, and a bidi suite filename no longer rides into
  the `[suite]` label unsanitized. Claim error messages no
  longer echo attacker text unbounded (a 200k-char unknown
  key/type/duplicate key/include entry, or 5,000 unknown
  fields, flooded CI logs): echoes are truncated with the true
  length and unknown lists cap at 20 named plus a count. A
  dangling symlink or FIFO as the claim file or an include now
  says so instead of bare "not found". New
  `tests/test_loop100_claimparse.py` also pins YAML
  anchor/tag/merge positions, sexagesimal/timestamp literals,
  duplicate-key escapes, UTF-16/double-BOM rejection, literal
  `$VAR`/`~`/glob paths, and claim-dir-relative resolution.
- Docs sweep round 4 (loop-99): merged the duplicate `Fixed`
  sections in Unreleased and ordered sections
  Added/Changed/Fixed/Security (all 119 bullets preserved);
  README/FAQ blank detection now says stdev + contrast-weighted
  coverage instead of the stale "luma variance"; CONTRIBUTING
  notes the shipped `py.typed`. New `tests/test_loop99_docs.py`
  pins entry points vs pyproject, action outputs/defaults vs
  integrations, the 16 OWNER placeholders in shipped files,
  demo/self-proof/template strengths (98/88/49), relative links
  in every doc, doc command flags vs the real parser, env vars,
  the 14-type README table, runner lists, and safe-mode/cap
  statements.
- History/chain/badge/log round 4 (loop-97): chain verification
  and plain `log` now agree on entry shape (a sealed entry nested
  past the reader cap verified VALID while `log` skipped it, and
  the next honest append forked the chain; appends of such entries
  are refused); `seal_entry` rejects non-JSON values instead of
  hashing their repr; `verify_history_file` streams instead of
  loading the whole history; an entry quoting
  `SHOWPROOF_CHAIN_KEY` is scrubbed before sealing and a badge
  label equal to a bare env credential no longer renders verbatim;
  badges reject impossible `checked_at` dates, invisible format
  characters in labels, and verdicts contradicting their counts
  (green "PASS 0/5"); `log` on a directory/FIFO at the history
  path errors instead of claiming no history, and `-n` takes
  plain ASCII digits only; `.showproof` is created `0o755` (not
  world-writable under umask 0) and appends fsync. Fork-merge,
  key-rotation, and tail-truncation limits pinned in
  `docs/chain.md`.
- Fix loop round 4 + loudnorm stream coherence (loop-96):
  multi-track files are now judged and fixed on ONE track
  everywhere — explicit `audio_stream`, else the
  disposition-default track players play. Previously `fix`
  loudnormed track 0 blindly (a loud non-default track was
  "fixed" while the silent/quiet default track stayed broken),
  the fixed file's default flag reset to the first track so the
  recheck could PASS on the swapped track, measured loudnorm
  values were assumed to describe track 0, the loudness cache
  was keyed by file alone, audio-only fix kept the wrong track
  or left an explicit `audio_stream: 1` pointing past the
  single-track fixed file, and loudness bounds split across
  tracks intersected into a target neither claimed. Now: the
  judged track is recorded in audio/video-score evidence and
  the fix report, `video-score` accepts `audio_stream`, the
  loudness cache is per-stream (audio check and video-score
  share it coherently), dead-air scan/cut and target bounds
  follow the selected (failing, when several are claimed)
  track, extra tracks keep their own sample rate, the default
  flag is preserved, audio-only fix keeps the selected track
  and remaps its ordinal to 0 in the fixed claim (a check on a
  dropped track still fails honestly), and multi-track or
  explicit-stream scoring/fixing uses the vendored engine so
  an external engine cannot judge a different track. Codec
  re-encode (to h264/aac) is noted even without a codec pin.
  A provably static picture (frozen-frames and visual-change
  both fail) caps the score at 84: a solid-colour still scored
  exactly 85 post-ready once fix repaired its loudness/framing.
- Git check round 4 (loop-95): HEAD hand-pointed at a tree/blob
  object no longer passes clean+branch (HEAD must resolve to a
  commit; the non-commit object is named); HEAD symref'd to a tag
  or remote-tracking ref no longer satisfies a `branch` claim
  (only `refs/heads/…` counts, full ref in `head_ref`); dirty
  files inside a submodule count individually toward
  `changed_files`/`changed_files_max` instead of collapsing to
  the one gitlink entry; a submodule stash, sibling worktrees,
  borrowed objects (`object_alternates`), and partial-clone
  promisor remotes are named in evidence; transport is disabled
  during the check so missing promisor objects fail closed
  instead of lazy-fetching; HEAD subject truncation past 200
  chars is named and author/committer times are recorded
  (forgeable context, no freshness claim). Pinned deliberate:
  CRLF-only edits read dirty under text/eol attributes, an
  untracked nested repo counts as one changed path, notes cannot
  spoof the subject.
- Lint/explain/strength denial of service on needle-stuffed
  claims (2,000 checks x 1,000 needles hung lint >90s):
  validation now caps a claim at 20,000 needles total across
  all checks/fields (merged `include` suites included; MCP
  builtin fallback at parity) as a validation error, strength
  needle credit is work-budgeted with an honest truncation
  suggestion (past the budget needles earn 0, so stuffing can
  only lower the score), lint substring/contradiction scans
  settle on gram counts with a reported verification budget,
  and explain truncates needle listings and huge task/name
  display. Correctness alongside: placeholder respellings
  (`replace-me`, `Replace Me`) stay capped weak and lint-error,
  absolute-vs-relative spellings of one artifact group as one
  piece of evidence, HEAD `contains` earns no specificity and
  lint-warns as can-never-pass, screenshot `expect_status`
  earns nothing without an http(s) URL to probe, more known
  token shapes (`sk_live_`, `AIza`, `glpat-`, `npm_`, `pypi-`,
  `hf_`, `shpat_`) warn in lint and never echo through
  explain, and bidi controls in names/tasks are escaped in
  explain/lint output. Honest anchors unchanged (demo 98,
  junk-01 100, templates 89/100/95/91/80/87).

- Video/video-score round 4 (loop-92): the score's new
  stream-coverage leg fails and caps at 64 a short/late picture
  or audio stream and a truncated file that decodes only a
  prefix (all scored 100 post-ready); container duration is the
  span, so Matroska/ASF end-timestamp durations no longer read
  a 6s offset clip as 3606s; `audio_codec` and the score's
  silence/loudness legs judge the disposition-default audio
  stream, not the first; a known video extension must match
  the actual container (Matroska renamed `.mp4`, H.264 named
  `.webm` fail); non-right-angle rotation counts at its
  bounding box; a timebase-disguised frame rate is unknown.
- Audio check round 4 (loop-84): the disposition-default audio
  stream is judged by default (a loud non-default track no longer
  covers for a silent default track, or vice versa); a
  finale/charge-up ending before a silent rest no longer passes
  `max_end_spike_db`/`max_tail_slope_db_per_second` on the
  silence after it (trailing silence trimmed, baseline from the
  first two thirds of the audible span, slope also fitted over a
  continuous audible quarter); taste windows are highpassed at
  20Hz so DC/subsonic energy reads as silence, not sound present,
  and extract up to 16 channels; `clipped_ratio` is the worst
  channel's (a clipped channel beside a silent one read 0.5) with
  `channel_peak_db` recorded; a sharp hit train at 0.15s spacing
  counts every hit instead of half; AAC priming/padding within
  0.1s no longer inflates decoded duration. All 25 test junks
  stay inside their audio taste bounds (event counts move at most
  +2). Known limits documented: constant-level pitch-rise
  charge-ups are invisible to the loudness bounds, and a soft
  bed start counts as one onset.
- Fresh-eyes UX round 2: first-time-user error messages name the
  actual mix-up. A directory passed as a claim said "claim file
  not found" (now: "claim path is a directory, not a claim file",
  with the `verify-dir` hint); an empty `.json` reported a JSON
  parse error while an empty `.yaml` said "empty claim file"
  (now the same message for every extension); a plain-text claim
  got "claim must be a mapping, got str" with no next step (now
  names `showproof init`); `verify-dir <file>` leaked a raw
  "[Errno 20] Not a directory" (now points at `showproof check`);
  and `--bundle <file>`, `--bundle <file>/sub`, `--junit
  <file>/x.xml`, `--sarif <file>/x.sarif` leaked raw errno text
  (now name the blocked path). `--junit`/`--sarif` reports were
  also written silently: terminal-mode `check`/`verify-dir` now
  print `JUnit report: …` / `SARIF report: …` like the evidence
  bundle line (`--json`/`--markdown` stdout stays clean).
- MCP round 4: the builtin fallback verifier PASSed a blank
  image and a blank video (its ffprobe facts cannot see pixels,
  and the engine's blank gate is on by default); it now
  delegates the final image/video verdict to the engine and
  fails closed when that is unimportable, and implements video
  `max_width`/`max_height` instead of refusing them. The
  fallback also PASSed claim shapes claim validation rejects —
  unknown top-level fields, non-string or line-forging metadata,
  invalid claim-level `max_age_seconds`, over-10000-check claims
  (which it ran in full), non-string check names, null fields,
  float `min_bytes`/`min_length`, `min_width: 0`, over-1000
  needles, `timeout` over the 86400 cap, and screenshot
  `expect_status` with no URL to probe; all fail there now, and
  a command argv empty argument is accepted like the engine.
  Protocol: a BOM frame no longer parse-errors, an explicit
  `id: null` gets an Invalid Request instead of hanging the
  client, non-object `params` are rejected instead of treated
  as `{}`, and `notifications/cancelled` suppresses the
  cancelled call's response (the work itself cannot be unwound).
  Advertised tool schemas now match the server:
  `additionalProperties: false`, `claim`/`claim_path` required
  via `anyOf`, and the inline claim object lists every field
  the engine accepts. Batch arrays and Content-Length framing
  stay rejected: the transport is newline-delimited only.
- Packaging round 4: the sdist's recursive-include patterns
  shipped planted junk — a `.env`, `.DS_Store`, or `*.bak` under
  `skills/` and `.tmp-*` scratch under `docs/`/`tests/` all rode
  into the tarball; MANIFEST.in now global-excludes scratch,
  secret, and editor files, and `.gitignore` covers `.tmp*`
  worker scratch, a root-dropped sdist, `.eggs/`, and parallel
  coverage data. `install.sh` no longer skips a valid conda env
  after a stale `VIRTUAL_ENV`, warns on a stale `CONDA_PREFIX`
  instead of silently using `--user`, and reports a pip-less
  Python as such instead of blaming PEP 668. The fully
  annotated package now ships `py.typed` (PEP 561, the only
  package data) with the `Typing :: Typed` classifier, so
  downstream type checkers use the inline annotations.
- Command test-count parsing round 4: a digit flood (5000 digits
  + ` passed in 0.1s`) crashed the verifier in `int()` past
  Python's conversion limit instead of failing the bound;
  lookalike digits (fullwidth/Arabic-Indic, which `int()` parses)
  credited tests, and grouped/decimal numbers were partially
  read (`Tests: 1,234 passed, 1,234 total` credited 234, `1.5
  passed` credited 5). Counts are now plain ASCII, length-capped,
  and never partially read. A summary overwritten by a carriage
  return (`999 passed in 0.1s\rDone.`) credited invisible tests —
  only the final visible segment of a CR line counts now (CRLF
  and trailing CR unaffected). C1 colour sequences (U+009B/U+009D)
  were not stripped, hiding real coloured summaries. Unittest's
  `Ran`/verdict lines were unanchored/prefix-matched (`log: Ran
  999 tests…`, `OKAY`, `OK whatever` credited a summary), and a
  verdict contradicting its detail (`OK (failures=1)`) parsed.
  A shell reporting an inner signal death as 128+signum now says
  so in the failure message.
- Text/JSON/file forbidden-needle round 4: an SGR colour code
  split a forbidden needle past `not_contains` in the `json`,
  `text`, `file`, `url`, and `document` checks (`SE` + ESC`[31m`
  + `CRET` passed a `SECRET` gate; only command output and the
  data parsed scan stripped SGR). SGR is now stripped in search
  normalization everywhere (so `contains` also matches the
  visible text, and a colour-code-only needle is trivial and
  rejected, including in claim validation and command
  `stdout_not_contains`, which passed any output). The forbidden
  search additionally strips every ANSI sequence (erase/cursor
  CSI, OSC hyperlink/title strings, charset designations, C1
  spellings) and control splitter (BEL/BS/NUL/DEL/C1), folds
  whitespace variants (tab/LF/VT/FF/NEL/ogham/line-separator)
  onto a needle's space, and folds squared/negative enclosed
  letters, Armenian/Coptic/Cherokee Latin-shaped letters, and
  typographic slash/minus; a needle contiguous inside an OSC
  payload is still caught. Streaming file search strips
  statefully, so an escape split across read chunks or an
  unbounded run of escapes inside a needle at a chunk boundary
  cannot hide it. ANSI parameter bytes no longer pad
  `min_length` or make a colour-code-only file look visible,
  and a regex matching only an ANSI sequence proves nothing.
  MCP builtin fallback mirrors all of it. `not_contains` stays
  case- and accent-sensitive; whitespace run length is content.
- Web adversarial round 4: redirect method rewriting follows the
  fetch spec for every verb (a PUT/POST answered 307/308 — or
  PUT/DELETE answered 301/302/303 — was never followed and failed
  as a phantom loop), and the recorded redirect chain no longer
  claims the refused loop/overflow hop. `Location` trailing spaces
  are stripped like a browser instead of quoted into the path;
  informational 1xx responses beyond 102/103 are skipped to the
  final response. Inexact `Transfer-Encoding` spelling
  (`chunked `) and chunked+`Content-Length` framing fail as
  unverifiable instead of judging raw chunk framing (a needle
  split across chunks hid from `not_contains`); duplicate
  `charset` parameters in one `Content-Type` fail closed, and the
  meta-charset prescan skips comments. Credential echoes are
  scrubbed from `Content-Encoding` evidence and in any case,
  `;jsessionid=` path parameters are redacted, `not_contains` on a
  206 partial slice fails as unverifiable, percent-encoded hosts
  are judged decoded by safe mode, claim request-header names are
  recorded in evidence, hyphenated methods (`M-SEARCH`) are
  accepted, and the MCP builtin fallback delegates url checks to
  the engine instead of judging raw gzip/latin-1 bytes as utf-8
  and echoing URL secrets.
- Diff of an animation inside the 320px comparison budget now
  decodes at full size: the 192px animation sampling cap (kept
  for blank/content judging) silently overrode diff's budget, so
  a 200px GIF diffed against itself was only a sampled match and
  never `identical`. Animations beyond 320px still report a
  sampled match (`identical` still requires full size).
- Document adversarial round 4: DOCX `mc:AlternateContent`
  counts only the branch Word displays (first `mc:Choice` whose
  `Requires` namespaces resolve to ones Word understands, else
  the `mc:Fallback`) — unknown-extension/second Choices proved
  `contains` while the Fallback escaped `not_contains`;
  `w:szCs=0` no longer hides Latin text nor `w:sz=0` Arabic;
  0%-scaled (`w:w`) and symbol-font (Wingdings/Symbol) DOCX
  runs and XLSX cells/rich-text runs no longer count as their
  stored letters. Plain text is ANSI-rendered: colour codes
  splitting a forbidden word no longer hide it, SGR-concealed
  text is excluded, OSC hyperlink targets are not displayed
  text. The minimal PDF parser follows the catalog page tree:
  orphan `/Type /Page` dictionaries outside it neither inflate
  page bounds nor contribute text, and a twice-listed `/Kids`
  leaf is two pages. `extract_document` refuses non-regular
  files instead of blocking on a FIFO.
- Image adversarial round 4: blank metrics area-average to
  640px instead of neighbour-sampling to 320px (100 dots parked
  on sampled positions of a 4000x3000 white image passed
  not-blank; a 1px dither's verdict depended on stride parity),
  and content fraction is contrast-weighted coverage (a spinner
  ring's partial sampled pixels counted as full content).
  SVG scan now catches entity/tab-obfuscated `javascript:`
  hrefs, entity `@import`, SMIL animation (including
  `<set>`/`<animate>` retargeting href externally), and
  handler/listener elements. PNG bytes named `.svgz`/`.jpe`
  fail the extension check. Image evidence records
  `sampled_dimensions`, `frames_total`, and the PNG/JPEG
  colour-profile/gamma signature raw-pixel metrics ignore.
- Watch adversarial round 4: a passing check under
  `max_age_seconds` (per-check, claim-level, or the
  `--max-age-seconds` ceiling) now re-runs at its freshness
  expiry even when nothing on disk changes — the expired PASS
  previously stayed on screen forever (a screenshot capture
  re-captures once per max-age period, rate-limited by the poll
  floor); SIGTERM/SIGHUP stop watch cleanly like Ctrl-C (exit 0)
  instead of killing it mid-check and orphaning a command
  check's child process (a caller's own handler / SIG_IGN is
  respected); watch's `ERROR:`/`WARNING:` lines and the CLI
  `Watching ...` line are log-safe, so a newline/ESC in a
  filename cannot forge CI log lines; polling compares snapshots
  directly instead of sorting every watched path each poll.
- GitHub job summary / markdown receipt size cap: thousands of
  checks (each detail cell ~2k chars) emitted a multi-megabyte
  summary that GitHub rejects wholesale over its 1MB job-summary
  limit. Both emitters now cap under 950KB, FAIL/ERROR rows
  first (claim order within each class), verdict and counts
  complete, with an honest truncation note counting omitted
  failing/passing rows (and omitted evidence lines in the
  markdown receipt). Appending to `$GITHUB_STEP_SUMMARY` budgets
  against what earlier steps already wrote, so the file total
  stays under the cap.
- Data check round 4: `not_contains` over parsed cells/keys now
  folds lookalikes and strips SGR colour codes, so an escaped
  homoglyph/fullwidth/NBSP needle (`"S\u0415CRET"`), a
  colour-split needle, one in a header-only CSV header, or one
  in a JSON wrapper sibling beside `rows` no longer passes;
  claimed `columns` must resolve to distinct actual columns
  (composed+decomposed or `id`+` id ` no longer prove two
  columns on a one-column dataset); `format: "CSV"`/`"ndjson"`
  (case/space-insensitive) is claimable end-to-end, with schema
  parity; a credential column's first bad value is masked for
  every type (nested/list/numeric leaked verbatim); evidence
  suffixes homoglyph/fullwidth twin column names; a
  directory/FIFO/broken symlink at the dataset path fails as
  "not a regular file" with kind recorded, not as missing.
- Lint/explain adversarial round 3: `explain` now describes
  `stdout_not_contains`/`stderr_not_contains` (including the
  truncation-FAIL and lookalike folding), structural `not_static`,
  `column_types` non-null semantics, `captions_burned`/timeouts,
  the operator `--max-age-seconds` ceiling, and identity
  re-verify; known-token-shaped secrets (`sk-…`, `ghp_…`, `AKIA…`)
  in needles/task no longer echo in explain output, and `lint`
  warns before such a claim/bundle is shared. Lint also warns on
  self-compare diff/baseline, loose match bounds
  (`max_mean_diff` ≥ 50 with no tight changed-fraction bound,
  trivial `max_changed_fraction: 1` rescued by
  `same_dimensions`), contradictory contains/not_contains
  needles, and 1–2 character forbidden needles; the freshness
  warning uses each check's effective window, and `REPLACE_ME`
  in `stdout/stderr_not_contains` gates is exempt like
  `not_contains` (lint and strength cap alike).
- Screenshot adversarial round 4: capture errors no longer leak URL
  secrets (`?api_key=`/fragment tokens and the password Chromium
  echoes in its stderr were copied into the failure text, unbounded);
  a crashed Chromium's partial PNG no longer counts as a capture
  (nonzero exit FAILs); a capture timeout kills the whole browser
  process tree instead of orphaning renderer children holding the
  profile; a dangling symlink at the capture destination is replaced
  rather than followed outside the bundle, and a directory
  destination fails as a capture instead of crashing the check;
  viewport area is capped at 100 megapixels (16384×16384 passed every
  per-side cap); the HTTP status probe keeps cookies across redirects
  like Chromium does (a set-cookie → `/app` site probed as
  `final_url /login`); the baseline gate FAILs colour-profile/gamma
  differences like the diff check, records
  `baseline_sampled_dimensions`, and rejects a runtime
  `max_mean_diff: nan`; a planted symlink at the baseline-diff name
  is not followed.
- GitHub Action adversarial round 3: the ffmpeg install is
  best-effort (a self-hosted/container runner without sudo/brew/
  choco previously failed the whole job before verification, even
  for claims with no video checks; now it warns and only
  ffmpeg-needing checks fail); the bundle artifact uploads only on
  a real verdict (exit 0/1 — on exit 2 or an early setup failure it
  previously uploaded whatever stale bundle already sat in
  `bundle-dir`), includes hidden files (dotfile evidence was
  silently dropped by upload-artifact's default, leaving dead
  receipt links), and a glob-shaped `bundle-dir` (`evidence[prod]`,
  newline, leading `!`/`~`) or an invalid `artifact-name` is an
  exit-2 error up front instead of a silently empty artifact or a
  job failure after PASS. Docs recipes fixed alongside: gate
  `continue-on-error` on `exit-code != '0'` (empty output from a
  setup failure previously read as pass), upload SARIF only on
  exit 0/1, least-privilege permissions + `timeout-minutes` in the
  example, workspace-root-relative input paths, matrix-leg
  artifact names, and the fork-PR limits (`url` checks still fetch
  under `no-commands`; SARIF upload needs a writable token).
- Completions + CLI parity round: bash completion offered nothing
  for the positional after `--` (so dash-prefixed claim files never
  completed) or after a word already carrying its value
  (`--bundle=DIR`, `-oFILE`, `-n5`), and offered subcommand flags
  after `--version check`; zsh completed options after `--` and
  suppressed already-used flags the CLI accepts repeating, with
  global flags hardcoded instead of parser-derived; fish helpers
  ignored tokens before the subcommand and missed abbreviations
  when counting positionals. CLI errors now show the subcommand's
  usage for an unknown flag (`check claim.json --jsoon` previously
  showed top-level usage), name a lone unknown top-level flag
  instead of swallowing it into "command required", and suggest
  near misses (`chek` → `check`, `--jsoon` → `--json`, template
  `cod` → `code`); exit code stays 2. Every subcommand `--help`
  now carries examples and its own exit codes, and
  `completions --help` carries the per-shell install paths.
- Piping CLI output into a closed pipe (`showproof check … | head`)
  exits 141 (128+SIGPIPE) quietly instead of a BrokenPipeError
  traceback (or exit 120 from a late flush); documented with the
  other exit codes.
- File check adversarial round 3: `exists: false` combined with
  `sha256`/`contains`/`not_contains`/size bounds/per-check
  `max_age_seconds` is rejected (it PASSed on a missing file with
  every other assertion dropped; claim-level freshness still
  composes). Size is bytes actually read, not `st_size`: procfs
  stats 0 over real content (`max_bytes: 0` PASSed, evidence said
  `"bytes": 0`), and such files are never hash-cached
  (`/proc/uptime` kept a stale cached hash). An unclaimed hash of
  a file over the 256MB identity cap is skipped (`sha256_skipped`
  recorded, size stat-judged) instead of hashing a huge sparse
  file for a bare `min_bytes` claim; a claimed pin always hashes.
  Unreadable files FAIL with evidence intact instead of a bare
  "check errored"; direct-runner type confusion (`exists:
  "false"`, `sha256: ""`, NaN/bool bounds) FAILs like the claim
  layer; symlink evidence names the target kind. MCP builtin
  verifier matches.
- verify-dir adversarial round 3: claim specs are snapshotted at
  discovery, so an earlier claim's command rewriting/deleting a
  later claim (or its included suite) is an exit-2 error under
  every output flag — plain mode used to PASS the weakened spec
  while `--junit` PASSed a deleted claim from its preload. A
  claim appearing/disappearing/changing during the run likewise
  errors instead of being silently skipped or PASSed. The same
  claim under symlink/hardlink aliases runs once (commands no
  longer execute per alias); `*.schema.json` is not discovered
  as a claim; claim-shaped `--bundle`/`--junit`/`--sarif`/
  `--history-file` outputs inside the claims directory are
  refused before anything runs (they poisoned the next run);
  a directory named like a claim errors as "not a regular claim
  file". Combined proof strength is the weakest claim's (with
  per-claim scores in `proof_strength.aggregate`) instead of
  scoring the concatenated checks, and errored claims are
  recorded in history as FAIL instead of leaving only the
  PASSing claims behind.
- pre-commit hook adversarial round 3: consumer `args:` are now
  validated against an allowlist before any claim runs.
  `--dry-run`/`--help`/`-h` (including abbreviations like `--dry`)
  were forwarded to `check` and exited 0 without a verdict, so a
  FAIL claim passed the hook; they are named config errors now, as
  are unknown/ambiguous flags and `--history-file` (the hook never
  records history mid-commit, so it was silently ignored).
  `--bundle`/`--junit`/`--sarif`/`--json` with several staged
  claims are rejected instead of each claim overwriting the
  previous claim's report (a later PASS replaced the FAIL bundle).
  Duplicate claim arguments run once, abbreviated value flags
  (`--max-age 3600`) canonicalise instead of splitting the value
  off as a bogus claim file, and the manifest declares
  `minimum_pre_commit_version: '3.2.0'` (its stage names need it)
  with the stash behaviour documented accurately.
- Doctor adversarial round 3: a banner is no longer proof of
  capability. ffmpeg is probed with `-filters` and ffprobe with
  `-demuxers` (same single spawn, banner on stderr) and must list
  the filters/demuxers the checks use (loudnorm, afftfilt, …;
  mov, matroska, …) — a banner-only shim or an old/minimal build
  is broken, not ready, and `--strict` fails on it. Chromium,
  git, Poppler and slopgone-CLI rows now say "version probe only"
  instead of implying the same proof. The vendored slopgone
  engine is verified by importing it (a partial install is
  broken, not "built in"), and an importable slopgone must have
  its engine submodules on disk. Probes no longer hand
  `SHOWPROOF_CHAIN_KEY` to the suspect PATH binaries they execute.
- Video adversarial round 3: `not_static` now compares edge
  structure in the picture area instead of mean pixel diff, so
  grain, brightness/hue pulsing, ticking timestamps, corner dots
  and animating letterbox bars over one frozen still fail (light
  and overlays are not motion; slow zoom/pan and slideshows still
  count). Alpha is composited before judging everywhere — an
  alpha=0 video's hidden RGB no longer passes blank/not_static/
  frozen/black/visual-change. Multi-stream files judge the
  disposition-default stream players show, consistently across
  spec, frame, freeze, black and motion legs (evidence records
  stream index/count, pixel format, alpha). The blank-sample
  guard covers sub-second clips. Score motion measures the
  centre picture area with a strobe-pulse veto and a grain-proof
  density bar; a sub-second clip fails frozen-frames as
  unverifiable instead of scoring post-ready on unrun legs, and
  NaN/out-of-range measurements fail honestly instead of
  printing nan%/500%.
- End-of-run evidence identity re-verify: a claim whose later
  command check rewrote (or deleted) evidence an earlier
  file-backed check had already judged still PASSED, with a
  receipt sha256 describing bytes that no longer existed (only
  the bundle copy-hash flag hinted at it, outside the verdict).
  After all checks complete, judged evidence identity is now
  re-verified — sha256 where recorded or cheap to record
  (256MB cap), size+mtime+inode above it, absence for
  `exists: false` — and a mismatch flips that one check to
  FAIL. Touch/identical-bytes replaces pass, freshness is not
  re-judged, and the receipt records `identity_reverified`
  with the method actually used.
- Fix loop adversarial round 3: `fix --bundle <claim dir>` no
  longer overwrites evidence named `index.html`/`receipt.json`
  (or the claim/original video under those names) after the
  recheck and reports PASS over it — the bundle path is refused
  up front, before any check runs, matching MCP/`check`; a
  bundle path naming an existing file is a usage error instead
  of a post-fix crash that lost the report, and a bundle write
  failure keeps the re-proof verdict with a `bundle_error` note.
  Fixed-output and fixed-claim names are now reserved atomically
  (O_EXCL), so a symlink planted at `<name>.fixed.mp4` during
  the encode (or a second fix run) cannot redirect ffmpeg onto
  a victim file; placeholders inherit the original's
  permissions, as does the fixed claim (it can carry command
  env secrets, and the report now says so). An engine reporting
  success with no/empty output is a failed fix, not `[FIXED]`;
  a fixed claim that cannot be written reports FAIL with the
  reason instead of crashing. Hardlinked aliases of one video
  are fixed once under all their bounds; included checks'
  `baseline`/`before`/`after`/`cwd` paths are written
  claim-relative in the fixed claim instead of leaking absolute
  home paths, and `$schema` is preserved. A claim file edited
  while fix runs is flagged (`claim_changed_during_fix`): the
  after verdict describes the claim as loaded.
- Evidence bundle adversarial round 3: labelled secrets (Bearer/
  Basic tokens, URL passwords and sensitive query params, env/
  header/api_key evidence values) are now scrubbed from every
  receipt emitter — MCP and explain already did this, the bundle
  did not. Case-insensitive/NFD filename twins (Frame.png vs
  frame.png) no longer merge into one evidence file on macOS/
  Windows; evidence sitting at bundle/index.html (or receipt.json/
  .md) is copied into evidence/ instead of being overwritten by
  the receipt; a blocked bundle output fails before anything is
  written, and receipt files are replaced atomically with
  index.html last. receipt.json records `evidence_sha256` (hash of
  each bundle copy) and flags a copy that no longer matches the
  check's own sha256; non-finite durations/values no longer make
  receipt.json invalid JSON.
- Init/scaffold adversarial round 3: secret-looking content is no
  longer copied into scaffolded claims (an `api_key = sk-live-...`
  document line was pinned as a needle, `password=...` JSON values
  as equals pins); dash-prefixed media artifacts scaffold an
  ffprobe recount ffprobe no longer parses as options; tabbed
  document lines keep verbatim needles instead of failing their
  own artifact; NaN/Infinity/`1e999` JSON, 5000-digit ints, and
  deeply nested JSON are clean scaffold refusals; JSONL renamed
  `.csv` is refused; `--task` rejects line-separator/bidi
  characters (it wrote claims the loader rejects); `init --force`
  onto a read-only claim stays editable, and a parent
  symlink-to-file no longer reports "already exists". Templates
  teach `stdout_not_contains` (code/api test commands) and
  `max_changed_fraction` (web baseline).
- Claim parsing adversarial round 3: claim JSON is now parsed as
  strictly as evidence JSON — `NaN`/`Infinity` constants, `1e999`
  overflow, `1e-999` underflow to zero, and lone surrogates
  (`"\ud800"`, which crashed the runner with a bare
  UnicodeEncodeError) are claim errors, including inside `equals`
  and inline `parse_claim` data. Huge ints (10**400) in `timeout`,
  `min_stdev`, and `max_changed_fraction` crashed validation with
  a bare OverflowError from `math.isfinite`, and huge
  `aspect_ratio`/`min_fps`/`max_fps` crashed the runner's float
  conversion; all are loud claim errors now. YAML block-scalar
  indent digit `0` (`|0`) and YAML floats underflowing to zero
  are errors instead of silent reinterpretations.
- Diff/text/json adversarial round 3: `not_contains` folds
  lookalike spellings (Cyrillic/Greek homoglyphs, fullwidth,
  mathematical bold, circled, small caps, ligatures) and
  variation selectors/default-ignorables no longer split a
  forbidden needle, in the engine and the MCP builtin; the text
  check refuses binary magic, NUL bytes outside a UTF-16/32 BOM,
  and non-UTF-8 bytes (a BOM-less UTF-16 or latin-1 file hid
  forbidden text); private-use/unassigned/filler/blank-Braille
  padding no longer counts toward `min_length`; regex searches
  the search-normalized haystack and a whitespace/invisible-only
  match proves nothing; empty-list and non-string needles fail
  at the runner; diff trivial bounds no longer rescue each other
  (`max_mean_diff: 255` + `max_changed_fraction: 1` passed any
  pair), downscaling is area-averaged (neighbour stride sampling
  missed 25% of pixels inverted), `identical` requires a
  full-size comparison (`sampled_dimensions` recorded), and
  differing PNG colour chunks / JPEG ICC profiles fail a diff
  whose pixels decode the same.
- Git adversarial round 3: an untracked symlink pointing at the
  claim file/bundle/history no longer vanishes from the dirty
  list as a showproof artifact; files shelved in an uninitialized
  submodule directory (invisible to parent status) break
  `clean:true` and are named; skip-worktree + delete without
  sparse checkout is a hidden deletion, not sparse (real sparse
  stays clean, absent files named); filter drivers defined via
  `include.path`/`includeIf` are discovered and neutralized like
  direct local ones; the 50-submodule scan cap sets
  `submodules_truncated` and fails a passing clean/bound as
  unproven; `changed_files` counts distinct paths. The sparse
  flag alone no longer excuses an absent skip-worktree file —
  the actual sparse patterns must exclude it (a hand-set
  `core.sparseCheckout=true` with no patterns, or patterns that
  include the file, is a hidden deletion); exotic local filter
  names (`evil+1`, `-evil`, `evil:1`) are neutralized like plain
  ones and a name containing `=` fails closed instead of running
  status; repo config `log.showSignature`/`gpg.program`,
  `trace2` targets, and `core.trustctime=false` can no longer
  execute code, write files, or hide a same-size edit.
- History/chain/badge/watch adversarial round 3: badge `-o` no
  longer follows a planted symlink into an unprotected file
  (README) or hangs on a FIFO (no-follow writer, like junit/sarif),
  carries the checked date in its SVG title so a stale badge shows
  its age, and caps `--label` at 1000 chars; a planted `.showproof`
  directory symlink no longer redirects the default history append
  (and the open is `O_NOFOLLOW`), a lone surrogate in a claim task
  no longer crashes history recording into an exit-2, and appending
  onto a corrupt tail warns instead of raising; `sig: null` chain
  malleability now verifies BROKEN; `--fail-on-regression` exits 1
  when the latest recorded verdict is FAIL (added/still-failing
  check), not just on a diff regression; watch stops re-running
  (with a printed warning) when evidence changes during 3
  consecutive runs instead of re-executing a self-rewriting check
  forever.
- MCP adversarial round 3: `showproof_check`/`showproof_fix`
  report outputs (`sarif`/`junit`/`outdir` bundle) can no longer
  overwrite the claim, the evidence it names, the history file, or
  each other -- refused before any check runs, like the CLI guard
  (previously `sarif=<claim>` destroyed the claim and still
  PASSed). Check/fix results scrub labelled credentials and bare
  claim env/header and server-env credential values, matching
  lint/explain. The builtin fallback verifier's file check now
  searches decoded, search-normalized text (UTF-16/CRLF/decomposed
  accents no longer hide a forbidden needle), `exists: false`
  means nothing at the path, NaN/inf/bool bounds fail, and the
  fallback claim loader rejects NaN/Infinity/1e999 JSON numbers.
- Audio adversarial round 3: a lone audible hit in the final
  ~50ms no longer fails as "inaudible" (the audible-band FFT
  branch is end-padded and dilution-corrected); quiet audible
  content under a loud ultrasonic tone is sound again, while
  10ms ultrasonic bursts are now measured instead of skipped;
  audio starting at t=5 in a 7s container is 2s of audio for
  duration bounds and taste windows (start offset recorded);
  loud sub-400ms/LFE-only audio fails LUFS bounds as
  unmeasurable instead of passing `max_lufs` at -inf; a known
  audio extension must match the actual container/codec (WAV
  named `.mp3` fails); taste windows stream instead of holding
  the whole band decode in RAM.
- Fresh-eyes UX round: missing-evidence paths under a dot-directory
  (`.github/`, `.showproof/`, `.venv/`) are no longer mangled in
  receipts (`proj.github/x`); typo'd check types, fields, and
  top-level names suggest the likely intent ("did you mean
  'checks'?"), a claim whose checks hide under a typo names the
  typo, and a check with no `type` says so instead of "unknown
  check type None"; `explain` ends with the copy-pasteable
  `showproof check <that file>` command, `lint` counts its
  `[error]` lines as errors, and `--help` (top, `check`, `init`)
  shows examples and exit codes with every flag/positional
  documented. README before/after proof-strength corrected to the
  real 59/100 (moderate).
- Packaging adversarial round 3 (`install.sh`): a symlinked
  installer now installs the checkout it points at instead of the
  symlink's directory; a stale `VIRTUAL_ENV` (venv deleted after
  activation) no longer drops `--user` and aims pip at the system
  Python, and conda envs install into the env like venvs; running
  outside a checkout and `--from-pypi` failures say so instead of
  always blaming PEP 668.
- Command adversarial round 3: test counts hidden behind
  terminal erase/cursor sequences (`999<erase> passed in 0.1s`)
  no longer credit invisible tests; a cargo result line printed
  by a test is no longer summed with the real binaries (results
  must add up to their `running N tests` header, anchored full
  shape, ok/FAILED agreeing with the failed count); summaries
  printing a category twice are rejected instead of summed;
  mocha categories combine only within the adjacent summary
  block; unittest expected failures count as skipped, not
  failed (an OK run failed the bounds gate before); pytest
  `rerun`/`subtests` summaries parse (failed subtests count as
  failures). Shell pipeline semantics (no pipefail, exit is the
  last command's) and negative signal exit codes are documented
  and pinned by tests.
- Document adversarial round 3: PDF optional-content layers turned
  off in the default configuration no longer count in the minimal
  parser (marked content, OCMD policies, visibility expressions,
  form/image `/OC`), and graphics state set inside an off layer no
  longer leaks past it to hide visible text; text covered by a
  later opaque image, polygon fill, extended shading, or
  form-XObject rectangle is excluded like rectangle cover (proof
  boxes are clip-intersected, so long needles past the page edge
  can be proven covered). DOCX first-page headers without
  `w:titlePg`, even-page headers without `w:evenAndOddHeaders`,
  and footnotes referenced only from deleted/hidden runs no
  longer count; a UTF-16/32 DOCTYPE in an Office XML part is
  refused instead of expanding entities into the text. XLSX
  `[White]`/`[Color n]` number-format colours are the cell
  foreground, zero-height rows / zero-width columns are hidden,
  boolean cells read as TRUE/FALSE, and error cells must carry a
  real error code. A PDF/zip/image wearing a `.md`/`.txt`
  extension fails as binary content.
- Web adversarial round 3: credential echoes are scrubbed from url
  receipts beyond the whole header value — the Bearer token part,
  Cookie pair values, the Basic password, URL userinfo/query
  secrets, redirect-minted credentials, and `Set-Cookie` values a
  server prints into its own body or redirect target (scrubbing now
  runs before excerpt truncation, so a secret straddling the
  boundary no longer leaks its prefix). Body decoding sniffs like a
  browser: a UTF-16/32/8 byte-order mark outranks the header
  charset and an HTML `<meta charset>` is prescanned when the
  header names none (both previously decoded to mojibake that
  `not_contains` passed over). Conflicting duplicate `Location` /
  `Content-Type` headers fail closed instead of silently judging
  the first; `contains`/`not_contains` on 304/1xx responses fail as
  unverifiable instead of passing vacuously; the method is
  case-normalized (`head` fetched a body while judged as HEAD) and
  `CONNECT` is refused; evidence records method and wire
  `body_bytes_read`.
- Data adversarial round 3: a forbidden needle split by a
  zero-width character inside a JSON/JSONL string cell no longer
  evades `not_contains` (the ASCII fast-skip trusted the raw
  value while normalization removes the invisible character, and
  the raw text only holds the `\u200b` escape), and the
  per-cell/per-needle scan that took ~14s on 20k rows x 200
  needles now normalizes once and caches per distinct string
  (~0.7s). Invisible/control/ANSI-only cells are null (they
  proved `no_nulls_in` and a `string` column before), a null
  spelling padded with invisible characters (`N\u200bULL`) is
  null, invisible-only CSV headers/JSON keys fail as empty
  column names, and a zero-width line no longer pads a
  one-column CSV. Evidence column names escape non-printable
  characters (`id\u200b` no longer reads as a second `id`) and
  composed/decomposed duplicates are suffixed. Lone surrogates
  in JSON strings are invalid (consumers disagree on the value),
  and a `date` offset of `+05:60` fails instead of normalizing
  to `+06:00`.
- CI/Action adversarial round 2: `--junit`/`--sarif`/`--bundle`
  outputs can no longer overwrite the claim, the evidence it
  names, the history file, bundle files, or each other (exit 2
  before any check runs; badge output already had this guard).
  Planted symlinks at report paths are replaced, not followed,
  and a FIFO report path errors instead of hanging the job.
  Claim/evidence filenames and detail text can no longer forge
  GitHub workflow commands (`::error::` at a line start) or repaint
  CI logs with ESC sequences. JUnit XML stays well-formed with
  control characters in task/name/detail, and a lone-surrogate
  task no longer crashes bundle/junit/summary writes (a PASS
  claim exited 2 in the action). Summary markdown escapes
  backticks/controls. Pre-commit: dash-prefixed claim filenames
  are checked instead of forwarded as flags, a value-less
  `--bundle` no longer silently eats the first claim filename,
  and the hook matches `CLAIM.JSON` and symlinked claims. CI now
  runs `pre-commit validate-manifest`; integrations docs explain
  `continue-on-error` + outputs.
- Lint/explain round 2: explain/lint/strength output no longer
  echoes labelled credentials (URL userinfo and `?api_key=`/
  `#access_token=` parameters, `Authorization: Bearer ...`,
  `API_KEY=...` in commands, env/header values — names only);
  explain now describes document/data checks (previously
  "unknown type"), engine defaults (command/url/screenshot
  timeouts, viewport, 2xx screenshot status, baseline bound,
  min_rows), safe-mode blocks (command, `chromium_path`,
  screenshot url+path), dead assertions beside `exists: false`,
  git `clean: false`, and per-check origin for included suites.
  Lint warns on dangerous commands (`rm -rf`, `curl | sh`,
  `git clean -f`/`reset --hard`/`push --force`),
  `chromium_path`, a claim setting `SHOWPROOF_CHAIN_KEY`,
  `clean: false`, content-free document/data checks,
  absence-only checks propped up by `exists: true`, a sha256 pin
  with no freshness on its own check, and audio bounds too wide
  to exclude anything. Strength: any-only regexes
  (`[\s\S]{100,}`) and trivial audio bounds earn no content
  specificity; invisible/whitespace-padded and boilerplate
  needles are discounted; the needle registry indexes one gram
  size (huge-claim lint roughly 2x faster).
- Image/screenshot round 3: capture-only screenshot fields
  (viewport/wait_ms/timeout/chromium_path) on an existing file
  are rejected instead of silently ignored (a mobile-viewport
  claim passed on a desktop file), as are baseline bounds
  without a baseline; new screenshot `max_changed_fraction`
  baseline bound catches a small modal/banner the mean diff
  cannot see; a known image extension must match the actual
  format (PNG named `.jpg` fails image/screenshot/baseline/diff,
  capture destinations must be `.png`); animated files are not
  screenshots or baselines; SVGs with script/handlers/external
  references fail (decoder pixels != browser rendering, bundle
  copy would run/fetch it); `wait_ms`/`timeout` are recorded.
- Freshness round: the operator's `--max-age-seconds` / MCP
  `max_age_seconds` is now a ceiling that tightens every
  file-backed check strictest-wins — before, it only replaced the
  claim-level default, so a loose per-check limit in the claim
  out-voted the operator and stale evidence PASSed. A
  several-hundred-digit `max_age_seconds` integer is a claim/usage
  error instead of an `OverflowError` traceback; the MCP builtin
  fallback fails closed on claim-level freshness instead of
  silently dropping it and PASSing stale evidence; future mtimes
  inside the clock-skew allowance record a negative `age_seconds`
  instead of a clamped 0; a diff against itself reports its stale
  file once.
- Diff/text/json adversarial round: image diff is colour-aware
  (max of luma and mean channel diff — an isoluminant red/green
  swap no longer reads identical), compares at the larger side's
  sampled size (a thumbnail reference cannot hide detail),
  `identical` requires the same dimensions, `same_dimensions:
  false` asserts difference, trivial bounds (`max_mean_diff:
  255` alone, min bounds of 0, screenshot baseline 255) are
  rejected, a min bound alone no longer collides with the
  default match bound, blank-vs-blank matches fail, diff
  evidence images are named per input pair so checks cannot
  overwrite each other, and new `max/min_changed_fraction`
  bounds catch small-region changes a mean cannot see. Text:
  blank/invisible-only files fail, `min_length` counts
  grapheme-ish content characters (combining, invisible, and
  NUL padding do not count), substring search strips invisible
  format characters so `not_contains` cannot be evaded with a
  zero-width character, and regex matching is NFC-normalized.
  Json: numbers underflowing to zero (`1e-999`) are rejected,
  a bare check on `null`/`{}`/`[]`/`""` fails as a stub, and
  string `contains` normalizes like text search. The MCP
  builtin verifier now matches the engine on all of the above
  (deep bool-strict equality, strict parsing, escaped-dot
  keys). Changed-during-check guards no longer include ctime,
  which bumps spontaneously on overlay/btrfs and false-failed
  stable evidence.
- Scaffold/init round 2: a frozen textured frame looped as video
  no longer scaffolds a 99/100 PASS (new absolute `not_static`
  video gate, also in the video template); a click padded with
  silence fails scaffolded audio (`max_silence_ratio` ceiling);
  all-null datasets and all-empty JSON objects are refused, and
  text/data/json/document scaffolds carry a `not_contains:
  REPLACE_ME` gate (new `not_contains` on `data`/`json` checks,
  parsed values included so unicode escapes cannot hide it;
  lint/strength no longer cap a claim for carrying the gate);
  HTML-comment/`display:none` markdown no longer pins hidden lines
  as document needles. `init` never writes through a symlink claim
  path, refuses FIFO/device claim paths instead of hanging, and
  refuses the artifact under hardlink/symlinked-parent aliases;
  claim writes are atomic (same-directory temp + link/replace).
- Parallel round 2 (`--jobs` adversarial): evidence swapped
  mid-check by a sibling command FAILs instead of composing a PASS
  from two versions; loudness/video-leg/motion-arc caches no longer
  key at store time (a swapped-in file inherited the old file's
  measurement and fake-passed); concurrent first history appends no
  longer fork the hash chain; a command registering after Ctrl-C
  terminated the run is killed instead of hanging the join; two
  concurrent runs of one claim write separate generated evidence
  (`-r2` siblings) and bundle copies publish atomically without
  following planted symlinks; a runner raising `SystemExit` fails
  only its own check; CLI `--jobs` rejects `int()` spellings like
  `1_0`/`+2`/non-ASCII digits; audio taste evidence key order is
  deterministic.
- Doctor honesty round 2: a version banner must now name the tool
  immediately followed by a version-shaped number — error prose
  exiting 0 (`ffmpeg: error loading libavcodec.so.60`, `ffmpeg is
  not installed; try version 7`) counted as ready before. Doctor
  also probes `pdftotext`/`pdfinfo` (Poppler, optional): a broken
  pdftotext is worse than a missing one (its PDF rejection is
  final), yet doctor reported "All tools ready" without listing
  it; `--strict` now requires Poppler too. A
  `SHOWPROOF_CHROMIUM`/`CHROME_PATH` pointing at nothing is named
  as ignored instead of silently skipped, and install hints match
  the OS (no `apt` on macOS, no `brew` on Windows).
- Git check round 2: `.git/info/grafts` can no longer forge
  `contains_commit` ancestry; assume-unchanged/skip-worktree edits
  inside submodules break the parent's `clean: true` (submodule
  ignored files are named with their prefix, uninitialized
  submodules recorded); `core.ignorecase=true` on Linux cannot
  hide case-twin files and repo config cannot redirect the
  worktree or make status execute a locally-defined clean filter;
  git timeouts and dubious-ownership refusals FAIL classified with
  evidence instead of crashing/mislabeling. Receipts now also
  record upstream ahead/behind (committed ≠ pushed), tags at
  HEAD, head subject, commit count, shallow, sparse-checkout, and
  linked-worktree/superproject markers.
- Audio-taste onset detection over beds: sharp tonal ticks
  standing 4-5 dB over a steady hum band now count (CFAR floor
  4 dB with a >=3.5 dB one-window rise), a steady last second
  overrides a MAD history contaminated by an earlier loud
  event, and periodic hits 0.4s apart are no longer swallowed
  by the per-band refractory. Bed-only controls gain no
  phantom onsets; silence and dense-SFX density verdicts are
  unchanged.
- Fix loop round 3: a quiet recording whose container outlasts
  its audio (VFR concat) no longer reads as dead air and gets cut
  to a stub; the fixed claim no longer repoints non-video checks
  (sha256/contains/min_bytes) onto the re-encode — they keep
  judging the original bytes, so passing pins survive and sizes
  cannot be satisfied by a bigger fixed file; reframe sizes
  itself to the claim (exact pin, aspect inside dimension caps)
  instead of preserving framing past a reachable size; audio-only
  fix converts to claimed sample-rate/channels pins like the
  video path; a strict claimed true-peak bound gets a limiter
  after loudnorm (dynamic mode overshot it on sparse transients);
  no-audio, fps-pin, and un-tonemappable-HDR cases are noted
  instead of reading as near-misses.
- Command check round 3: the inherited `SHOWPROOF_CHAIN_KEY` is
  withheld from command children (a claim command could print the
  history-signing secret into the shared receipt); setsid/
  double-fork daemons no longer outlive a PASS or a timeout
  (descendant snapshots plus an injected `SHOWPROOF_CMD_TOKEN`
  found via `/proc`, pid-reuse checked); summary parsing of a
  16MB output flood no longer stalls the verifier for tens of
  seconds; `stdout_contains`/`stderr_contains` search the stream
  tail beyond the 16MB head cap and match across CRLF, unicode
  composition, and colour codes; shell exit 126/127 failures say
  the command never ran, and a missing shebang interpreter is
  named. Test-count bounds now also read dotnet, phpunit, and
  rspec summaries (parts must add up; `go test`'s count-free
  summary still cannot verify bounds).
- Web checks round 3: a redirect loop / hop overflow / redirect to
  `file:` no longer passes as `expect_status: 302` while following
  redirects, and an https→http downgrade redirect fails (url and
  screenshot) instead of proving the https site with plaintext;
  redirect chains are recorded. CamelCase credential headers
  (`AuthToken`, `SessionId`, …) are stripped cross-origin like
  `Authorization`, hop-by-hop headers (`Host` above all) are never
  copied to a redirect target, HEAD/307/308 keep their method
  through redirects, backslash redirect targets and URLs are
  refused (browser and urllib fetch different origins), and
  session cookies set on a redirect are carried to its target
  (domain-scoped, merged with a claim `Cookie` header). Repeated
  `Content-Encoding` headers decode every layer, encoding stacks
  over 4 layers fail instead of CPU-bombing, `unicode_escape`/
  `utf-7` charsets no longer transform the body into a match, and
  incomplete/conflicting `Content-Length` or non-chunked
  `Transfer-Encoding` framing fails as unverifiable instead of
  judging a partial body. Sensitive query/fragment parameters
  (`?api_key=`, `#access_token=`) and credentials a server echoes
  into its body are redacted from receipts; unicode hosts/paths
  fetch via IDNA/percent-encoding; port 0 is rejected; 103 Early
  Hints is skipped to the real response; the screenshot probe and
  header-drip fetches honour the total deadline down to the
  socket.
- Data check round 3: whitespace-only CSV lines no longer count
  as rows (a header plus spaces passed the default `min_rows`),
  rows stream into stats instead of being retained (~230MB RSS
  for 1M tiny rows), over-cap files are rejected without hashing
  them, evidence column names are length/control bounded,
  assertion failures are capped, empty JSON keys and non-list
  wrapper siblings fail, and a date carrying an offset but no
  time (`2026-01-02Z`) no longer proves `date`.
- Claim parsing round 2: a >4300-digit JSON integer and a huge
  YAML hex integer are claim errors instead of bare crashes (the
  latter later killed report serialization); `claim`/`id`/`agent`
  metadata can no longer forge verdict lines with newlines/ANSI
  (only `task` was guarded) and `$schema`/`fixed_from` must be
  strings; screenshot `url: ""` beside a path no longer silently
  becomes an existing-file check; every `timeout` is capped at
  86,400s and needle lists at 1,000; inline claim data is
  depth/node capped like YAML; YAML indentation rejects NBSP and
  other invisible whitespace; long YAML tokens, 10k-check
  strength/lint, and long needles are no longer quadratic; the
  MCP builtin fallback now mirrors engine extension semantics,
  refuses FIFOs/fd claim paths, and rebases screenshot
  baseline/chromium/file: URLs; `claim.schema.json` matches the
  engine again (top-level nulls, caps, ECMA-valid patterns).
- Proof-strength calibration: padding no longer inflates the
  score. Coverage is substance-weighted (existence-only/echo/
  `not_contains` checks count a fraction, content facets cap at
  two for diversity), the same test runner re-run under different
  flags (and grep needles split on one file) collapses to one
  check, specificity contributions decay after the third group,
  a pile of trivial pins with freshness is capped weak, visual
  credit scales with asserted dimensions (1x1/dimension-free
  images earn little; baseline diffs earn more), and unfilled
  `REPLACE_ME` scaffolds are capped weak. Honest thorough claims
  are unchanged in grade; documented example strengths refreshed
  (91/98/97/91, demo 98).
- Absolute-path leaks in receipts/evidence: every emitter now
  applies one redaction rule — paths inside the working directory
  are shown cwd-relative, paths outside it degrade to the bare
  file name (directories to a placeholder), and copied bundle
  evidence is named by its bundle-relative path. This covers the
  bundle (`receipt.json`/`receipt.md`/`index.html`, including
  paths embedded in task/name/detail text and `evidence_map`
  keys), `--json`, JUnit, GitHub summary, `--markdown`, terminal
  verdict, SARIF messages and escaping-relative locations,
  `history.jsonl` claim/task/check names (trend/`--claim`
  matching now uses the same display form, so absolute filters
  still match), MCP tool results and errors, explain/lint,
  dry-run, fix reports, badge snippet, and CLI error messages.
  Previously several of these emitted `/home/<user>/...` verbatim
  (tracked examples scrubbed; self-proof bundle regenerates
  clean). No opt-out: relative path + claim location identifies
  the artifact. Python API: `display_path`, `redact_paths`,
  `redact_text`.
- Document check: invisible DOCX/XLSX text no longer counts.
  White-on-white (and any foreground near-identical to its
  effective background — highlight, run/paragraph/cell shading,
  page background, or XLSX cell fill), font size 0, and fully
  transparent XLSX font colours are excluded from extracted text,
  with the excluded character count recorded as
  `invisible_text_excluded`. Conservative by design: theme/indexed
  colours resolve through the theme part/palette when present,
  and unresolvable or automatic colours, unknown backgrounds
  (pattern shading, a drawing in the paragraph, a table style
  that may shade the cell, conditional formatting), and any
  ambiguity count the text, so legitimate white-on-dark is never
  failed on a guess.
- Document check: invisible PDF text no longer counts either.
  Render mode 3/7, white-on-white (any fill/stroke colour
  near-identical to the background painted under the text),
  alpha 0, font size 0 and other singular text transforms, text
  fully outside the clip/CropBox, `/ActualText` over invisible
  glyphs, and text fully covered by a later opaque rectangle are
  excluded, recorded as `invisible_text_excluded`. pdftotext
  prints all of those, so its output is cross-checked against a
  content-stream scan and invisible strings are removed only when
  provably safe (visible page `/Contents`, decodable font
  encodings including `/ToUnicode`, no visible duplicate);
  object-stream/encrypted PDFs and unprovable encodings keep the
  pdftotext text, and tiny-but-nonzero type, pattern/shading/image
  backgrounds, and partial cover count the text.
- Video/audio checks (adversarial round 2): a fully static video no
  longer scores 0% frozen (`freezedetect` emits no `freeze_end` at
  EOF; the open segment now closes at container duration), and
  temporal grain over a static frame no longer fakes motion (the
  global motion leg now uses a blurred-frame diff that grain
  collapses under; static+grain sfx score 91 -> 77). Cover art
  (`attached_pic`) no longer satisfies the `video` check, its
  90000Hz timebase no longer reads as fps, anamorphic SAR counts in
  aspect and score format (coded 9:16 SAR 2:1 displays landscape),
  the picture must cover the container (late-start/early-end video
  stream under long audio fails), blank-frame sampling moved to
  seven irregular points (snapped to the frame grid and deduped
  at low fps, so a real 1s video no longer fails sampling when
  the last fraction lands past the final frame start), and
  evidence frames map the measured stream. Audio: ultrasonic/infrasonic-only energy now fails
  `not_silent` (audible-band mean + mono fold-down peak recorded;
  LFE/short/bright controls still pass).
- Image/screenshot checks (adversarial round 2): near-blank evidence
  no longer passes on stdev alone — a 245->255 gradient, +-4 noise,
  white-on-248, tint halves, a single pixel in 100x100, and a lone
  spinner ring in a screenshot all FAIL the not-blank gate (channel
  range <= 16 or under 0.05% visibly-different pixels; both recorded
  as evidence). Header dimensions must match the decoded stream (a
  WebP VP8X canvas claiming 1920x1080 around a 64x64 frame passed
  `min_width: 1920`); first EXIF/SOF/TIFF-IFD wins where a file
  repeats them (a second EXIF flipped reported display dimensions
  away from the decoder, a TIFF thumbnail IFD overwrote the main
  dimensions); an SVG full of unclosed comments no longer takes
  ~19s in the header parser. Screenshot capture over the baseline
  (or the `file:` source page) is refused instead of overwriting it
  and diffing the shot against itself; baseline == screenshot and
  diff before == after FAIL as trivial; diff/baseline-diff evidence
  images never overwrite their inputs; a capture whose pixels are
  not the claimed viewport FAILS.
- Packaging/CI (adversarial round 2): `install.sh` always failed
  inside a venv — the setup the README recommends — because pip
  refuses `--user` there; it now installs into the active venv and
  explains PEP 668 on failure. The sdist shipped the demo's local
  verdict history (`examples/demo/.showproof/history.jsonl`, via the
  examples `*.jsonl` pattern); MANIFEST.in prunes it, ships tests
  explicitly instead of via setuptools' `test*.py` default, and
  covers YAML example claims. `.gitignore` now ignores verdict
  history/evidence bundles at any depth plus `.venv/`/`.env`. CI
  gained a packaging job (build sdist+wheel, `twine check`, sdist
  leak grep, clean-venv wheel install run from another directory),
  guards the fresh-checkout `verify-dir examples` promise, and runs
  Python 3.14 (classifier added to match); the release workflow
  installs and runs the wheel before anything is published.
- Audio onset detector: smooth bed swells (wind/flutter/water
  following visible motion) registered as onset pairs ~0.2s
  apart, inflating the count `max_events_per_second` judges
  (junk-11 one kite: 18 onsets for 11 discrete events). A
  candidate within 0.5s of the previous, rising <6 dB over the
  previous window with no >2 dB envelope dip, is now a swell
  continuation — suppressed and reported as
  `swell_continuations` evidence, extending the refractory so a
  swell counts once; sharp >=10 dB hits break through, and one
  landing right after a soft swell start merges into it retimed
  to the hit. Calibration: junk-11 18->14, junk-03 15->14,
  junk-04 25->24, junk-05 14->13, junk-06 14->12; junk-01/02/
  07/08/09 unchanged, no discrete event lost.
- Code claims round 2 (`command`/`git`/`file`/`text`): test-count
  bounds credited a jest/cargo-shaped line PRINTED by a test over
  the real later pytest summary (format precedence, not position)
  — the last summary now wins by position, disagreeing
  stdout/stderr summaries FAIL as ambiguous, truncated output
  cannot verify bounds, and jest/vitest summaries whose parts do
  not sum to their total are ignored. `file exists: false` passed
  over a directory/FIFO/broken symlink; it now requires nothing
  at the path (evidence records `kind`), and a file swapped
  mid-check FAILs instead of passing size/hash/contains on
  different versions. CRLF no longer hides forbidden text:
  `contains`/`not_contains`/`regex` match line-ending-normalized
  text. Git receipts name ignored paths (`ignored_files`), so
  work hidden via `.git/info/exclude` is visible even though
  ignored is not dirty.
- Documents + data round 2: a blank DOCX no longer proves
  `min_pages`/`not_contains` from `app.xml` metadata alone, and
  `not_contains` on a document with no extractable text (scanned
  PDF) FAILs as unproven instead of passing vacuously. The minimal
  PDF parser no longer counts orphan content streams no page
  references (the all-streams fallback is only for object-stream
  PDFs). XLSX number formats hide by section/value (`;;0`, `0;;`,
  `[<=100];0`), not only all-empty `;;;`. Foreign-namespace XML
  elements no longer pose as Word/Excel markup, DOCX vanish via
  `docDefaults`/default styles hides runs, and ambiguous Office
  packages (duplicate relationship/style/note/sheet/cell
  identities, two `officeDocument` parts) are refused. JSON
  `exists` without `key`, and `exists: false` combined with
  `equals`/`contains`, are claim errors instead of vacuous passes;
  CSV files containing NUL bytes FAIL as binary, not datasets.
- Web round 2 (`url`/`screenshot`): sensitive headers
  (`Authorization`, `Cookie`, API-key/token/secret/session headers)
  are stripped when a redirect crosses origins instead of leaking to
  the redirect target (same-origin redirects keep them); URL
  userinfo is sent as Basic auth — urllib alone put it in the Host
  header and the request died — and is redacted from evidence,
  failures, check names, `final_url`, and `Location`. A screenshot
  probe ending in 3xx (redirect loop / missing `Location`) or any
  non-2xx now FAILs unless `expect_status` claims it, a `file://`
  screenshot of a missing/non-regular file FAILs, `expect_status`
  on `file://` is rejected as unverifiable, and scheme-only URLs
  (`http:evil`) are rejected, and relative `file:page.html`
  resolves against the claim/suite dir instead of the process cwd. Truncated/corrupt
  gzip/deflate bodies are decode errors instead of partial bodies
  judged as whole, and concatenated gzip members are fully decoded.
  Header names must be HTTP tokens, values control-free, duplicates
  (case-insensitive) and framing headers rejected; web URLs must
  name a host with a valid port and no whitespace/control chars;
  viewport (≤16384) and `wait_ms` (≤600000) are capped, and
  `capture_url` rejects non-integer dimensions / non-finite timeout
  instead of crashing or hanging.
- `doctor` no longer calls a fake/broken tool ready: the version
  probe must exit 0 and print that tool's banner with a version
  number (empty stubs, wrong binaries, nonzero exits, hangs,
  output floods, undecodable bytes, and unexecutable shims report
  `broken`, and `--strict` fails on them). Banners are sanitized
  against terminal-escape/bidi forgery, probe output is capped and
  stdin is /dev/null, empty PATH entries no longer resolve tools
  from the current directory (doctor or Chromium discovery), a
  broken `slopgone` CLI / cwd copy / unimportable spec falls back
  to the vendored engine instead of posing as the install, and one
  probe blowing up cannot take the whole report down.
- Example 02 is self-contained: its render and frame now live in
  `examples/video-task/` instead of a sibling project's checkout, so
  `showproof verify-dir examples` PASSes in a fresh clone. Example 03
  serves over HTTP on an OS-assigned port instead of fixed
  localhost:8137 + `curl`, so a busy port no longer flakes it.
- `document` check hardening: PDF metadata/XMP no longer counts as
  page text in the minimal parser (content streams only, fake
  `/Type /Page` strings cannot inflate page counts, truncated PDFs
  are rejected, and a pdftotext rejection is final instead of falling
  back to the weaker parser); deleted DOCX revisions and field codes
  do not count, split runs join correctly; XLSX counts only cell
  values (unused shared strings and hidden sheets excluded); corrupt
  XML, duplicate parts, DOCTYPE entities, and empty documents FAIL
  instead of reading as empty-but-passing; zip/flate/text size caps
  reject bomb-like documents by name instead of OOM-ing or
  truncating. UTF-16 text documents are honoured via their BOM.
  Round 2: the minimal PDF parser only reads the latest object
  definitions (superseded incremental revisions excluded), skips
  stream bodies by length so embedded-file fake objects cannot pose
  as pages/content, honours declared stream filters
  (Flate/ASCII85/ASCIIHex/RunLength; filter lies are corrupt),
  tokenizes hex strings/TJ word gaps/ActualText/invoked Form
  XObjects in order, and refuses encrypted PDFs; DOCX reads the
  package's real main part, excludes vanish runs (direct or via
  style), mc:Fallback, moved-from ranges, ruby text, and orphan
  header/footnote parts; XLSX reads the real workbook part and
  excludes hidden rows/columns, phonetic guides, and `;;;`-format
  cells, refusing unmappable hidden sheets. Huge page counts, deep
  XML nesting, and DOCTYPEs padded past a head check no longer
  crash or slip through.
- Web checks: drip-feed responses hit the timeout instead of hanging,
  gzip/deflate bodies and declared charsets decode correctly, a
  HEAD-style empty body cannot pass a `contains`, and screenshots of
  unreachable or error-status URLs FAIL (Chromium's own error page
  is not blank, and is not proof).
- `data`/`json`/`text`: BOM and UTF-16 exports read correctly, CSV
  quoted newlines/commas, all-null rows, empty headers, and huge
  fields handled; strict JSON rejects duplicate keys, NaN/Infinity,
  and overflow, and `equals` no longer treats `true` as `1` at any
  depth.
- `git`/`diff` clean-tree bypasses closed: an untracked file named
  to impersonate the claim/bundle/history exclusion, assume-unchanged
  and skip-worktree bits, ignored submodules, replace grafts, and
  inherited `GIT_DIR`-style environment no longer hide a dirty tree.
- Video/`fix` edge cases (~20): dispatch follows stream content, not
  the file extension (a video named `.mp3` is not loudnormed into
  audio-only); extra audio tracks and subtitle streams are reported
  instead of silently dropped; loudnorm targets the claim's LUFS
  bounds; caption sidecars parse overlapping cues, VTT settings, and
  empty files; HDR sources are tone-mapped and reported; silent,
  mono, no-audio, 60fps, and unicode/space paths no longer crash
  the fix loop. Audio onset detection no longer double-counts a
  decaying thump/bell (19 real sounds, not 29).
- Evidence bundle: claim/evidence text is HTML-escaped (no XSS via
  task or check names), symlinked or colliding evidence names cannot
  escape or overwrite the bundle, absolute paths are redacted from
  the report, huge images are capped, and broken evidence paths
  degrade to a named failure instead of crashing the bundle.
- CI: the smoke job could never pass (it verified claims whose
  evidence CI never produced) — it now builds its evidence first.
  CLI: conflicting output formats, non-finite or negative numeric
  flags, and empty-string flag values are usage errors (exit 2),
  not silent passes or tracebacks.
- Adversarial rounds over the remaining surfaces, each pinned by
  tests: `image` (fully transparent PNGs no longer pass not-blank
  on invisible RGB, EXIF orientation, truncated/animated/SVG and
  huge-dimension inputs handled); `command` execution (stdin no
  longer inherited from the verifier, timeout/Ctrl-C kill the whole
  process tree instead of orphaning grandchildren, environment and
  cwd tricks closed); `watch` (changes during a run are not lost,
  debounce/settle, no CPU spin, no secret leakage in output);
  shell completions verified per-subcommand against the real CLI;
  `include` composition (symlink/hardlink cycle aliases, path
  rebasing for baseline/`file:`/Windows/`chromium_path`, freshness
  composition, huge include trees); `audio` defects (DC offset and
  all-NaN audio no longer pass as loud, truncated/antiphase inputs,
  `max_true_peak_db`/`max_dc_offset` bounds); history/badge
  (corrupt or huge history cannot crash, lie, or inject
  terminal/markup into the log or the badge SVG); parallel
  `--jobs` and sequential bundles no longer overwrite same-basename
  evidence, and Ctrl-C leaves no half-written verdict. Tool lookup
  everywhere goes through one safe PATH resolver (no cwd shims).
- `fix` round 2: reframing respects max-dimension/aspect pins,
  loudness bounds intersect across checks, a silence cut that would
  break `min_duration` is gated on the exact kept-duration estimate,
  sample rate is preserved, odd dimensions and anamorphic SAR no
  longer crash or squash, loudnorm reads the right audio track,
  24-bit WAV/Opus are not truncated, fixed outputs never overwrite
  user files or write through symlinks (numbered free name), and
  silent-stream/alpha/rotation/codec-pin loss is reported.
- Audio-taste detection calibration: onset detection gained
  spectral/CFAR legs so quiet event-tied sounds over a bed are
  counted without inventing phantoms, and the end-spike baseline
  no longer reads one ordinary tail event over sparse SFX as a
  forced finale. Combined decode makes junk-claim verification
  faster (~28s → ~18s for the set).

### Security
- Safe-mode network scope: `--no-commands` (MCP `no_commands:
  true`, builtin fallback included) no longer fetches internal
  addresses. A `url` check in safe mode may fetch only public
  addresses — loopback/private/CGNAT/link-local (including
  169.254.169.254 cloud metadata)/multicast/reserved targets
  FAIL as `blocked by --no-commands` without connecting, whether
  named literally (inet_aton spellings and v4-mapped/NAT64 forms
  included), resolved via DNS (one non-public answer blocks the
  name), or reached by redirect (every hop re-validated). The
  connection is pinned to the validated address (Host/SNI/cert
  hostname unchanged), so DNS rebinding cannot swap the target
  between validation and connect, and environment proxies are
  ignored in safe mode. Screenshot `url` capture is blocked
  outright in safe mode (Chromium's subresource/redirect/
  `file://` fetches cannot be confined to public addresses;
  a screenshot of an existing file still runs). `--dry-run
  --no-commands` flags statically non-public url targets and
  screenshot url capture; hostnames resolving private are
  blocked at connect time (dry-run does no DNS). Without safe
  mode nothing changes — localhost dev servers remain a
  legitimate url-check target for trusted claims. Safe mode is
  still not a sandbox: public URLs are fetched with the claim's
  method/headers and file checks still read what they name
  (SECURITY.md/FAQ/integrations wording updated to match).
- Secret-leak sweep round 3: a command printing its
  credential-named claim env value (or a credential-named
  variable inherited from the verifier) no longer puts the bare
  value in recorded stdout/stderr evidence, and a task/check name
  quoting a claim env/header value bare is exact-scrubbed at the
  report choke point — terminal, `--json`, markdown, JUnit,
  SARIF, GitHub summary, bundle, history, explain/lint,
  `--dry-run`, `fix` and MCP now match. A `json` check addressing
  a credential-named key masks the actual value in evidence and
  failures (nested and whole-document pins included), a `data`
  `column_types` failure no longer quotes the example cell under
  a credential-named column, the badge `--label` is redacted like
  other receipt text, and a labelled credential in a file name
  is scrubbed wherever the path is shown (including SARIF uris).
  Non-credential env echo and ordinary assignments
  (`author=`, `monkey=`, `codec_name=h264`) still survive.
- History/badge/watch adversarial round 2: `log`/trend now derive
  verdict and score from the recorded check list, so a hand-edited
  PASS/100 over failing checks displays FAIL/0 and is flagged
  inconsistent (duplicate-key and `1e999` history lines are corrupt,
  lone surrogates no longer crash `log`); `--fail-on-regression`
  exits 1 on a broken history chain (editing FAIL→PASS used to flip
  it green), 2 on inconsistent/hashless entries or a claim change
  with no recorded proof strength, and 1 when recorded proof
  strength drops (history entries now carry `proof_strength`, so
  softening assertions under the same check names is caught).
  Stripped `sig`/`chain_v`-only entries are broken, not legacy.
  `badge -o` refuses to overwrite evidence named in the claim
  (checked again at write time), the default history path is not
  followed through a planted symlink, oversize history entries are
  refused instead of forking the chain, and watch suppresses only
  named screenshot capture paths as self-rewriting — external
  edits during consecutive runs no longer leave a stale PASS.
- MCP adversarial round 2: `--no-commands` also blocks a
  `screenshot` `url`+`path` check — the capture unlinks and
  overwrites the claim-chosen path, so an untrusted claim could
  delete an arbitrary file in safe mode without naming an
  executable (capture without `path`, into the bundle, still
  runs; `--dry-run` flags it too). The MCP builtin fallback's
  command check no longer inherits the protocol stdin (`cat`
  could consume JSON-RPC frames and PASS on their bytes), one
  invalid-UTF-8 frame is a parse error instead of killing the
  server, a PASS verdict contradicting a FAILing after-fix
  verdict is `isError`, and non-finite evidence numbers are
  framed as strings instead of bare `NaN`/`Infinity`.
- `--no-commands` also blocks a `screenshot` check whose
  `chromium_path` names a claim-supplied executable — that was
  command execution by another name. Blocked checks FAIL, never
  skip, so a claim carrying one still cannot PASS in safe mode.
- `url` checks accept only `http`/`https`, including across
  redirects: `data:` (the needle embedded in its own "response"),
  `file:`, and other schemes FAIL instead of fetching. Internal
  addresses are still reachable by design — see SECURITY.md.
- A `slopgone` package sitting in the current working directory is
  no longer imported as the fix engine (`python -m showproof` puts
  the cwd on `sys.path`); only an installed slopgone or the vendored
  engine runs.
- MCP server hardening: malformed JSON-RPC, duplicate keys, deep
  nesting, oversized messages, notification tool calls, and unknown
  arguments are protocol errors; an engine failure is an error
  result, never a fallback PASS. Regex checks run with a time bound
  (catastrophic patterns FAIL by name instead of hanging), and
  per-process evidence caches are keyed so a swapped file cannot
  inherit an earlier check's verdict.

- CI / Action / pre-commit hardening (round 4): a job summary
  already at the 950KB budget no longer gets a false "No verdict
  was produced" error note appended on a FAIL verdict (and error
  notes respect the budget instead of pushing past GitHub's 1MB
  limit; the log warns instead, as does `--github-summary` when
  it cannot append). `artifact-name` validation now includes `?`,
  which upload-artifact rejects. While `upload-bundle` is on, a
  `bundle-dir` resolving to the workspace root (`.`, `ev/..`, a
  symlink to it) or escaping the workspace through a committed
  symlink is an exit-2 error instead of uploading the whole
  workspace (`.git` included) or an outside tree. The pre-commit
  lint hook has its own entry point (`showproof-precommit-lint`):
  `args: [--lint]` on the check hook previously downgraded it to
  lint, exiting 0 without a verdict on a strong-but-failing
  claim; `--lint` in hook args is now a named config error. CI
  smoke now also proves `verify-dir` rejects false (exit 1) and
  broken (exit 2) claims, and the release workflow queues
  same-tag runs instead of racing publish/upload.
- CI / Action / pre-commit hardening (round 5): while
  `upload-bundle` is on, a `bundle-dir` that is or sits inside a
  `.git` directory (`.git` itself, a symlink to it, a submodule's
  `.git`) is an exit-2 error — the workspace-root refusal left it
  uploading `.git/config` and its checkout token as the evidence
  bundle. The action's `max-age-seconds` description now names
  `archive` with the other file-backed types, CI smoke and the
  composite-action job run true and false `archive` claims (the
  action one under a freshness ceiling), and the integrations
  docs gain an `archive` + `url` `expect_headers` release-gate
  recipe. The pre-commit lint hook rejects `--json` with several
  claims (documents concatenated into invalid JSON) and
  `--json=true` by name. The documented `always_run: true`
  recipe now works: pre-commit passes no filenames on an
  evidence-only commit, so with no filenames the hooks discover
  tracked claim files from the git index and judge those (no
  tracked claims is still exit 2, never a vacuous pass). SARIF
  upload recipes carry the private-repository `actions: read` +
  `contents: read` alongside `security-events: write`. The CI
  package job runs every entry point (`showproof-mcp`,
  `showproof-precommit`, `showproof-precommit-lint`
  `--help`/`--version`, bogus-argument and no-claims exit-2
  smokes) instead of only checking the binaries exist.

## [0.3.0] - 2026-12-14

### Added
- `showproof fix <claim>`: closes the loop on measurable video
  failures. Already PASS changes nothing; FAIL on `video`,
  `video-score`, or `audio` checks runs the slopgone engine (dead-air
  cut, loudnorm to -14 LUFS, safe-zone captions from a sidecar,
  reframe) into `<name>.fixed.mp4` — the original is never
  overwritten — then re-checks a rewritten `<claim>.fixed.json` and
  reports before/after verdicts and scores. Burned-in captions are
  respected (`captions_burned: true` adds no second layer); with no
  caption source none are invented. Non-video failures are reported
  unfixable, honestly: fix repairs numbers (silence, loudness,
  caption placement, framing), not taste. The fix/score engine is
  vendored into showproof, so it works from a plain install; a real
  slopgone install is optional and preferred when present.
- MCP `showproof_fix` tool alongside `showproof_check`: same fix
  engine over tool calls (claim_path required, before/after verdicts,
  FAIL after-fix is an error result, engine errors are honest).
  `showproof doctor` reports the vendored engine as ready and a real
  slopgone install as optional (slopgone is not on PyPI, so nothing
  points at a pip install that cannot work).
- Shell completions: `showproof completions bash|zsh|fish` prints a
  completion script generated from the CLI parser itself (subcommands,
  flags, choice values, claim-file and directory completion), so it
  cannot drift from the installed version. Install paths and setup in
  `docs/completions.md`.
- Claim composition: top-level `"include": ["other.claim.json"]` merges
  another claim file's checks into yours (depth-first, included first),
  so teams reuse proof suites instead of copy-pasting checks. Include
  paths resolve relative to the including file; included checks'
  relative paths resolve relative to the suite that declared them, and
  verdicts label them with their suite (`[base.claim] ...`). Cycles
  error with the chain, diamonds merge once, missing includes error
  loudly, and a claim may consist of includes alone.

## [0.2.0] - 2026-12-14

### Added
- Seven new check types, 14 total: `screenshot` (file or URL captured via
  headless Chromium, sized and not blank), `video-score` (slopgone score
  at or above `min_score`), `diff` (two images match or visibly changed),
  `audio` (duration, not silent, loudness in LUFS bounds), `git` (clean
  tree, branch, `contains_commit` ancestry, `changed_files_max`),
  `document` (PDF/DOCX/XLSX/MD/TXT text contains, page bounds), and
  `data` (CSV/JSON/JSONL parses, min rows, required columns, null counts).
- Freshness gate: `max_age_seconds` (top-level, per-check, or
  `--max-age-seconds`) fails stale evidence; receipts record
  `checked_at` and a claim hash.
- Safe inspection of untrusted claims: `showproof explain` (plain-language
  what will be verified, runs nothing), `check --dry-run` (lists checks,
  executes and writes nothing, no verdict), and `check --no-commands`
  (command checks FAIL as blocked, never execute, so an untrusted claim
  cannot PASS).
- `showproof lint` plus proof-strength scoring (0-100): warns on proof
  that would pass even if the work were fake, even on a PASS.
- `showproof doctor` (tool readiness with install hints, `--strict`,
  `--json`), `init --template code|video|web|document|data`, and
  `watch` (re-verify on evidence change, verdict changes only).
- Badge + history: `showproof badge` writes a shields-style SVG verdict
  badge; every run appends to `.showproof/history.jsonl`, read back with
  `showproof log`.
- CI/reporting outputs: `--junit` XML, `--github-summary` markdown,
  `--markdown` paste-ready receipt (also `receipt.md` in the bundle),
  a GitHub Action (`action.yml`), and a pre-commit hook
  (`showproof-precommit`, `.pre-commit-hooks.yaml`).
- Parallel checks with `--jobs N` (results stay in claim order) and
  per-check timing in every report format.
- Richer evidence bundle: dark mode, print styles, contact sheets, and
  embedded screenshots/frames, still with no external assets.

## [0.1.0] - 2026-12-14

### Added
- Claim files (JSON, or YAML with the `[yaml]` extra): an agent states what
  it did and how to verify it.
- Check types: `file` (exists, size, contains, sha256), `command` (exit
  code, stdout), `image` (dimensions, not blank), `video` (ffprobe
  duration/resolution, frame extracted as evidence), `url` (HTTP status,
  body), `json` (key path), `text` (contains/regex).
- `showproof check` with PASS/FAIL verdict and exit code 1 on FAIL, so
  agents and CI cannot claim done without proof.
- Evidence bundle: JSON result plus a shareable HTML report with the
  actual screenshots/frames embedded.
- Agent skill (`skills/showproof/SKILL.md`, agentskills.io format) that
  forces agents to produce a receipt before claiming done, plus Claude
  plugin manifests and an MCP server.
- Local-only by design: no upload, no telemetry. See SECURITY.md — claim
  files can run commands, so only run claims you trust.
