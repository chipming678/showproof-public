"""Requirements coverage: receipt, not promise.

A claim may declare requirements defined outside the checks --
ideally a manifest file written by a person or a separate process
and pinned by sha256 in the claim, so the agent being judged
cannot quietly delete the hard requirement and then PASS against
what is left. Every declared requirement must be mapped in the
claim's ``requirement_map`` to named check(s), or explicitly
declared ``not_proven`` with a reason. Partial coverage (some
requirement NOT PROVEN) can never read as a plain PASS: the
verdict is PARTIAL, the exit code is non-zero, and proof strength
is capped in proportion to the covered share, always below the
80 final gate.

Claims without requirements behave exactly as before, except the
receipt says so (``requirements.status == "not_declared"``): a
PASS then covers only the checks in the claim, not a requirements
list nobody wrote down.

This module is pure: claim.py resolves and validates the manifest
at load (pin mismatch, duplicate ids, unmapped/duplicate/unknown
mapping entries are claim errors, so lint and check both fail),
strength.py applies the cap, checks.py appends one FAIL result
per NOT PROVEN requirement, and report.py derives the verdict and
the receipt coverage block from here -- one definition, every
surface.
"""
from __future__ import annotations

import hashlib
import json
import re

MAX_REQUIREMENTS = 10000

# verify-dir's merged aggregate block is internal run state, not a
# claim spelling: a claim file (or a hand-built/forged claim dict
# wearing the receipt-shaped aggregate block) must not be able to
# declare itself "complete, pinned" and skip the cap. cli marks
# the aggregate dict it built from per-claim coverage with this
# token (claim_hash excludes "_" keys, a claim file cannot set
# it); an unmarked aggregate block fails closed as invalid.
_AGGREGATE_TOKEN = object()


def mark_aggregate(claim):
    """Mark a verify-dir aggregate claim dict as trusted internal
    state (see _AGGREGATE_TOKEN). Returns the claim."""
    if isinstance(claim, dict):
        claim["_requirements_aggregate"] = _AGGREGATE_TOKEN
    return claim

_MAX_ID_CHARS = 128
_MAX_TEXT_CHARS = 4096

# Same single-line rule as claim metadata: requirement ids/text and
# not_proven reasons are printed in verdicts and must not forge
# verdict lines. Kept in sync with claim._LINE_BREAK_RE.
_LINE_BREAK_RE = re.compile(
    "[\x00-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b\u200e\u200f"
    "\u2028\u2029\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff"
    "\ufff9-\ufffb\U000e0001\U000e0020-\U000e007f]")


class RequirementsError(ValueError):
    """Requirements/mapping shape is invalid (claim.py re-raises
    as ClaimError with the claim file named)."""


def _single_line(value, where, cap):
    if not isinstance(value, str) or not value.strip():
        raise RequirementsError(
            f"{where} must be a non-empty string")
    if _LINE_BREAK_RE.search(value):
        raise RequirementsError(
            f"{where} must be a single line without control "
            f"characters (it is printed in the verdict)")
    if len(value) > cap:
        raise RequirementsError(
            f"{where} is {len(value)} characters, over the "
            f"{cap} cap")
    return value


