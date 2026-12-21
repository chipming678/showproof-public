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
- ``recheck``: run ``showproof check --compact`` now and gate on
  its exit code. Stronger (nothing is taken on trust) but pays
  the check cost at every stop.
- ``auto``: receipt mode when a receipt file exists, else recheck.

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
import os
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
                     now: float | None = None) -> None:
    """Raise Block unless the receipt is a fresh PASS for the
    claim and evidence files as they stand right now."""
    now = time.time() if now is None else now
    rerun = (f"rerun: showproof check {claim_path.name} "
             f"--json > {receipt_path.name}")
    try:
        claim = json.loads(claim_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise InfraError(f"claim unreadable ({exc.__class__.__name__})")
    if not isinstance(claim, dict):
        raise Block(f"claim is not a JSON object; {rerun}")
    if claim.get("include"):
        raise Block("claim uses include; receipt hash cannot be "
                    "verified from the top file, use --mode recheck")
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
                   for c in checks) \
            or receipt.get("passed") != len(checks) \
            or receipt.get("total") != len(checks):
        raise Block(f"receipt is not a clean PASS "
                    f"({receipt.get('passed')}/{receipt.get('total')}); "
                    f"fix the work, then {rerun}")
    strength = (receipt.get("proof_strength") or {}).get("score")
    if not isinstance(strength, (int, float)) \
            or isinstance(strength, bool) or strength < min_strength:
        raise Block(f"proof strength {strength} below gate "
                    f"{min_strength:g}; strengthen the claim, then {rerun}")
    checked_at = _parse_checked_at(receipt.get("checked_at"))
    if checked_at is None:
        raise Block(f"receipt has no parseable checked_at; {rerun}")
    if checked_at > now + 300:
        raise Block(f"receipt checked_at is in the future; {rerun}")
    if now - checked_at > max_age:
        raise Block(f"receipt stale ({int(now - checked_at)}s old, "
                    f"limit {int(max_age)}s); {rerun}")
    if receipt.get("claim_hash") != claim_hash(claim):
        raise Block(f"claim changed since receipt (hash mismatch); {rerun}")
    for path in _evidence_files(claim, claim_path.parent):
        if not path.is_file():
            raise Block(f"evidence missing: {path.name}; {rerun}")
        # 2s grace: checked_at is whole-second and files written
        # by the check itself land in the same second.
        if path.stat().st_mtime > checked_at + 2:
            raise Block(f"stale receipt: {path.name} changed after "
                        f"the PASS; {rerun}")


def recheck(claim_path: Path, min_strength: float,
            showproof_bin: str) -> None:
    """Run showproof now; raise Block unless it PASSes."""
    try:
        proc = subprocess.run(
            [showproof_bin, "check", str(claim_path),
             "--min-strength", f"{min_strength:g}",
             "--no-history", "--compact"],
            capture_output=True, text=True, timeout=1800)
    except FileNotFoundError:
        raise InfraError(f"'{showproof_bin}' not found on PATH; "
                         "install showproof or remove this hook")
    except subprocess.TimeoutExpired:
        raise InfraError("showproof check timed out in stop hook")
    if proc.returncode == 0:
        return
    detail = " ".join((proc.stdout + proc.stderr).split())[:300]
    raise Block(
        f"claim did not PASS (exit {proc.returncode}): {detail} "
        "Fix the cause and re-run until it passes. "
        "Do not weaken checks or lower the gate to get a PASS.")


def _find_receipt(claim_path: Path, explicit: str | None) -> Path:
    if explicit:
        path = Path(explicit)
        return path if path.is_absolute() else claim_path.parent / path
    for candidate in RECEIPT_CANDIDATES:
        path = claim_path.parent / candidate
        if path.is_file():
            return path
    return claim_path.parent / RECEIPT_CANDIDATES[0]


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
    parser.add_argument("--min-strength", type=float,
                        default=float(os.environ.get(
                            "SHOWPROOF_MIN_STRENGTH", "50")))
    parser.add_argument("--max-age-seconds", type=float,
                        default=float(os.environ.get(
                            "SHOWPROOF_MAX_AGE_SECONDS", "3600")))
    parser.add_argument("--bin", dest="showproof_bin",
                        default=os.environ.get("SHOWPROOF_BIN", "showproof"))
    parser.add_argument("--runtime",
                        choices=("generic", "claude", "codex", "cursor",
                                 "gemini"),
                        default=os.environ.get("SHOWPROOF_RUNTIME",
                                               "generic"))
    args = parser.parse_args(argv)
    runtime = args.runtime
    fail_open = os.environ.get("SHOWPROOF_FAIL_OPEN") == "1"

    payload = {}
    if not sys.stdin.isatty():
        raw = sys.stdin.read()
        if raw.strip():
            try:
                payload = json.loads(raw)
            except ValueError:
                payload = {}
    if isinstance(payload, dict) and payload.get("stop_hook_active") \
            and os.environ.get("SHOWPROOF_STRICT_LOOP") != "1":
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
        if os.environ.get("SHOWPROOF_REQUIRE_CLAIM") == "1":
            return _emit(runtime,
                         f"no claim file at {claim_path.name}; write a "
                         "claim covering this task and make it PASS "
                         "before claiming done")
        return _emit(runtime, None)

    receipt_path = _find_receipt(claim_path, args.receipt)
    try:
        if args.mode == "recheck" or (
                args.mode == "auto" and not receipt_path.is_file()):
            recheck(claim_path, args.min_strength, args.showproof_bin)
        else:
            validate_receipt(claim_path, receipt_path,
                             args.min_strength, args.max_age_seconds)
    except Block as block:
        return _emit(runtime, str(block))
    except InfraError as error:
        if fail_open:
            return _emit(runtime, None)
        return _emit(runtime, f"{error}; done is not proven")
    return _emit(runtime, None)


if __name__ == "__main__":
    sys.exit(main())
