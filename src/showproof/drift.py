"""Silent claim-drift / freshness guard for `showproof check`.

No new command, flag, or claim field: every check run looks for a
prior receipt where one already lives (the ``--receipt-out`` /
``--bundle`` target this run is about to overwrite, and the
token-saver default ``<claim dir>/.showproof/receipt.json``),
snapshots it before any check runs, and afterwards compares it
against what this run actually judged. Drift surfaces only as
compact ``warnings`` in the receipt (terminal / compact / JSON /
markdown); a clean or first run stays silent and costs no tokens.

Warn, never fail, on purpose. This run judges the current files,
so a true PASS must not flip because history moved: edit ->
recheck is the honest loop, and failing it would punish exactly
the behaviour showproof wants. The warning says the *prior* PASS
receipt no longer describes the current claim/evidence, so nobody
presents that stale receipt as fresh proof. The deterministic
FAILs already exist elsewhere and are not duplicated here:
evidence rewritten mid-run flips its check (identity
re-verification in checks.py), and stale evidence FAILs when the
claim/operator sets ``max_age_seconds``.

Calibration (honest runs stay silent):
- no prior receipt, or a prior FAIL (it proved nothing done;
  fixing after it is normal), or an unchanged claim+evidence
  rerun: no warning. A bare ``touch`` is not drift when a sha256
  was recorded both times -- content identity wins over mtime.
- a receipt for a different claim sharing the claim directory is
  not attributed to this claim (claim_hash match, an operator-named
  receipt target, or same task text for an edited claim).
- age alone is judged only against a declared ``max_age_seconds``
  (or a future-dated ``checked_at``): without a freshness limit,
  old-but-unchanged evidence is not drift.
"""
from __future__ import annotations

import calendar
import json
import math
import os
import re
import stat as _stat
import time

# A prior receipt is untrusted input (committed, copied, forged):
# cap the read like history lines, never follow it into a FIFO.
_MAX_RECEIPT_BYTES = 16 * 1024 * 1024
# Same clock-skew allowance the freshness check uses for future
# mtimes: small clock disagreement is not a forged receipt.
_SKEW_SECONDS = 300
_SHA256_RE = re.compile(r"[0-9a-fA-F]{64}\Z")
_MAX_LABELS = 3


def snapshot_prior_receipts(candidates) -> list:
    """Read prior receipts before checks run.

    ``candidates`` is [(path, explicit)]: explicit means the
    operator named this receipt target (``--receipt-out`` /
    ``--bundle``), so it is attributable to this claim and an
    unreadable one is worth a warning; the default
    ``.showproof/receipt.json`` may belong to another claim in
    the same directory, so it must prove attribution first.
    Missing files are simply absent. Never raises: the guard
    must not break the check it rides along with."""
    snapshots = []
    seen = set()
    for path, explicit in candidates:
        if not isinstance(path, str) or not path:
            continue
        try:
            key = os.path.realpath(path)
        except (OSError, ValueError):
            continue
        if key in seen:
            continue
        seen.add(key)
        snap = {"path": path, "explicit": bool(explicit),
                "receipt": None, "error": None}
        try:
            raw = _read_regular_capped(path)
        except OSError as exc:
            snap["error"] = exc.strerror or type(exc).__name__
            snapshots.append(snap)
            continue
        if raw is None:
            continue  # missing / not a regular file: no prior
        try:
            receipt = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError, RecursionError):
            snap["error"] = "not valid JSON"
            snapshots.append(snap)
            continue
        if not isinstance(receipt, dict) \
                or not isinstance(receipt.get("checks"), list):
            snap["error"] = "no checks list"
            snapshots.append(snap)
            continue
        snap["receipt"] = receipt
        snapshots.append(snap)
    return snapshots


