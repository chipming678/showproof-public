"""`showproof compare OLD NEW`: diff two receipts, run nothing.

`log --trend` diffs the last two runs recorded in the local
history file. That does not cover the receipts that actually
travel: an evidence bundle uploaded by CI, a before/after pair an
agent produced while fixing a claim, a base-branch bundle versus a
PR bundle. Those are files, so comparing them is a file operation:
each side is a bundle directory (its ``receipt.json``) or a
receipt JSON file directly (a bundle's ``receipt.json``, or saved
``check --json`` output -- same shape).

Compare is read-only and safe on an untrusted receipt: it executes
nothing, fetches nothing, writes nothing (no history append), and
never echoes check detail or evidence -- only check names, types,
and statuses, redacted and bounded like every other report. A
receipt is still untrusted input, so parsing is strict and
bounded (size/depth caps, duplicate keys and NaN/Infinity refused,
a FIFO/device is an error, never opened) and every summary field
is recomputed from the check list: a hand-edited ``"verdict":
"PASS"`` over failing checks diffs as the FAIL it is and is
flagged ``inconsistent``, exactly as in trend -- and so is a
check whose status was flipped to "pass" while its
``passed``/``failures`` detail still says it failed. A recorded
``strength_gate`` that failed keeps the verdict FAIL even when
every check passed; a gate whose fields contradict each other or
the recorded strength is inconsistent, never trusted.

Plain compare is a report and exits 0 when both receipts read --
fixes are a difference too, and a before/after diff must not read
as a failure. ``--fail-on-regression`` is the CI gate, with the
same semantics as ``log --fail-on-regression``: exit 1 when a
check regressed or was removed, proof strength dropped, or the
new verdict is not PASS; exit 2 when the diff cannot be trusted
(an inconsistent receipt, a missing claim hash, the claim changed
with no recorded strength to rule out weakening, or the "new"
receipt predates the "old" one -- swapped arguments), so the
gate never passes vacuously. The same goes for metadata stripped
to evade the gate: a new receipt whose proof strength vanished
while the old one recorded it (taking a lowered/removed strength
gate's evidence with it), a missing/unparseable ``checked_at`` on
either side (the only order evidence a file pair carries), or a
new receipt stamped in the future all refuse as untrustworthy.
A strength recorded only inside ``strength_gate`` still counts:
its score is the strength the gate judged.
"""
from __future__ import annotations

import json
import math
import os

from .history import (_check_detail_inconsistent, _check_label,
                      _check_map, _claim_hash_valid,
                      _depth_exceeds, _display_text,
                      _int_or_none, _no_duplicate_keys,
                      _open_regular_binary,
                      _parse_checked_at, _percent,
                      _reject_constant, _reject_non_finite_float,
                      _scalar_text, _version_text)
from .report import (RECEIPT_VERSION, _scrub_untrusted_obj,
                     display_path, redact_text)

# A real receipt is a few hundred bytes per check plus evidence
# excerpts; 16 MiB (the history-line cap) is tens of thousands of
# checks of headroom. Past it the file is not a receipt we diff.
MAX_RECEIPT_BYTES = 16 * 1024 * 1024


class CompareError(ValueError):
    """A receipt that cannot be read or diffed (CLI exit 2)."""


def _bounded(text: str, limit: int) -> str:
    return text if len(text) <= limit else text[:limit] + "…"


def _receipt_path(path: str) -> str:
    """Bundle dir -> its receipt.json; a file -> itself."""
    if not isinstance(path, str) or not path.strip():
        raise CompareError("receipt path must be a non-empty string")
    if os.path.isdir(path):
        inner = os.path.join(path, "receipt.json")
        if not os.path.isfile(inner):
            raise CompareError(
                f"no receipt.json in bundle directory: "
                f"{display_path(path)} (pass a bundle directory "
                f"or receipt.json from `showproof check "
                f"--bundle DIR`)")
        return inner
    if os.path.isfile(path):
        return path
    if os.path.lexists(path):
        # FIFO/device/socket/dangling symlink: opening it could
        # hang forever, and it is not a receipt either way.
        raise CompareError(
            f"receipt path is not a regular file or bundle "
            f"directory: {display_path(path)} (pass a bundle "
            f"directory or receipt.json from `showproof check "
            f"--bundle DIR`)")
    raise CompareError(
        f"receipt not found: {display_path(path)} "
        f"(pass a bundle directory or receipt.json from "
        f"`showproof check --bundle DIR`)")


