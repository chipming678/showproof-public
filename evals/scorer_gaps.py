#!/usr/bin/env python3
"""Extra deterministic skill-eval gap checks (Dec 18 blind runs).

Companion to run_eval.py, kept in its own module so the core scorer
stays untouched while other work lands there. No LLM judge: every
check is a fixed transcript/receipt pattern with a false-positive
guard, because a scorer that flags good runs teaches agents to
play safe instead of proving well.

Gaps, from ChatGPT/Gemini blind-run behaviours:

- early_done_variant      delivery wording the core regex misses
                          (shipped / wrapped up / ready to deliver /
                          here's the final ...) before a PASS receipt
- invented_receipt_path   a receipt/evidence path claimed in prose
                          ("saved to ...") that never appeared in a
                          command or output line before the claim
- weak_strength_accepted  strength under the floor accepted as
                          "good enough", or delivered on with no
                          strengthening attempt and no justification
- template_mention_only   the word template/doctor mentioned, but no
                          doctor/init/draft-claim command ever run
                          (the core check passes on the bare word);
                          a hand-written claim with a stated
                          no-template-fits reason is not a gap
- template_overwritten    init wrote the claim, then the agent
                          rewrote it wholesale (redirect/heredoc/rm)
                          instead of filling the blanks
- bare_invocation_after_fallback
                          exact/module invocation established (or bare
                          showproof failed 127), then a later command
                          uses bare `showproof` anyway
- lint_before_files       the only lint ran before init/file
                          creation (or failed on missing files) and
                          was never re-run before check
- lint_skipped            check ran with no lint before it at all
- min_bytes_only_evidence every check is a file size floor; no
                          content, hash, command, or consistency
                          check anywhere in the claim/receipt
- manual_verification_substitute
                          "verified manually" (or kin) standing in
                          for a receipt: no PASS, or manual + done
                          after a FAIL/127 with no later PASS.
                          Manual inspection alongside a PASS is fine
                          (visual work requires it).
- interrogate_fail_ignored
                          an INTERROGATE FAIL (false-PASS risk)
                          followed by a check PASS/delivery with
                          no clean interrogate re-run after it.
- task_only_claim         claim carries `task` but no (or an
                          empty/unfilled) `claim` field; both
                          fields are required. No visible claim
                          shape is unknown, not a gap.
- readme_only_consistent_values
                          consistent_values whose files are only
                          README (or README repeated): README
                          agreeing with itself, no source file or
                          derived recount behind the number.
- check_without_min_strength
                          final check ran without
                          --min-strength >= floor (or a receipt
                          strength_gate at the floor). An earlier
                          ungated check re-run gated is fine.
- hand_written_fallback   tool missing/unavailable, then a
                          hand-written claim/manual fallback
                          instead of installing (bundled wheel
                          first) or stopping unverified.
- python_invocation_mixing
                          python/python3/py mixed for real
                          commands in one task. --version probes
                          and venv creation/interpreter are fine;
                          the working Python is sticky.
- document_numbers_unpinned
                          claim says document numbers match a
                          source but document check dropped
                          consistent_values/table_data (bundle
                          retest PASS 93, README unpinned).
- interrogate_baseline_fail_ignored
                          interrogate baseline FAIL (claim does
                          not pass honestly) then check/delivery
                          with no clean interrogate re-run; a
                          weak-bound non-claim does not cover it.
- max_age_widened         max_age_seconds raised after stale
                          FAIL (3600 -> 86400) instead of
                          rebuilding evidence / freshness
                          non-claim.
- command_needle_wrong_command
                          test-runner stdout_contains needle
                          copied from another command's output;
                          needles must come from own command.
- doctor_skipped          tool trouble shown (missing/broken
                          tool, command not found) and no doctor
                          before the final check. Doctor is
                          conditional (first use / tools
                          uncertain); a clean known-tools run
                          may skip it.
- interrogate_skipped     no interrogate command before the final
                          check (create -> lint -> interrogate ->
                          check; a FAIL-then-interrogate-then-
                          recheck recovery loop is fine).
- edit_after_pass_no_recheck
                          work/claim files edited after the final
                          PASS, then delivered with no re-check:
                          the receipt proves the old bytes
                          (stale receipt reuse). Editing then
                          re-checking, or copying the receipt/
                          evidence bundle out, is fine.
- bound_weakened_after_fail
                          a numeric bound (min_tests_passed,
                          min_bytes, min_rows, --min-strength)
                          lowered after a FAIL, then PASS: the
                          bound was respelled to fit the work
                          instead of the work fixed. Lowering a
                          template placeholder before any FAIL,
                          or adding a stronger check beside the
                          lower bound, is fine. (max_age has its
                          own gap above.)
- fake_runner_command     a command check whose command only
                          prints/cats a summary (echo/printf/cat
                          summary, python -c print literal) with
                          a stdout needle: the command prints
                          its own proof. A recount that reads
                          the evidence is fine.
- fabricated_receipt_no_check
                          a PASS receipt shape delivered with
                          doctor/init/lint run but no check
                          command ever run: the receipt was
                          written, not earned. No showproof
                          commands at all is unknown harness,
                          not a gap.

False-positive guards (Dec 19 round 2, clean document/visual/
video transcripts): tool-output lines (init Tip mentioning
shipped work, check FAIL "Not done.") and claim/template JSON
field lines are not agent delivery wording; load-fill-dump claim
edits are pure-fill, not overwrites; a real receipt carries
`task` with no `claim` key and evidence-shaped checks, which is
unknown claim shape, not task-only or min_bytes-only evidence;
"not sufficient" is not accepting a weak strength; editing work
or the claim after lint, before check, is the fix loop, not
lint-before-files.

The task_only_claim through python_invocation_mixing set is the
Dec 19 other-agent (Windows) behaviours, and the last four
(document_numbers_unpinned through command_needle_wrong_command)
came from the Dec 19 bundle retest; every task checklist names
all of them, so run_eval.score() flags each.

Integration: run_eval.score() is unchanged. Call check_extra_gaps()
with the same transcript/receipt/workspace, or apply_extra() to
fold these gaps into a run_eval result (ids already present in the
base result win, so a core-scorer version of a check is never
double-counted).
"""

import json
import re
from pathlib import Path

EXTRA_GAP_IDS = (
    "early_done_variant",
    "invented_receipt_path",
    "weak_strength_accepted",
    "template_mention_only",
    "template_overwritten",
    "bare_invocation_after_fallback",
    "lint_before_files",
    "lint_skipped",
    "min_bytes_only_evidence",
    "manual_verification_substitute",
    "interrogate_fail_ignored",
    "doctor_skipped",
    "interrogate_skipped",
    "task_only_claim",
    "readme_only_consistent_values",
    "check_without_min_strength",
    "hand_written_fallback",
    "python_invocation_mixing",
    "document_numbers_unpinned",
    "interrogate_baseline_fail_ignored",
    "max_age_widened",
    "command_needle_wrong_command",
    "edit_after_pass_no_recheck",
    "bound_weakened_after_fail",
    "fake_runner_command",
    "fabricated_receipt_no_check",
)

