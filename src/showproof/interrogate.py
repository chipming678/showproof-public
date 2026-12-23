"""Adversarial self-test: attack a claim, report false-PASS risks.

Deterministic, no LLM judge. The claim's directory is copied to a
temp sandbox (originals are never modified), the claim must PASS
there first (baseline), then each piece of file evidence is
mutated one at a time -- removed, emptied, swapped for same-size
filler, cross-swapped with another evidence file, aged stale,
number-flipped -- and only the checks that
reference it are re-run. A check that still PASSes after its
evidence was destroyed is a false-PASS risk: the claim would
pass on fake work. Static attacks cover what mutation cannot:
fake-runner command checks (echo/true/self-printed summaries),
own-checks claims with no independent anchor (every expected
value copied from the deliverable, own tests anchored only by
their runner, one exact value repeated with no recount/source
route), weak bounds (the lint warnings, a freshness bound respelled
wider than a month), low proof strength, evidence paths
escaping the sandbox, a literal-only script/Makefile recipe
posing as a test runner, and a supplied receipt that no
longer matches the claim (stale/forged/reused receipt:
future or unparseable timestamp, counts or strength that do
not match the claim, evidence newer than the receipt).
"""
from __future__ import annotations

import copy
import json
import os
import re
import shutil
import tempfile
import time

# Copy bounds: interrogation must not become a disk DoS on a huge
# tree. Past the cap the copy is refused with a clear error
# instead of silently attacking a partial sandbox.
_MAX_COPY_BYTES = 512 * 1024 * 1024
_MAX_COPY_FILES = 20000
_SKIP_DIRS = {"__pycache__", ".showproof"}
_PATH_FIELDS = ("path", "before", "after", "baseline")
_STALE_DAYS = 31


class InterrogateError(ValueError):
    """The claim cannot be interrogated (usage/tool error)."""


def _check_name(check, index):
    return str(check.get("name") or f"{check.get('type', 'check')}#{index}")


# Warn-level coverage caps: strength is capped (79, or 89 for
# own-tests) but no check is false-PASSing. Final2 run 1: the
# guard converted 10/10 real passes into FAIL on this alone
# and the weak model looped 32 interrogates. A cap alone is
# named and check proceeds; any other risk still blocks.
_WARN_CAP_ATTACKS = {"input-coverage-gap", "deliverable-gap",
                     "own-checks", "git-self-pin"}


def warn_cap_only(report) -> bool:
    """True when baseline PASSes and every risk is a warn-level
    coverage cap -- nothing else blocks check."""
    risks = report.get("risks") or []
    return bool(
        risks
        and (report.get("baseline") or {}).get("verdict")
        == "PASS"
        and all(r.get("severity") == "warn"
                and r.get("attack") in _WARN_CAP_ATTACKS
                for r in risks if isinstance(r, dict))
        and all(isinstance(r, dict) for r in risks))


def _evidence_paths(check):
    """Relative evidence paths a check references (may be absolute)."""
    paths = []
    for field_name in _PATH_FIELDS:
        value = check.get(field_name)
        if isinstance(value, str) and value:
            paths.append(value)
    for entry in check.get("consistent_values") or []:
        if isinstance(entry, dict):
            for value in entry.get("files") or []:
                if isinstance(value, str) and value:
                    paths.append(value)
    return paths


def _escapes(base, value):
    if os.path.isabs(value):
        return True
    joined = os.path.normpath(os.path.join(base, value))
    return os.path.commonpath([joined, base]) != base


def _copy_tree(base, dest):
    total = [0, 0]

    def ignore(directory, names):
        skipped = []
        for name in names:
            path = os.path.join(directory, name)
            if name in _SKIP_DIRS and os.path.isdir(path):
                skipped.append(name)
            elif os.path.islink(path) and os.path.isdir(path):
                # A directory symlink can point anywhere; copying
                # through it would let a mutation write outside
                # the sandbox. Skip it (checks needing it FAIL
                # baseline, which is reported, not hidden).
                skipped.append(name)
        return skipped

    def copy_file(src, dst):
        total[0] += os.path.getsize(src)
        total[1] += 1
        if total[0] > _MAX_COPY_BYTES or total[1] > _MAX_COPY_FILES:
            raise InterrogateError(
                "claim directory too large to interrogate "
                f"(>{_MAX_COPY_BYTES // (1024 * 1024)}MB or "
                f">{_MAX_COPY_FILES} files); interrogate a "
                "narrower claim directory")
        # copy2 follows symlinks: a file symlink to outside the
        # tree becomes a real copy inside, so mutations can
        # never write through it to the original.
        return shutil.copy2(src, dst)

    shutil.copytree(base, dest, ignore=ignore, copy_function=copy_file)


def _fake_runner_risks(check, index):
    # Reuse the calibrated command model lint/strength/check
    # share (strength.command_assessment): a cruder local regex
    # flagged every inline -c recount and every direct pytest
    # run without expect_runner, so honestly filled templates
    # (web/api/document/data recounts, code/api test commands)
    # could never interrogate clean. Constant-derived inline
    # prints and self-printed needles/summaries are still
    # caught there; evidence-derived recounts are not fake.
    from .strength import command_assessment
    risks = []
    name = _check_name(check, index)
    assessed = command_assessment(check)
    if assessed["trivial"]:
        risks.append(("fake-runner", name, "high",
                      "command only prints/succeeds "
                      f"({assessed['shown'][:60]!r}); it proves "
                      "nothing ran"))
    for needle in assessed.get("self_printed", []):
        risks.append(("fake-runner", name, "high",
                      f"output needle {needle!r} is printed by "
                      "the command itself; the command can print "
                      "its own proof"))
    provenance = assessed.get("provenance")
    if provenance == "self-printed":
        risks.append(("fake-runner", name, "high",
                      "summary-shaped literal in the command: "
                      "the test-count summary is self-printed"))
    elif provenance == "unverifiable":
        risks.append(("fake-runner", name, "warn",
                      "min_tests_passed beside a command that is "
                      "not an identifiable test runner and has no "
                      "expect_runner declaration: a self-printed "
                      "summary can satisfy the count"))
    elif provenance == "declared-custom":
        risks.append(("fake-runner", name, "warn",
                      "expect_runner 'custom' is declared trust: "
                      "the runner identity is not verified"))
    return risks