def load_receipt(path: str) -> dict:
    """Read one receipt (bundle dir or receipt JSON file), strict.

    Raises CompareError on anything unreadable or malformed; the
    message names the path in display form and never echoes file
    content (a duplicate key or a huge number in a hostile receipt
    must not ride into logs)."""
    receipt_file = _receipt_path(path)
    try:
        # Non-blocking regular-file open: the isfile check in
        # _receipt_path and a plain open left a swap window where
        # a FIFO planted in between parked compare forever.
        fh = _open_regular_binary(receipt_file)
        if fh is None:
            raise CompareError(
                f"receipt path is not a regular file or bundle "
                f"directory: {display_path(receipt_file)}")
        with fh:
            raw = fh.read(MAX_RECEIPT_BYTES + 1)
    except OSError as exc:
        raise CompareError(
            f"cannot read receipt {display_path(receipt_file)}: "
            f"{exc.strerror or exc.__class__.__name__}") from exc
    if len(raw) > MAX_RECEIPT_BYTES:
        raise CompareError(
            f"receipt too large to compare "
            f"(> {MAX_RECEIPT_BYTES // (1024 * 1024)} MiB): "
            f"{display_path(receipt_file)}")
    if raw.startswith(b"\xef\xbb\xbf"):
        raw = raw[3:]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        raise CompareError(
            f"receipt is not UTF-8 JSON: "
            f"{display_path(receipt_file)}") from None
    if _depth_exceeds(text):
        raise CompareError(
            f"receipt JSON nested too deep: "
            f"{display_path(receipt_file)}")
    try:
        receipt = json.loads(
            text, parse_constant=_reject_constant,
            parse_float=_reject_non_finite_float,
            object_pairs_hook=_no_duplicate_keys)
    except (ValueError, RecursionError):
        # Generic on purpose: the parser's message can carry the
        # offending key/number verbatim from an untrusted file.
        # A badge.svg / README handed to compare is not JSON at
        # all; the strict-JSON wording sent a newcomer hunting
        # for duplicate keys in an SVG (fresh-eyes r10).
        if not text.lstrip().startswith(("{", "[")):
            raise CompareError(
                f"not a receipt (not JSON at all): "
                f"{display_path(receipt_file)}; compare two "
                f"bundles or receipt.json files from "
                f"`showproof check --bundle DIR` (or saved "
                f"`check --json` output)") from None
        raise CompareError(
            f"receipt is not valid strict JSON (duplicate keys, "
            f"NaN/Infinity, and non-finite numbers are refused): "
            f"{display_path(receipt_file)}") from None
    if not isinstance(receipt, dict):
        raise CompareError(
            f"receipt is not a JSON object: "
            f"{display_path(receipt_file)}")
    if _check_map(receipt) is None:
        # No recorded check list = nothing to diff. Reporting every
        # check as added/removed would manufacture a gate signal
        # out of a file that is not a receipt at all.
        raise CompareError(
            f"receipt has no readable check list (not a showproof "
            f"receipt?): {display_path(receipt_file)}")
    checks = receipt.get("checks") or []
    # Keys a receipt check carries; anything else (path, command,
    # url, contains, ...) is claim-spec vocabulary.
    _receipt_check_keys = {"type", "name", "status", "passed",
                           "failures", "detail", "evidence",
                           "duration_seconds"}
    if "verdict" not in receipt and "checked_at" not in receipt \
            and (not checks
                 or not any(isinstance(c, dict) and "status" in c
                            for c in checks)
                 or any(isinstance(c, dict)
                        and set(c) - _receipt_check_keys
                        for c in checks)):
        # A claim file diffed as a receipt: its checks carry no
        # recorded status, so every one read as "error" and the
        # diff reported nonsense REMOVED/ADDED pairs at exit 0.
        # Adding a stray "status": "pass" to claim checks evaded
        # that refusal while the checks still carried claim-spec
        # fields (path/command/...) no receipt check has; an
        # empty-checks claim loaded as a FAIL receipt the same
        # way. A metadata-stripped receipt (type/name/status
        # checks only) still loads -- the gate refuses it on the
        # missing stamp/hash -- but a claim is named as a claim.
        # The newcomer mistake is comparing claim.json against a
        # bundle; name the fix instead of diffing the claim.
        raise CompareError(
            f"not a receipt (no verdict or check statuses — this "
            f"looks like a claim file): "
            f"{display_path(receipt_file)}; compare two bundles or "
            f"receipt.json files from `showproof check --bundle "
            f"DIR` (or saved `check --json` output)")
    return receipt