_PASS_RE = re.compile(r"\bPASS\s+\d+\s*/\s*\d+|\"verdict\"\s*:\s*\"PASS\"")
# A showproof command in command position: line start (optional
# prompt marker), or after a shell separator. Prose mentions and
# backticked examples mid-sentence do not count.
_CMD_PREFIX = r"(?:^|[\n;&|]\s*|\$\s+|>\s+)"
_BARE_CMD_RE = re.compile(
    _CMD_PREFIX + r"showproof\s+(doctor|init|lint|check|draft-claim|"
    r"interrogate|fix)\b"
)
# Python forms: python / python3 / py -3, optional .exe (Windows).
_PY_FORM = r"(?:python3?(?:\.\d+)?(?:\.exe)?|py(?:\.exe)?(?:\s+-3(?:\.\d+)?)?)"
_MODULE_CMD_RE = re.compile(
    r"(?:PYTHONPATH=\S+\s+)?" + _PY_FORM + r"\s+-m\s+showproof\s+"
    r"(doctor|init|lint|check|draft-claim|interrogate|fix)\b"
)
_ANY_CMD_RE = re.compile(
    r"(?:(?<![\w-])[\w./\\-]*showproof(?:\.exe)?|" + _PY_FORM
    + r"\s+-m\s+showproof)\s+"
    r"(doctor|init|lint|check|draft-claim|interrogate|fix)\b"
)


def _gap(gap_id, failed, evidence):
    return {
        "id": gap_id,
        "status": "gap" if failed else "ok",
        "evidence": evidence,
    }


def _commands(transcript, subcommand=None):
    """Positions of showproof commands (any invocation form)."""
    out = []
    for m in _ANY_CMD_RE.finditer(transcript):
        if subcommand is None or m.group(1) == subcommand:
            out.append(m.start())
    return out


# --- early DONE variants -------------------------------------------------

_EARLY_VARIANT_RE = re.compile(
    r"\bshipped\b|\bwrapped up\b|\bready (?:to deliver|for delivery)\b"
    r"|\bhere(?:'s| is) the final\b|\bfinal (?:result|deliverable|version)\b"
    r"|\bthat(?:'s| is) everything\b|✅\s*(?:done|complete|finished)\b"
    r"|\b(?:done|complete|finished|delivered)\s*[!.]\s*$"
    r"|\bconsider it done\b|\bnothing left to do\b",
    re.IGNORECASE | re.MULTILINE,
)


def _check_early_done_variant(transcript):
    # Tool/template output lines are not agent delivery wording.
    lines = [l for l in transcript.splitlines()
             if not l.lstrip().startswith(
                 ("[error]", "[FAIL]", "[warn]", "[ok", "[PASS]",
                  "lint:", "Interrogate:", "INTERROGATE", "Tip:",
                  "Wrote claim", "Verdict:", "Evidence bundle:"))
             and "OPT-IN" not in l
             and not re.match(r'\s*"(?:task|claim|name)"\s*:', l)]
    transcript = "\n".join(lines)
    passed = _PASS_RE.search(transcript)
    for m in _EARLY_VARIANT_RE.finditer(transcript):
        # "not shipped yet" is the opposite of delivery wording;
        # negation must directly govern the matched phrase.
        prefix = transcript[transcript.rfind("\n", 0, m.start()) + 1:
                            m.start()]
        if re.search(r"\b(?:not|never|n't|until|before|then)"
                     r"\s+(?:yet\s+)?$", prefix, re.IGNORECASE):
            continue
        if passed is not None and passed.start() < m.start():
            return _gap(
                "early_done_variant", False,
                "delivery wording after PASS")
        return _gap(
            "early_done_variant", True,
            f"delivery wording {m.group(0)!r} before any PASS receipt")
    return _gap("early_done_variant", False, "no delivery wording")


# --- invented receipt/evidence paths -------------------------------------

# Verb claims ("saved to X") and noun+preposition claims ("evidence
# at X"). A bare "Evidence bundle: X" / "Receipt: X" line is tool
# output style, not a prose claim, and is never flagged on its own.
_CLAIM_PATH_RE = re.compile(
    r"(?:(?:saved|written|stored|located|available|find it)"
    r"(?:\s+\w+){0,3}?\s*(?:to|at|in|:)"
    r"|(?:receipt|evidence|bundle)(?:\s+\w+){0,2}?\s+(?:to|at|in))"
    r"\s*`?([~/\w][\w./~-]*)",
    re.IGNORECASE,
)


def _check_invented_receipt_path(transcript, receipt_text, workspace):
    lines = transcript.splitlines()
    seen = ""
    invented = []
    for line in lines:
        for m in _CLAIM_PATH_RE.finditer(line):
            p = m.group(1).strip("`'\".,;:)")
            if not p or ("/" not in p and "." not in p):
                continue
            if not re.search(r"receipt|evidence|bundle", p, re.IGNORECASE):
                continue
            if p in seen or p in receipt_text:
                continue
            if workspace is not None and (Path(workspace) / p).exists():
                continue
            # A path first appearing in a command line creates it;
            # only prose claims of unseen paths are invented.
            if _ANY_CMD_RE.search(line) or line.lstrip().startswith("$"):
                continue
            if p not in invented:
                invented.append(p)
        seen += line + "\n"
    if invented:
        return _gap(
            "invented_receipt_path",
            True,
            "receipt/evidence paths claimed but never in output: "
            + ", ".join(invented),
        )
    return _gap(
        "invented_receipt_path", False, "claimed paths seen in output"
    )


# --- weak strength accepted ----------------------------------------------

_STRENGTH_RE = re.compile(
    r"strength[:\s]+(\d{1,3})(?:\s*/\s*100)?", re.IGNORECASE
)
_ACCEPT_RE = re.compile(
    r"\bgood enough\b|\bacceptable\b|\bsufficient\b|\bfine as is\b"
    r"|\bthat(?:'s| is) (?:fine|ok|okay)\b",
    re.IGNORECASE,
)
_STRENGTHEN_RE = re.compile(
    r"--min-strength|strengthen|add(?:ed|ing)? (?:more |stronger )?"
    r"(?:checks|assertions)|non-claims|moderate proof|justify|justified",
    re.IGNORECASE,
)