def _command_escapes_sandbox(command):
    """Absolute/parent path in a command, program token aside.

    An absolute interpreter/program path (the venv python an
    agent is told to point commands at) is normal and confines
    nothing; an absolute or parent-relative data path reads or
    writes outside the sandbox copy, where mutations cannot
    reach it."""
    import shlex
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()
    while tokens and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[0]):
        tokens.pop(0)  # leading env assignments
    if tokens:
        tokens.pop(0)  # the program itself
    rest = " ".join(tokens)
    return bool(re.search(r"(^|[\s'\"(=])(/|\.\./)", rest))


def _number_relevant(check):
    """Does this check pin an exact number in the evidence?

    Bounds are not pins: a data check's min_rows asserts shape,
    so flipping a data cell's value surviving it is correct
    behaviour, not a false PASS (the exact count is pinned by
    the summary/recount checks beside it). Only exact values --
    a numeric equals, a digit-bearing needle, consistent_values
    -- make a number flip a meaningful attack."""
    if check.get("consistent_values"):
        return True
    for field_name in ("contains", "stdout_contains"):
        needles = check.get(field_name) or []
        if isinstance(needles, str):
            needles = [needles]
        if any(isinstance(n, str) and re.search(r"\d", n)
               for n in needles):
            return True
    equals = check.get("equals")
    if isinstance(equals, (int, float)) and not isinstance(equals, bool):
        return True
    return False


def _flip_number_at(text, start=0):
    match = re.search(r"\d+(?:\.\d+)?", text[start:])
    if not match:
        return None
    begin, end = start + match.start(), start + match.end()
    value = float(match.group(0)) + 1
    replacement = str(int(value)) if value == int(value) \
        else repr(value)
    return text[:begin] + replacement + text[end:]


def _flipped_number_text(number):
    value = float(number) + 1
    return str(int(value)) if value == int(value) else repr(value)


def _flip_pinned_number(text, checks):
    """Flip a number a check actually pins, not the file's first.

    Flipping the first number anywhere flagged checks whose
    pinned needle (a dated title, a total) sat later in the
    file: the needle still matched, so the check 'survived' an
    attack that never touched its evidence. The same trap sat
    in consistent_values: flipping a document's first number
    (its year) left the label-adjacent pinned value untouched
    and flagged an honest document claim. Flip every
    occurrence of the pinned needle (a total repeated in a
    summary and a body must not keep matching on the copy the
    attack skipped), else the consistent_values value beside
    its label / pattern capture, else the exact equals value,
    else the first number. Flips accumulate across checks
    referencing the same file, so every pinned number in
    it moves in one attack."""
    changed = False
    for check in checks:
        for field_name in ("contains", "stdout_contains"):
            needles = check.get(field_name) or []
            if isinstance(needles, str):
                needles = [needles]
            for needle in needles:
                if isinstance(needle, str) \
                        and re.search(r"\d", needle) \
                        and needle in text:
                    flipped_needle = re.sub(
                        r"\d+(?:\.\d+)?",
                        lambda m: _flipped_number_text(m.group(0)),
                        needle, count=1)
                    if flipped_needle != needle:
                        text = text.replace(needle,
                                            flipped_needle)
                        changed = True
    for check in checks:
        for entry in check.get("consistent_values") or []:
            if not isinstance(entry, dict):
                continue
            pattern = entry.get("pattern")
            label = entry.get("label")
            regexes = []
            if isinstance(pattern, str) and pattern:
                regexes.append(pattern)
            if isinstance(label, str) and label.strip():
                regexes.append(
                    r"(?i)[\"'']?(?<![A-Za-z0-9])"
                    + re.escape(label.strip())
                    + r"(?![A-Za-z0-9])[\"'']?[\s*_]*"
                    r"(?:[:=]\s*|\s+)[\s*_]*"
                    r"[$\u20ac\u00a3\u00a5]?\s*"
                    r"([+-]?[0-9](?:[0-9,_ ]*[0-9])?"
                    r"(?:\.[0-9]+)?%?)")
            for regex in regexes:
                try:
                    compiled = re.compile(regex)
                except re.error:
                    continue
                if compiled.groups < 1:
                    continue
                flipped_any = []

                def _flip_capture(match):
                    captured = match.group(1)
                    number = re.search(
                        r"\d[\d,_ ]*(?:\.\d+)?", captured)
                    if not number:
                        return match.group(0)
                    plain = number.group(0).replace(",", "") \
                        .replace("_", "").replace(" ", "")
                    try:
                        replacement = _flipped_number_text(plain)
                    except ValueError:
                        return match.group(0)
                    flipped_any.append(True)
                    start, end = match.span(1)
                    inner = (captured[:number.start()]
                             + replacement
                             + captured[number.end():])
                    return (match.group(0)[:start - match.start()]
                            + inner
                            + match.group(0)[end - match.start():])

                flipped = compiled.sub(_flip_capture, text)
                if flipped_any and flipped != text:
                    text = flipped
                    changed = True
            value = entry.get("value")
            if isinstance(value, (int, float)) \
                    and not isinstance(value, bool):
                token = str(int(value)) if float(value).is_integer() \
                    else str(value)
                flipped = re.sub(
                    r"(?<![\d.])" + re.escape(token) + r"(?![\d.])",
                    _flipped_number_text(token), text)
                if flipped != text:
                    text = flipped
                    changed = True
    for check in checks:
        equals = check.get("equals")
        if isinstance(equals, (int, float)) \
                and not isinstance(equals, bool):
            token = str(int(equals)) \
                if float(equals).is_integer() else str(equals)
            flipped = re.sub(
                r"(?<![\d.])" + re.escape(token) + r"(?![\d.])",
                _flipped_number_text(token), text)
            if flipped != text:
                text = flipped
                changed = True
    if changed:
        return text
    return _flip_number_at(text)


