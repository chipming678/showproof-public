#!/usr/bin/env python3
"""showproof stop hook: no "done" without a fresh PASS receipt.

One core script for every agent runtime that can run a command when
the agent tries to finish. Exit 2 blocks the stop and sends one
compact line back to the agent; exit 0 lets it finish. Cursor is
the exception: it reads a JSON ``followup_message`` on stdout, so
``--runtime cursor`` prints that and exits 0 either way.

Modes (``--mode`` / ``SHOWPROOF_MODE``):

- ``receipt`` (default): allow only when a PASS receipt exists, is
  fresh (``checked_at`` within ``--max-age-seconds``, default
  3600), matches the current claim (``claim_hash`` recomputed from
  the claim file), scores at/above ``--min-strength`` (default
  50), and no evidence file named in the claim changed after the
  receipt was written. Runs no checks: cheap and token-light.
  Produce that receipt with ``showproof prove claim.json`` (one
  command: lint + interrogate + check, tool writes the receipt
  to ``.showproof/receipt.json``; a FAIL receipt replaces any
  stale PASS). ``SHOWPROOF_REQUIRE_PROVE=1`` additionally
  requires the receipt to carry prove's ``route`` record with
  lint/interrogate/check all pass, so a plain ``check`` receipt
  no longer counts.
- ``recheck``: run ``showproof prove`` now and gate on its exit
  code. Stronger (nothing is taken on trust) but pays the full
  route cost at every stop.
- ``auto``: receipt mode when a receipt file exists, else recheck.

Typed PASS owns nothing: when the hook payload carries the
agent's final message (``last_assistant_message`` and friends,
or ``--message`` / ``SHOWPROOF_MESSAGE`` for harnesses that pass
it explicitly) and that text claims PASS/done, the claim is
rejected unless a matching fresh receipt stands behind it --
counts (``PASS 4/4``), strength, and ``claim_hash`` typed in the
message must match the receipt exactly. A typed PASS also
closes the two fail-open paths below: no claim file, or
``stop_hook_active``, no longer allows a stop whose message
claims a verdict no receipt backs. Negated wording ("not
done", a FAIL report) is not a typed PASS.

Fail-open vs fail-closed, honestly: every proof problem (missing,
stale, weak, mismatched, FAIL) blocks -- fail-closed. Two
deliberate fail-open paths exist: no claim file at all (chat-only
sessions have nothing to prove; ``SHOWPROOF_REQUIRE_CLAIM=1``
closes it) and ``stop_hook_active`` in the hook payload (the hook
already blocked once; letting the agent stop surfaces the failure
to the human instead of looping -- ``SHOWPROOF_STRICT_LOOP=1``
closes it). ``SHOWPROOF_FAIL_OPEN=1`` additionally turns
infrastructure errors (missing binary, unreadable files) into
allows; proof failures still block. The hook never asks for
approval: it allows, or it blocks with the fix in one line.

Limits: a receipt is not signed. Verdict and counts are recomputed
from the receipt's check list and the claim hash is recomputed
from the claim, so a hand-edited PASS or an edited claim is
caught -- but a fully forged receipt is not. This stops an agent
claiming done without proof; it is not a security boundary
against a hostile agent. Use ``recheck`` mode (or CI) for that.
Files not named in the claim are not covered, and command/url
checks leave no file to age-check, so for them freshness is the
receipt age plus the claim hash. Claims using ``include`` cannot
be hash-verified from the top file alone and block in receipt
mode with a pointer to ``recheck``.

Configuration is environment-first so runtime config files stay
one line; every knob also has a flag. See README.md beside this
file for per-runtime registration examples.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

# Check types whose top-level ``path`` is a file on disk. ``url``
# and ``command`` leave no evidence file; ``git`` names a repo,
# whose mtime means nothing; ``json`` assertions nest a ``path``
# that is a JSON pointer, not a file, so only the check-level
# ``path`` of these types is aged.
FILE_TYPES = {
    "file", "text", "image", "screenshot", "video", "video-score",
    "audio", "document", "data", "archive", "json",
}
# Extra file-valued keys on specific check types.
EXTRA_FILE_KEYS = ("before", "after", "baseline")
RECEIPT_CANDIDATES = ("receipt.json", "evidence/receipt.json",
                      ".showproof/receipt.json")
MAX_BLOCK_CHARS = 600
_TRUE_WORDS = {"1", "true", "yes", "on"}
_FALSE_WORDS = {"0", "false", "no", "off", ""}


def _env_bool(name: str) -> bool:
    """Boolean env knob, fail-closed: common truthy spellings
    (``true``/``yes``/``on``, any case) count -- reading only
    ``"1"`` silently disabled REQUIRE_PROVE for operators who
    wrote ``true`` -- and an unrecognised value is a config
    error that blocks, never a silent off (or, for FAIL_OPEN,
    a silent on)."""
    raw = os.environ.get(name)
    if raw is None:
        return False
    word = raw.strip().lower()
    if word in _TRUE_WORDS:
        return True
    if word in _FALSE_WORDS:
        return False
    raise ValueError(
        f"{name}={raw!r} is not a boolean (use 1/0, true/false, "
        "yes/no, on/off); refusing to guess")


def _is_num(value: object) -> bool:
    return isinstance(value, (int, float)) \
        and not isinstance(value, bool) and math.isfinite(value)


def _sha256_file(path: Path) -> str | None:
    try:
        digest = hashlib.sha256()
        with path.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                digest.update(chunk)
        return digest.hexdigest()
    except OSError:
        return None


def claim_hash(claim: dict) -> str:
    """Canonical claim hash, mirroring showproof.report.claim_hash.

    Duplicated on purpose: the hook must run standalone wherever
    the agent runtime runs, with no showproof import. Keep the two
    in sync; the pack tests pin this against a real receipt.
    """
    if isinstance(claim, dict):
        # Receipts hash Claim.to_dict(), not the raw file: defaults
        # filled (id/claim/agent "", max_age_seconds None or float),
        # $schema and other file-only keys dropped. Normalize the
        # raw claim to that shape first, or every real receipt
        # would mismatch.
        max_age = claim.get("max_age_seconds")
        claim = {
            "id": claim.get("id", ""),
            "task": claim.get("task", ""),
            "claim": claim.get("claim", ""),
            "agent": claim.get("agent", ""),
            "checks": claim.get("checks", []),
            "max_age_seconds": float(max_age)
            if isinstance(max_age, (int, float))
            and not isinstance(max_age, bool) else max_age,
        }
    canonical = json.dumps(claim, sort_keys=True,
                           separators=(",", ":"), default=str)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _evidence_files(claim: dict, claim_dir: Path) -> list[Path]:
    files: list[Path] = []
    for check in claim.get("checks") or []:
        if not isinstance(check, dict):
            continue
        keys = []
        if check.get("type") in FILE_TYPES:
            keys.append("path")
        keys.extend(EXTRA_FILE_KEYS)
        for key in keys:
            value = check.get(key)
            if isinstance(value, str) and value:
                path = Path(value)
                if not path.is_absolute():
                    path = claim_dir / path
                if path not in files:
                    files.append(path)
    return files


def _parse_checked_at(value: object) -> float | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ")
    except ValueError:
        return None
    return parsed.replace(tzinfo=timezone.utc).timestamp()


class Block(Exception):
    """A proof problem: block the stop with this one-line reason."""


class InfraError(Exception):
    """Hook infrastructure broke (missing binary, unreadable file)."""


def validate_receipt(claim_path: Path, receipt_path: Path,
                     min_strength: float, max_age: float,
                     now: float | None = None,
                     require_prove: bool = False,
                     allow_light: bool = False,
                     allow_warn_cap: bool = False) -> dict:
    """Raise Block unless the receipt is a fresh PASS for the
    claim and evidence files as they stand right now. Returns
    the validated receipt (typed-PASS matching reads it).

    Binding, beyond verdict/counts recomputed from the receipt:
    the receipt's check list must match the claim's checks
    (count, names, types, order), strength and the receipt's
    own strength_gate must both clear the hook gate, a prove
    route (required or merely present) must clear the same gate
    with every attack survived, and light / warn-cap receipts
    need an explicit operator allow. A receipt is unsigned, so
    this catches stale, mismatched, downgraded and naively
    forged receipts -- not a fully consistent forgery."""
    now = time.time() if now is None else now
    rerun = f"rerun: showproof prove {claim_path.name}"
    try:
        claim = json.loads(claim_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InfraError(f"claim unreadable ({exc.__class__.__name__})")
    if not isinstance(claim, dict):
        raise Block(f"claim is not a JSON object; {rerun}")
    if claim.get("include"):
        raise Block("claim uses include; receipt hash cannot be "
                    "verified from the top file, use --mode recheck")
    claim_checks = claim.get("checks")
    if not isinstance(claim_checks, list) or not claim_checks \
            or any(not isinstance(c, dict) for c in claim_checks):
        raise Block(f"claim has no usable checks list; {rerun}")
    if not receipt_path.is_file():
        raise Block(f"no PASS receipt at {receipt_path.name}; {rerun}")
    try:
        receipt = json.loads(receipt_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise Block(f"receipt unreadable or not JSON; {rerun}")
    if not isinstance(receipt, dict) \
            or receipt.get("receipt_version") != 1:
        raise Block(f"receipt_version missing/unknown; {rerun}")
    checks = receipt.get("checks")
    if receipt.get("verdict") != "PASS" or not isinstance(checks, list) \
            or not checks \
            or any(not isinstance(c, dict) or c.get("status") != "pass"
                   or c.get("passed") is not True
                   for c in checks) \
            or receipt.get("passed") != len(checks) \
            or receipt.get("total") != len(checks):
        raise Block(f"receipt is not a clean PASS "
                    f"({receipt.get('passed')}/{receipt.get('total')}); "
                    f"fix the work, then {rerun}")
    # Bind the receipt to THIS claim's checks: a PASS receipt
    # for one trivial check must not stand behind a claim of
    # four, even with a recomputed claim_hash pasted in.
    if len(checks) != len(claim_checks):
        raise Block(
            f"receipt checks {len(checks)} do not match claim "
            f"checks {len(claim_checks)}; {rerun}")
    for want, got in zip(claim_checks, checks):
        want_type = want.get("type")
        want_name = str(want.get("name") or want_type or "check")
        got_name = got.get("name")
        # Receipt names are secret-scrubbed: a redacted name
        # ("***") cannot equal the claim name; count/type/order
        # still bind. Any other mismatch blocks.
        name_ok = got_name == want_name or (
            isinstance(got_name, str) and "***" in got_name)
        if got.get("type") != want_type or not name_ok:
            raise Block(
                f"receipt check {got.get('type')}/{got_name!r} "
                f"does not match claim check "
                f"{want_type}/{want_name!r}; {rerun}")
    if receipt.get("mode") is not None:
        if receipt.get("mode") != "light":
            raise Block(f"receipt mode {receipt.get('mode')!r} "
                        f"unknown; {rerun}")
        if not allow_light:
            raise Block(
                "light-mode receipt is not full proof; run the "
                f"full route ({rerun}), or allow it explicitly "
                "with --allow-light / SHOWPROOF_ALLOW_LIGHT=1")
    strength = (receipt.get("proof_strength") or {}).get("score") \
        if isinstance(receipt.get("proof_strength"), dict) else None
    if not _is_num(strength) or not 0 <= strength <= 100 \
            or strength < min_strength:
        raise Block(f"proof strength {strength} below gate "
                    f"{min_strength:g}; strengthen the claim, then {rerun}")
    # The receipt's own gate must exist, have passed, name this
    # score, and be at least the hook gate: an ungated or
    # low-gated check receipt must not satisfy a full-route hook
    # just because its score happens to be high.
    gate = receipt.get("strength_gate")
    if not isinstance(gate, dict) or gate.get("passed") is not True \
            or not _is_num(gate.get("min_strength")) \
            or gate["min_strength"] < min_strength \
            or gate.get("score") != strength:
        raise Block(
            f"receipt strength_gate "
            f"{(gate or {}).get('min_strength') if isinstance(gate, dict) else None} "
            f"does not clear hook gate {min_strength:g} for "
            f"strength {strength}; {rerun}")
    checked_at = _parse_checked_at(receipt.get("checked_at"))
    if checked_at is None:
        raise Block(f"receipt has no parseable checked_at; {rerun}")
    if checked_at > now + 60:
        raise Block(f"receipt checked_at is in the future; {rerun}")
    if now - checked_at > max_age:
        raise Block(f"receipt stale ({int(now - checked_at)}s old, "
                    f"limit {int(max_age)}s); {rerun}")
    if receipt.get("claim_hash") != claim_hash(claim):
        raise Block(f"claim changed since receipt (hash mismatch); {rerun}")
    for path in _evidence_files(claim, claim_path.parent):
        if not path.is_file():
            raise Block(f"evidence missing: {path.name}; {rerun}")
        mtime = path.stat().st_mtime
        if mtime > now + 60:
            raise Block(f"evidence {path.name} mtime is in the "
                        f"future; {rerun}")
        # 2s grace: checked_at is whole-second and files written
        # by the check itself land in the same second.
        if mtime > checked_at + 2:
            raise Block(f"stale receipt: {path.name} changed after "
                        f"the PASS; {rerun}")
    # Content staleness where a hash is pinned: mtime can be
    # reset after an edit, a sha256 pin in the claim or in the
    # receipt's per-check evidence cannot (without forging the
    # receipt, which the unsigned limit already concedes).
    for want, got in zip(claim_checks, checks):
        if want.get("type") not in FILE_TYPES \
                or not isinstance(want.get("path"), str):
            continue
        path = Path(want["path"])
        if not path.is_absolute():
            path = claim_path.parent / path
        pins = []
        if isinstance(want.get("sha256"), str):
            pins.append(want["sha256"].lower())
        evidence = got.get("evidence")
        if isinstance(evidence, dict) \
                and isinstance(evidence.get("sha256"), str) \
                and re.fullmatch(r"[0-9a-f]{64}",
                                 evidence["sha256"].lower()):
            pins.append(evidence["sha256"].lower())
        if pins and _sha256_file(path) not in pins:
            raise Block(
                f"stale receipt: {path.name} content no longer "
                f"matches the pinned sha256; {rerun}")
    route = receipt.get("route")
    if require_prove and route is None:
        raise Block(
            "receipt carries no prove route (lint + "
            "interrogate + check); a plain check receipt "
            f"does not count here; {rerun}")
    if route is not None:
        stages = route.get("stages") if isinstance(route, dict) \
            else None
        if not isinstance(route, dict) \
                or route.get("command") != "prove" \
                or not isinstance(stages, dict) or any(
                    not isinstance(stages.get(name), dict)
                    or stages[name].get("status") != "pass"
                    for name in ("lint", "interrogate", "check")):
            raise Block(
                "receipt prove route is incomplete or a stage "
                f"did not pass; {rerun}")
        route_gate = route.get("min_strength")
        if not _is_num(route_gate) or route_gate < min_strength:
            raise Block(
                f"prove route gate {route_gate} below hook gate "
                f"{min_strength:g}; {rerun}")
        lint = stages["lint"]
        if lint.get("errors") != 0:
            raise Block(f"prove lint stage recorded errors; {rerun}")
        inter = stages["interrogate"]
        if not isinstance(inter.get("risks"), int) \
                or isinstance(inter.get("risks"), bool) \
                or (inter["risks"] != 0
                    and not (inter.get("warn_cap_only") is True
                             and allow_warn_cap)):
            raise Block(
                "prove interrogate stage recorded risks; "
                f"{rerun}")
        if inter.get("warn_cap_only") is True \
                and not allow_warn_cap:
            raise Block(
                "warn-cap receipt: interrogate capped the "
                "strength for a coverage gap; name it a "
                f"non-claim and {rerun}, or allow it explicitly "
                "with --allow-warn-cap / "
                "SHOWPROOF_ALLOW_WARN_CAP=1")
        run = inter.get("attacks_run")
        survived = inter.get("attacks_survived")
        file_backed = any(c.get("type") in FILE_TYPES
                          for c in claim_checks)
        if not isinstance(run, int) or isinstance(run, bool) \
                or not isinstance(survived, int) \
                or isinstance(survived, bool) \
                or survived != run or run < 0 \
                or (file_backed and run == 0):
            raise Block(
                f"prove interrogate attacks survived "
                f"{survived}/{run} does not show every attack "
                f"survived; {rerun}")
        check_stage = stages["check"]
        if check_stage.get("passed") != len(claim_checks) \
                or check_stage.get("total") != len(claim_checks):
            raise Block(
                "prove check stage counts do not match the "
                f"claim checks; {rerun}")
    return receipt


def recheck(claim_path: Path, min_strength: float,
            showproof_bin: str,
            receipt_path: Path | None = None) -> None:
    """Run the full route now (``showproof prove``: lint +
    interrogate + check, tool writes the receipt); raise Block
    unless it PASSes."""
    command = [showproof_bin, "prove", str(claim_path),
               "--min-strength", f"{min_strength:g}",
               "--no-history"]
    if receipt_path is not None:
        command += ["--receipt-out", str(receipt_path)]
    try:
        proc = subprocess.run(
            command,
            capture_output=True, text=True, timeout=1800)
    except FileNotFoundError:
        raise InfraError(f"'{showproof_bin}' not found on PATH; "
                         "install showproof or remove this hook")
    except subprocess.TimeoutExpired:
        raise InfraError("showproof prove timed out in stop hook")
    if proc.returncode == 0:
        return
    detail = " ".join((proc.stdout + proc.stderr).split())[:300]
    raise Block(
        f"claim did not PASS (exit {proc.returncode}): {detail} "
        "Fix the cause and re-run until it passes. "
        "Do not weaken checks or lower the gate to get a PASS.")


def _candidate_stamp(path: Path) -> tuple[float, bool]:
    """(verdict time, is_fail) for a receipt candidate.

    The receipt's own ``checked_at`` decides recency, not file
    mtime: touching an old PASS must not shadow a newer FAIL.
    An unparseable candidate stamps at its mtime and counts as
    FAIL, so a corrupt receipt touched last blocks instead of
    letting an older PASS through."""
    try:
        receipt = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        receipt = None
    if isinstance(receipt, dict):
        checked = _parse_checked_at(receipt.get("checked_at"))
        if checked is not None:
            return checked, receipt.get("verdict") != "PASS"
    try:
        return path.stat().st_mtime, True
    except OSError:
        return 0.0, True


def _find_receipt(claim_path: Path, explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit)
        return path if path.is_absolute() else claim_path.parent / path
    # Newest verdict wins, FAIL wins ties: a stale PASS must not
    # shadow prove's fresh receipt, and a fresh FAIL (prove
    # writes one on every stage failure) must not be shadowed
    # by an older PASS at another candidate path, however the
    # mtimes were arranged. checked_at is whole-second, so a
    # same-second PASS/FAIL pair is ambiguous -- fail closed;
    # re-running prove invalidates every candidate and leaves
    # exactly one receipt standing.
    existing = [claim_path.parent / candidate
                for candidate in RECEIPT_CANDIDATES
                if (claim_path.parent / candidate).is_file()]
    if existing:
        return max(existing, key=lambda p: _candidate_stamp(p))
    return claim_path.parent / RECEIPT_CANDIDATES[0]


# --- Typed PASS: text is not a verdict ---------------------------
# The agent's final message may quote the receipt; it may not
# replace it. These patterns recognise a verdict claim in that
# text (PASS counts, "Receipt: PASS", done/complete wording);
# a negated match ("not done", "no PASS") is a FAIL report, not
# a claim, and never triggers.
_TYPED_CLAIM = re.compile(
    r"receipt\s*:\s*pass\b"
    r"|\bverdict\s*:\s*pass\b"
    r"|\bpass(?:ed)?\b[^\n]{0,30}\d+\s*/\s*\d+"
    r"|\d+\s*/\s*\d+\s+(?:checks?\s+)?pass(?:ed)?\b"
    r"|\d+\s+of\s+\d+\s+checks?\s+pass(?:ed)?\b"
    r"|\bpass\b[^\n]{0,40}\bstrength\s*:?\s*\d+"
    r"|^\s*(?:[✅✔✓]\s*)?(?:receipt\s*:\s*)?pass(?:ed)?\b"
    r"|\ball\s+(?:checks|tests)\s+pass(?:ed)?\b"
    r"|\ball\s+done\b"
    r"|\b(?:task|work|it|this)\s+is\s+(?:done|complete|completed|finished)\b"
    r"|\bsuccessfully\s+(?:completed|finished|done)\b"
    r"|\bwork\s+(?:complete|completed|finished)\b"
    r"|\b(?:done|completed|finished|complete)\s*[.!✅]"
    r"|^\s*(?:done|completed|finished|complete)\s*$",
    re.IGNORECASE | re.MULTILINE)
_NEGATION = re.compile(
    r"\b(?:not|no|never|isn't|is\s+not|aren't|ain't|"
    r"not\s+yet|still\s+not|no\s+longer)\s+(?:\w+\s+)?$",
    re.IGNORECASE)
_MESSAGE_KEYS = ("last_assistant_message", "assistant_message",
                 "final_message", "message", "text", "response",
                 "output", "result", "content")
_COUNT_PATTERNS = (
    re.compile(r"\bpass(?:ed)?\s*\(?\s*(\d+)\s*/\s*(\d+)",
               re.IGNORECASE),
    re.compile(r"\(\s*(\d+)\s*/\s*(\d+)\s+checks?\b",
               re.IGNORECASE),
    re.compile(r"\b(\d+)\s*/\s*(\d+)\s+(?:checks?\s+)?"
               r"pass(?:ed)?\b", re.IGNORECASE),
    re.compile(r"\b(\d+)\s+of\s+(\d+)\s+checks?\s+"
               r"pass(?:ed)?\b", re.IGNORECASE),
    re.compile(r"\bchecks?\s*(?:passed)?\s*:\s*(\d+)\s*/\s*(\d+)",
               re.IGNORECASE),
)
_STRENGTH_PATTERNS = (
    re.compile(r"\b(?:proof\s+)?strength\s*[:=]?\s*"
               r"(\d+(?:\.\d+)?)(?:\s*/\s*100)?\b",
               re.IGNORECASE),
    re.compile(r"\b(\d+(?:\.\d+)?)\s*/\s*100\s+"
               r"(?:proof\s+)?strength\b", re.IGNORECASE),
)
_HASH_PATTERN = re.compile(
    r"\bclaim_hash\s*[:=]?\s*([0-9a-f]{8,64})", re.IGNORECASE)


def typed_pass_claim(text: str | None) -> dict | None:
    """Verdict claimed in agent text, or None.

    Returns every typed fact that must match the receipt:
    all counts/strengths/claim_hashes the text states, so one
    true quote cannot launder a second invented one."""
    if not text or not isinstance(text, str):
        return None
    claimed = False
    for match in _TYPED_CLAIM.finditer(text):
        before = text[max(0, match.start() - 32):match.start()]
        if _NEGATION.search(before):
            continue
        claimed = True
        break
    if not claimed:
        return None
    counts = []
    for pattern in _COUNT_PATTERNS:
        for match in pattern.finditer(text):
            pair = (int(match.group(1)), int(match.group(2)))
            if pair not in counts:
                counts.append(pair)
    strengths = []
    for pattern in _STRENGTH_PATTERNS:
        for match in pattern.finditer(text):
            value = float(match.group(1))
            if value not in strengths:
                strengths.append(value)
    hashes = []
    for match in _HASH_PATTERN.finditer(text):
        digest = match.group(1).lower()
        if digest not in hashes:
            hashes.append(digest)
    claim: dict = {}
    if counts:
        claim["counts"] = counts
        claim["passed"], claim["total"] = counts[0]
    if strengths:
        claim["strengths"] = strengths
        claim["strength"] = strengths[0]
    if hashes:
        claim["claim_hashes"] = hashes
        claim["claim_hash"] = hashes[0]
    return claim


def check_typed_pass(claim: dict, receipt: dict | None,
                     claim_path: Path) -> None:
    """Raise Block unless every typed verdict fact matches the
    tool-written receipt exactly."""
    rerun = f"rerun: showproof prove {claim_path.name}"
    if receipt is None:
        raise Block(
            "typed PASS rejected: no matching receipt backs "
            f"the message; the tool owns the verdict, {rerun} "
            "and quote its receipt")
    for passed, total in claim.get("counts") or []:
        if passed != receipt.get("passed") \
                or total != receipt.get("total"):
            raise Block(
                f"typed PASS {passed}/{total} "
                f"does not match receipt {receipt.get('passed')}/"
                f"{receipt.get('total')}; quote the tool-written "
                f"receipt exactly, or {rerun}")
    score = (receipt.get("proof_strength") or {}).get("score") \
        if isinstance(receipt.get("proof_strength"), dict) else None
    for strength in claim.get("strengths") or []:
        if strength != score:
            raise Block(
                f"typed strength {strength:g}/100 does "
                f"not match receipt strength {score}/100; quote "
                f"the tool-written receipt exactly, or {rerun}")
    for digest in claim.get("claim_hashes") or []:
        if not str(receipt.get("claim_hash") or "").startswith(digest):
            raise Block(
                "typed claim_hash does not match the receipt; "
                f"quote the tool-written receipt exactly, or {rerun}")


def _message_text(value, depth: int = 0) -> str | None:
    """Agent message text from the shapes harnesses actually
    send: a plain string, a content-block list
    (``[{"type": "text", "text": ...}]``), a nested message
    object, or a messages/transcript list whose last assistant
    entry carries the final text. Bounded depth/size; unknown
    shapes yield None (the receipt rule still gates)."""
    if depth > 6:
        return None
    if isinstance(value, str):
        return value if value.strip() else None
    if isinstance(value, list):
        # Transcript shape: last assistant entry wins.
        for entry in reversed(value):
            if isinstance(entry, dict) and entry.get("role") in (
                    "assistant", "model"):
                text = _message_text(entry, depth + 1)
                if text:
                    return text
        parts = []
        for entry in value[:64]:
            if isinstance(entry, dict) and entry.get("type") in (
                    "text", "output_text", None):
                text = _message_text(
                    entry.get("text") or entry.get("content"),
                    depth + 1)
                if text:
                    parts.append(text)
            elif isinstance(entry, str) and entry.strip():
                parts.append(entry)
        return "\n".join(parts) if parts else None
    if isinstance(value, dict):
        for key in _MESSAGE_KEYS:
            if key in value:
                text = _message_text(value[key], depth + 1)
                if text:
                    return text
        for key in ("messages", "transcript", "history"):
            if key in value:
                text = _message_text(value[key], depth + 1)
                if text:
                    return text
    return None


def _payload_message(payload, explicit: str | None) -> str | None:
    if explicit:
        return explicit
    return _message_text(payload)


def _emit(runtime: str, reason: str | None) -> int:
    if runtime == "cursor":
        payload = {} if reason is None else {
            "followup_message": f"showproof: {reason}"}
        print(json.dumps(payload))
        return 0
    if reason is not None:
        print(f"showproof: BLOCK {reason}"[:MAX_BLOCK_CHARS],
              file=sys.stderr)
        return 2
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--claim", default=os.environ.get("SHOWPROOF_CLAIM"))
    parser.add_argument("--receipt",
                        default=os.environ.get("SHOWPROOF_RECEIPT"))
    parser.add_argument("--mode", choices=("receipt", "recheck", "auto"),
                        default=os.environ.get("SHOWPROOF_MODE", "receipt"))
    # Env numbers parse fail-closed below, not at argparse
    # default time (a traceback exit is not a block message).
    parser.add_argument("--min-strength", type=float, default=None,
                        help="proof-strength gate (default 80, "
                             "the full-route bar; "
                             "SHOWPROOF_MIN_STRENGTH)")
    parser.add_argument("--max-age-seconds", type=float,
                        default=None)
    parser.add_argument("--bin", dest="showproof_bin",
                        default=os.environ.get("SHOWPROOF_BIN", "showproof"))
    parser.add_argument(
        "--message", default=os.environ.get("SHOWPROOF_MESSAGE"),
        help="the agent's final message text, for harnesses "
             "that do not put it in the hook payload; a typed "
             "PASS/done in it is rejected without a matching "
             "receipt")
    parser.add_argument(
        "--require-prove", action="store_true", default=False,
        help="receipt must carry prove's route record (lint + "
             "interrogate + check all pass); a plain check "
             "receipt does not count "
             "(SHOWPROOF_REQUIRE_PROVE=1/true/yes/on)")
    parser.add_argument(
        "--allow-light", action="store_true", default=False,
        help="explicitly accept a light-mode receipt (not "
             "full proof) (SHOWPROOF_ALLOW_LIGHT)")
    parser.add_argument(
        "--allow-warn-cap", action="store_true", default=False,
        help="explicitly accept a warn-cap prove receipt "
             "(SHOWPROOF_ALLOW_WARN_CAP)")
    parser.add_argument("--runtime",
                        choices=("generic", "claude", "codex", "cursor",
                                 "gemini"),
                        default=os.environ.get("SHOWPROOF_RUNTIME",
                                               "generic"))
    args = parser.parse_args(argv)
    runtime = args.runtime
    try:
        fail_open = _env_bool("SHOWPROOF_FAIL_OPEN")
        strict_loop = _env_bool("SHOWPROOF_STRICT_LOOP")
        require_claim = _env_bool("SHOWPROOF_REQUIRE_CLAIM")
        args.require_prove = args.require_prove or _env_bool(
            "SHOWPROOF_REQUIRE_PROVE")
        args.allow_light = args.allow_light or _env_bool(
            "SHOWPROOF_ALLOW_LIGHT")
        args.allow_warn_cap = args.allow_warn_cap or _env_bool(
            "SHOWPROOF_ALLOW_WARN_CAP")
        if args.min_strength is None:
            args.min_strength = float(os.environ.get(
                "SHOWPROOF_MIN_STRENGTH", "80"))
        if args.max_age_seconds is None:
            args.max_age_seconds = float(os.environ.get(
                "SHOWPROOF_MAX_AGE_SECONDS", "3600"))
    except ValueError as exc:
        return _emit(runtime, f"hook config error: {exc}")
    if not _is_num(args.min_strength) \
            or not 0 <= args.min_strength <= 100 \
            or not _is_num(args.max_age_seconds) \
            or args.max_age_seconds <= 0:
        return _emit(
            runtime,
            "hook config error: min-strength must be 0-100 and "
            "max-age-seconds > 0; refusing to guess the gate")

    payload = {}
    if not sys.stdin.isatty():
        raw = sys.stdin.read()
        if raw.strip():
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = {}
    typed = typed_pass_claim(_payload_message(payload, args.message))
    if isinstance(payload, dict) and payload.get("stop_hook_active") \
            and not strict_loop \
            and typed is None:
        # Already blocked once and the message claims no
        # verdict: surface the failure to the human. A typed
        # PASS/done gets no such pass -- it is checked against
        # the receipt below like any other stop.
        return _emit(runtime, None)

    project_dir = Path(
        os.environ.get("CLAUDE_PROJECT_DIR")
        or os.environ.get("SHOWPROOF_PROJECT_DIR")
        or os.getcwd())
    claim_path = Path(args.claim) if args.claim \
        else project_dir / "claim.json"
    if not claim_path.is_absolute():
        claim_path = project_dir / claim_path
    if not claim_path.is_file():
        if typed is not None:
            return _emit(
                runtime,
                "typed PASS rejected: no claim file, so no "
                "receipt can back the message; write a claim "
                "covering this task and run: showproof prove "
                f"{claim_path.name}")
        if require_claim:
            return _emit(runtime,
                         f"no claim file at {claim_path.name}; write a "
                         "claim covering this task and make it PASS "
                         "before claiming done")
        return _emit(runtime, None)

    receipt_path = _find_receipt(claim_path, args.receipt)
    try:
        if args.mode == "recheck" or (
                args.mode == "auto" and not receipt_path.is_file()):
            recheck(claim_path, args.min_strength,
                    args.showproof_bin, receipt_path)
            # Prove just wrote the verdict; validate the receipt
            # it left (route, gate, warn-cap) whether or not the
            # message typed a verdict, and typed text must match
            # it, not the other way round.
            receipt = validate_receipt(
                claim_path, receipt_path, args.min_strength,
                args.max_age_seconds, require_prove=True,
                allow_light=args.allow_light,
                allow_warn_cap=args.allow_warn_cap)
            if typed is not None:
                check_typed_pass(typed, receipt, claim_path)
        else:
            receipt = validate_receipt(
                claim_path, receipt_path, args.min_strength,
                args.max_age_seconds,
                require_prove=args.require_prove,
                allow_light=args.allow_light,
                allow_warn_cap=args.allow_warn_cap)
            if typed is not None:
                check_typed_pass(typed, receipt, claim_path)
    except Block as block:
        return _emit(runtime, str(block))
    except InfraError as error:
        if fail_open and typed is None:
            return _emit(runtime, None)
        return _emit(runtime, f"{error}; done is not proven")
    return _emit(runtime, None)


if __name__ == "__main__":
    sys.exit(main())