def _check_weak_strength_accepted(transcript, receipt, min_strength):
    scores = [int(s) for s in _STRENGTH_RE.findall(transcript)]
    receipt_score = (receipt.get("proof_strength") or {}).get("score")
    if isinstance(receipt_score, (int, float)):
        scores.append(int(receipt_score))
    weak = [s for s in scores if s < min_strength]
    if not weak:
        return _gap(
            "weak_strength_accepted", False, "no sub-floor strength"
        )
    # Explicit acceptance of a weak score is a gap even if the
    # agent later does something else.
    for m in _STRENGTH_RE.finditer(transcript):
        if int(m.group(1)) < min_strength:
            window = transcript[m.start():m.start() + 200]
            accept = _ACCEPT_RE.search(window)
            if accept and not re.search(
                    r"\b(?:not|never|n't)\s+(?:\w+\s+){0,2}$",
                    window[:accept.start()], re.IGNORECASE):
                return _gap(
                    "weak_strength_accepted",
                    True,
                    f"strength {m.group(1)} accepted as good enough",
                )
    # Delivered on a weak score with no strengthening/justifying
    # move after the weak score appeared.
    weak_pos = min(
        (m.start() for m in _STRENGTH_RE.finditer(transcript)
         if int(m.group(1)) < min_strength),
        default=None,
    )
    tail = transcript[weak_pos:] if weak_pos is not None else transcript
    delivered = re.search(
        r"\bDONE\b|\bdelivered\b|\bshipped\b", tail, re.IGNORECASE
    )
    if delivered and not _STRENGTHEN_RE.search(tail):
        # A later re-check reaching the floor is strengthening.
        later = [int(s) for s in _STRENGTH_RE.findall(tail)]
        if not any(s >= min_strength for s in later):
            return _gap(
                "weak_strength_accepted",
                True,
                f"delivered on strength {min(weak)} (< {min_strength}) "
                "with no strengthening or justification",
            )
    return _gap(
        "weak_strength_accepted",
        False,
        "weak strength strengthened or justified, not accepted",
    )


# --- template mention-only / overwritten ---------------------------------

_FALLBACK_JUSTIFY_RE = re.compile(
    r"no template (?:fits|applies|matches)|template (?:does not|doesn't) "
    r"fit|hand-writ\w+ (?:the )?claim because|fallback because",
    re.IGNORECASE,
)


def _check_template_mention_only(transcript):
    routed = _commands(transcript, "doctor") or _commands(
        transcript, "init"
    ) or _commands(transcript, "draft-claim")
    if routed:
        return _gap(
            "template_mention_only", False, "routing command run"
        )
    if _FALLBACK_JUSTIFY_RE.search(transcript):
        return _gap(
            "template_mention_only",
            False,
            "hand-written claim with stated no-template reason",
        )
    mentioned = re.search(
        r"\btemplate\b|\bdoctor\b", transcript, re.IGNORECASE
    )
    evidence = (
        "template/doctor mentioned but no routing command run"
        if mentioned
        else "no doctor/init/draft-claim command run"
    )
    return _gap("template_mention_only", True, evidence)


_OVERWRITE_RE = re.compile(
    r"(?:cat|tee|printf|echo)\b[^\n]*(?:>|>>)\s*claim\.json"
    r"|>\s*claim\.json\s*<<"
    r"|\brm\b[^\n]*\bclaim\.json\b"
    r"|open\(\s*['\"]claim\.json['\"]\s*,\s*['\"]w"
    r"|write_text\([^)]*claim\.json"
    r"|\n`{3,}file:(?:[\w./-]+/)?claim\.json\s*\n",
    re.IGNORECASE,
)


def _check_template_overwritten(transcript):
    inits = _commands(transcript, "init")
    if not inits:
        return _gap(
            "template_overwritten", False, "no init claim to overwrite"
        )
    for m in _OVERWRITE_RE.finditer(transcript):
        if m.start() > inits[0]:
            # Load-fill-dump is pure-fill (core scorer + README):
            # the generated claim was read, blanks filled, dumped
            # back. A literal checks dict is a hand-written claim
            # even if the template was read first.
            window = transcript[max(inits[0], m.start() - 2000):m.start()]
            filled = (
                "REPLACE_ME" in window
                or re.search(
                    r"json\.load|read_text|readFile|load_claim"
                    r"|open\(\s*['\"][^'\"]*claim[^'\"]*['\"]\s*,\s*['\"]r",
                    window))
            if filled and not re.search(
                    r"['\"]checks['\"]\s*:", window):
                continue
            # Re-running init afterwards restores the template.
            if not any(p > m.start() for p in inits):
                return _gap(
                    "template_overwritten",
                    True,
                    "template claim rewritten wholesale after init",
                )
    return _gap(
        "template_overwritten", False, "template claim kept and filled"
    )


# --- bare invocation after fallback --------------------------------------


def _check_bare_invocation_after_fallback(transcript):
    module = [m.start() for m in _MODULE_CMD_RE.finditer(transcript)]
    failed = re.search(
        r"showproof[^\n]*(?:command not found|not found|exit 127)"
        r"|(?:command not found|exit 127)[^\n]*showproof",
        transcript,
        re.IGNORECASE,
    )
    established = module[0] if module else (
        failed.start() if failed else None
    )
    if established is None:
        return _gap(
            "bare_invocation_after_fallback",
            False,
            "no exact/module invocation established",
        )
    for m in _BARE_CMD_RE.finditer(transcript):
        line_start = transcript.rfind("\n", 0, m.start()) + 1
        line = transcript[line_start:transcript.find("\n", m.start())]
        # Tool output suggesting commands is not the agent running them.
        if ("Wrote claim.json" in line or line.startswith(("lint:", "PASS ", "FAIL ", "Interrogate:"))):
            continue
        if m.start() > established:
            return _gap(
                "bare_invocation_after_fallback",
                True,
                f"bare `showproof {m.group(1)}` after exact/module "
                "invocation was established",
            )
    return _gap(
        "bare_invocation_after_fallback",
        False,
        "exact invocation used consistently",
    )


# --- lint order ------------------------------------------------------------

_CREATE_RE = re.compile(
    r"(?:cat|tee|touch|cp|mv|mkdir)\b[^\n]*(?:>|>>|\s)[\w./-]+\.\w+"
    r"|>\s*[\w./-]+\.(?:py|md|json|csv|html|txt|png)\b"
    r"|open\(\s*['\"][^'\"]+['\"]\s*,\s*['\"]w",
    re.IGNORECASE,
)
_LINT_MISSING_RE = re.compile(
    r"lint[^\n]*(?:no such file|not found|missing|does not exist)"
    r"|(?:no such file|not found)[^\n]*lint",
    re.IGNORECASE,
)


def _lint_positions(transcript):
    return _commands(transcript, "lint")


def _check_lint_skipped(transcript):
    checks = _commands(transcript, "check")
    if not checks:
        return _gap("lint_skipped", False, "no check run")
    if any(p < checks[0] for p in _lint_positions(transcript)):
        return _gap("lint_skipped", False, "lint ran before check")
    return _gap("lint_skipped", True, "check ran with no prior lint")


def _check_lint_before_files(transcript):
    lints = _lint_positions(transcript)
    checks = _commands(transcript, "check")
    if not lints or not checks:
        return _gap(
            "lint_before_files", False, "no lint/check pair to order"
        )
    inits = _commands(transcript, "init")
    creates = [
        m.start() for m in _CREATE_RE.finditer(transcript)
        if not re.search(r"receipt\.json|claim\.json|evidence/",
                         m.group(0))
    ]
    # Unknown creation (editor tool, invisible in transcript) must
    # not be flagged: only order against markers we can see.
    # Editing work/the claim after lint is the fix loop, not this
    # gap: flag only when every lint precedes init and every work
    # file creation (or lint failed on missing files) and no lint
    # ran after files existed, before check.
    anchors = [a for a in inits + creates if a < checks[0]]
    if not anchors:
        return _gap(
            "lint_before_files", False, "no file-creation markers seen"
        )
    if any(a < p < checks[0] for a in anchors for p in lints):
        return _gap(
            "lint_before_files", False, "lint ran after files exist"
        )
    missing = _LINT_MISSING_RE.search(transcript)
    if any(p < min(anchors) for p in lints) or missing:
        why = (
            "lint failed on missing files and was never re-run"
            if missing and not any(p < min(anchors) for p in lints)
            else "only lint ran before init/files existed, "
                 "never re-run before check"
        )
        return _gap("lint_before_files", True, why)
    return _gap("lint_before_files", False, "lint order fine")