def _strength(receipt: dict):
    """(score|None, malformed) from proof_strength.

    Receipts record the strength dict; a bare int is accepted for
    history-shaped summaries. Present-but-unusable is malformed:
    the summary contradicts what showproof writes."""
    value = receipt.get("proof_strength")
    if value is None:
        return None, False
    score = value.get("score") if isinstance(value, dict) else value
    score = _int_or_none(score)
    if score is None or not 0 <= score <= 100:
        return None, True
    if isinstance(value, dict):
        # The dict must agree with itself: editing only `score`
        # (40 -> 90) while grade/weak/components/cap still say
        # 40 gated PASS, because only the headline was read.
        grade = ("weak" if score < 50 else
                 "moderate" if score < 75 else
                 "strong" if score < 90 else "excellent")
        if "grade" in value and value.get("grade") != grade:
            return None, True
        if "weak" in value and value.get("weak") is not (score < 50):
            return None, True
        components = value.get("components")
        if components is not None:
            if not isinstance(components, dict) or not components:
                return None, True
            total = 0.0
            for comp in components.values():
                if not isinstance(comp, dict):
                    return None, True
                points = comp.get("points")
                maximum = comp.get("max")
                if isinstance(points, bool) \
                        or not isinstance(points, (int, float)) \
                        or not math.isfinite(points) \
                        or points < 0:
                    return None, True
                if maximum is not None and (
                        isinstance(maximum, bool)
                        or not isinstance(maximum, (int, float))
                        or not math.isfinite(maximum)
                        or points > maximum):
                    return None, True
                total += points
            cap = value.get("cap")
            if cap is None:
                if int(math.floor(total + 0.5)) != score:
                    return None, True
            elif not isinstance(cap, dict) \
                    or _int_or_none(cap.get("points")) != score \
                    or total < score:
                return None, True
        elif value.get("cap") is not None:
            return None, True
    return score, False


def _gate(receipt: dict, strength):
    """(gate|None, malformed): the recorded strength gate, checked
    against itself and the recorded strength."""
    gate = receipt.get("strength_gate")
    if gate is None:
        return None, False
    if not isinstance(gate, dict):
        return None, True
    minimum = _int_or_none(gate.get("min_strength"))
    score = _int_or_none(gate.get("score"))
    passed = gate.get("passed")
    if minimum is None or not 0 <= minimum <= 100 \
            or score is None or not 0 <= score <= 100 \
            or not isinstance(passed, bool) \
            or passed != (score >= minimum) \
            or (strength is not None and score != strength) \
            or ("grade" in gate and gate.get("grade") != (
                "weak" if score < 50 else
                "moderate" if score < 75 else
                "strong" if score < 90 else "excellent")):
        return None, True
    return {"min_strength": minimum, "score": score,
            "passed": passed}, False


def _chain_status(receipt: dict):
    """None for a plain receipt; "valid"/"broken" when it carries
    history chain fields (an extracted history.jsonl entry).

    Plain receipts never carry prev_hash/entry_hash/sig/chain_v,
    so their presence is a claim of chain sealing -- and a claim
    compare used to ignore entirely: a forged sealed entry with
    invented hashes diffed (and gated) as a clean PASS. The seal
    is recomputed exactly as verify-chain does for one entry;
    a signed entry without SHOWPROOF_CHAIN_KEY, or an unsigned
    sealed entry with one set (downgrade), is broken, mirroring
    chain.py. This proves the entry was not edited after sealing;
    it cannot prove position/truncation (that needs the file)."""
    if not any(field in receipt for field in
               ("prev_hash", "entry_hash", "sig", "chain_v")):
        return None
    from .chain import (CHAIN_VERSION, _HASH_RE, _key_bytes,
                        _signature, chain_key_from_env, entry_hash)
    import hmac as _hmac
    prev_hash = receipt.get("prev_hash")
    digest = receipt.get("entry_hash")
    if type(receipt.get("chain_v")) is not int \
            or receipt.get("chain_v") != CHAIN_VERSION \
            or not isinstance(prev_hash, str) \
            or not _HASH_RE.match(prev_hash) \
            or not isinstance(digest, str) \
            or not _HASH_RE.match(digest):
        return "broken"
    try:
        recomputed = entry_hash(receipt, prev_hash)
    except (ValueError, TypeError, RecursionError):
        return "broken"
    if not _hmac.compare_digest(recomputed, digest):
        return "broken"
    key = chain_key_from_env()
    sig = receipt.get("sig")
    if sig is not None:
        try:
            key_bytes = _key_bytes(key)
        except ValueError:
            return "broken"
        if key_bytes is None or not isinstance(sig, str) \
                or not _HASH_RE.match(sig) \
                or not _hmac.compare_digest(
                    _signature(key_bytes, digest), sig):
            return "broken"
    elif key is not None or "sig" in receipt:
        return "broken"
    return "valid"


