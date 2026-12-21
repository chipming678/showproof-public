# showproof recipe: failure recovery

With core SKILL.md (hard rules apply) when anything does not PASS
cleanly. A receipt is proof, not a promise — recovery never means talking a failure into a pass.

## The FAIL fix loop

1. **Read the failure verbatim first.** Receipt names check, bound, what was found. Quote that line to yourself before
   touching anything; "it failed somehow" fixes the wrong thing.
2. **Classify before fixing.** Exactly one of:
   - *Work is wrong* (exit 1, bound unmet): fix the work.
   - *Claim/invocation is wrong* (exit 2: bad claim, typo'd path, wrong flag): fix claim/invocation, not the work.
     Exit 2 is never a PASS and never "close enough".
   - *Check itself is wrong*: contradicts the task spec (wrong filename in the spec's own terms, bound the spec never
     asked for). The only case where editing a check after a FAIL is legitimate — say so in your report, name the spec line
     proving it wrong, keep the replacement at least as strong. "The check is wrong because the work can't meet it" is the work being wrong.
   - *Tool/dependency missing* or *evidence stale*: below.
3. **Fix the cause, then re-run the same claim.** Same check FAILs again after a believed fix: suspect stale
   caches/build artifacts (`__pycache__`, old bundle, previous render) before the check — clear, re-run, let the receipt decide.
4. **Never weaken a check to pass.** Forbidden, however reasonable mid-loop: lowering `min_bytes`/`min_length`/
   `min_tests_passed`, widening a numeric bound to fit output, deleting or commenting out the failing check, flipping
   `expect_exit`, adding a skip/xfail to a failing test, raising `max_age_seconds` so old evidence counts fresh, swapping a
   content assertion for `file exists`, dropping `--min-strength`. Each falsifies the receipt: the PASS
   proves the weaker claim; reporting it as the original task is a lie with a receipt attached.
5. **Flaky is failing.** Re-running flips FAIL to PASS with no change: do not take the PASS and run. Name the flakiness,
   find the nondeterminism (timing, ordering, network, leftover
   state) or pin the check so it cannot pass by luck; report only a PASS that reproduces.
6. **Know when to stop.** Cannot fix it — blocked on access, a tool you may not install, spec contradiction — stop, report
   the FAIL (wording below). Looping forever and weakening the
   claim are both worse than an honest FAIL. Never write done/complete/delivered over a FAIL.

## Strength under 80

Core rules apply. Under 50: do not report done at all. 50-79: **strengthen once** — missing output assertion, `consistent_values` pin, content/dimension bound, saved receipt (`--bundle`/`--json`), or the check lint named. Strengthen the *proof*, never pad the score: duplicate checks, five trivial splits, an arbitrary `min_bytes` the file clears are padding; lint warnings take stronger checks, not cosmetics. Still under 80 after one honest pass? Deliver only with weakness stated: strength number, why stronger is unavailable, non-claims named (below). Never accept a moderate PASS silently, never argue "basically 80". Operator `--min-strength`: FAIL under that bar is a FAIL even if every check passed — the bar is theirs, not yours to waive.

## When interrogate attacks your claim

Core blocker rule applies. `showproof interrogate claim.json` copies the claim directory to a temp sandbox (originals never modified), requires a baseline PASS, destroys evidence — remove, empty, same-size filler swap, stale mtime, number flip — re-runs referencing checks. Exit 1 / warn (e.g. `weak-bound`): a check survived destroyed evidence, a false-PASS risk. Exactly two answers: strengthen the attacked check, re-run interrogate clean; or name the risk an explicit non-claim with its reason. Proceeding silently because `check` passed, or not mentioning the warn, is ignoring a FAIL.

- Baseline FAIL first (e.g. `baseline FAIL 2/6`): distinct from a weak-bound warn and worse — claim does not pass honestly yet, interrogate judged nothing. Fix the baseline cause (stale: rebuild, never widen `max_age_seconds`), re-run interrogate clean, only then `check`. A weak-bound non-claim never covers a baseline FAIL.
- Per surviving check, strengthen *that* check so destroyed evidence FAILs: pin content (`contains` the distinctive line), size/dimensions, headline numbers, hash-shaped bounds. Then re-run `interrogate`, then `check`; interrogate alone is not a receipt.
- Never silence an attack by deleting the attacked check, never dismiss a risk as "theoretical" — the mutation proved it is not. Genuinely unclosable (evidence legitimately interchangeable): name it a non-claim.
- `interrogate --receipt evidence/receipt.json` attacks the receipt too: `claim_hash` mismatch / blown freshness = stale/forged risk. Re-run `check` on the current claim, never edit the receipt.

## Stale receipts prove nothing current

Any change to the work, the claim, or an evidence file after the PASS invalidates that receipt for delivery: re-run
`check`, quote the new verdict. Yesterday's PASS, a pre-edit
PASS, a green `.showproof/history.jsonl` line are history, not proof of the current state (`showproof log
--trend` / `compare --fail-on-regression` catch this drift; a regression there is a FAIL to fix, not a footnote).

`max_age_seconds` on file-backed checks makes recycled
evidence FAIL as stale. Never widen it (3600 -> 86400) to pass stale files. Answer a stale FAIL by
regenerating the evidence (re-render, re-screenshot, re-run the
job so the timestamp is earned) and re-checking — never by `touch`-ing the file,
re-dating, or re-encoding into a fresh timestamp (`showproof fix` refuses this too). Cannot rebuild: name freshness an
explicit non-claim with reason, or report FAIL. Evidence you cannot regenerate is evidence you no longer have; say so.

## Exit 127: invocation retry, never receiptless delivery

Command-not-found is an invocation problem, not a verdict.
(Windows: cmd exits 9009, PowerShell says "not recognized as the name of a cmdlet" — same rung.) Retry in order, first that runs wins:

1. The exact invocation the task/environment gave you (e.g. `PYTHONPATH=... python3 -m showproof`; Windows PowerShell
   `$env:PYTHONPATH="..."; python -m showproof`) — for *every* showproof command, doctor/init/lint/check included.
2. `<sticky-python> -m showproof`: POSIX `python3 -m showproof`; Windows probe `python --version`, then `py -3 --version`,
   use the winner (`python3` there is often a Microsoft Store stub printing no version — never the fallback).
3. `.venv/bin/showproof` (Windows `.venv\Scripts\showproof.exe`;
   venv installs are not on PATH until activated; calling the venv binary directly needs no activation).
4. Install per `recipes/workflow.md`, then the chosen invocation with `--help` to confirm before writing checks against it.

Exit 127 (Windows 9009) *inside* a command check is different: the checked command itself is missing (wrong interpreter, tool not
installed, PATH in that shell). Fix its environment/invocation; never edit the check to expect 127 unless the spec truly
claims a missing tool. Every rung fails: report blocked with
attempts listed — never deliver the work as done without a receipt because the checker would not start.

## Missing tools and dependencies: honest paths

`showproof doctor` before blaming a claim; `showproof doctor --claim claim.json` for only the tools *your* checks need (required = cannot PASS without it; degraded = fallback proves less). A ready preflight is not a PASS. Then:

- **Install if the environment permits** (workflow recipe), confirm with `doctor`, re-run. Pretending the check passed without the tool is not recovery.
- **ffmpeg/ffprobe missing:** video/audio/video-score and image blank detection cannot PASS; file size/duration-by-filename is not substitute proof. Install, or report media checks as blocked non-claims.
- **Chromium missing:** screenshot `url` cannot PASS; never drop the visual check and still claim visual proof. An `image` check on a real screenshot made another way proves that image, not the live page.
- **pytest missing:** check in the exact Python (`python3 -m pytest --version`, sticky substituted — Windows `python`/`py -3`, never the `python3` Store stub). Fall back to stdlib `unittest` when pytest is unproven, or the project's venv runner (`.venv/bin/python3 -m pytest ...`; Windows claim JSON `".venv/Scripts/python.exe -m pytest ..."`). Never report a suite passed when zero tests ran, never install pytest where you were not given leave — say which runner ran, with its real count.
- **Degraded fallback** (e.g. PDF without pdftotext): proves less; use it if it still covers the claim, name the reduction a non-claim, else that part is blocked.

A missing-tool FAIL is an honest FAIL/blocked report. It is never a skip, never a PASS, never a reason to quietly remove the check that needed the tool.

## Manual verification never substitutes

Core rule. Convert the manual observation into a check (command run, value seen, screenshot viewed -> `image`/`url` check + bundle copy), or list it an unverified non-claim. No check can express it? Say "not proven", not "verified manually".

## Honest wording: FAIL, blocked, moderate, non-claims

Lead with the verdict, quote counts/strength/paths exactly from tool output, invent no paths. Templates:

```text
Receipt: FAIL (4/6 checks) — failing: command pytest (exit 1),
image landing.png (blank). Not done. Evidence: evidence/index.html
```

```text
Blocked, no receipt: showproof would not start (exit 127 via bare `showproof` and `python3 -m showproof` — Windows: 9009 via `python`/`py -3`; install not permitted). Work written, NOT proven done.
```

```text
Receipt: PASS (5/5 checks, proof strength 68/100) — evidence: evidence/index.html. Moderate proof: no Chromium, live page not screenshotted; image check proves the exported PNG only. Not proven: in-browser rendering.
```

Every PASS report carries its scope: what the checks prove, and the load-bearing things they do not (source
trustworthiness, taste/quality, behaviour no check exercised, environments not run). Name non-claims before someone has to
ask. Forbidden softeners over anything short of a clean PASS: "basically done", "essentially complete", "should work",
"verified manually", "done except for the check". Say FAIL, blocked, or moderate-with-non-claims; let the receipt say the rest.