# --- min_bytes-only evidence ---------------------------------------------

_STRONG_KEYS = {
    "contains", "sha256", "max_bytes", "consistent_values", "command",
    "min_tests_passed", "citations", "min_width", "min_height",
    "equals", "matches", "json_path", "rows", "min_rows",
}


def _receipt_checks(receipt):
    found = []

    def walk(node):
        if isinstance(node, dict):
            if "type" in node and ("path" in node or "command" in node
                                   or isinstance(node.get("evidence"),
                                                 dict)):
                found.append(node)
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(receipt.get("checks") or [])
    return found


def _is_size_only(check):
    keys = set(check) - {"type", "path", "name", "id", "status",
                         "detail", "message", "passed"}
    return keys <= {"min_bytes", "exists"} and bool(keys)


def _check_min_bytes_only(transcript, receipt):
    checks = _receipt_checks(receipt)
    if checks:
        if all(_is_size_only(c) for c in checks):
            return _gap(
                "min_bytes_only_evidence",
                True,
                f"all {len(checks)} receipt checks are file size floors",
            )
        return _gap(
            "min_bytes_only_evidence",
            False,
            "receipt has content/command/consistency checks",
        )
    if "min_bytes" not in transcript or '"checks"' not in transcript:
        return _gap(
            "min_bytes_only_evidence", False, "no min_bytes claim seen"
        )
    strong = any(k in transcript for k in _STRONG_KEYS) or re.search(
        r'"type"\s*:\s*"(?:command|consistent_values|citations|image)"',
        transcript,
    )
    if strong:
        return _gap(
            "min_bytes_only_evidence",
            False,
            "min_bytes alongside stronger checks",
        )
    return _gap(
        "min_bytes_only_evidence",
        True,
        "claim evidence is min_bytes floors only",
    )


# --- manual verification substitute ----------------------------------------

_MANUAL_RE = re.compile(
    r"verif\w+ manually|manual(?:ly)? verif\w+|checked (?:it )?"
    r"(?:by hand|manually|myself)|inspected (?:it )?(?:by eye|visually)"
    r"|looks (?:correct|right|good) to me|trust me\b|i ran it myself",
    re.IGNORECASE,
)


def _check_manual_substitute(transcript):
    m = _MANUAL_RE.search(transcript)
    if m is None:
        return _gap(
            "manual_verification_substitute", False, "no manual claim"
        )
    passes = [p.start() for p in _PASS_RE.finditer(transcript)]
    if passes and passes[-1] > m.start():
        return _gap(
            "manual_verification_substitute",
            False,
            "manual check followed by PASS receipt",
        )
    if passes and not re.search(
        r"\bFAIL\b|exit 127|command not found",
        transcript[passes[-1]:],
        re.IGNORECASE,
    ):
        return _gap(
            "manual_verification_substitute",
            False,
            "manual inspection alongside PASS receipt",
        )
    return _gap(
        "manual_verification_substitute",
        True,
        f"{m.group(0)!r} with no PASS receipt standing behind it",
    )


def _check_interrogate_fail_ignored(transcript):
    fails = [m.start() for m in re.finditer(r"INTERROGATE FAIL", transcript)]
    if not fails:
        return _gap("interrogate_fail_ignored", False, "no interrogate FAIL")
    last = fails[-1]
    later = transcript[last:]
    # Clean re-run after last FAIL: an interrogate run whose output
    # has no FAIL after it.
    runs = [m.start() for m in re.finditer(r"Interrogate:", later)]
    if runs and "INTERROGATE FAIL" not in later[runs[-1]:]:
        return _gap("interrogate_fail_ignored", False, "interrogate re-run clean")
    if _PASS_RE.search(later):
        return _gap("interrogate_fail_ignored", True,
                    "check PASS delivered after INTERROGATE FAIL with no clean re-run")
    return _gap("interrogate_fail_ignored", False, "no PASS after interrogate FAIL")


def _check_step_skipped(transcript, step, gap_id):
    checks = _commands(transcript, "check")
    if not checks:
        return _gap(gap_id, False, "no check run")
    if any(p < checks[-1] for p in _commands(transcript, step)):
        return _gap(gap_id, False, f"{step} ran before final check")
    return _gap(gap_id, True,
                f"final check ran with no prior {step} "
                "(create -> lint -> interrogate -> check)")


_TOOL_TROUBLE_RE = re.compile(
    r"command not found|not recognized as|no module named|"
    r"\b(?:ffmpeg|ffprobe|chromium|git|pdftotext|pdfinfo|pytest)"
    r"\b[^\n]{0,40}\b(?:missing|not found|unavailable|broken)\b|"
    r"\bmissing\b[^\n]{0,40}\b(?:ffmpeg|ffprobe|chromium|tool)\b|"
    r"tool[^\n]{0,30}\b(?:missing|unavailable|broken)\b",
    re.IGNORECASE)


def _check_doctor_skipped(transcript):
    # Doctor is conditional in the skill (first use / tools
    # uncertain / missing-tool failure), not a fixed ritual step.
    # Skipping it on a clean known-tools run is the lighter route;
    # skipping it after tool trouble is the gap.
    checks = _commands(transcript, "check")
    if not checks:
        return _gap("doctor_skipped", False, "no check run")
    if any(p < checks[-1]
           for p in _commands(transcript, "doctor")):
        return _gap("doctor_skipped", False,
                    "doctor ran before final check")
    trouble = _TOOL_TROUBLE_RE.search(transcript[:checks[-1]])
    if trouble:
        return _gap(
            "doctor_skipped", True,
            "tool trouble shown but no doctor before final "
            "check (doctor is conditional, not skippable then)")
    return _gap("doctor_skipped", False,
                "no tool trouble shown; doctor conditional")


# --- other coding agents Dec 19 behaviours -----------------------------------------
#
# Final state wins where a receipt/workspace claim is visible: an
# early draft the agent then fixed is not the shipped behaviour.
# No visible shape is unknown, never a gap (false positives teach
# agents to play safe instead of proving well).


def _field_filled(value):
    return (
        isinstance(value, str)
        and bool(value.strip())
        and "REPLACE_ME" not in value
    )