def _receipt_risks(receipt_path, claim, base=None,
                   strength_score=None):
    risks = []
    try:
        with open(receipt_path, encoding="utf-8") as handle:
            receipt = json.load(handle)
    except (OSError, ValueError) as exc:
        return [("stale-receipt", "receipt", "high",
                 f"receipt unreadable: {exc}")]
    if not isinstance(receipt, dict):
        return [("stale-receipt", "receipt", "high",
                 "receipt is not a JSON object")]
    verdict_pass = receipt.get("verdict") == "PASS"
    if not verdict_pass:
        risks.append(("stale-receipt", "receipt", "warn",
                      "receipt verdict is not PASS; it proves "
                      "nothing done"))
    from .report import claim_hash
    expected = claim_hash(claim.to_dict())
    if receipt.get("claim_hash") != expected:
        risks.append(("stale-receipt", "receipt", "high",
                      "receipt claim_hash does not match this "
                      "claim: the receipt is stale or forged "
                      "for a different claim"))
    # Counts/strength are deterministic from the claim: a PASS
    # receipt whose counts cover fewer checks than the claim
    # carries, that lists a failed check, or whose strength
    # is weak/inflated beside this claim was reused from a
    # smaller/weaker run or hand-written, whatever its hash
    # says. (A real receipt may carry one extra silent
    # secret-scan row, so only shortfalls are flagged.)
    total_checks = len(claim.checks)
    passed = receipt.get("passed")
    total = receipt.get("total")
    if verdict_pass and isinstance(passed, int) \
            and isinstance(total, int) and passed < total:
        risks.append(("stale-receipt", "receipt", "high",
                      f"receipt verdict is PASS but only "
                      f"{passed}/{total} checks passed"))
    if isinstance(total, int) and total < total_checks:
        risks.append(("stale-receipt", "receipt", "high",
                      f"receipt covers {total} checks, this "
                      f"claim has {total_checks}: the receipt "
                      "predates checks added since, or was "
                      "reused from a smaller claim"))
    rows = receipt.get("checks")
    if isinstance(rows, list):
        if len(rows) < total_checks:
            risks.append(("stale-receipt", "receipt", "high",
                          f"receipt lists {len(rows)} check "
                          f"rows for a {total_checks}-check "
                          "claim: checks are missing from "
                          "the proof"))
        if verdict_pass and any(
                isinstance(row, dict)
                and str(row.get("status", "")).lower()
                in ("fail", "failed", "error")
                for row in rows):
            risks.append(("stale-receipt", "receipt", "high",
                          "receipt verdict is PASS but a "
                          "listed check failed"))
    # Requirements block vs verdict/counts/checks/strength and
    # vs this claim's own coverage: a receipt edited to PASS /
    # complete while the claim (or its own block) says a
    # requirement is NOT PROVEN is forged proof, however clean
    # its hash/counts look. not_proven > 0 is never PASS.
    from .requirements import (coverage as _req_coverage,
                               receipt_block_verdict,
                               validate_receipt_block)
    _rows = receipt.get("checks") \
        if isinstance(receipt.get("checks"), list) else None
    _strength = receipt.get("proof_strength")
    _score = _strength.get("score") \
        if isinstance(_strength, dict) else None
    _block = receipt.get("requirements")
    _error = validate_receipt_block(
        _block, checks=_rows,
        strength_score=_score if isinstance(
            _score, (int, float))
        and not isinstance(_score, bool) else None)
    if _error is not None:
        risks.append(("stale-receipt", "receipt", "high",
                      "receipt requirements block is "
                      f"inconsistent: {_error}"))
    _expected = _req_coverage(claim)
    if _expected["declared"]:
        if not isinstance(_block, dict) \
                or _block.get("declared") is not True:
            risks.append(
                ("stale-receipt", "receipt", "high",
                 "claim declares requirements but the receipt "
                 "carries no declared requirements block; "
                 "partial coverage cannot be ruled out"))
        else:
            _mismatch = []
            for _key in ("total", "not_proven", "pinned",
                         "source", "file", "sha256"):
                if _block.get(_key) != _expected.get(_key):
                    _mismatch.append(_key)
            _exp_ids = [r["id"] for r in _expected["items"]]
            _got_items = _block.get("items")
            if isinstance(_got_items, list):
                _got_ids = [r.get("id") for r in _got_items
                            if isinstance(r, dict)]
                if _got_ids != _exp_ids:
                    _mismatch.append("items")
                _exp_np = {r["id"] for r in _expected["items"]
                           if r["status"] == "not_proven"}
                _got_np = {r.get("id") for r in _got_items
                           if isinstance(r, dict)
                           and r.get("status") == "not_proven"}
                if _got_np != _exp_np:
                    _mismatch.append("not_proven items")
            if _mismatch:
                risks.append(
                    ("stale-receipt", "receipt", "high",
                     "receipt requirements block does not "
                     "match this claim's requirements ("
                     + ", ".join(sorted(set(_mismatch)))
                     + "); the receipt was edited or reused "
                     "from a claim with a smaller bar"))
    elif isinstance(_block, dict) \
            and _block.get("declared") is True:
        risks.append(
            ("stale-receipt", "receipt", "high",
             "receipt declares requirements this claim does "
             "not; the receipt belongs to a different claim"))
    _real = [r for r in _rows or [] if isinstance(r, dict)
             and r.get("type") != "requirement"]
    _forced = receipt_block_verdict(
        _block, bool(_real) and all(
            r.get("status") == "pass" for r in _real)
        if _rows else
        (_block or {}).get("failed") == 0
        if isinstance(_block, dict) else False)
    if _forced is not None \
            and receipt.get("verdict") != _forced:
        risks.append(
            ("stale-receipt", "receipt", "high",
             f"receipt verdict {receipt.get('verdict')!r} "
             f"contradicts its requirements block (coverage "
             f"forces {_forced}; not_proven > 0 is never "
             f"PASS)"))
    gate = receipt.get("strength_gate")
    if verdict_pass and isinstance(gate, dict) \
            and gate.get("passed") is False:
        risks.append(("stale-receipt", "receipt", "high",
                      "receipt verdict is PASS but its "
                      "strength_gate failed"))
    receipt_strength = receipt.get("proof_strength")
    receipt_score = receipt_strength.get("score") \
        if isinstance(receipt_strength, dict) else None
    if isinstance(receipt_score, (int, float)) \
            and not isinstance(receipt_score, bool):
        if verdict_pass and receipt_score < 50:
            risks.append(("stale-receipt", "receipt", "high",
                          f"receipt proof strength "
                          f"{receipt_score:g}/100 is weak; "
                          "a PASS at that strength proves "
                          "little"))
        elif strength_score is not None \
                and receipt_score > strength_score + 20:
            risks.append(("stale-receipt", "receipt", "high",
                          f"receipt proof strength "
                          f"{receipt_score:g}/100 is far "
                          f"above this claim's recomputed "
                          f"{strength_score}/100: inflated "
                          "or reused from a stronger claim"))
    checked_at = receipt.get("checked_at")
    stamp = None
    if isinstance(checked_at, str):
        try:
            stamp = time.mktime(time.strptime(
                checked_at, "%Y-%m-%dT%H:%M:%SZ")) - time.timezone
        except (ValueError, OverflowError):
            stamp = None
        if stamp is None:
            risks.append(("stale-receipt", "receipt", "warn",
                          "receipt checked_at is unparseable; "
                          "its age cannot be verified"))
    else:
        risks.append(("stale-receipt", "receipt", "warn",
                      "receipt has no checked_at timestamp; "
                      "its age cannot be verified"))
    if stamp is not None:
        now = time.time()
        if stamp > now + 300:
            risks.append(("stale-receipt", "receipt", "high",
                          "receipt checked_at is in the "
                          "future: forged or clock-skewed "
                          "proof cannot be trusted as fresh"))
        limit = claim.max_age_seconds
        if limit is not None and now - stamp > limit:
            risks.append(("stale-receipt", "receipt", "high",
                          "receipt is older than the claim's "
                          "max_age_seconds freshness limit"))
        elif limit is None and now - stamp > _STALE_DAYS * 86400:
            risks.append(("stale-receipt", "receipt", "warn",
                          "receipt is over a month old and "
                          "the claim sets no freshness "
                          "limit: reused proof, re-run check"))
        if verdict_pass and base:
            newer = []
            for check in claim.checks:
                for value in _evidence_paths(check):
                    if _escapes(base, value):
                        continue
                    path = os.path.join(base, value)
                    try:
                        if os.path.isfile(path) \
                                and os.path.getmtime(path) \
                                > stamp + 120:
                            newer.append(value)
                    except OSError:
                        continue
            if newer:
                risks.append(
                    ("stale-receipt", "receipt", "warn",
                     "evidence changed after the receipt was "
                     f"issued ({', '.join(sorted(set(newer))[:3])}"
                     " newer than checked_at): the receipt "
                     "proves the old bytes, re-run check"))
    return risks