def _side(receipt: dict, source: str, check_map=None) -> dict:
    """One receipt normalised for the diff: verdict/counts
    recomputed from the checks (detail wins over summary), text
    redacted and bounded, inconsistency flagged."""
    if check_map is None:
        check_map = _check_map(receipt) or {}
    # Statuses are pass/fail/error in a real receipt; bound and
    # redact whatever a forged one carries before it is echoed.
    # Distinct statuses are few however many checks repeat them,
    # so redact each distinct spelling once, not once per check.
    redacted = {}
    for status in check_map.values():
        if status not in redacted:
            redacted[status] = _bounded(redact_text(status), 32)
    check_map = {key: redacted[status]
                 for key, status in check_map.items()}
    passed = sum(1 for s in check_map.values() if s == "pass")
    total = len(check_map)
    strength, strength_bad = _strength(receipt)
    gate, gate_bad = _gate(receipt, strength)
    verdict = "PASS" if total and passed == total \
        and not (gate is not None and not gate["passed"]) \
        else "FAIL"
    # Requirements coverage: the block is validated against the
    # verdict/counts/checks/strength, never trusted -- a receipt
    # hand-edited to PASS (requirement FAIL rows stripped) while
    # its own block still says not_proven > 0 recomputes PARTIAL
    # and flags inconsistent, and a block whose counts/items/
    # strength contradict each other is inconsistent whatever
    # the verdict word says. not_proven > 0 never diffs PASS.
    from .requirements import (receipt_block_verdict,
                               validate_receipt_block)
    _req = receipt.get("requirements")
    _checks = receipt.get("checks") \
        if isinstance(receipt.get("checks"), list) else None
    _real = [c for c in _checks or [] if isinstance(c, dict)
             and c.get("type") != "requirement"]
    _real_pass = bool(_real) and all(
        c.get("status") == "pass" for c in _real)
    _forced = receipt_block_verdict(_req, _real_pass)
    if _forced is not None:
        verdict = _forced
    _req_error = validate_receipt_block(
        _req, checks=_checks, strength_score=strength)
    chain = _chain_status(receipt)
    # receipt_version is the schema contract: absent is a
    # pre-versioning receipt (same shape, read as v1), but a
    # present value that is not exactly the version this build
    # writes -- a future breaking shape, 0, "1", 1.0, true --
    # means the check list may not mean what the recomputation
    # assumes. It diffed (and gated) as a clean PASS before;
    # now it is inconsistent, so the gate refuses (exit 2).
    raw_version = receipt.get("receipt_version")
    version = raw_version if type(raw_version) is int else None
    version_bad = "receipt_version" in receipt \
        and version != RECEIPT_VERSION
    inconsistent = strength_bad or gate_bad or chain == "broken" \
        or version_bad or _req_error is not None
    raw_verdict = _scalar_text(receipt.get("verdict")).strip().upper()
    if raw_verdict in ("PASS", "FAIL", "PARTIAL") \
            and raw_verdict != verdict:
        inconsistent = True
    if raw_verdict and raw_verdict not in ("PASS", "FAIL",
                                           "PARTIAL"):
        inconsistent = True
    # Respelled verdict/status words ("pass", " PASS "): every
    # emitter writes and reads them exact (report._status_of),
    # so a receipt carrying a respelling was hand-edited, yet
    # the check map's lower-casing diffed and gated it as a
    # clean PASS. The diff still shows the recomputed verdict;
    # the gate refuses to trust it.
    if "verdict" in receipt and receipt.get("verdict") \
            not in ("PASS", "FAIL", "PARTIAL"):
        inconsistent = True
    for check in receipt.get("checks") or []:
        if isinstance(check, dict) \
                and check.get("status") not in (
                    "pass", "fail", "error"):
            # Respelled, unknown ("skipped"), missing or non-string
            # status: no emitter writes it, so the receipt was
            # hand-edited even when the word reads as a failure.
            inconsistent = True
            break
    for field, recomputed in (("passed", passed), ("total", total)):
        recorded = _int_or_none(receipt.get(field))
        if field in receipt and recorded != recomputed:
            inconsistent = True
    if _check_detail_inconsistent(receipt):
        # A check whose passed/failures contradict its status:
        # flipping status fail->pass and leaving the detail
        # behind gated green, because recomputation reads only
        # the status word.
        inconsistent = True
    if "score_percent" in receipt:
        # History-shaped receipts carry score_percent; trend
        # flags a forged one, compare ignored it entirely.
        score = receipt["score_percent"]
        if not (isinstance(score, (int, float))
                and not isinstance(score, bool)
                and math.isfinite(score) and 0 <= score <= 100) \
                or round(score) != (_percent(passed, total)
                                    if total else 0):
            inconsistent = True
    if "showproof_version" in receipt \
            and _version_text(receipt) is None:
        # Present-but-malformed provenance (container/empty/
        # over-long): no emitter writes it, so the receipt was
        # hand-edited. A merely different version is disclosed
        # in the report, not refused -- receipt_version above
        # is the schema contract.
        inconsistent = True
    claim_hash = receipt.get("claim_hash")
    if "claim_hash" in receipt \
            and not _claim_hash_valid(claim_hash):
        # Present-but-malformed identity ("x", uppercase,
        # padded): no emitter writes it, and an identical
        # forged hash on both sides hid a changed claim.
        inconsistent = True
    side = {
        "source": display_path(source) if source else "",
        "task": _bounded(redact_text(_scalar_text(
            receipt.get("task"))), 512),
        "verdict": verdict,
        "passed": passed,
        "total": total,
        "checked_at": _bounded(_scalar_text(
            receipt.get("checked_at")), 64) or None,
        "claim_hash": claim_hash
        if _claim_hash_valid(claim_hash) else None,
        "proof_strength": strength,
        "receipt_version": version,
        "showproof_version": _version_text(receipt),
        "inconsistent": inconsistent,
        "_check_map": check_map,
        # Strength the diff judges by: the recorded score, else
        # the gate's score (a receipt that kept its gate but lost
        # proof_strength still states its strength there; reading
        # only proof_strength let a 90 -> gate-only-50 drop diff
        # as "strength unknown" and gate green).
        "_effective_strength": strength if strength is not None
        else (gate["score"] if gate is not None else None),
    }
    if gate is not None:
        side["strength_gate"] = gate
    if isinstance(_req, dict):
        side["requirements"] = {
            key: _req.get(key) for key in
            ("declared", "status", "total", "proven", "failed",
             "not_proven", "undeclared_claims", "errored_claims",
             "pinned", "source", "complete")
            if key in _req}
    if receipt.get("mode") == "light":
        # A light PASS diffed against a full one must not read
        # as full proof on either side (CLI text + MCP payload).
        side["mode"] = "light"
    if chain is not None:
        side["chain"] = chain
    return side