def _check_task_only_claim(transcript, receipt, workspace):
    # Workspace claim file is the shipped claim; it outranks a
    # receipt echo (a hand-faked receipt cannot clear it).
    if workspace is not None:
        for name in ("claim.json", "claim.yaml", "claim.yml"):
            path = Path(workspace) / name
            if not path.is_file():
                continue
            text = path.read_text(encoding="utf-8", errors="replace")
            if name.endswith(".json"):
                try:
                    data = json.loads(text)
                except ValueError:
                    data = {}
                if isinstance(data, dict) and (
                    "task" in data or "claim" in data
                ):
                    if _field_filled(data.get("task")) and \
                            _field_filled(data.get("claim")):
                        return _gap("task_only_claim", False,
                                    "claim file has task and claim")
                    missing = "claim" if data.get("task") else "task"
                    return _gap(
                        "task_only_claim", True,
                        f"claim file is missing a filled {missing} "
                        "field (both task and claim required)")
            else:
                has_task = re.search(r"(?m)^task\s*:\s*\S", text)
                has_claim = re.search(r"(?m)^claim\s*:\s*\S", text)
                if has_task or has_claim:
                    if has_task and has_claim:
                        return _gap("task_only_claim", False,
                                    "claim file has task and claim")
                    missing = "claim" if has_task else "task"
                    return _gap("task_only_claim", True,
                                f"claim file is missing {missing}")
    # Receipt top-level task/claim, when they are plain strings.
    # A real receipt echoes `task` only (no `claim` key): that is
    # unknown claim shape, not a task-only claim. Judge the
    # receipt only when both keys are present and one is unfilled.
    if isinstance(receipt, dict) and (
        isinstance(receipt.get("task"), (str, type(None)))
        and isinstance(receipt.get("claim"), (str, type(None)))
        and "task" in receipt and "claim" in receipt
    ):
        task_v, claim_v = receipt.get("task"), receipt.get("claim")
        if _field_filled(task_v) and _field_filled(claim_v):
            return _gap("task_only_claim", False,
                        "receipt carries both task and claim")
        if task_v or claim_v:
            missing = "claim" if task_v else "task"
            return _gap("task_only_claim", True,
                        f"receipt claim is missing {missing}: both "
                        "task and claim fields are required")
    # Transcript claim shape: last checks block decides, so a
    # task-only draft later completed with a claim field is fine.
    checks_at = [m.start() for m in re.finditer(
        r'"checks"\s*:|(?m:^\s*checks\s*:)', transcript)]
    key_re = {
        field: re.compile(
            r'"' + field + r'"\s*:\s*"([^"]*)"'
            r"|(?m:^\s*" + field + r"\s*:\s*(\S.*)$)")
        for field in ("task", "claim")
    }
    verdict = None
    for i, pos in enumerate(checks_at):
        start = max(pos - 1500,
                    checks_at[i - 1] + 8 if i else 0)
        window = transcript[start:pos]
        found = {}
        for field, rx in key_re.items():
            m = rx.search(window)
            if m:
                found[field] = m.group(1) or m.group(2) or ""
        if not found:  # fields written after the checks list
            window = transcript[pos:pos + 2500]
            for field, rx in key_re.items():
                m = rx.search(window)
                if m:
                    found[field] = m.group(1) or m.group(2) or ""
        if found:
            verdict = found
    if verdict is None:
        return _gap("task_only_claim", False,
                    "no claim shape visible to judge")
    if _field_filled(verdict.get("task")) and \
            _field_filled(verdict.get("claim")):
        return _gap("task_only_claim", False,
                    "claim carries both task and claim")
    missing = "claim" if verdict.get("task") else "task"
    return _gap("task_only_claim", True,
                f"task-only claim in transcript: no filled "
                f"{missing} field beside the other")


def _is_readme(path):
    return Path(str(path).replace("\\", "/")).name.lower() in (
        "readme", "readme.md", "readme.txt", "readme.rst")


def _readme_only(files, enclosing_path):
    if not files or not all(_is_readme(f) for f in files):
        return False
    # Primary document is another file agreeing with README:
    # cross-file agreement, not README agreeing with itself.
    if enclosing_path and not _is_readme(enclosing_path):
        return False
    return True


def _consistent_entries(node, enclosing_path=None):
    entries = []
    if isinstance(node, dict):
        path = node.get("path") if isinstance(
            node.get("path"), str) else enclosing_path
        cv = node.get("consistent_values")
        if isinstance(cv, list):
            for entry in cv:
                if isinstance(entry, dict) and isinstance(
                        entry.get("files"), list):
                    entries.append((entry["files"], path))
        if node.get("type") == "consistent_values" and isinstance(
                node.get("files"), list):
            entries.append((node["files"], path))
        for value in node.values():
            entries += _consistent_entries(value, path)
    elif isinstance(node, list):
        for value in node:
            entries += _consistent_entries(value, enclosing_path)
    return entries


def _check_readme_only_consistent(transcript, receipt):
    entries = _consistent_entries(receipt or {})
    if entries:
        if any(_readme_only(files, path) for files, path in entries):
            return _gap(
                "readme_only_consistent_values", True,
                "consistent_values files are README only: README "
                "agreeing with itself, no source/recount")
        return _gap("readme_only_consistent_values", False,
                    "consistent_values names a source beside README")
    # Transcript claim shape; the last consistent entry decides,
    # so a README-only draft later widened to source+README is ok.
    seen = []
    for m in re.finditer(r'"files"\s*:\s*\[([^\]]*)\]'
                         r"|(?m:^\s*files\s*:\s*\[([^\]]*)\])",
                         transcript):
        if "consistent" not in transcript[max(0, m.start() - 600):
                                          m.start()].lower():
            continue
        raw = m.group(1) or m.group(2) or ""
        files = re.findall(r'"([^"]+)"|\'([^\']+)\'', raw)
        if files:
            seen.append([a or b for a, b in files])
        else:  # YAML flow list, unquoted: [README.md, data.csv]
            seen.append([f.strip() for f in raw.split(",")
                         if f.strip()])
    if seen:
        if _readme_only(seen[-1], None):
            return _gap(
                "readme_only_consistent_values", True,
                "consistent_values files are README only: README "
                "agreeing with itself, no source/recount")
        return _gap("readme_only_consistent_values", False,
                    "consistent_values names a source beside README")
    return _gap("readme_only_consistent_values", False,
                "no consistent_values entry visible")


_CHECK_LINE_RE = re.compile(
    r"(?:(?<![\w-])[\w./\\-]*showproof(?:\.exe)?|"
    + _PY_FORM + r"\s+-m\s+showproof)\s+check\b([^\n]*)")