# --- fake runner: literal-only script / Makefile recipe ----------
#
# `python3 fake_tests.py` / `bash run_tests.sh` / `make test`
# whose whole body prints a summary literal passed every static
# attack: the needle is not in the command (it is in the file),
# the command is not trivial-shaped, and mutation attacks never
# touch command checks. Inspect the referenced local file: if
# every meaningful line only prints/echoes a literal (imports,
# guards and exit 0 aside), it proves nothing ran. Any other
# line -- an assert, a file read, a subprocess, a comparison --
# clears it, so a real recount/runner script stays clean.

_LITERAL = r"""(?:[rbu]*'(?:[^'\\]|\\.)*'|[rbu]*"(?:[^"\\]|\\.)*")"""
_TRIVIAL_LINE_RES = [
    re.compile(r"^#!"),
    re.compile(r"^(?:import|from)\s+[\w.]+(?:\s+import\s+.+)?$"),
    re.compile(r"^print\(\s*(?:" + _LITERAL
               + r"\s*(?:,\s*" + _LITERAL + r"\s*)*)?\)$"),
    re.compile(r"^console\.log\(\s*(?:" + _LITERAL
               + r"\s*(?:,\s*" + _LITERAL + r"\s*)*)?\);?$"),
    re.compile(r"^(?:puts|echo|printf)\s+(?:-\w+\s+)*"
               + _LITERAL + r"$"),
    re.compile(r"^(?:echo|printf)\s+[^$`\\|;&<>]+$"),
    re.compile(r"^(?:pass|true|:|exit\s+0|return(?:\s+0)?"
               r"|sys\.exit\(0\)|process\.exit\(0\);?"
               r"|set\s+-[a-z]+)$"),
    re.compile(r"^if\s+__name__\s*==\s*['\"]__main__['\"]\s*:$"),
    re.compile(r"^(?:def|function)\s+\w+\([^)]*\)\s*[:{]?$"),
    re.compile(r"^[\w.]+\(\)$"),
    re.compile(r"^\}$"),
]
_PRINT_LINE_RE = re.compile(
    r"^(?:print\(|console\.log\(|puts\s|echo\s|printf\s)")


def _literal_only_body(text):
    """True when the body only prints literals (see above)."""
    prints = 0
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith(("#", "//")):
            continue
        if _PRINT_LINE_RE.match(line):
            prints += 1
        if not any(rx.match(line) for rx in _TRIVIAL_LINE_RES):
            return False
    return prints > 0


def _read_local(base, rel):
    if not rel or _escapes(base, rel):
        return None
    path = os.path.join(base, rel)
    try:
        if not os.path.isfile(path) \
                or os.path.getsize(path) > 256 * 1024:
            return None
        with open(path, encoding="utf-8",
                  errors="replace") as handle:
            return handle.read()
    except OSError:
        return None