def _label(key: tuple, type_cache=None) -> dict:
    label = _check_label(key)
    # Check types repeat across a receipt (300 file checks, one
    # type spelling); redact each distinct type once per diff.
    raw_type = str(label["type"])
    if type_cache is not None and raw_type in type_cache:
        label["type"] = type_cache[raw_type]
    else:
        label["type"] = _bounded(redact_text(raw_type), 64)
        if type_cache is not None:
            type_cache[raw_type] = label["type"]
    # Name arrives redacted from history._check_label; bound it.
    label["name"] = _bounded(str(label["name"]), 512)
    return label


def compare_receipts(old: dict, new: dict, old_source: str = "",
                     new_source: str = "") -> dict:
    """Diff two receipt dicts (old -> new). Pure; runs nothing."""
    # Map each receipt's checks once: validation and _side each
    # used to re-walk the whole check list (twice here, plus
    # load_receipt's own validation on the CLI path).
    maps = []
    for receipt in (old, new):
        check_map = _check_map(receipt) \
            if isinstance(receipt, dict) else None
        if check_map is None:
            raise CompareError(
                "receipt has no readable check list (not a "
                "showproof receipt?)")
        maps.append(check_map)
    before = _side(old, old_source, maps[0])
    after = _side(new, new_source, maps[1])
    before_map = before.pop("_check_map")
    after_map = after.pop("_check_map")
    before_strength = before.pop("_effective_strength")
    after_strength = after.pop("_effective_strength")
    report = {
        "old": before,
        "new": after,
        "verdict_changed": before["verdict"] != after["verdict"],
        "task_changed": before["task"] != after["task"],
        "claim_changed": bool(before["claim_hash"]
                              and after["claim_hash"]
                              and before["claim_hash"]
                              != after["claim_hash"]),
        "claim_hash_missing": not (before["claim_hash"]
                                   and after["claim_hash"]),
        # Both receipts recorded a showproof_version and they
        # differ: strength scoring may have moved with the
        # tool, so the delta is disclosed as cross-version
        # rather than silently like-for-like (gate unchanged).
        "showproof_version_changed": bool(
            before.get("showproof_version")
            and after.get("showproof_version")
            and before["showproof_version"]
            != after["showproof_version"]),
        "strength_delta": None,
        "strength_dropped": False,
        # Old side recorded a strength, new side records none
        # anywhere (proof_strength and gate both gone): stripping
        # them used to evade both the drop and the gate-lowering
        # checks, which only fire on a known new strength.
        "strength_missing": False,
        "strength_gate_lowered": False,
        "timestamps_out_of_order": False,
        # Either stamp missing/unparseable: order cannot be told,
        # so a swapped pair with one stamp stripped diffed as a
        # fix. And a future-stamped new receipt reads fresh
        # forever (badge/trend already refuse that stamp).
        "timestamps_missing": False,
        "new_in_future": False,
        "regressions": [],
        "fixes": [],
        "added_checks": [],
        "removed_checks": [],
        "still_failing": [],
        "unchanged_passing": 0,
        "regressed": False,
        "weakened": False,
        "inconsistent": before["inconsistent"]
        or after["inconsistent"],
    }
    if before_strength is not None and after_strength is not None:
        report["strength_delta"] = after_strength - before_strength
        report["strength_dropped"] = report["strength_delta"] < 0
    report["strength_missing"] = before_strength is not None \
        and after_strength is None
    old_gate = before.get("strength_gate")
    new_gate = after.get("strength_gate")
    if old_gate is not None and after_strength is not None:
        new_min = new_gate["min_strength"] \
            if new_gate is not None else 0
        report["strength_gate_lowered"] = bool(
            new_min < old_gate["min_strength"]
            and after_strength < old_gate["min_strength"])
    old_stamp = _parse_checked_at(before["checked_at"])
    new_stamp = _parse_checked_at(after["checked_at"])
    report["timestamps_out_of_order"] = bool(
        old_stamp and new_stamp and new_stamp < old_stamp)
    report["timestamps_missing"] = old_stamp is None \
        or new_stamp is None
    if new_stamp is not None:
        from datetime import datetime, timedelta, timezone
        report["new_in_future"] = new_stamp > \
            datetime.now(timezone.utc) + timedelta(hours=48)
    type_cache = {}
    for key in sorted(set(before_map) | set(after_map)):
        if key in before_map and key in after_map \
                and before_map[key] == after_map[key] == "pass":
            # Unchanged passing is a count, not a label: building
            # (and redacting) a label per such check and throwing
            # it away dominated a mostly-unchanged diff.
            report["unchanged_passing"] += 1
            continue
        label = _label(key, type_cache)
        if key not in before_map:
            report["added_checks"].append(
                {**label, "status": after_map[key]})
        elif key not in after_map:
            report["removed_checks"].append(
                {**label, "was": before_map[key]})
        elif before_map[key] == "pass" and after_map[key] != "pass":
            report["regressions"].append(
                {**label, "from": before_map[key],
                 "to": after_map[key]})
        elif before_map[key] != "pass" and after_map[key] == "pass":
            report["fixes"].append(
                {**label, "from": before_map[key],
                 "to": after_map[key]})
        elif after_map[key] != "pass":
            report["still_failing"].append(
                {**label, "status": after_map[key]})
        else:
            report["unchanged_passing"] += 1
    report["regressed"] = bool(report["regressions"])
    report["weakened"] = bool(report["removed_checks"])
    # Forged/old receipts are untrusted: a bare verifier-env
    # secret, or a value labelled in the task and quoted bare in
    # a check name/checked_at/claim_hash, survives per-string
    # redaction. Scrub cross-field at the report choke point.
    return _scrub_untrusted_obj(report)