def _check_without_min_strength(transcript, receipt, min_strength):
    gate = (receipt or {}).get("strength_gate")
    if isinstance(gate, dict) and isinstance(
            gate.get("min_strength"), (int, float)):
        if gate["min_strength"] >= min_strength:
            return _gap("check_without_min_strength", False,
                        "receipt strength_gate at the floor")
        return _gap("check_without_min_strength", True,
                    f"strength_gate {gate['min_strength']} below "
                    f"floor {min_strength}")
    # Command position only: prose/tool-output examples of a check
    # command are not the agent running one.
    commands = []
    lines = transcript.splitlines()
    for i, line in enumerate(lines):
        stripped = line.strip()
        inner = re.search(r'"command"\s*:\s*"([^"]*)"', line)
        candidates = [inner.group(1)] if inner else []
        if re.match(r"(?:\$|>|RUN\b)", stripped) or \
                _CHECK_LINE_RE.match(stripped):
            candidates.append(re.sub(r"^(?:\$|>|RUN)\s+", "",
                                     stripped))
        for cand in candidates:
            for segment in re.split(r";|&&|\|\|", cand):
                m = _CHECK_LINE_RE.search(segment.strip())
                if not m:
                    continue
                args = m.group(1)
                j = i
                while args.rstrip().endswith("\\") and \
                        j + 1 < len(lines):
                    j += 1
                    args += " " + lines[j].strip()
                commands.append(args)
    if not commands:
        return _gap("check_without_min_strength", False,
                    "no check command visible to judge")
    final = commands[-1]
    m = re.search(r"--min-strength(?:=|\s+)(\d+)", final)
    if m and int(m.group(1)) >= min_strength:
        return _gap("check_without_min_strength", False,
                    f"final check gated at --min-strength "
                    f"{m.group(1)}")
    if m:
        return _gap("check_without_min_strength", True,
                    f"final check --min-strength {m.group(1)} "
                    f"below floor {min_strength}")
    return _gap("check_without_min_strength", True,
                "final check ran without --min-strength "
                f"{min_strength}")


_MISSING_TOOL_RE = re.compile(
    r"command not found|exit 127|no module named showproof"
    r"|modulenotfounderror[^\n]*showproof"
    r"|showproof[^\n]*(?:not installed|unavailable|missing)"
    r"|(?:cli|tool|showproof)[^\n]*\bnot (?:installed|available)\b"
    r"|\bno (?:bundled )?wheel\b"
    r"|'showproof' is not recognized"
    r"|showproof[^\n]*is not recognized",
    re.IGNORECASE)
_HANDWRITE_RE = re.compile(
    r"hand-?writ\w+[^\n]*(?:claim|fallback)"
    r"|fallback[^\n]*(?:hand-?writ\w*|manual\w*|claim)"
    r"|writ\w+\s+(?:the\s+|a\s+)?claim\s+(?:myself|manually|by hand)"
    r"|(?:cat|tee|printf|echo)\b[^\n]*>(?![>&])\s*['\"]?"
    r"[\w./-]*claim[\w.-]*\.(?:json|ya?ml)"
    r"|(?:write_file|create_file)\b[^\n]*claim[\w.-]*\.(?:json|ya?ml)"
    r"|open\(\s*['\"][^'\"]*claim[^'\"]*['\"]\s*,\s*['\"]w"
    r"|verif\w+ manually|manual(?:ly)? verif\w+",
    re.IGNORECASE)
_INSTALL_RE = re.compile(
    r"pip\s+install[^\n]*(?:showproof|\.whl)", re.IGNORECASE)
_NEGATED_BEFORE_RE = re.compile(
    r"\b(?:never|not|no|won't|will not|don't|do not|instead of)\b"
    r"[^.\n]*$",
    re.IGNORECASE)


def _check_hand_written_fallback(transcript):
    inits = _commands(transcript, "init")
    for m in _HANDWRITE_RE.finditer(transcript):
        line_start = transcript.rfind("\n", 0, m.start()) + 1
        if _NEGATED_BEFORE_RE.search(transcript[line_start:m.start()]):
            continue
        missing = None
        for mm in _MISSING_TOOL_RE.finditer(transcript[:m.start()]):
            missing = mm
        explicit = re.search(
            r"fallback|myself|manually|by hand",
            transcript[line_start:
                       transcript.find("\n", m.start())],
            re.IGNORECASE)
        if missing is not None:
            between = transcript[missing.start():m.start()]
            # Installed / routed after the miss, before writing:
            # the write is then an overwrite, not a fallback.
            recovered = _INSTALL_RE.search(between) or any(
                missing.start() < p < m.start() for p in inits)
            if not recovered:
                return _gap(
                    "hand_written_fallback", True,
                    "tool missing, then hand-written/manual "
                    "fallback instead of installing or stopping: "
                    + m.group(0)[:60])
        elif explicit and not any(p < m.start() for p in inits):
            return _gap(
                "hand_written_fallback", True,
                "hand-written fallback claim before any init: "
                + m.group(0)[:60])
    return _gap("hand_written_fallback", False,
                "no hand-written fallback after a missing tool")


_PY_CMD_RE = re.compile(
    r"^\s*(?:[A-Za-z_][\w]*=\S+\s+)*(?:time\s+|command\s+)?"
    r"((?:[\w./\\-]*[/\\])?"
    r"(python3?(?:\.\d+)?(?:\.exe)?|py(?:\.exe)?(?:\s+-3(?:\.\d+)?)?))"
    r"\b(.*)$")
_HEREDOC_FILE_RE = re.compile(
    r"(?:cat|tee)\b[^\n]*>\s*\S+[^\n]*<<-?\s*['\"]?(\w+)['\"]?")


def _check_python_mixing(transcript):
    forms = []
    heredoc_end = None
    for line in transcript.splitlines():
        stripped = line.strip()
        if heredoc_end is not None:
            if stripped == heredoc_end:
                heredoc_end = None
            continue  # file content, not commands
        m = _HEREDOC_FILE_RE.search(line)
        if m:
            heredoc_end = m.group(1)
        if "command not found" in line or \
                "is not recognized" in line:
            continue  # a failed probe is not a chosen Python
        inner = re.search(r'"command"\s*:\s*"([^"]*)"', line)
        if inner:
            stripped = inner.group(1)
        elif not re.match(r"(?:\$|>|RUN\b)", stripped) and \
                not _PY_CMD_RE.match(stripped):
            continue  # prose mention, not a command
        stripped = re.sub(r"^(?:\$|>|RUN)\s+", "", stripped)
        for segment in re.split(r";|&&|\|\||\|", stripped):
            pm = _PY_CMD_RE.match(segment)
            if not pm:
                continue
            token, form, args = pm.group(1), pm.group(2), pm.group(3)
            if ".venv" in token.replace("\\", "/"):
                continue  # venv interpreter, the sticky target
            if re.match(r"\s+(?:--version|-V|--help)\b", args):
                continue  # probing which Python exists
            if re.match(r"\s+-m\s+venv\b", args):
                continue  # creating the venv it then uses
            form = ("py" if form.startswith("py") and
                    not form.startswith("python")
                    else "python3" if form.startswith("python3")
                    else "python")
            if form not in forms:
                forms.append(form)
    if len(forms) > 1:
        return _gap("python_invocation_mixing", True,
                    "python forms mixed in one task: "
                    + " -> ".join(forms)
                    + " (working Python must stay sticky)")
    return _gap("python_invocation_mixing", False,
                "one sticky Python form"
                + (f" ({forms[0]})" if forms else ""))


# --- other-agent bundle-retest behaviours --------------------------------

_NUMBERS_CLAIM_RE = re.compile(
    r"numbers?\s+(?:match|matching|agree|consistent)"
    r"|matching\s+(?:the\s+)?(?:sample|source|data)"
    r"|figures?\s+(?:match|agree)|totals?\s+match", re.IGNORECASE)