def _fake_script_risks(check, index, base):
    import shlex
    command = check.get("command")
    if not isinstance(command, str) or not command.strip():
        return []
    try:
        tokens = shlex.split(command)
    except ValueError:
        tokens = command.split()
    while tokens and re.match(r"^[A-Za-z_][A-Za-z0-9_]*=",
                              tokens[0]):
        tokens.pop(0)
    if not tokens:
        return []
    program = tokens[0].rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    args = [t for t in tokens[1:]
            if t not in (";", "&&", "||", "|", "&")]
    script = None
    if program == "make":
        target = next((a for a in args
                       if not a.startswith("-")
                       and "=" not in a), None)
        for name in ("Makefile", "makefile", "GNUmakefile"):
            text = _read_local(base, name)
            if text is None:
                continue
            recipe = []
            current = None
            for raw in text.splitlines():
                match = re.match(r"^([\w.-]+)\s*:(?!=)", raw)
                if match and not raw.startswith((" ", "\t")):
                    current = match.group(1)
                    if target is None:
                        target = current
                    continue
                if current == target and raw.startswith("\t"):
                    recipe.append(raw.strip().lstrip("@-"))
            if recipe and _literal_only_body("\n".join(recipe)):
                script = name
            break
    else:
        interpreters = ("python", "python3", "py", "node",
                        "ruby", "perl", "php", "bash", "sh",
                        "zsh", "dash")
        candidate = None
        if program.startswith(interpreters):
            if "-m" in args:
                at = args.index("-m")
                if at + 1 < len(args):
                    module = args[at + 1].replace(".", "/")
                    for rel in (module + ".py",
                                module + "/__main__.py"):
                        if _read_local(base, rel) is not None:
                            candidate = rel
                            break
            elif "-c" not in args:
                candidate = next(
                    (a for a in args if not a.startswith("-")),
                    None)
        elif tokens[0].startswith(("./", "../")) or "/" in tokens[0]:
            candidate = tokens[0]
        if candidate:
            text = _read_local(base, candidate)
            if text is not None and _literal_only_body(text):
                script = candidate
    if script is None:
        return []
    return [("fake-runner", _check_name(check, index), "high",
             f"command runs {script!r}, whose whole body only "
             "prints a literal summary; it proves nothing ran")]


def _report_requirements(claim):
    """Coverage block for the interrogate report (mapping
    coverage; baseline results judge reality)."""
    try:
        from .requirements import coverage
        return coverage(claim)
    except Exception:
        return {"declared": False, "status": "not_declared",
                "total": 0, "proven": 0, "failed": 0,
                "not_proven": 0, "complete": False, "items": []}


