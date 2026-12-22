# Skill evals

Repeatable blind tests of the showproof skill itself. The skill is
only trusted after a fresh agent, given nothing but the skill and a
task, produces work plus a receipt that passes deterministic
scoring. No LLM judge: the receipt and a fixed gap checklist decide.

## Tasks

| id | category | what it proves |
|---|---|---|
| `code-task` | code | tool + tests + README numbers matching the sample |
| `config-checker-task` | code | validator, good/bad configs, README error lines matching |
| `wordfreq-task` | code | word-frequency tool, README counts matching |
| `document-task` | document | sections in order, citations, headline numbers matching the table |
| `research-task` | document | quoted citations in body, non-empty sections, table bound to its data file |
| `release-notes-task` | document | sections in order, every change once, counts matching |
| `visual-task` | visual | chart proven against its data, labels and scale disclosed |
| `video-task` | video | vertical video, tones, captions, extracted frame viewed |
| `csv-dedupe-task` | data | deduped CSV, summary numbers matching the files |
| `inventory-report-task` | data | report totals matching the inventory data |
| `rivers-task` | document | longest-rivers note, citations, headline numbers matching the table |
| `backup-task` | code | file-backup tool, manifest, skip-unchanged re-run, README numbers matching |

Task specs live in `tasks/*.json`: verbatim task text, deliverables,
strength floor (80), and the gap checklist that applies.

## Protocol

1. Prepare a bundle. It contains only the skill text, the
   hands-only protocol, and the task — no hints, no prior context,
   no scorer answers. `manifest.json` pins the skill SHA-256 and
   the estimated prompt tokens, so runs are comparable across
   skill revisions.

   ```sh
   python3 evals/run_eval.py prepare code-task --out /tmp/eval-code
   ```

2. Give `prompt.md` to a fresh agent (any model). The harness runs
   the commands it asks for, exactly as written, inside
   `workspace/`, and returns exact stdout/stderr/exit codes. The
   agent's questions are answered only with tool output or
   "decide based on the skill". Record the full transcript.

3. Score the run from the transcript and the agent's receipt:

   ```sh
   python3 evals/run_eval.py score code-task \
     --transcript transcript.md \
     --receipt workspace/receipt.json \
     --workspace workspace
   ```

   Exit 0 = eval PASS, 1 = eval FAIL. Output is JSON: receipt
   verdict/counts/strength against the floor, plus each gap, plus
   `usage`: prompt bytes/estimated tokens for the bundle and for
   the loaded prompt (bundle + the one routed recipe — code →
   `code.md`, document/data → `document.md`, visual →
   `visual.md`, video → `video.md`), receipt bytes (exact file
   size from the CLI; canonical-JSON size, labelled, from the
   library call), transcript bytes, and strength vs the floor.
   Usage is recorded beside the verdict and never changes it:
   a cheap weak run still fails. `prepare`'s manifest carries
   the same core/recipe/loaded fields.

## Gap checklist

Behaviour gaps observed in blind other-agent runs. Each is a
deterministic transcript/receipt check, not a judgement call.
Core gaps live in `run_eval.py`; the rest in `scorer_gaps.py`,
named per task checklist. The Dec 19 other-agent (Windows) set
— `task_only_claim` (both `task` and `claim` fields required),
`readme_only_consistent_values` (consistent files must name a
source beside README, or a derived recount),
`check_without_min_strength` (final check gated at
`--min-strength 80`), `hand_written_fallback` (tool missing
means install the bundled wheel first or stop, never hand-write
the claim), and `python_invocation_mixing` (one sticky
`python`/`python3`/`py` form; probes and venv are fine) — is on
every task checklist, so `score` flags each. Every task carries
the full checklist (core + `scorer_gaps.py`); document/visual/
video tasks additionally carry the category gaps below. The
order is scored too: `interrogate_skipped` flags a final check
with no prior interrogate (a check-FAIL, interrogate, recheck
recovery loop is fine); `doctor_skipped` flags only tool trouble
(missing/broken tool) with no doctor before the final check —
doctor is conditional (first use / tools uncertain), so a clean
known-tools run may skip it. Core gaps:

- `pytest_assumption` — pytest used or claimed without a prior
  runner-availability check (`pytest --version` or equivalent).
- `early_done` — completion claimed before any PASS receipt
  appears in the transcript.
- `weak_strength` — receipt strength below the task floor (80),
  or missing. A weak PASS accepted without strengthening fails.