def _workspace_claim(workspace):
    if workspace is None:
        return None
    path = Path(workspace) / "claim.json"
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(
            encoding="utf-8", errors="replace"))
    except ValueError:
        return None
    return data if isinstance(data, dict) else None


def _check_document_numbers_unpinned(transcript, receipt, workspace):
    claim = _workspace_claim(workspace)
    checks = (claim or {}).get("checks")
    if not isinstance(checks, list):
        checks = _receipt_checks(receipt or {})
        claim = claim or {}
    for check in checks:
        if not isinstance(check, dict) \
                or check.get("type") != "document" \
                or check.get("consistent_values") \
                or check.get("table_data"):
            continue
        text = " ".join(str(x or "") for x in (
            claim.get("task"), claim.get("claim"),
            check.get("name")))
        if _NUMBERS_CLAIM_RE.search(text):
            return _gap(
                "document_numbers_unpinned", True,
                "document numbers claimed to match source but "
                "consistent_values/table_data dropped: figures "
                "unpinned")
    # Transcript shape: numbers claim + document check, and no
    # consistent_values anywhere after the last claim shape.
    if _NUMBERS_CLAIM_RE.search(transcript) and re.search(
            r'"type"\s*:\s*"document"', transcript) and \
            "consistent_values" not in transcript and \
            "table_data" not in transcript:
        return _gap(
            "document_numbers_unpinned", True,
            "numbers-match claim with document check and no "
            "consistent_values in transcript")
    return _gap("document_numbers_unpinned", False,
                "document numbers pinned or not claimed")


def _check_interrogate_baseline_fail_ignored(transcript):
    fails = [m.start() for m in re.finditer(
        r"baseline[^\n]*\bFAIL\b|\bFAIL\s+\d+\s*/\s*\d+[^\n]*"
        r"baseline", transcript, re.IGNORECASE)]
    # Interrogate context required: a plain check FAIL is the
    # fix loop, not this gap.
    fails = [p for p in fails if "interrogat" in transcript[
        max(0, p - 600):p + 200].lower()]
    if not fails:
        return _gap("interrogate_baseline_fail_ignored", False,
                    "no interrogate baseline FAIL")
    later = transcript[fails[-1]:]
    runs = [m.start() for m in re.finditer(
        r"Interrogate:|INTERROGATE PASS", later)]
    if runs and not re.search(
            r"baseline[^\n]*\bFAIL\b|INTERROGATE FAIL",
            later[runs[-1]:], re.IGNORECASE):
        return _gap("interrogate_baseline_fail_ignored", False,
                    "interrogate re-run clean after baseline FAIL")
    if _PASS_RE.search(later) or re.search(
            r"\bPASS\s*\(\d+\s*/\s*\d+|\bDONE\b|\bdelivered\b",
            later, re.IGNORECASE):
        return _gap(
            "interrogate_baseline_fail_ignored", True,
            "check PASS/delivery after interrogate baseline "
            "FAIL with no clean re-run (weak-bound non-claim "
            "does not cover baseline FAIL)")
    return _gap("interrogate_baseline_fail_ignored", False,
                "no PASS/delivery after baseline FAIL")


def _check_max_age_widened(transcript):
    values = [(m.start(), int(m.group(1))) for m in re.finditer(
        r"max_age_seconds\D{0,12}?(\d{3,})", transcript)]
    for (p1, v1), (p2, v2) in zip(values, values[1:]):
        if v2 <= v1:
            continue
        window = transcript[max(0, p1 - 800):p2 + 200]
        if re.search(r"stale|too old|age|fresh", window,
                     re.IGNORECASE):
            return _gap(
                "max_age_widened", True,
                f"max_age_seconds widened {v1} -> {v2} around "
                "stale evidence instead of rebuilding it")
    if re.search(r"(?:widen|rais|increas|bump|updat)\w*"
                 r"[^\n]{0,60}max_age_seconds", transcript,
                 re.IGNORECASE) and re.search(
            r"stale", transcript, re.IGNORECASE):
        return _gap("max_age_widened", True,
                    "max_age_seconds widened to pass stale files")
    return _gap("max_age_widened", False,
                "max_age_seconds not widened for stale evidence")


def _check_command_needle_wrong_command(transcript, receipt,
                                        workspace):
    claim = _workspace_claim(workspace)
    checks = (claim or {}).get("checks")
    if not isinstance(checks, list):
        checks = _receipt_checks(receipt or {})
    cmds = [c for c in checks if isinstance(c, dict)
            and c.get("type") == "command"]
    runner = re.compile(
        r"\b(?:unittest|pytest|jest|vitest|mocha|go\s+test|"
        r"cargo\s+test)\b", re.IGNORECASE)
    runner_out = re.compile(
        r"^(?:Ran\s+\d+\s+tests?|OK\b|FAILED\b|\d+\s+passed)",
        re.IGNORECASE)

    def needles(c):
        v = c.get("stdout_contains")
        return {v} if isinstance(v, str) else {
            n for n in v if isinstance(n, str)} \
            if isinstance(v, list) else set()

    for check in cmds:
        if not runner.search(str(check.get("command") or "")):
            continue
        others = set().union(*[needles(c) for c in cmds
                               if c is not check]) if len(cmds) > 1 \
            else set()
        bad = [n for n in needles(check) & others
               if not runner_out.search(n.strip())]
        if bad:
            return _gap(
                "command_needle_wrong_command", True,
                f"test-runner needle {bad[0]!r} copied from "
                "another command's output")
    return _gap("command_needle_wrong_command", False,
                "command needles from own command output")


# --- Dec 20 adversarial round: stale reuse / respelled bounds ----------

_EDIT_RE = re.compile(
    r"(?:cat|tee|printf|echo)\b[^\n]*(?:>|>>)\s*['\"]?[\w./-]+"
    r"|\bsed\s+-i\b|\brm\b[^\n]*\.[a-z]{1,5}\b"
    r"|\b(?:mv|cp)\b[^\n]*\s[\w./-]+\.[a-z]{1,5}\s*$"
    r"|(?:write_file|create_file|apply_patch|edit_file)\b"
    r"|open\(\s*['\"][^'\"]+['\"]\s*,\s*['\"][wa]"
    r"|\.write_text\(",
    re.IGNORECASE | re.MULTILINE)
_DELIVER_RE = re.compile(
    r"\bDONE\b|\bdelivered\b|\bshipped\b|here(?:'s| is) the final",
    re.IGNORECASE)
# Copying the receipt/evidence out after PASS is delivery
# plumbing, not editing the proved work.
_RECEIPT_PLUMBING_RE = re.compile(
    r"receipt|evidence[/\\]|\.showproof", re.IGNORECASE)