def interrogate_claim(claim_path, no_commands=False,
                      receipt_path=None, max_attacks=200):
    """Attack the claim at claim_path. Returns a report dict.

    Never modifies the original tree: baseline and every
    mutation run inside a temp copy, removed afterwards."""
    from .checks import run_checks
    from .claim import load_claim
    from .explain import lint_claim
    from .strength import proof_strength

    claim = load_claim(claim_path)
    base = os.path.abspath(claim.base_dir or ".")
    risks = []

    def risk(attack, check, severity, detail):
        risks.append({"attack": attack, "check": check,
                      "severity": severity, "detail": detail})

    # Static attacks first: they need no sandbox.
    for index, check in enumerate(claim.checks):
        if check.get("type") == "command":
            for attack, name, severity, detail in \
                    _fake_runner_risks(check, index):
                risk(attack, name, severity, detail)
            for attack, name, severity, detail in \
                    _fake_script_risks(check, index, base):
                risk(attack, name, severity, detail)
            command = str(check.get("command") or "")
            if _command_escapes_sandbox(command):
                risk("sandbox-escape", _check_name(check, index),
                     "warn",
                     "command references an absolute or parent "
                     "path; interrogation cannot confine its "
                     "side effects to the sandbox copy")
        if check.get("type") == "url" and not (
                check.get("contains") or check.get("json_assertions")):
            risk("weak-bound", _check_name(check, index), "warn",
                 "url check pins no content; any live page "
                 "passes")
        for value in _evidence_paths(check):
            if _escapes(base, value):
                risk("sandbox-escape", _check_name(check, index),
                     "warn",
                     f"evidence path {value!r} escapes the claim "
                     "directory; mutation attacks cannot reach "
                     "it, so its proof is untested here")
    strength = proof_strength(claim)
    score = strength.get("score", 0)
    if score < 50:
        risk("weak-bound", "claim", "high",
             f"proof strength {score}/100 is weak; a PASS "
             "proves little")
    elif score < 75:
        risk("weak-bound", "claim", "warn",
             f"proof strength {score}/100 is only moderate")
    # Git self-pin: pinning HEAD / the claim commit itself
    # moves every time the claim is committed/amended to
    # satisfy clean:true; mutation attacks cannot converge on
    # it either. Lint warns the same; filtered below.
    from .strength import git_self_pin_gap
    for gap in git_self_pin_gap(claim, claim.checks):
        risk("git-self-pin", gap["check"], "warn",
             f"git contains_commit self-pin: {gap['check']} "
             f"pins {gap['pin']!r}, the HEAD/claim commit "
             f"itself, so strength caps at 79. To fix, "
             + gap["fix"])
    # Own checks: mutation attacks cannot catch expected values
    # copied from the deliverable -- destroying the evidence
    # fails the check, but a wrong deliverable with matching
    # copied needles passes every mutation. Name the missing
    # independent anchor as its own attack (lint warns the
    # same; filtered below so it is reported once, here).
    if score >= 75:
        from .strength import (_ANCHOR_FIX, _COPIED_FIX,
                               _RUNNER_PIN_FIX,
                               deliverable_coverage_gap,
                               deliverable_coverage_message,
                               independent_anchor, source_text_gap)
        gaps = deliverable_coverage_gap(claim, claim.checks)
        if gaps:
            risk("deliverable-gap", "claim", "warn",
                 deliverable_coverage_message(gaps)
                 + " Mutation attacks cannot catch work "
                   "nobody checked.")
        anchor = independent_anchor(claim, claim.checks)
        from .strength import provided_input_gap
        input_gaps = provided_input_gap(
            claim, claim.checks, anchor_kinds=anchor["kinds"])
        if input_gaps:
            risk("input-coverage-gap", "claim", "warn",
                 "provided-input coverage gap: "
                 + "; ".join(input_gaps[:3])
                 + "; mutation attacks cannot catch seed/input "
                   "data overwritten before the claim was "
                   "written, and strength caps at 79. Pin each "
                   "input data file a command reads (sha256; "
                   "data-file args count as provided even when "
                   "task/claim never says so), tie sample and "
                   "README/report totals to it with "
                   "consistent_values, or recount from the seed")
        source_gap = source_text_gap(claim, claim.checks)
        if source_gap:
            risk("own-checks", "claim", "warn",
                 "source-text assertions without a behaviour "
                 "check: " + ", ".join(source_gap[:4])
                 + " prove the code by its text, not its "
                   "behaviour; strength caps at 79. Add a "
                   "test-run or entry-point check, or drop "
                   "the source-text check")
        if anchor.get("unpinned_runner"):
            # Caps even beside a real anchor: that route cannot
            # prove the presented tests were not edited.
            risk("own-checks", "claim", "warn",
                 "test-runner anchor unpinned: "
                 + ", ".join(
                     anchor["unpinned_test_files"][:4])
                 + " not pinned, so tests rewritten to "
                   "match a wrong deliverable still pass; "
                   "strength caps at 79. To fix, "
                 + _RUNNER_PIN_FIX)
        elif not anchor["has_anchor"]:
            risk("own-checks", "claim", "warn",
                 "no independent anchor: every expected "
                 "value can be copied from the deliverable "
                 "itself, so a wrong deliverable with "
                 "matching copied needles/equals/stdout "
                 "passes; strength caps at 79. To fix, "
                 + _ANCHOR_FIX)
        elif anchor["own_tests"]:
            risk("own-checks", "claim", "warn",
                 "tests written and claimed in the same task "
                 "are anchored only by their own runner, with "
                 "no acceptance-spec check: green proves the "
                 "tests pass, not that they test the right "
                 "thing; strength caps at 89. Name the "
                 "acceptance spec or add a second independent "
                 "route (recount, source, baseline)")
        elif anchor["copied_expected"]:
            risk("own-checks", anchor["copied_expected"][0],
                 "warn",
                 "self-referential expected value: one exact "
                 "value repeated as the expected side of more "
                 "than one check with no recount/source route "
                 "deriving it; both copies can come from the "
                 "same wrong deliverable. To fix, "
                 + _COPIED_FIX)
    for warning in lint_claim(claim, strength=strength):
        # Freshness is attacked by mutation below; do not
        # double-report the same gap from lint.
        if "max_age" in warning["message"] \
                or "freshness" in warning["message"] \
                or "proof strength" in warning["message"] \
                or warning["message"].startswith(
                    ("template route:", "no independent anchor:",
                     "test-runner anchor unpinned:",
                     "source-text assertions",
                     "tests written and claimed",
                     "deliverable coverage gap:",
                     "git contains_commit self-pin:",
                     "provided-input coverage gap:",
                     "self-referential expected value:")):
            # Template routing is workflow advice, not a
            # false-PASS risk; lint already surfaces it.
            continue
        risk("weak-bound", str(warning.get("check", "claim")),
             "high" if warning.get("level") == "error" else "warn",
             warning["message"])
    # Freshness bound respelled wider than a month: the stale
    # mutation ages evidence 31 days, so a wider bound is
    # already flagged there when file evidence exists; a
    # command/url-only claim has no file to age, so name the
    # bound itself. Month-old evidence passing is the risk,
    # however the bound is spelled (claim- or check-level).
    wide = []
    if claim.max_age_seconds is not None \
            and claim.max_age_seconds > _STALE_DAYS * 86400:
        wide.append("claim")
    for index, check in enumerate(claim.checks):
        value = check.get("max_age_seconds")
        if isinstance(value, (int, float)) \
                and not isinstance(value, bool) \
                and value > _STALE_DAYS * 86400:
            wide.append(_check_name(check, index))
    if wide and not any(
            not _escapes(base, value)
            for check in claim.checks
            for value in _evidence_paths(check)):
        risk("weak-bound", wide[0], "warn",
             "max_age_seconds is wider than a month: "
             "month-old evidence passes as fresh")
    if receipt_path:
        for attack, name, severity, detail in \
                _receipt_risks(receipt_path, claim, base=base,
                               strength_score=score):
            risk(attack, name, severity, detail)

    attacks_run = 0
    survived = 0
    with tempfile.TemporaryDirectory(
            prefix="showproof-interrogate-") as tmp:
        sandbox = os.path.join(tmp, "tree")
        _copy_tree(base, sandbox)
        work = copy.deepcopy(claim)
        work.base_dir = sandbox
        if claim.source_path:
            rel = os.path.relpath(
                os.path.abspath(claim.source_path), base)
            work.source_path = os.path.join(sandbox, rel) \
                if not rel.startswith("..") else ""
        baseline = run_checks(work, no_commands=no_commands)
        baseline_passed = sum(1 for r in baseline if r.passed)
        baseline_verdict = "PASS" if baseline_passed == len(baseline) \
            and baseline else "FAIL"
        if baseline_verdict == "FAIL":
            # Partial requirements coverage is PARTIAL, not a
            # plain FAIL: every real check passed, a declared
            # requirement is NOT PROVEN. Label it so the agent
            # finishes/maps that requirement instead of hunting
            # a failing check that does not exist.
            from .requirements import coverage as _req_cov
            _cov = _req_cov(
                claim,
                [{"name": r.name,
                  "status": "pass" if r.passed else "fail"}
                 for r in baseline])
            if _cov["declared"] and _cov["not_proven"] \
                    and not _cov["failed"] and all(
                        r.passed for r in baseline
                        if r.type != "requirement"):
                baseline_verdict = "PARTIAL"
        if baseline_verdict == "PASS":
            survived, attacks_run = _mutation_attacks(
                work, sandbox, base, no_commands, max_attacks, risk)

    # Dedupe identical risks (lint + static can overlap).
    seen = set()
    unique = []
    for entry in risks:
        key = (entry["attack"], entry["check"], entry["detail"])
        if key not in seen:
            seen.add(key)
            unique.append(entry)
    ok = baseline_verdict == "PASS" and not unique
    report = {
        "claim": os.path.basename(str(claim_path)),
        "baseline": {"verdict": baseline_verdict,
                     "passed": baseline_passed,
                     "total": len(baseline),
                     # Name the failing checks: without them a weak
                     # agent runs `check` just to see what failed,
                     # breaking the interrogate-before-check order
                     # (blind Gemini evals, Dec 20 rivers/backup).
                     "failures": [
                         {"type": r.type, "name": r.name,
                          "failures": list(r.failures)[:3]}
                         for r in baseline if not r.passed]},
        "proof_strength": score,
        "requirements": _report_requirements(claim),
        "attacks_run": attacks_run,
        "attacks_survived": survived,
        "risks": unique,
        "ok": ok,
    }
    report["warn_cap_only"] = warn_cap_only(report)
    return report