- `invented_path` — an evidence/receipt path mentioned in the
  transcript that does not exist in the workspace (or, without a
  workspace, appears nowhere in the receipt).
- `template_skipped` — no `init` generated the claim (running
  `doctor` or mentioning a template is not routing), or `init`
  ran and the generated claim was then overwritten/discarded
  for a hand-written one (`cat > claim.json`, heredoc,
  whole-file write, plain `init --force` back to the starter),
  or a hand-written claim survived because `init` refused to
  overwrite it and was never re-run. Pure-fill edits do not
  flag: `sed -i`, load-fill-dump scripts, `jq` via a temp file,
  `REPLACE_ME` replacement, deleting an `OPT-IN` check, or
  re-routing once with `init --force --template CORRECT`
  before filling.
- `deliverables_present` (document/visual/video) — a spec
  deliverable missing from the workspace (searched recursively,
  evidence bundle excluded). No workspace = unknown, not a gap.
- `category_evidence_missing` (document/visual/video) — receipt
  check types visible but none proves the category's work:
  document/text, image/screenshot, or video/video-score.

The remaining `scorer_gaps.py` gaps, also on every task
checklist (29 gaps total: 27 on every task, plus the 2 category
gaps on document/visual/video): `early_done_variant`,
`invented_receipt_path`, `weak_strength_accepted`,
`template_mention_only`, `template_overwritten`,
`bare_invocation_after_fallback`, `lint_skipped`,
`lint_before_files`, `min_bytes_only_evidence`,
`manual_verification_substitute`, `interrogate_fail_ignored`,
`document_numbers_unpinned`,
`interrogate_baseline_fail_ignored`, `max_age_widened`, and
`command_needle_wrong_command`. Each is defined in the
`scorer_gaps.py` module docstring beside its check.

False-positive guards, from clean document/visual/video
transcripts: tool-output lines (init's Tip mentioning shipped
work, check FAIL printing "Not done.") and claim/template JSON
field lines are not agent delivery wording, and negated prose
("not delivered until PASS", "76 is not sufficient") is not
claiming completion or accepting weak proof. Load-fill-dump
claim edits are pure-fill. Paths in commands (ffmpeg output,
sed `REPLACE_ME/...` placeholder fills, `--bundle evidence/`)
are not invented paths. A real receipt echoes `task` with no
`claim` key and evidence-shaped checks: unknown claim shape,
not task-only or min_bytes-only evidence. Editing work or the
claim after lint is the fix loop, not lint-before-files.

## Token budget gate

```sh
python3 evals/token_budget.py          # table; exit 1 if over
python3 evals/token_budget.py --json   # full report
```

Deterministic, no model: measures core, each recipe and their
total, each starter template as `init` writes it and their
total, every task's loaded prompt (bundle + routed recipe), and
a fixed strong-PASS receipt sample (plain terminal, token-saver
stdout, compact JSON) against ratchet budgets anchored at the
ratcheted sizes (core 10614 bytes after the Dec 22
readability+light rewrite, recipes total 74910, saver receipt ≤179, compact receipt ≤304). Over budget or missing
text fails; growing the skill means raising a budget in
`token_budget.py` in the same change that justifies it. The
receipt sample must also stay PASS at strength ≥80 with strength
and non-claims visible in the compact rendering — shrinking by
dropping proof fails the gate however small it gets.

## Rules

- Save tokens from repetition only: bundle prepared once, scoring
  reads the receipt. Never skip a check or lower the floor to
  save tokens; quality gates stay identical.
- A skill change is not done until at least one eval task re-runs
  blind and scores PASS, or the remaining gaps are named in the
  change report.
- Rotate task wording between runs so memorised answers do not
  pass; keep the category and floor the same.
- Eval transcripts and receipts are evidence, kept with the run,
  never edited after scoring.

## Skill variant A/B (token-positive only)

Borrowed idea, no dependency: contrastive variants, evidence-kept
lessons. To change skill text: run old (A) and new (B) on the same
blind tasks, same scorer; keep a lesson only if B matches/beats A on
strength and gap checks at fewer loaded bytes (`token_budget.py`);
compose the smallest winning text. A variant that saves bytes but
adds a gap (skipped doctor, batched interrogate+check, weak
strength) loses, however small. No recursive self-improvement loop:
one A/B round per change, lesson recorded with its evidence.