def normalize_items(data, source="requirements"):
    """Manifest data -> [{id, text}], or RequirementsError.

    Accepted shapes: a bare list, or {"requirements": [...]} (extra
    top-level keys such as a version are the manifest author's
    business and are ignored). Each item is {"id": ..., "text":
    ...} ("description" is accepted as the text spelling); extra
    item keys (priority, owner, ...) are likewise ignored, never
    carried into the receipt."""
    if isinstance(data, dict):
        if "requirements" not in data:
            raise RequirementsError(
                f"{source}: requirements manifest must be a list "
                f"or an object with a 'requirements' list")
        data = data["requirements"]
    if not isinstance(data, list) or not data:
        raise RequirementsError(
            f"{source}: 'requirements' must be a non-empty list; "
            f"an empty requirements list proves nothing -- omit "
            f"requirements entirely instead")
    if len(data) > MAX_REQUIREMENTS:
        raise RequirementsError(
            f"{source}: {len(data)} requirements exceeds the "
            f"{MAX_REQUIREMENTS} cap")
    items = []
    seen = set()
    for i, item in enumerate(data):
        where = f"{source}: requirements[{i}]"
        if not isinstance(item, dict):
            raise RequirementsError(
                f"{where} must be an object like "
                f"{{\"id\": \"REQ-1\", \"text\": \"...\"}}")
        req_id = _single_line(item.get("id"), f"{where}.id",
                              _MAX_ID_CHARS)
        if req_id in seen:
            raise RequirementsError(
                f"{where}.id {req_id!r} is a duplicate "
                f"requirement id; ids must be unique so the "
                f"mapping cannot cover one requirement twice "
                f"and skip another")
        seen.add(req_id)
        text = item.get("text", item.get("description"))
        text = _single_line(text, f"{where}.text", _MAX_TEXT_CHARS)
        items.append({"id": req_id, "text": text})
    return items


def validate_map(items, mapping, check_names=None,
                 source="requirement_map"):
    """Validate requirement_map against items (and, when given,
    the claim's check names). Returns the normalized map list in
    requirements order.

    Every requirement needs exactly one entry: either
    {"id": ..., "checks": [check names]} or {"id": ...,
    "not_proven": "reason"}. Unmapped, duplicate, unknown-id and
    unknown-check entries are errors -- a mapping hole must fail
    loudly, never silently shrink the requirements."""
    if not isinstance(mapping, list) or not mapping:
        raise RequirementsError(
            f"{source}: 'requirement_map' must be a non-empty "
            f"list with one entry per requirement: "
            f"{{\"id\": \"REQ-1\", \"checks\": [\"check name\"]}} "
            f"or {{\"id\": \"REQ-1\", \"not_proven\": \"reason\"}}")
    if len(mapping) > MAX_REQUIREMENTS:
        raise RequirementsError(
            f"{source}: {len(mapping)} mapping entries exceeds "
            f"the {MAX_REQUIREMENTS} cap")
    known_ids = [item["id"] for item in items]
    known = set(known_ids)
    by_id = {}
    for i, entry in enumerate(mapping):
        where = f"{source}: requirement_map[{i}]"
        if not isinstance(entry, dict):
            raise RequirementsError(
                f"{where} must be an object like "
                f"{{\"id\": \"REQ-1\", \"checks\": [\"name\"]}}")
        unknown_keys = set(entry) - {"id", "checks", "not_proven"}
        if unknown_keys:
            raise RequirementsError(
                f"{where} has unknown field(s): "
                f"{', '.join(sorted(map(str, unknown_keys)))}; "
                f"valid: id, checks, not_proven")
        req_id = _single_line(entry.get("id"), f"{where}.id",
                              _MAX_ID_CHARS)
        if req_id not in known:
            raise RequirementsError(
                f"{where}.id {req_id!r} is not a declared "
                f"requirement id (declared: "
                f"{', '.join(known_ids[:8])}"
                f"{', ...' if len(known_ids) > 8 else ''}); a "
                f"mapping for an undeclared requirement covers "
                f"nothing")
        if req_id in by_id:
            raise RequirementsError(
                f"{where}.id {req_id!r} is mapped more than "
                f"once; exactly one entry per requirement")
        has_checks = "checks" in entry
        has_not_proven = "not_proven" in entry
        if has_checks == has_not_proven:
            raise RequirementsError(
                f"{where} ({req_id}) must carry exactly one of "
                f"'checks' (the check names proving it) or "
                f"'not_proven' (the reason it is not proved)")
        if has_not_proven:
            reason = _single_line(entry.get("not_proven"),
                                  f"{where}.not_proven",
                                  _MAX_TEXT_CHARS)
            by_id[req_id] = {"id": req_id, "not_proven": reason}
            continue
        names = entry.get("checks")
        if not isinstance(names, list) or not names:
            raise RequirementsError(
                f"{where}.checks ({req_id}) must be a non-empty "
                f"list of check names, or use 'not_proven' with "
                f"a reason")
        clean = []
        for name in names:
            name = _single_line(name, f"{where}.checks entry",
                                _MAX_TEXT_CHARS)
            if name in clean:
                raise RequirementsError(
                    f"{where}.checks ({req_id}) names check "
                    f"{name!r} twice")
            clean.append(name)
        by_id[req_id] = {"id": req_id, "checks": clean}
    unmapped = [req_id for req_id in known_ids
                if req_id not in by_id]
    if unmapped:
        raise RequirementsError(
            f"{source}: requirement(s) with no mapping: "
            f"{', '.join(unmapped[:8])}"
            f"{', ...' if len(unmapped) > 8 else ''}; map each "
            f"to check name(s) or declare it not_proven with a "
            f"reason -- an unmapped requirement is not covered "
            f"by a PASS")
    if check_names is not None:
        validate_check_names(items, by_id, check_names, source)
    return [by_id[req_id] for req_id in known_ids]