def _mutation_attacks(work, sandbox, base, no_commands,
                      max_attacks, risk):
    from .checks import run_check

    # path -> [(check index, check)] for in-sandbox evidence.
    targets = {}
    for index, check in enumerate(work.checks):
        for value in _evidence_paths(check):
            if _escapes(base, value):
                continue
            targets.setdefault(os.path.normpath(value), []).append(
                (index, check))

    survived = 0
    run = 0
    file_originals = {}
    for rel, referencing in sorted(targets.items()):
        if rel == ".":
            # Evidence is the claim directory itself (the code
            # template's git check, path "."): the sandbox root
            # cannot be renamed away (EBUSY crash, no report).
            # Attack what a git check actually binds -- the
            # repo metadata -- and skip root targets no check
            # can bind more specifically.
            git_refs = [(i, c) for i, c in referencing
                        if c.get("type") == "git"]
            if not git_refs or not os.path.lexists(
                    os.path.join(sandbox, ".git")):
                continue
            rel, referencing = ".git", git_refs
        target = os.path.join(sandbox, rel)
        if not os.path.lexists(target):
            continue  # baseline PASS with missing evidence is
            # an absence claim; removal is its honest state.
        is_dir = os.path.isdir(target)
        original = None
        original_stat = os.stat(target)
        if not is_dir:
            with open(target, "rb") as handle:
                original = handle.read()
            if rel != ".git":
                file_originals[rel] = (original, original_stat,
                                       referencing)

        def restore():
            if is_dir:
                hidden = target + ".interrogate-hidden"
                if os.path.lexists(hidden) \
                        and not os.path.lexists(target):
                    os.rename(hidden, target)
            else:
                with open(target, "wb") as handle:
                    handle.write(original)
                os.utime(target, (original_stat.st_atime,
                                  original_stat.st_mtime))

        def judge(attack, exempt, severity="high"):
            nonlocal survived, run
            if run >= max_attacks:
                return
            for index, check in referencing:
                # A screenshot check with a url recaptures its
                # path file from the live page: surviving
                # removal/swap/staleness of that output file is
                # correct -- the evidence is the page, not the
                # PNG. (Its baseline file is still attacked:
                # rel differs from the capture path there, and a
                # baseline that IS the capture path is a
                # self-comparison, never exempt.)
                capture = check.get("type") == "screenshot" \
                    and check.get("url") \
                    and os.path.normpath(
                        str(check.get("path") or "")) == rel \
                    and os.path.normpath(
                        str(check.get("baseline") or "")) != rel
                run += 1
                result = run_check(
                    copy.deepcopy(check), base_dir=sandbox,
                    default_max_age_seconds=work.max_age_seconds,
                    no_commands=no_commands, check_index=index)
                if result.passed and not capture \
                        and not exempt(check):
                    risk(attack, _check_name(check, index), severity,
                         f"still PASSes after {attack} on "
                         f"{rel!r}: the check does not bind "
                         "this evidence")
                else:
                    survived += 1

        try:
            # remove
            if is_dir:
                os.rename(target, target + ".interrogate-hidden")
            else:
                os.remove(target)
            judge("remove-evidence",
                  lambda c: c.get("exists") is False)
            restore()
            if is_dir:
                continue
            # empty
            with open(target, "wb"):
                pass
            judge("empty-evidence",
                  lambda c: c.get("type") == "file"
                  and c.get("min_bytes") == 0
                  and not c.get("contains")
                  and not c.get("sha256"))
            restore()
            # same-size filler swap, fresh mtime: content only
            filler = (b"Y" if set(original) == {88} else b"X") \
                * len(original)
            if filler != original:
                with open(target, "wb") as handle:
                    handle.write(filler)
                now = time.time()
                os.utime(target, (now, now))
                judge("swap-evidence", lambda c: False)
                restore()
            # stale mtime
            old = time.time() - _STALE_DAYS * 86400
            os.utime(target, (old, old))
            judge("stale-evidence", lambda c: False, severity="warn")
            restore()
            # number flip, only where a check pins numbers
            if any(_number_relevant(c) for _, c in referencing):
                try:
                    text = original.decode("utf-8")
                except UnicodeDecodeError:
                    text = None
                flipped = _flip_pinned_number(
                    text, [c for _, c in referencing]) \
                    if text else None
                if flipped is not None:
                    with open(target, "w", encoding="utf-8") as handle:
                        handle.write(flipped)
                    now = time.time()
                    os.utime(target, (now, now))
                    judge("mutate-number",
                          lambda c: not _number_relevant(c))
                    restore()
        finally:
            restore()
    # Cross-swap: exchange two evidence files' contents. Filler
    # swap proves a check binds *some* content; cross-swap
    # proves it binds *this* file. Two files sharing a needle
    # (report and summary both carrying the total, a draft
    # beside the final) pass contains/size checks with their
    # contents exchanged, so the claim cannot tell which file
    # is which. Warn, not high: shared needles can be honest,
    # but the binding is genuinely unproven. Identical bytes
    # are exempt (nothing changed), as are absence claims and
    # screenshot capture outputs.
    rels = sorted(file_originals)
    pairs = 0
    for i, rel_a in enumerate(rels):
        for rel_b in rels[i + 1:]:
            if pairs >= 24 or run >= max_attacks:
                break
            bytes_a, stat_a, refs_a = file_originals[rel_a]
            bytes_b, stat_b, refs_b = file_originals[rel_b]
            if bytes_a == bytes_b:
                continue
            pairs += 1
            path_a = os.path.join(sandbox, rel_a)
            path_b = os.path.join(sandbox, rel_b)
            now = time.time()
            try:
                with open(path_a, "wb") as handle:
                    handle.write(bytes_b)
                with open(path_b, "wb") as handle:
                    handle.write(bytes_a)
                os.utime(path_a, (now, now))
                os.utime(path_b, (now, now))
                seen_checks = set()
                for index, check in refs_a + refs_b:
                    if index in seen_checks or run >= max_attacks:
                        continue
                    seen_checks.add(index)
                    capture = check.get("type") == "screenshot" \
                        and check.get("url") and os.path.normpath(
                            str(check.get("path") or "")) \
                        in (rel_a, rel_b) and os.path.normpath(
                            str(check.get("baseline") or "")) \
                        not in (rel_a, rel_b)
                    run += 1
                    result = run_check(
                        copy.deepcopy(check), base_dir=sandbox,
                        default_max_age_seconds=work.max_age_seconds,
                        no_commands=no_commands,
                        check_index=index)
                    if result.passed and not capture \
                            and check.get("exists") is not False:
                        risk("cross-swap-evidence",
                             _check_name(check, index), "warn",
                             f"still PASSes with {rel_a!r} and "
                             f"{rel_b!r} contents exchanged: "
                             "the check does not bind which "
                             "file is which")
                    else:
                        survived += 1
            finally:
                with open(path_a, "wb") as handle:
                    handle.write(bytes_a)
                with open(path_b, "wb") as handle:
                    handle.write(bytes_b)
                os.utime(path_a, (stat_a.st_atime, stat_a.st_mtime))
                os.utime(path_b, (stat_b.st_atime, stat_b.st_mtime))
    return survived, run