def _read_regular_capped(path):
    """Bytes of a regular file up to the cap, else None.

    Non-blocking open + fstat, like history's reader: a FIFO or
    device swapped in at the receipt path must not park check."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) \
        | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except OSError as exc:
        import errno
        if exc.errno in (errno.ELOOP, errno.ENAMETOOLONG):
            return None
        raise
    try:
        if not _stat.S_ISREG(os.fstat(fd).st_mode):
            return None
        chunks, total = [], 0
        while total <= _MAX_RECEIPT_BYTES:
            chunk = os.read(fd, min(65536,
                                    _MAX_RECEIPT_BYTES + 1 - total))
            if not chunk:
                break
            chunks.append(chunk)
            total += len(chunk)
        if total > _MAX_RECEIPT_BYTES:
            raise OSError("receipt too large to compare")
        return b"".join(chunks)
    finally:
        os.close(fd)


def _parse_checked_at(value):
    """Receipt checked_at (UTC, %Y-%m-%dT%H:%M:%SZ) as epoch."""
    if not isinstance(value, str):
        return None
    try:
        return calendar.timegm(time.strptime(
            value, "%Y-%m-%dT%H:%M:%SZ"))
    except (ValueError, OverflowError):
        return None


def _sha(evidence):
    value = evidence.get("sha256") \
        if isinstance(evidence, dict) else None
    return value.lower() if isinstance(value, str) \
        and _SHA256_RE.match(value) else None


def _label(result):
    evidence = result.get("evidence")
    path = evidence.get("path") if isinstance(evidence, dict) \
        else None
    if isinstance(path, str) and path:
        return os.path.basename(path.replace("\\", "/")) or path
    name = result.get("name") or result.get("type") or "check"
    return str(name)


def _evidence_mtime(result, claim_dir):
    evidence = result.get("evidence")
    path = evidence.get("path") if isinstance(evidence, dict) \
        else None
    if not isinstance(path, str) or not path:
        return None
    for candidate in (path, os.path.join(claim_dir, path)
                      if claim_dir else path):
        try:
            st = os.stat(candidate)
        except OSError:
            continue
        if _stat.S_ISREG(st.st_mode):
            return st.st_mtime
    return None


def _drifted_labels(prior_checks, results, claim_changed,
                    prior_stamp, claim_dir):
    """Labels of evidence whose identity moved since the prior
    PASS. Hash identity decides when both sides recorded one
    (touch-only stays silent); without a hash pair, a recorded
    modified_at change, else an mtime after the prior receipt,
    is the only signal left and is named as such by the caller
    only through the shared wording -- it is still drift of the
    file the receipt described, not proof of new content."""
    if claim_changed:
        # Edited claim: position no longer identifies a check.
        # Match only unique (type, name) pairs; ambiguity is
        # silence, not a guess.
        by_key = {}
        for old in prior_checks:
            if isinstance(old, dict):
                key = (old.get("type"), old.get("name"))
                by_key.setdefault(key, []).append(old)
        pairs = []
        for result in results:
            olds = by_key.get((result.get("type"),
                               result.get("name")), [])
            if len(olds) == 1:
                pairs.append((olds[0], result))
    else:
        pairs = [(old, result) for old, result
                 in zip(prior_checks, results)
                 if isinstance(old, dict)]
    labels, seen = [], set()
    for old, result in pairs:
        if old.get("status") != "pass":
            continue
        old_ev, new_ev = old.get("evidence"), result.get("evidence")
        old_sha, new_sha = _sha(old_ev), _sha(new_ev)
        drifted = False
        if old_sha and new_sha:
            drifted = old_sha != new_sha
        elif isinstance(old_ev, dict) and isinstance(new_ev, dict):
            old_mod, new_mod = old_ev.get("modified_at"), \
                new_ev.get("modified_at")
            if isinstance(old_mod, str) \
                    and isinstance(new_mod, str) \
                    and old_mod != new_mod:
                drifted = True
            elif prior_stamp is not None \
                    and isinstance(old_ev.get("path"), str) \
                    and old_ev["path"]:
                mtime = _evidence_mtime(result, claim_dir)
                drifted = mtime is not None \
                    and mtime > prior_stamp + _SKEW_SECONDS
        if drifted:
            label = _label(result)
            if label not in seen:
                seen.add(label)
                labels.append(label)
    return labels


def drift_warnings(snapshots, claim, results, claim_dir="",
                   now=None) -> list:
    """One compact warning per drifted prior PASS receipt."""
    from .report import claim_hash, display_path
    now = time.time() if now is None else now
    current_hash = claim_hash(claim)
    task = claim.get("task") if isinstance(claim, dict) else None
    limit = claim.get("max_age_seconds") \
        if isinstance(claim, dict) else None
    if isinstance(limit, bool) or not isinstance(limit, (int, float)) \
            or not math.isfinite(limit) or limit < 0:
        limit = None
    warnings, seen_receipts = [], set()
    for snap in snapshots or []:
        shown = display_path(snap["path"])
        if snap.get("error"):
            if snap.get("explicit"):
                warnings.append(
                    f"drift: prior receipt {shown} is unreadable "
                    f"({snap['error']}); drift since it cannot "
                    f"be checked")
            continue
        receipt = snap["receipt"]
        if receipt.get("verdict") != "PASS":
            continue  # a prior FAIL proved nothing; fixing is honest
        fingerprint = (receipt.get("claim_hash"),
                       receipt.get("checked_at"),
                       receipt.get("verdict"))
        if fingerprint in seen_receipts:
            continue  # same receipt at two candidate paths
        seen_receipts.add(fingerprint)
        claim_changed = receipt.get("claim_hash") != current_hash
        if claim_changed and not snap.get("explicit"):
            prior_task = receipt.get("task")
            if not (isinstance(task, str) and task
                    and prior_task == task):
                continue  # another claim's receipt in this directory
        stamp = _parse_checked_at(receipt.get("checked_at"))
        reasons = []
        if claim_changed:
            old_total = receipt.get("total")
            if not isinstance(old_total, int) \
                    or isinstance(old_total, bool):
                old_total = len(receipt["checks"])
            reasons.append(
                f"claim changed since prior PASS receipt "
                f"(checks {old_total}->{len(results)})")
        labels = _drifted_labels(
            receipt["checks"], results, claim_changed, stamp,
            claim_dir)
        if labels:
            shown_labels = ", ".join(labels[:_MAX_LABELS])
            if len(labels) > _MAX_LABELS:
                shown_labels += f", +{len(labels) - _MAX_LABELS} more"
            reasons.append(
                f"evidence changed since prior PASS receipt: "
                f"{shown_labels}")
        stale_only = not reasons
        if stamp is None:
            reasons.append(
                "prior PASS receipt has no usable checked_at; "
                "its age cannot be verified")
        elif stamp > now + _SKEW_SECONDS:
            reasons.append(
                f"prior PASS receipt is future-dated "
                f"({receipt.get('checked_at')})")
        elif limit is not None and now - stamp > limit:
            reasons.append(
                f"prior PASS receipt is stale "
                f"({now - stamp:.0f}s old, max_age_seconds "
                f"{float(limit):g})")
        if not reasons:
            continue
        tail = ("do not present that receipt as fresh proof"
                if stale_only and len(reasons) == 1 else
                "that receipt no longer describes the current "
                "claim/evidence")
        warnings.append(
            "drift: " + "; ".join(reasons)
            + f" ({shown}); {tail} -- this run judged current files")
    return warnings