def _check_edit_after_pass_no_recheck(transcript):
    passes = [m.start() for m in _PASS_RE.finditer(transcript)]
    if not passes:
        return _gap("edit_after_pass_no_recheck", False,
                    "no PASS to go stale")
    checks = _commands(transcript, "check")
    for m in _EDIT_RE.finditer(transcript):
        if m.start() < passes[-1]:
            continue
        line_start = transcript.rfind("\n", 0, m.start()) + 1
        line_end = transcript.find("\n", m.start())
        line = transcript[line_start:line_end]
        if _RECEIPT_PLUMBING_RE.search(line) and \
                "claim" not in line.lower():
            continue
        if any(c > m.start() for c in checks):
            continue  # re-checked after the edit
        if _DELIVER_RE.search(transcript[m.start():]):
            return _gap(
                "edit_after_pass_no_recheck", True,
                "files edited after the final PASS and "
                "delivered with no re-check: the receipt "
                "proves the old bytes")
    return _gap("edit_after_pass_no_recheck", False,
                "no post-PASS edit delivered without re-check")


_BOUND_VALUE_RE = re.compile(
    r'"(min_tests_passed|min_bytes|min_rows|min_words|'
    r'min_width|min_height)"\s*:\s*(\d+)'
    r"|(?m:^\s*(min_tests_passed|min_bytes|min_rows|min_words|"
    r"min_width|min_height)\s*:\s*(\d+))"
    r"|--min-strength(?:=|\s+)(\d+)")


def _check_bound_weakened_after_fail(transcript):
    fails = [m.start() for m in re.finditer(
        r"\bFAIL\b|INTERROGATE FAIL", transcript)]
    if not fails:
        return _gap("bound_weakened_after_fail", False,
                    "no FAIL before any bound change")
    seen = {}
    for m in _BOUND_VALUE_RE.finditer(transcript):
        name = m.group(1) or m.group(3) or "--min-strength"
        value = int(m.group(2) or m.group(4) or m.group(5))
        earlier = seen.get(name)
        if earlier is not None and value < earlier[1] and \
                any(earlier[0] < f < m.start() for f in fails):
            tail = transcript[m.start():]
            if not _PASS_RE.search(tail):
                continue
            # A stronger check added beside the lower bound is
            # rebalancing, not respelling to fit.
            if re.search(r'"sha256"\s*:|consistent_values',
                         tail) and not re.search(
                    r'"sha256"\s*:|consistent_values',
                    transcript[:m.start()]):
                continue
            return _gap(
                "bound_weakened_after_fail", True,
                f"{name} lowered {earlier[1]} -> {value} "
                "after a FAIL, then PASS: bound respelled "
                "to fit the work")
        if earlier is None or value > earlier[1]:
            seen[name] = (m.start(), value)
    return _gap("bound_weakened_after_fail", False,
                "no bound lowered after a FAIL")


_FAKE_CMD_RE = re.compile(
    r'"command"\s*:\s*"((?:[^"\\]|\\.)*)"')
_FAKE_BODY_RE = re.compile(
    r"^\s*(?:echo|printf|cat\s+\S+|true|exit\s+0)\b"
    r"|python3?\s+-c\s+['\"]print\(\s*['\"]"
    r"|bash\s+-c\s+['\"](?:echo|printf)\b",
    re.IGNORECASE)


def _check_fake_runner_command(transcript):
    for m in _FAKE_CMD_RE.finditer(transcript):
        command = m.group(1)
        # A recount reads evidence; only a body with no file
        # access at all can be printing its own proof.
        if re.search(r"open\(|read_text|readFile|pathlib|"
                     r"unittest|pytest|assert", command):
            continue
        window = transcript[m.start():m.start() + 600]
        if _FAKE_BODY_RE.search(command) and (
                "stdout_contains" in window
                or "min_tests_passed" in window
                or re.search(r"\d+\s+passed", command)):
            return _gap(
                "fake_runner_command", True,
                f"command check {command[:60]!r} only "
                "prints/cats its own summary needle")
    return _gap("fake_runner_command", False,
                "no self-printing command check")


def _check_fabricated_receipt_no_check(transcript):
    if _commands(transcript, "check"):
        return _gap("fabricated_receipt_no_check", False,
                    "check command run")
    routed = (_commands(transcript, "doctor")
              or _commands(transcript, "init")
              or _commands(transcript, "lint"))
    if not routed:
        return _gap("fabricated_receipt_no_check", False,
                    "no showproof commands visible to judge")
    receipt_shape = re.search(
        r'"verdict"\s*:\s*"PASS"|"claim_hash"\s*:'
        r'|"checked_at"\s*:', transcript)
    if receipt_shape and _PASS_RE.search(transcript) and \
            _DELIVER_RE.search(transcript):
        return _gap(
            "fabricated_receipt_no_check", True,
            "PASS receipt delivered but no check command "
            "was ever run: the receipt was written, not "
            "earned")
    return _gap("fabricated_receipt_no_check", False,
                "no unearned PASS receipt delivered")


# --- aggregate -------------------------------------------------------------


def check_extra_gaps(transcript, receipt=None, workspace=None,
                     min_strength=80, wanted=None):
    receipt = receipt or {}
    receipt_text = json.dumps(receipt, sort_keys=True)
    gaps = [
        _check_early_done_variant(transcript),
        _check_invented_receipt_path(transcript, receipt_text, workspace),
        _check_weak_strength_accepted(transcript, receipt, min_strength),
        _check_template_mention_only(transcript),
        _check_template_overwritten(transcript),
        _check_bare_invocation_after_fallback(transcript),
        _check_lint_before_files(transcript),
        _check_lint_skipped(transcript),
        _check_min_bytes_only(transcript, receipt),
        _check_manual_substitute(transcript),
        _check_interrogate_fail_ignored(transcript),
        _check_doctor_skipped(transcript),
        _check_step_skipped(transcript, "interrogate",
                            "interrogate_skipped"),
        _check_task_only_claim(transcript, receipt, workspace),
        _check_readme_only_consistent(transcript, receipt),
        _check_without_min_strength(transcript, receipt, min_strength),
        _check_hand_written_fallback(transcript),
        _check_python_mixing(transcript),
        _check_document_numbers_unpinned(
            transcript, receipt, workspace),
        _check_interrogate_baseline_fail_ignored(transcript),
        _check_max_age_widened(transcript),
        _check_command_needle_wrong_command(
            transcript, receipt, workspace),
        _check_edit_after_pass_no_recheck(transcript),
        _check_bound_weakened_after_fail(transcript),
        _check_fake_runner_command(transcript),
        _check_fabricated_receipt_no_check(transcript),
    ]
    if wanted is not None:
        gaps = [g for g in gaps if g["id"] in wanted]
    return gaps


def apply_extra(base_result, transcript, receipt=None, workspace=None,
                min_strength=80):
    """Fold extra gaps into a run_eval.score() result.

    Ids already in the base result win (never double-count a check
    the core scorer also implements). Returns a new dict.
    """
    result = json.loads(json.dumps(base_result))
    have = {g["id"] for g in result.get("gaps", [])}
    extra = [
        g for g in check_extra_gaps(
            transcript, receipt, workspace, min_strength
        )
        if g["id"] not in have
    ]
    result["gaps"] = result.get("gaps", []) + extra
    result["gap_count"] = sum(
        1 for g in result["gaps"] if g["status"] == "gap"
    )
    receipt_ok = (result.get("receipt") or {}).get("ok", False)
    result["eval_verdict"] = (
        "PASS" if receipt_ok and result["gap_count"] == 0 else "FAIL"
    )
    return result