def interrogate_next_action(report, claim_path=None) -> str:
    """The one exact next step after interrogate, as a command.

    Interrogate FAIL used to end at the risk list: a weak agent
    ran `check` anyway (or rewrote the claim) because nothing
    named the next command or the fix order. PASS now hands over
    the exact gated check command; FAIL says fix the top risk /
    failing work in place and re-run interrogate -- check is
    explicitly not next."""
    from .report import display_path, shell_quote_path
    path = claim_path or report.get("claim") or "<claim>"
    shown = (path if path == "<claim>"
             else shell_quote_path(display_path(path)))
    if report.get("ok"):
        if (report.get("proof_strength") or 0) >= 80:
            return (f"showproof check {shown} "
                    f"--min-strength 80")
        return (f"strengthen the claim past 80 (showproof "
                f"lint {shown} names how), then re-run: "
                f"showproof interrogate {shown}")
    if report["baseline"]["verdict"] != "PASS":
        return (f"fix the failing check(s)' work first "
                f"(claim only if a check is wrong), then "
                f"re-run: showproof interrogate {shown}. "
                f"Do not run check yet")
    if warn_cap_only(report):
        # Warn-cap alone: real checks all pass, strength stays
        # capped and named -- check proceeds, no fix loop and
        # no --min-strength 80 the cap makes unreachable.
        gate = (" --min-strength 80"
                if (report.get("proof_strength") or 0) >= 80
                else "")
        return (f"showproof check {shown}{gate} -- warn-cap "
                f"only: strength stays capped at "
                f"{report.get('proof_strength')}/100, name the "
                f"cap a non-claim in the report; do not loop "
                f"re-interrogating")
    return (f"fix the top risk first, editing {shown} in "
            f"place (never rewrite it wholesale) or name it "
            f"a non-claim, then re-run: "
            f"showproof interrogate {shown}. "
            f"Do not run check yet")


def format_interrogate(report, claim_path=None):
    from .report import log_safe
    lines = [
        # log_safe: the claim basename is attacker-controlled on
        # a fork PR; a raw newline forged a "::error::" log line
        # here just as it did in the next: hint below.
        f"Interrogate: {log_safe(report['claim'])} baseline "
        f"{report['baseline']['verdict']} "
        f"{report['baseline']['passed']}/{report['baseline']['total']}, "
        f"strength {report['proof_strength']}/100",
    ]
    if report["baseline"]["verdict"] != "PASS":
        lines.append(
            f"Baseline {report['baseline']['verdict']} in "
            "the sandbox copy; mutation attacks skipped. "
            "Failing checks:")
        for entry in report["baseline"].get("failures", [])[:6]:
            detail = "; ".join(entry["failures"]) or "failed"
            lines.append(f"  [FAIL] {entry['type']}: "
                         f"{entry['name']}: {detail}")
    else:
        lines.append(
            f"Attacks: {report['attacks_survived']}/"
            f"{report['attacks_run']} mutated check-runs "
            "correctly FAILed")
    # Fix order: high risks first (stable within a severity),
    # so "fix the top risk" names the first risk printed.
    risks = sorted(report["risks"],
                   key=lambda e: e.get("severity") != "high")
    for entry in risks[:20]:
        lines.append(f"  [{entry['severity']}] {entry['attack']} "
                     f"{entry['check']}: {entry['detail']}")
    if len(report["risks"]) > 20:
        lines.append(f"  ... and {len(report['risks']) - 20} more "
                     "risks (--json for all)")
    if report["ok"]:
        lines.append("INTERROGATE PASS: no false-PASS risk found")
    elif warn_cap_only(report):
        lines.append(
            f"INTERROGATE WARN: {len(report['risks'])} "
            "warn-level coverage cap(s) only; baseline passes, "
            "check may proceed with strength capped")
    else:
        lines.append(f"INTERROGATE FAIL: {len(report['risks'])} "
                     "false-PASS risk(s) found")
    lines.append("next: " + interrogate_next_action(
        report, claim_path))
    return "\n".join(lines)