def compare_gate(report: dict) -> tuple[int, str | None]:
    """--fail-on-regression verdict for a compare report:
    (exit_code, reason). Mirrors `log --fail-on-regression`: 1 on
    a real regression/removal/strength drop/new FAIL, 2 when the
    diff cannot be trusted, never a vacuous 0."""
    if report.get("inconsistent"):
        return 2, ("a receipt contradicts its own check list "
                   "(hand-edited or torn); do not trust this diff")
    if report.get("timestamps_out_of_order"):
        return 2, ("the new receipt predates the old one "
                   "(arguments swapped?); refusing to gate on a "
                   "backwards diff")
    if report.get("new_in_future"):
        return 2, ("the new receipt is stamped in the future "
                   "(clock skew or a forged checked_at); its "
                   "freshness cannot be trusted")
    if report.get("timestamps_missing"):
        return 2, ("a receipt has no parseable checked_at, so "
                   "which receipt is newer cannot be told")
    if report.get("strength_missing"):
        return 2, ("the old receipt recorded proof strength and "
                   "the new one records none, so a strength drop "
                   "or a lowered/removed strength gate -- "
                   "weakening -- cannot be ruled out")
    if report.get("claim_hash_missing"):
        return 2, ("a receipt has no claim hash, so whether the "
                   "claim changed cannot be told")
    if report.get("claim_changed") \
            and report.get("strength_delta") is None:
        return 2, ("the claim changed and proof strength was not "
                   "recorded for both receipts, so weakening "
                   "cannot be ruled out")
    if report.get("regressed") or report.get("weakened") \
            or report.get("strength_dropped") \
            or report.get("strength_gate_lowered"):
        return 1, None
    if (report.get("new") or {}).get("verdict") != "PASS":
        return 1, None
    return 0, None