def validate_check_names(items, by_id_or_map, check_names,
                         source="requirement_map"):
    """Mapped check names must exist exactly once in the claim:
    a name matching no check proves nothing, and a duplicated
    check name makes the mapping ambiguous."""
    mapping = by_id_or_map.values() \
        if isinstance(by_id_or_map, dict) else by_id_or_map
    counts = {}
    for name in check_names:
        if isinstance(name, str) and name:
            counts[name] = counts.get(name, 0) + 1
    for entry in mapping:
        for name in entry.get("checks") or []:
            if counts.get(name, 0) == 0:
                raise RequirementsError(
                    f"{source}: requirement {entry['id']} maps "
                    f"to check {name!r}, but no check carries "
                    f"that name; name the check exactly (mapped "
                    f"checks need an explicit 'name') or declare "
                    f"the requirement not_proven")
            if counts[name] > 1:
                raise RequirementsError(
                    f"{source}: check name {name!r} is used by "
                    f"{counts[name]} checks, so requirement "
                    f"{entry['id']}'s mapping is ambiguous; "
                    f"rename checks uniquely when requirements "
                    f"are declared")


def inline_digest(items):
    """sha256 of the canonical inline requirements, so the
    receipt pins exactly what was declared even without a file."""
    canonical = json.dumps(items, sort_keys=True,
                           separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _declared_block(claim):
    """The normalized requirements block from a Claim object or a
    claim dict, or None when not declared. A raw (unresolved)
    claim dict carrying the file form, or a malformed block,
    returns {"invalid": reason} so every surface fails closed
    instead of reading it as no requirements."""
    block = getattr(claim, "requirements", None)
    if block is None and isinstance(claim, dict):
        block = claim.get("requirements")
        if block is None and "requirement_map" in claim:
            return {"invalid": "requirement_map without "
                               "requirements"}
        if isinstance(block, list):
            # Raw inline form that never went through parse_claim:
            # normalize here so strength/report still judge it.
            try:
                items = normalize_items(block, "requirements")
                mapping = validate_map(
                    items, claim.get("requirement_map"),
                    check_names=[c.get("name") for c in
                                 claim.get("checks") or []
                                 if isinstance(c, dict)])
            except RequirementsError as exc:
                return {"invalid": str(exc)}
            return {"declared": True, "source": "inline",
                    "pinned": False, "file": None,
                    "sha256": inline_digest(items),
                    "items": items, "map": mapping}
        if isinstance(block, dict) \
                and block.get("status") in (
                    "complete", "partial", "failed",
                    "incomplete") \
                and isinstance(block.get("items"), list):
            # Precomputed aggregate (verify-dir merges per-claim
            # coverage). A claim file cannot spell this shape --
            # load validation only accepts a list or {file,
            # sha256} -- but a hand-built claim dict can, so only
            # the aggregate cli itself marked (mark_aggregate)
            # is trusted; a forged aggregate block claiming
            # complete/pinned coverage fails closed. coverage()
            # still re-checks counts/items/results before
            # trusting even the marked block.
            if claim.get("_requirements_aggregate") \
                    is not _AGGREGATE_TOKEN:
                return {"invalid": "aggregate requirements "
                                   "block is internal "
                                   "verify-dir state, not a "
                                   "claim declaration"}
            return {"precomputed": block}
        if isinstance(block, dict) and "items" not in block:
            return {"invalid": "requirements file reference was "
                               "not resolved (load the claim "
                               "from its file so the manifest "
                               "and its sha256 pin are verified)"}
    if block is None:
        return None
    if not isinstance(block, dict) \
            or not isinstance(block.get("items"), list) \
            or not isinstance(block.get("map"), list):
        return {"invalid": "malformed requirements block"}
    # Re-validate the normalized block: a hand-built/forged claim
    # dict must not fake complete coverage with a map that skips
    # requirements or names checks that do not exist.
    try:
        items = normalize_items(block["items"], "requirements")
        checks = claim.get("checks") if isinstance(claim, dict) \
            else getattr(claim, "checks", None)
        names = [c.get("name") for c in checks or []
                 if isinstance(c, dict)] \
            if isinstance(checks, list) else None
        mapping = validate_map(items, block["map"],
                               check_names=names)
    except RequirementsError as exc:
        return {"invalid": str(exc)}
    return {"declared": True,
            "source": block.get("source") or "inline",
            "pinned": block.get("pinned") is True,
            "file": block.get("file"),
            "sha256": block.get("sha256"),
            "items": items, "map": mapping}


def _worst_status_by_name(results):
    """name -> worst status seen. A duplicated result name cannot
    prove: one pass beside one fail/error (either order) is a
    failure for that name, never whichever row came last/first."""
    by_name = {}
    for result in results or []:
        if not isinstance(result, dict) \
                or not isinstance(result.get("name"), str):
            continue
        status = result.get("status")
        prior = by_name.get(result["name"])
        if prior is None or prior == "pass":
            # First sighting, or a pass downgraded by whatever
            # follows; a non-pass is never upgraded by a later
            # pass wearing the same name.
            if prior is None or status != "pass":
                by_name[result["name"]] = status
    return by_name


def _invalid_coverage(error):
    return {"declared": True, "status": "invalid",
            "error": error, "total": 0, "proven": 0,
            "failed": 0, "not_proven": 0, "complete": False,
            "items": []}


def coverage(claim, results=None):
    """Receipt-ready requirements coverage for a claim.

    With results (list of result dicts), each mapped requirement
    is proven only when every named check is present and passed;
    a missing mapped check is failed, never assumed. Without
    results (lint/strength, nothing ran) mapped requirements are
    "mapped" -- coverage of the mapping, not yet of reality."""
    block = _declared_block(claim)
    if block is None:
        return {"declared": False, "status": "not_declared",
                "total": 0, "proven": 0, "failed": 0,
                "not_proven": 0, "complete": False, "items": []}
    if "precomputed" in block:
        raw = block["precomputed"]
        undeclared = raw.get("undeclared_claims", 0)
        errored = raw.get("errored_claims", 0)
        if any(isinstance(v, bool) or not isinstance(v, int)
               or v < 0 for v in (undeclared, errored)):
            return _invalid_coverage(
                "aggregate requirements undeclared/errored "
                "claim counts are malformed")
        if not raw["items"]:
            return _invalid_coverage(
                "aggregate requirements block declares no "
                "requirements; empty coverage proves nothing")
        items = []
        counts = {"proven": 0, "failed": 0, "not_proven": 0}
        seen_ids = set()
        by_name = _worst_status_by_name(results) \
            if results is not None else None
        for row in raw["items"]:
            if not isinstance(row, dict) \
                    or row.get("status") not in counts:
                return _invalid_coverage(
                    "malformed aggregate requirements item")
            try:
                req_id = _single_line(row.get("id"),
                                      "aggregate requirement id",
                                      _MAX_ID_CHARS + 512)
                text = _single_line(row.get("text"),
                                    "aggregate requirement text",
                                    _MAX_TEXT_CHARS)
            except RequirementsError as exc:
                return _invalid_coverage(str(exc))
            if req_id in seen_ids:
                return _invalid_coverage(
                    "aggregate requirements item id "
                    f"{req_id!r} is duplicated")
            seen_ids.add(req_id)
            checks = row.get("checks")
            reason = row.get("not_proven_reason")
            if row["status"] == "not_proven":
                if checks:
                    return _invalid_coverage(
                        "aggregate NOT PROVEN requirement "
                        f"{req_id!r} also names proving checks")
                try:
                    reason = _single_line(
                        reason, "aggregate not_proven reason",
                        _MAX_TEXT_CHARS)
                except RequirementsError as exc:
                    return _invalid_coverage(str(exc))
            else:
                if not isinstance(checks, list) or not checks \
                        or any(not isinstance(c, str) or not c
                               or _LINE_BREAK_RE.search(c)
                               for c in checks) \
                        or len(set(checks)) != len(checks):
                    return _invalid_coverage(
                        "aggregate requirement "
                        f"{req_id!r} names no proving checks")
                if by_name is not None:
                    statuses = [by_name.get(c) for c in checks]
                    if row["status"] == "proven" and not all(
                            st == "pass" for st in statuses):
                        return _invalid_coverage(
                            "aggregate requirement "
                            f"{req_id!r} claims proven but its "
                            "named check(s) did not all pass "
                            "in the results")
                    if row["status"] == "failed" and all(
                            st == "pass" for st in statuses):
                        return _invalid_coverage(
                            "aggregate requirement "
                            f"{req_id!r} claims failed but its "
                            "named check(s) all passed")
            counts[row["status"]] += 1
            items.append({"id": req_id, "text": text,
                          "status": row["status"],
                          **({"checks": list(checks)}
                             if row["status"] != "not_proven"
                             else {}),
                          **({"not_proven_reason": reason}
                             if row["status"] == "not_proven"
                             else {})})
        status = ("failed" if counts["failed"] else
                  "partial" if counts["not_proven"] else
                  "incomplete" if undeclared or errored else
                  "complete")
        if raw.get("status") != status or any(
                raw.get(key) != counts[key] for key in counts) \
                or raw.get("total") != len(items) \
                or ("complete" in raw and raw.get("complete")
                    is not (status == "complete")):
            return _invalid_coverage(
                "aggregate requirements counts do not match "
                "their items")
        return {"declared": True, "status": status,
                "source": "aggregate",
                "pinned": raw.get("pinned") is True
                and not undeclared and not errored,
                "file": None, "sha256": None,
                "total": len(items), **counts,
                "complete": status == "complete",
                "undeclared_claims": undeclared,
                "errored_claims": errored,
                "items": items}
    if "invalid" in block:
        return _invalid_coverage(block["invalid"])
    by_name = _worst_status_by_name(results) \
        if results is not None else {}
    items = []
    proven = failed = not_proven = 0
    for item, entry in zip(block["items"], block["map"]):
        row = {"id": item["id"], "text": item["text"]}
        if "not_proven" in entry:
            row["status"] = "not_proven"
            row["not_proven_reason"] = entry["not_proven"]
            not_proven += 1
        elif results is None:
            row["status"] = "mapped"
            row["checks"] = list(entry["checks"])
            proven += 1  # mapped share, for the strength cap
        else:
            row["checks"] = list(entry["checks"])
            statuses = [by_name.get(name)
                        for name in entry["checks"]]
            if all(status == "pass" for status in statuses):
                row["status"] = "proven"
                proven += 1
            else:
                row["status"] = "failed"
                failed += 1
        items.append(row)
    total = len(items)
    if results is None:
        status = "partial" if not_proven else "mapped"
    elif failed:
        status = "failed"
    elif not_proven:
        status = "partial"
    else:
        status = "complete"
    return {"declared": True, "status": status,
            "source": block["source"], "pinned": block["pinned"],
            "file": block["file"], "sha256": block["sha256"],
            "total": total, "proven": proven, "failed": failed,
            "not_proven": not_proven,
            "complete": status == "complete",
            "items": items}


def strength_cap(claim):
    """(points, reason) ceiling from requirements coverage, or
    None. Partial coverage caps in proportion to the mapped
    share of 79 -- always below the 80 final gate, however strong
    the mapped checks are (a strength-93 claim that never proved
    the payment requirement is not 93 proof of the work).
    Complete but self-declared (inline, unpinned) requirements
    cap at 89: the claimant wrote the bar it cleared. A pinned
    manifest with complete mapping caps nothing. An invalid/
    unresolved block caps weak: it must not read as strength."""
    cov = coverage(claim)
    if not cov["declared"]:
        return None
    if cov["status"] == "invalid":
        return (49, "requirements declared but invalid/"
                    "unresolved")
    if cov["not_proven"]:
        mapped = cov["proven"] + cov["failed"]
        points = int(79 * mapped / cov["total"]) \
            if cov["total"] else 49
        return (points,
                f"requirements coverage partial "
                f"({mapped}/{cov['total']} mapped, "
                f"{cov['not_proven']} NOT PROVEN)")
    if cov.get("undeclared_claims") \
            or cov.get("errored_claims"):
        return (89, "aggregate requirements coverage is "
                    "incomplete (some claims declared no "
                    "requirements or were not verified)")
    if not cov["pinned"]:
        if cov.get("source") == "aggregate":
            return (89, "aggregate requirements are not all "
                        "pinned manifests (some claim "
                        "self-declared its requirements)")
        return (89, "requirements self-declared in the claim "
                    "(not a pinned manifest)")
    return None


_RECEIPT_STATUSES = ("not_declared", "complete", "partial",
                     "failed", "incomplete", "invalid")


def _count(value):
    return value if isinstance(value, int) \
        and not isinstance(value, bool) and value >= 0 else None


def receipt_strength_cap(block):
    """Strength ceiling a receipt requirements block implies, or
    None. Mirrors strength_cap for the recorded shape: partial
    caps at the proven share of 79 (only judged when nothing
    failed -- a failed requirement was still mapped, so the
    recorded proven count understates the mapped share the
    scorer capped by), incomplete/unpinned caps at 89, invalid
    at 49. A receipt scoring above its own block's cap was
    hand-edited."""
    if not isinstance(block, dict) \
            or block.get("declared") is not True:
        return None
    status = block.get("status")
    if status == "invalid":
        return 49
    proven = _count(block.get("proven"))
    total = _count(block.get("total"))
    not_proven = _count(block.get("not_proven"))
    failed = _count(block.get("failed"))
    if None in (proven, total, not_proven, failed) or not total:
        return None
    if not_proven and not failed:
        return int(79 * proven / total)
    if status == "incomplete" or _count(
            block.get("undeclared_claims")) \
            or _count(block.get("errored_claims")):
        return 89
    if status in ("complete", "partial") \
            and block.get("pinned") is not True \
            and "pinned" in block:
        return 89
    return None


def validate_receipt_block(block, checks=None,
                           strength_score=None):
    """Error string when a receipt/history requirements block
    contradicts itself, its check list, or its strength; else
    None. Absent block is legacy (pre-requirements receipts) and
    passes -- surfaces that know the claim declared requirements
    (interrogate) compare against the claim separately.

    This is the shared choke point for compare/history/
    prcomment/interrogate: a hand-edited receipt flipping the
    verdict to PASS while its own block still says
    not_proven > 0 (or status complete beside not_proven > 0,
    counts that do not sum, items that do not match the counts,
    proven items whose named checks failed/vanished, strength
    above the partial cap) is inconsistent on every surface,
    never a clean PASS on any of them."""
    if block is None:
        # A requirement FAIL row with no block at all: the block
        # was stripped to hide partial coverage.
        if isinstance(checks, list) and any(
                isinstance(c, dict)
                and c.get("type") == "requirement"
                for c in checks):
            return ("receipt lists requirement results but "
                    "carries no requirements block")
        return None
    if not isinstance(block, dict):
        return "requirements block is not an object"
    declared = block.get("declared")
    status = block.get("status")
    if not isinstance(declared, bool) \
            or status not in _RECEIPT_STATUSES:
        return "requirements block declared/status is malformed"
    counts = {key: _count(block.get(key)) for key in
              ("total", "proven", "failed", "not_proven")}
    if any(value is None for value in counts.values()):
        return "requirements block counts are malformed"
    undeclared = _count(block.get("undeclared_claims", 0))
    errored = _count(block.get("errored_claims", 0))
    if undeclared is None or errored is None:
        return "requirements block claim counts are malformed"
    if not declared:
        if status != "not_declared" or any(counts.values()) \
                or undeclared or errored:
            return ("requirements block says not declared but "
                    "carries coverage counts")
        if block.get("items"):
            return ("requirements block says not declared but "
                    "lists requirement items")
    else:
        if status == "not_declared":
            return ("requirements block is declared but its "
                    "status says not_declared")
        if status != "invalid":
            if not counts["total"]:
                return ("declared requirements block covers "
                        "zero requirements")
            if counts["total"] != (counts["proven"]
                                   + counts["failed"]
                                   + counts["not_proven"]):
                return ("requirements block total does not "
                        "equal proven+failed+not_proven")
            expected = (
                "failed" if counts["failed"] else
                "partial" if counts["not_proven"] else
                "incomplete" if undeclared or errored else
                "complete")
            if status != expected:
                return (f"requirements block status {status!r} "
                        f"contradicts its counts (expected "
                        f"{expected!r}; not_proven="
                        f"{counts['not_proven']}, failed="
                        f"{counts['failed']}, undeclared_claims="
                        f"{undeclared})")
    if "complete" in block and block.get("complete") is not (
            status == "complete"):
        return ("requirements block complete flag contradicts "
                "its status")
    # Provenance consistency, when recorded (history entries
    # record counts only and skip this).
    source = block.get("source")
    if source is not None and source not in (
            "inline", "file", "aggregate"):
        return "requirements block source is malformed"
    if "pinned" in block:
        if not isinstance(block.get("pinned"), bool):
            return "requirements block pinned flag is malformed"
        if block["pinned"] and source == "inline":
            return ("requirements block claims pinned but "
                    "self-declared inline")
        if block["pinned"] and (undeclared or errored):
            return ("aggregate requirements block claims "
                    "pinned while some claims declared no "
                    "requirements or were not verified")
        if source == "file" and declared \
                and status != "invalid" \
                and isinstance(block.get("items"), list):
            sha = block.get("sha256")
            if block.get("pinned") is not True \
                    or not isinstance(block.get("file"), str) \
                    or not block["file"] \
                    or not isinstance(sha, str) \
                    or re.fullmatch(r"[0-9a-f]{64}", sha) is None:
                return ("pinned-manifest requirements block "
                        "lacks its file/sha256 pin")
    items = block.get("items")
    if items is not None:
        if not isinstance(items, list):
            return "requirements block items are malformed"
        if declared and status != "invalid" \
                and len(items) != counts["total"]:
            return ("requirements block items do not match "
                    "its total")
        item_counts = {"proven": 0, "failed": 0,
                       "not_proven": 0}
        seen_ids = set()
        by_name = _worst_status_by_name(checks) \
            if isinstance(checks, list) else None
        for row in items:
            if not isinstance(row, dict) \
                    or row.get("status") not in item_counts \
                    or not isinstance(row.get("id"), str) \
                    or not row["id"] \
                    or _LINE_BREAK_RE.search(row["id"]):
                return "requirements block item is malformed"
            if row["id"] in seen_ids:
                return ("requirements block item id "
                        f"{row['id']!r} is duplicated")
            seen_ids.add(row["id"])
            item_counts[row["status"]] += 1
            row_checks = row.get("checks")
            if row["status"] == "not_proven":
                if row_checks:
                    return ("NOT PROVEN requirement "
                            f"{row['id']!r} also names proving "
                            "checks")
                continue
            if not isinstance(row_checks, list) \
                    or not row_checks or any(
                        not isinstance(c, str) or not c
                        for c in row_checks) \
                    or len(set(row_checks)) != len(row_checks):
                return ("requirement "
                        f"{row['id']!r} names no proving checks")
            if by_name is not None and checks:
                statuses = [by_name.get(c) for c in row_checks]
                if row["status"] == "proven" and not all(
                        st == "pass" for st in statuses):
                    return ("requirement "
                            f"{row['id']!r} claims proven but "
                            "its named check(s) did not all "
                            "pass in the receipt")
                if row["status"] == "failed" and all(
                        st == "pass" for st in statuses):
                    return ("requirement "
                            f"{row['id']!r} claims failed but "
                            "its named check(s) all passed")
        if declared and status != "invalid" and any(
                item_counts[key] != counts[key]
                for key in item_counts):
            return ("requirements block item statuses do not "
                    "match its counts")
    if isinstance(checks, list):
        req_rows = [c for c in checks if isinstance(c, dict)
                    and c.get("type") == "requirement"]
        if any(c.get("status") == "pass" for c in req_rows):
            return ("receipt lists a passing requirement "
                    "result; requirement results only fail")
        allowed = counts["not_proven"] + (
            1 if status == "invalid" else 0)
        if len(req_rows) > allowed:
            return ("receipt lists more requirement results "
                    "than its requirements block declares "
                    "NOT PROVEN")
    cap = receipt_strength_cap(block)
    if cap is not None and isinstance(
            strength_score, (int, float)) \
            and not isinstance(strength_score, bool) \
            and strength_score == strength_score \
            and strength_score > cap:
        return (f"proof strength {strength_score} exceeds "
                f"the {cap} cap its requirements block "
                f"implies")
    return None


def receipt_block_verdict(block, real_checks_pass,
                          gate_passed=True):
    """Verdict a requirements block forces, or None to derive
    from the checks as usual. not_proven > 0 with every real
    check passing is PARTIAL (never PASS, gate or no gate --
    summarize verdicts PARTIAL and records the gate beside it);
    a failed/invalid block is FAIL even when the surviving
    check list passes (the mapped check that failed may have
    been stripped from the list)."""
    if not isinstance(block, dict) \
            or block.get("declared") is not True:
        return None
    if block.get("status") in ("failed", "invalid") \
            or _count(block.get("failed")):
        return "FAIL"
    if _count(block.get("not_proven")):
        return "PARTIAL" if real_checks_pass else "FAIL"
    return None


def not_proven_entries(claim):
    """[(item, reason)] for explicit NOT PROVEN requirements."""
    cov = coverage(claim)
    return [(row, row.get("not_proven_reason", ""))
            for row in cov["items"]
            if row["status"] == "not_proven"]


def unmapped_check_names(claim):
    """Named checks no requirement maps to (lint advisory)."""
    block = _declared_block(claim)
    if not block or "invalid" in block \
            or "precomputed" in block:
        return []
    mapped = {name for entry in block["map"]
              for name in entry.get("checks") or []}
    checks = claim.get("checks") if isinstance(claim, dict) \
        else getattr(claim, "checks", None)
    return [c["name"] for c in checks or []
            if isinstance(c, dict)
            and isinstance(c.get("name"), str) and c["name"]
            and c["name"] not in mapped]


# Public alias (showproof.requirements_coverage).
requirements_coverage = coverage