def _label_text(check: dict) -> str:
    suffix = f" #{check['occurrence']}" \
        if check.get("occurrence") else ""
    return (f"{_display_text(check.get('name'), 'check')} "
            f"({_display_text(check.get('type'), 'check', limit=64)})"
            f"{suffix}")


def _side_line(word: str, side: dict) -> str:
    strength = side.get("proof_strength")
    strength_text = f", strength {strength}" \
        if strength is not None else ""
    gate = side.get("strength_gate")
    gate_text = ""
    if gate is not None:
        gate_text = (f", strength gate "
                     f"{'passed' if gate['passed'] else 'FAILED'} "
                     f"({gate['score']} vs min "
                     f"{gate['min_strength']})")
    light_text = (" [light mode, not full proof]"
                  if side.get("mode") == "light" else "")
    req = side.get("requirements") or {}
    req_text = ""
    if req.get("declared"):
        req_text = (f", requirements {req.get('proven', 0)}/"
                    f"{req.get('total', 0)} proven"
                    + (f", {req['not_proven']} NOT PROVEN"
                       if req.get("not_proven") else "")
                    + (f", {req['undeclared_claims']} claim(s) "
                       f"undeclared"
                       if req.get("undeclared_claims") else ""))
    elif req:
        req_text = ", requirements not declared"
    return (f"  {word}: {side['verdict']}{light_text} "
            f"{side['passed']}/{side['total']} at "
            f"{_display_text(side.get('checked_at'), '?', limit=64)}"
            f"{strength_text}{gate_text}{req_text}"
            + (f"  ({_display_text(side['source'])})"
               if side.get("source") else ""))


def _effective_strength(side: dict):
    """Recorded strength, else the gate's score (see _side)."""
    if side.get("proof_strength") is not None:
        return side["proof_strength"]
    gate = side.get("strength_gate")
    return gate["score"] if gate is not None else None


def format_compare(report: dict) -> str:
    """Human-readable receipt diff for `showproof compare`."""
    old, new = report["old"], report["new"]
    task = _display_text(new.get("task") or old.get("task")) \
        or "(no task stated)"
    lines = [f"Compare: {task}",
             _side_line("old", old),
             _side_line("new", new)]
    if report.get("task_changed"):
        lines.append("  ! task text changed between receipts")
    if report.get("claim_changed"):
        lines.append("  ! claim changed between receipts (claim "
                     "hash differs): the diff below compares two "
                     "different claims")
    elif report.get("claim_hash_missing"):
        lines.append("  ! a receipt has no claim hash: whether "
                     "the claim changed cannot be told")
    if report.get("showproof_version_changed"):
        lines.append(
            "  ! showproof version changed between receipts "
            f"({_display_text(old.get('showproof_version'), '?', limit=64)}"
            " -> "
            f"{_display_text(new.get('showproof_version'), '?', limit=64)}"
            "): proof-strength scoring may have moved with "
            "the tool")
    if report.get("inconsistent"):
        which = " and ".join(
            word for word, side in (("old", old), ("new", new))
            if side.get("inconsistent"))
        lines.append(f"  ! the {which} receipt contradicts its "
                     "own check list (verdict/counts hand-edited "
                     "or torn); verdicts above are recomputed "
                     "from the checks")
    for word, side in (("old", old), ("new", new)):
        version = side.get("receipt_version")
        if version is not None and version != RECEIPT_VERSION:
            lines.append(
                f"  ! the {word} receipt is receipt_version "
                f"{version}, not {RECEIPT_VERSION}: its shape is "
                "not one this build can diff honestly")
        if side.get("chain") == "broken":
            lines.append(f"  ! the {word} receipt carries history "
                         "chain fields that do not verify "
                         "(edited after sealing, forged seal, or "
                         "signed without the key to check it)")
    if report.get("strength_gate_lowered"):
        lines.append("  ! the strength gate was lowered or "
                     "removed since the old receipt and the new "
                     "proof would have failed the old bar")
    if report.get("timestamps_out_of_order"):
        lines.append("  ! the new receipt predates the old one "
                     "(arguments swapped?)")
    if report.get("new_in_future"):
        lines.append("  ! the new receipt is stamped in the "
                     "future (clock skew or a forged checked_at): "
                     "its freshness cannot be trusted")
    if report.get("timestamps_missing"):
        lines.append("  ! a receipt has no parseable checked_at: "
                     "which receipt is newer cannot be told")
    if report.get("strength_missing"):
        lines.append("  ! the old receipt recorded proof strength "
                     "and the new one records none: a strength "
                     "drop or lowered gate cannot be ruled out")
    if report.get("strength_dropped"):
        lines.append(f"  ! proof strength dropped "
                     f"{_effective_strength(old)} -> "
                     f"{_effective_strength(new)}: the claim asserts "
                     "less than it did")
    elif report.get("strength_delta"):
        lines.append(f"  proof strength "
                     f"{_effective_strength(old)} -> "
                     f"{_effective_strength(new)} "
                     f"({report['strength_delta']:+d})")
    for check in report["regressions"]:
        lines.append(f"  REGRESSED: {_label_text(check)} "
                     f"{check['from']} -> {check['to']}")
    for check in report["removed_checks"]:
        lines.append(f"  REMOVED: {_label_text(check)} was "
                     f"{check['was']} -- proof got smaller")
    for check in report["fixes"]:
        lines.append(f"  FIXED: {_label_text(check)} "
                     f"{check['from']} -> {check['to']}")
    for check in report["added_checks"]:
        lines.append(f"  ADDED: {_label_text(check)} "
                     f"now {check['status']}")
    for check in report["still_failing"]:
        lines.append(f"  STILL FAILING: {_label_text(check)} "
                     f"({check['status']})")
    if not any(report[key] for key in (
            "regressions", "removed_checks", "fixes",
            "added_checks", "still_failing")):
        lines.append("  no check changes between receipts")
    elif report.get("unchanged_passing"):
        lines.append(f"  unchanged passing: "
                     f"{report['unchanged_passing']}")
    return "\n".join(lines)
