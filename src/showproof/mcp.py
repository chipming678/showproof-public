"""Minimal MCP stdio server: showproof_check/prove/fix/lint/explain/compare tools.

Implements the JSON-RPC subset MCP clients need (initialize, tools/list,
tools/call) with no dependencies, so Claude Code / Codex / Cursor can gate
a "done" claim on real evidence instead of shelling out.

Verification delegates to the showproof engine when it is importable
(showproof.check / showproof.cli), then to the `showproof` CLI on PATH, then
to a small builtin verifier covering the v1 check types, so the tool
never silently passes because a piece is missing.

Run with no arguments to serve on stdio. `--help` / `--version`
print and exit 0 without serving (argparse abbreviations included,
like the `showproof` CLI and the pre-commit entry points); any
other argument is a usage error (exit 2), never a silently
started server waiting on stdin.
"""
from __future__ import annotations

import codecs
import hashlib
import inspect
import json
import math
import os
import re
import subprocess
import sys
import threading
import unicodedata

try:
    from . import __version__
    from .toolpath import safe_env, safe_which
except Exception:  # standalone file load, no package context
    # `from toolpath import ...` only worked when this file's
    # directory happened to be on sys.path (run-as-script); loaded
    # by file path it died with ModuleNotFoundError. Load the
    # sibling module by path, like visual.py/document.py.
    __version__ = "0.3.0"
    import importlib.util as _ilu
    _spec = _ilu.spec_from_file_location(
        "showproof_toolpath",
        os.path.join(os.path.dirname(os.path.abspath(__file__)),
                     "toolpath.py"))
    _toolpath = _ilu.module_from_spec(_spec)
    _spec.loader.exec_module(_toolpath)
    safe_env, safe_which = _toolpath.safe_env, _toolpath.safe_which
    del _ilu, _spec, _toolpath

# Inline claim object as the engine validates it (claim.py
# _parse_claim_data): advertising only {claim, checks} hid the
# task/id/agent/$schema/fixed_from/input_lock/max_age_seconds fields the
# server accepts, and no additionalProperties anywhere meant a
# client could send typo'd arguments the schema called valid
# and the server then rejected (schema drift = agent-facing lie).
_INLINE_CLAIM_SCHEMA = {
    "type": "object",
    "description": "Inline claim object with 'task' (or 'claim') "
                   "text and a non-empty 'checks' list",
    "properties": {
        "task": {"type": "string"},
        "claim": {"type": "string"},
        "id": {"type": "string"},
        "agent": {"type": "string"},
        "$schema": {"type": "string"},
        "fixed_from": {"type": "string"},
        "input_lock": {"type": "object",
                       "description": "Pre-work provided-input "
                                      "lock (lock-inputs); "
                                      "enforced by the engine, "
                                      "refused by the builtin "
                                      "fallback"},
        "include": {"type": ["string", "array"],
                    "description": "Only in claim files; inline "
                                   "claims cannot include"},
        "max_age_seconds": {"type": "number", "minimum": 0},
        "requirements": {
            "type": ["array", "object"],
            "description": "Inline [{id, text}] list, or "
                           "{file, sha256} pinned manifest "
                           "(claim files only); every "
                           "requirement must be mapped in "
                           "requirement_map or declared "
                           "not_proven -- partial coverage "
                           "verdicts PARTIAL, never PASS"},
        "requirement_map": {"type": "array",
                            "items": {"type": "object"}},
        "checks": {"type": "array", "minItems": 1,
                   "items": {"type": "object"}},
    },
    "required": ["checks"],
    "additionalProperties": False,
}

# Light mode gate, mirroring cli.LIGHT_MIN_STRENGTH (pinned equal
# by tests): mode="light" is the explicit tiny low-risk path
# (CLI check --light) -- exactly 2 checks (file + command,
# refused pre-run otherwise; command declares >=3 test cases,
# max_tests_skipped 0), compact payload, gate exactly 50, and
# a would-be PASS verifies red/green against the changed
# file's pre-fix git version (light.py)
# (any min_strength combination is an error), and the receipt
# is labelled mode="light" / not full proof. Omitted mode is a
# full check, unchanged.
_LIGHT_MIN_STRENGTH = 50

TOOLS = [
    {
        "name": "showproof_check",
        "description": "Verify an agent's done-claim against real evidence. "
                       "Pass claim_path (a claim file path, JSON/YAML) or "
                       "claim (an inline claim object {claim, checks:[...]}); "
                       "jobs runs independent checks in parallel. Check types: file, "
                       "command, git, image, screenshot, video, video-score, "
                       "diff, audio, url, json, text, document, data, archive. "
                       "Returns a "
                       "PASS/FAIL/PARTIAL verdict with per-check evidence "+
                       "(PARTIAL = requirements coverage incomplete, "+
                       "not done). Only "
                       "claim done when the verdict is PASS. For an "
                       "untrusted claim pass no_commands=true (safe "
                       "mode, like CLI --no-commands): command checks "
                       "and screenshot url capture FAIL as blocked "
                       "without executing, and url checks may fetch "
                       "only public addresses (loopback/private/"
                       "link-local/cloud-metadata targets, including "
                       "via redirects or DNS, FAIL blocked); other "
                       "checks still run. Optional sarif/junit "
                       "paths write the same CI reports as CLI "
                       "--sarif/--junit (outputs that would "
                       "overwrite the claim, its evidence, or each "
                       "other are refused before any check runs, "
                       "as are unwritable report/bundle outputs "
                       "and an outdir bundle over evidence, and "
                       "sarif/junit must not be the outdir or "
                       "inside it -- the bundle writer owns that "
                       "directory, so put reports beside it); "
                       "max_age_seconds is a "
                       "freshness ceiling tightening every "
                       "file-backed check strictest-wins (CLI "
                       "--max-age-seconds); min_strength is a "
                       "proof-strength gate (0-100, CLI "
                       "--min-strength): the verdict FAILs if "
                       "the claim scores below it even when "
                       "every check passes, so a weak PASS "
                       "cannot read as done. mode=\"light\" is the "
                       "explicit tiny low-risk path (CLI check "
                       "--light): exactly 2 checks (one file "
                       "check on the changed file, one command "
                       "check running its test, "
                       "min_tests_passed >= 3, "
                       "max_tests_skipped 0; any other shape "
                       "is refused before running; a PASS "
                       "requires verified red/green: the test "
                       "fails on the changed file's pre-fix "
                       "git version), the payload "
                       "is compact, the proof-strength gate is "
                       "exactly 50 (combining with min_strength "
                       "is an error before anything runs), and "
                       "the receipt is labelled mode=\"light\" / "
                       "not full proof, so a light PASS never "
                       "reads as done; visual, release, "
                       "security, multi-file or uncertain work "
                       "escalates to the full route "
                       "(min_strength 80); omitted mode is a "
                       "full check. "
                       "compact=true returns "
                       "a one-line verdict listing only failed "
                       "checks; since_receipt=<path> returns a "
                       "delta receipt against that prior receipt "
                       "(implies compact). MCP verdicts do not "
                       "append to .showproof/history.jsonl (CLI "
                       "check does).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "claim_path": {"type": "string",
                               "description": "Path to claim.json/claim.yaml"},
                "claim": _INLINE_CLAIM_SCHEMA,
                "outdir": {"type": "string",
                           "description": "Evidence bundle directory"},
                "jobs": {"type": "integer", "minimum": 1, "maximum": 64,
                         "default": 1,
                         "description": "Run up to N independent checks "
                                        "in parallel, 1-64 (default 1)"},
                "sarif": {"type": "string",
                          "description": "Write a SARIF 2.1.0 report "
                                         "to this path (CLI --sarif; "
                                         "empty results on PASS)"},
                "junit": {"type": "string",
                          "description": "Write a JUnit XML report "
                                         "to this path (CLI --junit)"},
                "max_age_seconds": {"type": "number", "minimum": 0,
                                    "description": "Freshness ceiling: "
                                                   "file-backed "
                                                   "evidence older "
                                                   "than this FAILs "
                                                   "as stale (CLI "
                                                   "--max-age-seconds; "
                                                   "tightens claim/"
                                                   "per-check limits, "
                                                   "strictest wins)"},
                "min_strength": {"type": "integer", "minimum": 0,
                                 "maximum": 100,
                                 "description": "Proof-strength "
                                                "gate 0-100 (CLI "
                                                "--min-strength): "
                                                "verdict FAILs if "
                                                "proof strength "
                                                "scores below it, "
                                                "even when every "
                                                "check passes"},
                "no_commands": {"type": "boolean", "default": False,
                                "description": "Safe mode for untrusted "
                                               "claims (CLI "
                                               "--no-commands): command "
                                               "checks and screenshot "
                                               "url capture FAIL as "
                                               "blocked by --no-commands "
                                               "without executing (not "
                                               "skipped, so the claim "
                                               "cannot PASS), and url "
                                               "checks may fetch only "
                                               "public addresses "
                                               "(non-public targets "
                                               "FAIL blocked); other "
                                               "checks still run"},
                "compact": {"type": "boolean", "default": False,
                            "description": "Token-cheap receipt "
                                           "(CLI --compact): verdict, "
                                           "counts, strength, failed "
                                           "checks only; passing "
                                           "checks stay silent"},
                "mode": {"type": "string",
                         "enum": ["full", "light"],
                         "default": "full",
                         "description": "Explicit tiny "
                                        "low-risk mode (CLI "
                                        "check --light): "
                                        "\"light\" requires "
                                        "exactly 2 checks "
                                        "(file on the changed "
                                        "file + command "
                                        "running its test, "
                                        ">=3 declared cases), "
                                        "requires verified "
                                        "red/green vs the "
                                        "pre-fix git version, "
                                        "returns the compact "
                                        "receipt, gates proof "
                                        "strength at exactly "
                                        "50 (no min_strength "
                                        "combination), and "
                                        "labels the receipt "
                                        "mode=\"light\" / not "
                                        "full proof; visual, "
                                        "release, security, "
                                        "multi-file or "
                                        "uncertain work uses "
                                        "\"full\" (default, "
                                        "min_strength 80)"},
                "since_receipt": {"type": "string",
                                  "description": "Prior receipt.json "
                                                 "path for a delta "
                                                 "receipt (CLI "
                                                 "--since): compact "
                                                 "verdict plus only "
                                                 "changed checks; "
                                                 "implies compact"},
            },
            "anyOf": [{"required": ["claim_path"]},
                      {"required": ["claim"]}],
            "additionalProperties": False,
        },
    },
    {
        "name": "showproof_prove",
        "description": "One command, full route: lint, then "
                       "interrogate, then check, and the tool "
                       "writes the receipt itself (default "
                       ".showproof/receipt.json beside the "
                       "claim; a FAIL receipt replaces any "
                       "stale PASS at every hook candidate "
                       "path). This is the verdict to quote: "
                       "never type a PASS the tool did not "
                       "write. min_strength defaults to 80 "
                       "(the full-route bar); a lower gate is "
                       "the operator's explicit choice and is "
                       "recorded in the receipt route. "
                       "claim_path only (prove invalidates and "
                       "writes receipts beside the claim file, "
                       "so inline claims cannot prove); "
                       "receipt_out overrides the receipt path, "
                       "max_age_seconds tightens freshness, "
                       "max_attacks caps interrogate, jobs "
                       "parallelises checks. "
                       "no_commands=true is safe mode for "
                       "untrusted claims (command checks FAIL "
                       "blocked, so such a claim cannot PASS). "
                       "Returns the tool-written receipt plus "
                       "exit_code (0 PASS, 1 stage FAIL).",
        "inputSchema": {
            "type": "object",
            "properties": {
                "claim_path": {"type": "string",
                               "description": "Path to claim.json/claim.yaml"},
                "receipt_out": {"type": "string",
                                "description": "Receipt file to "
                                               "write (default "
                                               ".showproof/receipt.json "
                                               "beside the claim; "
                                               "prove owns and "
                                               "invalidates it)"},
                "min_strength": {"type": "integer", "minimum": 0,
                                 "maximum": 100, "default": 80,
                                 "description": "Proof-strength "
                                                "gate 0-100 "
                                                "(default 80, "
                                                "the full-route "
                                                "bar)"},
                "max_age_seconds": {"type": "number", "minimum": 0,
                                    "description": "Freshness "
                                                   "ceiling for "
                                                   "the check "
                                                   "stage"},
                "max_attacks": {"type": "integer", "minimum": 1,
                                "default": 200,
                                "description": "Cap interrogate "
                                               "mutated "
                                               "check-runs"},
                "jobs": {"type": "integer", "minimum": 1,
                         "maximum": 64, "default": 1,
                         "description": "Run up to N "
                                        "independent checks "
                                        "in parallel"},
                "no_commands": {"type": "boolean", "default": False,
                                "description": "Safe mode for "
                                               "untrusted claims: "
                                               "command checks "
                                               "FAIL blocked "
                                               "without executing"},
            },
            "required": ["claim_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "showproof_fix",
        "description": "Fix what a FAILing claim can measure, then re-check. "
                       "For video/video-score/audio failures it runs the "
                       "slopgone fix engine (dead-air cut, loudnorm to "
                       "the claimed LUFS window, -14 by default and "
                       "sfx-aware, caption safe-zone, reframe) into a "
                       "new <name>.fixed.* file (numbered when that "
                       "name is taken; the original is never "
                       "overwritten), writes <claim>.fixed.json "
                       "pointing at it, re-runs the checks, and returns "
                       "before/after verdicts. Each fixes entry is "
                       "labelled like the CLI text report: FIXED only "
                       "when the checks judging that file pass on the "
                       "re-check (and the strength gate passes); an "
                       "encode that succeeded but whose file still "
                       "fails is RE-ENCODED with still_failing=true -- "
                       "ok=true alone means the encode ran, not that "
                       "the file is repaired. Cap legs a re-encode "
                       "cannot lift (letterbox picture-area, "
                       "decode-errors, structural-change, "
                       "stream-coverage) and taste bounds loudnorm "
                       "cannot reshape (finale/charge-up spike, "
                       "flat-topped clipping) are named not "
                       "auto-fixable with the human redo. An "
                       "already-PASS claim "
                       "is a no-op unless a claimed video carries dead "
                       "air no check caught, which fix still cuts. "
                       "Other failures are reported unfixable, "
                       "never faked. Requires claim_path (fixing "
                       "writes files next to the claim, so inline "
                       "claims are rejected). WARNING: the before/after "
                       "checks execute the claim's command checks, so "
                       "for an untrusted claim pass no_commands=true "
                       "(safe mode, like CLI fix --no-commands): "
                       "command checks and screenshot url capture "
                       "FAIL as blocked in both verdicts without "
                       "executing, url checks may fetch only public "
                       "addresses, so the after "
                       "verdict cannot PASS until you have read them "
                       "and re-run without safe mode; media repair "
                       "still writes new .fixed files. Optional "
                       "min_strength (0-100, CLI fix --min-strength) "
                       "gates the before/after verdicts on proof "
                       "strength like showproof_check; fix repairs "
                       "media, not claim strength, so an unclearable "
                       "gate stays FAIL after the fix (a RE-ENCODED "
                       "entry, never FIXED). Only claim "
                       "done when the after verdict is PASS "
                       "(isError otherwise); outdir "
                       "bundles the after-fix evidence and jobs runs "
                       "independent checks in parallel. MCP "
                       "fix does not append to "
                       ".showproof/history.jsonl. Taste "
                       "problems (e.g. forced SFX) are not fixable here.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "claim_path": {"type": "string",
                               "description": "Path to claim.json/claim.yaml"},
                "outdir": {"type": "string",
                           "description": "Evidence bundle directory for "
                                          "the after-fix re-check"},
                "jobs": {"type": "integer", "minimum": 1, "maximum": 64,
                         "default": 1,
                         "description": "Run up to N independent checks "
                                        "in parallel, 1-64 (default 1)"},
                "min_strength": {"type": "integer", "minimum": 0,
                                 "maximum": 100,
                                 "description": "Proof-strength "
                                                "gate 0-100 (CLI "
                                                "fix --min-strength): "
                                                "before/after verdicts "
                                                "FAIL below it even "
                                                "when every check "
                                                "passes"},
                "no_commands": {"type": "boolean", "default": False,
                                "description": "Safe mode for untrusted "
                                               "claims (CLI fix "
                                               "--no-commands): "
                                               "command checks and "
                                               "screenshot url capture "
                                               "FAIL as blocked, url "
                                               "checks fetch public "
                                               "addresses only, in the "
                                               "before and "
                                               "after verdicts without "
                                               "executing; media "
                                               "repair still writes "
                                               "new .fixed files "
                                               "(never overwrites)"},
            },
            "required": ["claim_path"],
            "additionalProperties": False,
        },
    },
    {
        "name": "showproof_lint",
        "description": "Lint a claim for weak proof WITHOUT running any "
                       "check (no commands executed, no URLs fetched): "
                       "visual task with no visual evidence, echo-only "
                       "commands, trivial needles, no freshness limit. "
                       "Returns warnings plus a proof-strength score; "
                       "isError when warnings exist. Optional "
                       "min_strength (0-100, CLI lint "
                       "--min-strength) also makes ok=false / "
                       "isError when the score is below the "
                       "gate, even with no warnings. Pass claim_path "
                       "or an inline claim. Run before "
                       "showproof_check to strengthen the claim first.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "claim_path": {"type": "string",
                               "description": "Path to claim.json/claim.yaml"},
                "claim": _INLINE_CLAIM_SCHEMA,
                "min_strength": {"type": "integer", "minimum": 0,
                                 "maximum": 100,
                                 "description": "Proof-strength "
                                                "gate 0-100 (CLI "
                                                "lint "
                                                "--min-strength): "
                                                "ok=false when the "
                                                "score is below "
                                                "it, even with no "
                                                "warnings"},
            },
            "anyOf": [{"required": ["claim_path"]},
                      {"required": ["claim"]}],
            "additionalProperties": False,
        },
    },
    {
        "name": "showproof_explain",
        "description": "Explain in plain language what a claim's checks "
                       "will verify and how each could fail, WITHOUT "
                       "running anything. Safe on untrusted claims. "
                       "Pass claim_path or an inline claim. "
                       "Use to sanity-check a claim before executing it "
                       "with showproof_check.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "claim_path": {"type": "string",
                               "description": "Path to claim.json/claim.yaml"},
                "claim": _INLINE_CLAIM_SCHEMA,
            },
            "anyOf": [{"required": ["claim_path"]},
                      {"required": ["claim"]}],
            "additionalProperties": False,
        },
    },
    {
        "name": "showproof_compare",
        "description": "Diff two receipts (bundle directories or "
                       "receipt.json files, old_path -> new_path) "
                       "WITHOUT running anything: regressed / "
                       "fixed / removed / added / still-failing "
                       "checks, claim-hash and proof-strength "
                       "change, verdicts recomputed from the "
                       "check lists (a hand-edited PASS is "
                       "flagged inconsistent, never trusted). "
                       "Safe on untrusted receipts; check detail "
                       "and evidence are never echoed. Plain "
                       "compare is a report, but ok/isError "
                       "mirror the regression gate: ok=false "
                       "when the new verdict is not PASS, a "
                       "check regressed or was removed, proof "
                       "strength dropped, the strength gate was "
                       "lowered/removed below the old bar, or "
                       "the diff cannot be trusted (inconsistent "
                       "receipt -- including an unknown "
                       "receipt_version -- missing claim hash, "
                       "claim changed with no recorded "
                       "strength, strength stripped from the "
                       "new receipt, swapped/missing/future "
                       "timestamps); "
                       "fail_on_regression=true adds the CLI "
                       "--fail-on-regression gate result "
                       "(gate.exit_code 0/1/2, 2 = diff cannot "
                       "be trusted). Use it to prove a "
                       "fix actually fixed something, or that a "
                       "PR did not quietly remove proof.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "old_path": {"type": "string",
                             "description": "Older receipt: "
                                            "bundle directory "
                                            "or receipt.json"},
                "new_path": {"type": "string",
                             "description": "Newer receipt: "
                                            "bundle directory "
                                            "or receipt.json"},
                "fail_on_regression": {
                    "type": "boolean", "default": False,
                    "description": "Add the regression gate "
                                   "result (CLI compare "
                                   "--fail-on-regression): "
                                   "gate.passed false / isError "
                                   "on regression, removed "
                                   "check, strength drop, a "
                                   "lowered/removed strength "
                                   "gate, new FAIL, or an "
                                   "untrustworthy diff"},
            },
            "required": ["old_path", "new_path"],
            "additionalProperties": False,
        },
    },
]

# Modern MCP clients expect outputSchema (so structuredContent can be
# validated) and tool annotations (so hosts can warn before a tool
# that executes commands or writes files). Payloads vary per tool and
# evolve with the receipt format, so the schema pins the common keys
# and stays open for the rest -- a closed schema here would make
# clients reject valid receipts after any additive change.
_OUTPUT_SCHEMA = {
    "type": "object",
    "properties": {
        "verdict": {"type": "string",
                    "enum": ["PASS", "FAIL", "PARTIAL"]},
        # Present only on a light receipt (mode="light" request);
        # a full receipt carries no mode key.
        "mode": {"type": "string", "enum": ["light"]},
        "ok": {"type": "boolean"},
        "passed": {"type": "integer"},
        "total": {"type": "integer"},
        "proof_strength": {"type": "object"},
        "checks": {"type": "array"},
        "warnings": {"type": "array"},
        "fixes": {"type": "array"},
    },
    "additionalProperties": True,
}
_TOOL_META = {
    # check runs command checks and may fetch URLs / write a bundle.
    "showproof_prove": ("Prove a done-claim (full route, "
                        "tool-written receipt)",
                        {"readOnlyHint": False,
                         "destructiveHint": False,
                         "idempotentHint": False,
                         "openWorldHint": True}),
    "showproof_check": ("Verify a done-claim",
                        {"readOnlyHint": False,
                         "destructiveHint": False,
                         "idempotentHint": False,
                         "openWorldHint": True}),
    # fix writes new .fixed.* files (originals never overwritten).
    "showproof_fix": ("Fix a failing video claim and re-prove it",
                      {"readOnlyHint": False,
                       "destructiveHint": False,
                       "idempotentHint": False,
                       "openWorldHint": True}),
    "showproof_lint": ("Lint a claim for weak proof",
                       {"readOnlyHint": True,
                        "destructiveHint": False,
                        "idempotentHint": True,
                        "openWorldHint": False}),
    "showproof_explain": ("Explain what a claim will verify",
                          {"readOnlyHint": True,
                           "destructiveHint": False,
                           "idempotentHint": True,
                           "openWorldHint": False}),
    "showproof_compare": ("Compare two proof receipts",
                          {"readOnlyHint": True,
                           "destructiveHint": False,
                           "idempotentHint": True,
                           "openWorldHint": False}),
}
for _tool in TOOLS:
    _title, _annotations = _TOOL_META[_tool["name"]]
    _tool["title"] = _title
    _tool["outputSchema"] = _OUTPUT_SCHEMA
    _tool["annotations"] = _annotations
del _tool, _title, _annotations

_TOOL_NAMES = {tool["name"] for tool in TOOLS}
_TOOL_ARGS = {tool["name"]: set(tool["inputSchema"]["properties"])
              for tool in TOOLS}
_METHODS = ("initialize", "ping", "tools/list", "tools/call")


_SURROGATE_RE = re.compile(r"[\ud800-\udfff]")


def _echo(value, limit: int = 80) -> str:
    """Bounded echo of client-supplied text for error messages.

    An unknown tool/method/argument name is echoed back so the
    caller can see its typo, but unbounded it is an amplifier:
    a 200KB tool name produced a 200KB error frame (and the
    name could be a credential value pasted into the wrong
    field, riding into logs verbatim). Truncation is marked,
    never silent."""
    text = value if isinstance(value, str) else repr(value)
    # A lone surrogate echoed into a frame is not valid Unicode
    # JSON text (strict parsers reject the whole frame).
    text = _SURROGATE_RE.sub("\ufffd", text)
    if len(text) <= limit:
        return text
    return f"{text[:limit]}…({len(text)} chars)"


# Same per-string echo cap and marker as report.MAX_ECHO_CHARS /
# report._bound_echo, duplicated so the wire bound holds even
# when the engine (and report.py) cannot be imported: a result
# is sent twice (text + structuredContent), so one 200KB
# path/command/url echo in a receipt doubled to ~1.6MB of frame.
_MAX_ECHO_CHARS = 4096
_ECHO_MARKER_RE = re.compile(
    r" … \[truncated, (\d+) chars total, "
    r"sha256:([0-9a-f]{16})\]$")


def _bound_echo(obj, _depth=0, _seen=frozenset()):
    if isinstance(obj, str):
        if len(obj) <= _MAX_ECHO_CHARS:
            return obj
        marker = _ECHO_MARKER_RE.search(obj)
        if marker and int(marker.group(1)) > _MAX_ECHO_CHARS \
                and len(obj) <= _MAX_ECHO_CHARS + 64:
            return obj  # already bounded by report._bound_echo
        digest = hashlib.sha256(
            obj.encode("utf-8", "replace")).hexdigest()[:16]
        return (obj[:_MAX_ECHO_CHARS]
                + f" … [truncated, {len(obj)} chars total, "
                  f"sha256:{digest}]")
    if _depth > 50:
        return obj
    if isinstance(obj, dict):
        if id(obj) in _seen:
            return obj
        seen = _seen | {id(obj)}
        out = {}
        changed = False
        for key, value in obj.items():
            shown_key = _bound_echo(key, _depth + 1, seen) \
                if isinstance(key, str) else key
            shown_value = _bound_echo(value, _depth + 1, seen)
            if shown_key is not key or shown_value is not value:
                changed = True
            if shown_key in out:
                n = 2
                while f"{shown_key} ({n})" in out:
                    n += 1
                shown_key = f"{shown_key} ({n})"
                changed = True
            out[shown_key] = shown_value
        return out if changed else obj
    if isinstance(obj, (list, tuple)):
        if id(obj) in _seen:
            return obj
        seen = _seen | {id(obj)}
        out = [_bound_echo(value, _depth + 1, seen)
               for value in obj]
        if all(new is old for new, old in zip(out, obj)):
            return obj
        return out
    return obj


def _did_you_mean(name, valid) -> str:
    """' (did you mean 'x'?)' for a near-miss name, else ''.

    Same shape as claim.py's helper: case/separator slips and
    difflib near misses, plus the bare-suffix form agents
    actually send ("check" for showproof_check). Suggestion
    only -- the unknown name is still an error."""
    if not isinstance(name, str) or len(name) > 64:
        return ""
    folded = name.casefold().replace("-", "_")
    for candidate in sorted(valid):
        if candidate.casefold().replace("-", "_") == folded \
                or candidate.endswith("_" + folded):
            return f" (did you mean '{candidate}'?)"
    import difflib
    close = difflib.get_close_matches(name, sorted(valid), n=1,
                                      cutoff=0.6)
    return f" (did you mean '{close[0]}'?)" if close else ""


# CLI subcommands with no MCP tool. difflib happily suggested
# showproof_compare for showproof_badge (and showproof_check for
# showproof_watch): an agent hunting a badge audit -- badge
# --check is CLI-only -- was pointed at a tool that cannot do
# it instead of being told where the capability lives.
_CLI_ONLY_TOOLS = ("badge", "completions", "doctor", "init",
                   "interrogate", "log", "verify-dir", "watch")


def _unknown_tool_hint(name) -> str:
    if isinstance(name, str) and len(name) <= 64:
        folded = name.casefold().replace("_", "-")
        bare = folded.removeprefix("showproof-")
        if bare in _CLI_ONLY_TOOLS:
            return (f" (no MCP tool for '{bare}': it is CLI-only, "
                    f"`showproof {bare}`; MCP tools are "
                    f"{', '.join(sorted(_TOOL_NAMES))})")
    return _did_you_mean(name, _TOOL_NAMES)


# Protocol versions whose tools surface we fully implement; echo the
# client's version when we speak it, else answer with the newest we do.
def _strict_float(raw_num, exc_type=ValueError):
    """JSON number -> float, exactly or not at all.

    Same rule as claim JSON (claim.py): a non-finite,
    underflowing-to-zero, or precision-losing number is an
    error, never a nearby value. The frame parser used plain
    float(), so an inline claim sent over MCP could PASS an
    ``equals: 1e-999`` (read as 0.0) or an imprecise
    ``equals: 0.12345678901234567890123`` (rounded to the file
    value) that the same claim in a file is rejected for --
    and ``min_strength: 75.000000000000001`` silently became
    the weaker integral gate 75."""
    value = float(raw_num)
    if not math.isfinite(value):
        raise exc_type(f"number {raw_num!r} is not finite JSON")
    if value == 0.0 and any(
            ch in "123456789" for ch in
            raw_num.split("e")[0].split("E")[0]):
        raise exc_type(
            f"number {raw_num!r} underflows to zero; it "
            f"cannot be verified exactly")
    from decimal import Decimal
    if Decimal(raw_num) != Decimal(repr(value)):
        raise exc_type(
            f"number {raw_num!r} loses precision as a "
            f"float (reads as {value!r}); it cannot be "
            f"verified exactly -- quote it as a string or "
            f"use fewer digits")
    return value


_PROTOCOL_VERSIONS = ("2024-11-05", "2025-03-26", "2025-06-18")
_MAX_MESSAGE_BYTES = 16 * 1024 * 1024
_MAX_INFLIGHT_CALLS = 16


# --- builtin fallback verifier -------------------------------------------
# Used only when the real engine cannot be imported. It must never
# PASS what the engine would FAIL, so it is fail-closed: any check
# field it does not fully implement makes that check FAIL with
# "builtin verifier cannot verify ..." instead of being silently
# ignored (the old fallback ignored sha256/not_contains/blank-image
# gates and passed them).

_BUILTIN_FIELDS = {
    "file": {"type", "name", "path", "exists", "min_bytes",
             "max_bytes", "contains", "not_contains", "sha256"},
    "command": {"type", "name", "command", "cwd", "timeout",
                "expect_exit", "stdout_contains", "stderr_contains",
                "stdout_not_contains", "stderr_not_contains"},
    "text": {"type", "name", "path", "contains", "not_contains",
             "regex", "min_length"},
    "json": {"type", "name", "path", "key", "equals", "contains",
             "not_contains", "exists"},
    "url": {"type", "name", "url", "expect_status", "contains",
            "not_contains", "timeout", "headers", "method",
            "follow_redirects", "expect_headers",
            "not_expect_headers"},
    "image": {"type", "name", "path", "width", "height", "min_width",
              "min_height", "max_width", "max_height"},
    "video": {"type", "name", "path", "width", "height", "min_width",
              "min_height", "max_width", "max_height",
              "min_duration", "max_duration",
              "has_audio", "aspect_ratio", "min_fps", "max_fps",
              "video_codec", "audio_codec"},
    # screenshot delegates to the engine check below (so baseline /
    # max_mean_diff / max_changed_fraction / max_age_seconds get
    # exact engine semantics, and an unimportable engine FAILs) --
    # but only for the known claim fields: an unknown/future field
    # must fail closed here, not be silently ignored by the
    # delegate, which does not validate field names.
    "screenshot": {"type", "name", "path", "url", "width", "height",
                   "min_width", "min_height", "max_width",
                   "max_height", "not_blank", "min_stdev",
                   "no_edge_clipping", "safe_margin_px",
                   "min_contrast_ratio", "min_color_diversity",
                   "max_blank_region_ratio",
                   "max_empty_band_ratio",
                   "max_empty_top_ratio",
                   "max_empty_bottom_ratio",
                   "max_empty_left_ratio",
                   "max_empty_right_ratio",
                   "max_interior_empty_region_ratio",
                   "no_label_collisions",
                   "no_subtitle_intrusion",
                   "min_palette_hues", "min_palette_harmony",
                   "min_subject_coverage",
                   "min_composition_balance",
                   "min_hierarchy_layers", "min_gradient_texture",
                   "viewport_width", "viewport_height", "timeout",
                   "wait_ms", "chromium_path", "expect_status",
                   "baseline", "max_mean_diff",
                   "max_changed_fraction", "max_age_seconds",
                   "viewports", "require_text", "no_console_errors",
                   "no_horizontal_overflow", "no_clipped_elements",
                   "no_overlap"},
}

# Engine check types the builtin does not implement at all. These
# fail closed explicitly (never PASS, never "unknown type" -- the
# type is real, e.g. data column_types/not_contains, diff
# max_changed_fraction; the fallback just cannot verify them).
_BUILTIN_UNIMPLEMENTED = {"git", "video-score", "diff", "audio",
                          "document", "data", "archive"}


def _needles(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


# Same set as checks._INVISIBLE_RE: the copy here had drifted
# (Arabic number signs, U+06DD/U+070F, Egyptian format controls
# missing), so "SE\u0600CRET" PASSed a SECRET gate in the
# builtin while the engine FAILed it.
_INVISIBLE_RE = re.compile(
    "[\u00ad\u034f\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891"
    "\u08e2\u115f\u1160\u17b4\u17b5\u180b-\u180f"
    "\u200b-\u200f\u202a-\u202e\u2060-\u206f"
    "\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb"
    "\U000110bd\U000110cd\U00013430-\U0001343f"
    "\U0001bca0-\U0001bca3\U0001d173-\U0001d17a"
    "\U000e0000-\U000e0fff]")
# Soft-hyphen line-break join, as checks._SHY_BREAK_RE: VT/NEL/
# LS/PS are breaks too, and invisible characters may sit
# between the soft hyphen, the break, and the indent.
_SHY_BREAK_RE = re.compile(
    "\u00ad(?:[^\\S\n\f\x0b\u0085\u2028\u2029]"
    "|[\u034f\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891"
    "\u08e2\u115f\u1160\u17b4\u17b5\u180b-\u180f"
    "\u200b-\u200f\u202a-\u202e\u2060-\u206f"
    "\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb"
    "\U000110bd\U000110cd\U00013430-\U0001343f"
    "\U0001bca0-\U0001bca3\U0001d173-\U0001d17a"
    "\U000e0000-\U000e0fff])*"
    "(?:[\n\f\x0b\u0085\u2028\u2029]"
    "(?:[^\\S\n\f\x0b\u0085\u2028\u2029]"
    "|[\u034f\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891"
    "\u08e2\u115f\u1160\u17b4\u17b5\u180b-\u180f"
    "\u200b-\u200f\u202a-\u202e\u2060-\u206f"
    "\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb"
    "\U000110bd\U000110cd\U00013430-\U0001343f"
    "\U0001bca0-\U0001bca3\U0001d173-\U0001d17a"
    "\U000e0000-\U000e0fff])*)+")
_BREAK_CLASS = "\n\f\x0b\u0085\u2028\u2029"


# Same ANSI handling as checks: SGR colour codes are zero-width
# display noise stripped for every substring search; the
# forbidden search additionally strips every ANSI sequence and
# control splitter (erase/cursor/hyperlink/title sequences and
# BEL/BS/NUL/C1 controls split a needle exactly like a
# zero-width space), while tab/LF/VT/FF/NEL fold to a space.
_SGR_RE = re.compile(r"(?:\x1b\[|\u009b)[0-9;:]*m")
_ANSI_SEQ_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]"
    r"|\][^\x07\x1b]*(?:\x07|\x1b\\|$)"
    r"|[PX^_][^\x1b]*(?:\x1b\\|$)"
    r"|[ -/]+[0-~]"
    r"|[@-Z\\-_0-9=<>c])"
    r"|\u009b[0-?]*[ -/]*[@-~]"
    r"|\u009d[^\u009c\x07]*(?:\u009c|\x07|$)"
    r"|[\u0090\u0098\u009e\u009f][^\u009c]*(?:\u009c|$)")
_SPLITTER_RE = re.compile(
    "[\x00-\x08\x0e-\x1f\x7f-\x84\x86-\x9f]")
_SPLITTER_DELETE = {code: None for code in
                    (*range(0x09), *range(0x0E, 0x20),
                     *range(0x7F, 0x85), *range(0x86, 0xA0))}


def _has_splitter(text: str) -> bool:
    """Any control splitter in text. translate-delete is
    several times faster than a character-class regex search
    over megabyte haystacks, and this check runs per chunk."""
    return len(text.translate(_SPLITTER_DELETE)) != len(text)


_BIDI_SPECIAL_RE = re.compile("[\u202c\u202d\u202e\n]")
# Streaming tail strip, as checks: invisible characters go but
# bidi override controls stay (collapsed to the last of a run),
# so segment state survives a chunk boundary.
# Soft hyphen stays (chunk-boundary join state), as checks.
_INVISIBLE_TAIL_RE = re.compile(
    "[\u034f\u0600-\u0605\u061c\u06dd\u070f\u0890\u0891"
    "\u08e2\u115f\u1160\u17b4\u17b5\u180b-\u180f"
    "\u200b-\u200f\u202a\u202b\u2060-\u206f"
    "\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffb"
    "\U000110bd\U000110cd\U00013430-\U0001343f"
    "\U0001bca0-\U0001bca3\U0001d173-\U0001d17a"
    "\U000e0000-\U000e0fff]")
_BIDI_RUN_RE = re.compile("[\u202c\u202d\u202e]+")


def _bidi_visual(text: str) -> str:
    """Explicit bidi override segments in displayed order, as
    checks._bidi_visual: "\u202eTERCES\u202c" reads SECRET to
    a reviewer, so not_contains must catch it and contains must
    not fail on it. The builtin skipped this entirely and PASSed
    the Trojan-Source spelling the engine FAILs."""
    if "\u202d" not in text and "\u202e" not in text:
        return text
    stack = [(None, [])]
    pos = 0
    for match in _BIDI_SPECIAL_RE.finditer(text):
        if match.start() > pos:
            stack[-1][1].append(text[pos:match.start()])
        char = match.group()
        pos = match.end()
        if char in ("\u202d", "\u202e"):
            stack.append((char, []))
        else:
            while len(stack) > 1:
                mode, rope = stack.pop()
                stack[-1][1].append(
                    (rope,) if mode == "\u202e" and rope else rope)
            if char == "\n":
                stack[-1][1].append(char)
    if pos < len(text):
        stack[-1][1].append(text[pos:])
    while len(stack) > 1:
        mode, rope = stack.pop()
        stack[-1][1].append(
            (rope,) if mode == "\u202e" and rope else rope)
    out = []
    work = [(stack[0][1], False)]
    while work:
        node, flipped = work.pop()
        if isinstance(node, str):
            out.append(node[::-1] if flipped else node)
        elif isinstance(node, tuple):
            work.append((node[0], not flipped))
        elif flipped:
            work.extend((child, True) for child in node)
        else:
            work.extend((child, False)
                        for child in reversed(node))
    return "".join(out)


def _search_norm(text: str) -> str:
    """Same normalization as checks._search_norm: LF endings,
    SGR colour codes removed, bidi override segments in
    displayed order, NFC, invisible format characters removed,
    so a forbidden needle cannot hide behind CRLF, a colour
    code, a zero-width character, or a reversed segment."""
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    if "\x1b" in text or "\u009b" in text:
        text = _SGR_RE.sub("", text)
    if "\u00ad" in text:
        # Soft hyphen at a line break joins the word, as
        # checks._search_norm: without this "secre\u00ad\ntary"
        # PASSed a secretary not_contains gate here (and
        # contains false-FAILed) while the engine FAILed it.
        text = _SHY_BREAK_RE.sub("", text)
    if text.isascii():
        return text
    return _INVISIBLE_RE.sub(
        "", unicodedata.normalize("NFC", _bidi_visual(text)))


def _logical_norm(text: str) -> str:
    """Search normalization without bidi reordering, as
    checks._logical_norm: "SE\u202eCRET" joins to the needle a
    consumer reading the logical string sees."""
    logical = text.replace("\r\n", "\n").replace("\r", "\n")
    if "\x1b" in logical or "\u009b" in logical:
        logical = _SGR_RE.sub("", logical)
    if "\u00ad" in logical:
        logical = _SHY_BREAK_RE.sub("", logical)
    if logical.isascii():
        return logical
    return _INVISIBLE_RE.sub(
        "", unicodedata.normalize("NFC", logical))


# Same lookalike folding as checks._forbidden_norm (not_contains
# only): a homoglyph/fullwidth/ligature spelling of a forbidden
# word must not PASS the builtin while the engine FAILs it.
_CONFUSABLES = str.maketrans({
    # Cyrillic
    "\u0410": "A", "\u0412": "B", "\u0415": "E", "\u041a": "K",
    "\u041c": "M", "\u041d": "H", "\u041e": "O", "\u0420": "P",
    "\u0421": "C", "\u0422": "T", "\u0425": "X", "\u0406": "I",
    "\u0408": "J", "\u0405": "S", "\u04ba": "H",
    "\u0430": "a", "\u0435": "e", "\u043e": "o", "\u0440": "p",
    "\u0441": "c", "\u0443": "y", "\u0445": "x", "\u0456": "i",
    "\u0458": "j", "\u0455": "s", "\u04bb": "h", "\u0501": "d",
    # Greek
    "\u0391": "A", "\u0392": "B", "\u0395": "E", "\u0397": "H",
    "\u0399": "I", "\u039a": "K", "\u039c": "M", "\u039d": "N",
    "\u039f": "O", "\u03a1": "P", "\u03a4": "T", "\u03a7": "X",
    "\u0396": "Z", "\u03b1": "a", "\u03b5": "e", "\u03b9": "i",
    "\u03ba": "k", "\u03bd": "v", "\u03bf": "o", "\u03c1": "p",
    "\u03c4": "t", "\u03c5": "u", "\u03c7": "x", "\u03f2": "c",
    # Latin lookalikes: long s, small caps, modifier capitals
    "\u017f": "s", "\u0251": "a",
    "\u1d00": "A", "\u0299": "B", "\u1d04": "C", "\u1d05": "D",
    "\u1d07": "E", "\ua730": "F", "\u0262": "G", "\u029c": "H",
    "\u026a": "I", "\u1d0a": "J", "\u1d0b": "K", "\u029f": "L",
    "\u1d0d": "M", "\u0274": "N", "\u1d0f": "O", "\u1d18": "P",
    "\u0280": "R", "\ua731": "S", "\u1d1b": "T", "\u1d1c": "U",
    "\u1d20": "V", "\u1d21": "W", "\u028f": "Y", "\u1d22": "Z",
    "\u1d2c": "A", "\u1d2e": "B", "\u1d30": "D", "\u1d31": "E",
    "\u1d33": "G", "\u1d34": "H", "\u1d35": "I", "\u1d36": "J",
    "\u1d37": "K", "\u1d38": "L", "\u1d39": "M", "\u1d3a": "N",
    "\u1d3c": "O", "\u1d3e": "P", "\u1d3f": "R", "\u1d40": "T",
    "\u1d41": "U", "\u2c7d": "V", "\u1d42": "W",
    # Armenian / Coptic / Cherokee Latin-shaped letters, and
    # typographic slash/minus equivalents (as checks).
    "\u0555": "O", "\u0585": "o", "\u0578": "n", "\u057d": "u",
    "\u0570": "h", "\u054d": "U",
    "\u2c80": "A", "\u2c82": "B", "\u2c88": "E", "\u2c8e": "H",
    "\u2c92": "I", "\u2c94": "K", "\u2c98": "M", "\u2c9a": "N",
    "\u2c9e": "O", "\u2ca2": "P", "\u2ca4": "C", "\u2ca6": "T",
    "\u2c9f": "o", "\u2ca3": "p", "\u2ca5": "c",
    "\u2ca7": "t", "\u2c81": "a", "\u2c89": "e", "\u2c93": "i",
    "\u2c95": "k", "\u2c99": "m", "\u2c9b": "n",
    "\u13a0": "D", "\u13a2": "T", "\u13aa": "A", "\u13b3": "W",
    "\u13da": "S", "\ua4e2": "S",
    "\u2044": "/", "\u2215": "/", "\u2212": "-",
    "\u2010": "-", "\u2011": "-",
    # Separator lookalikes: low-line/macron/overline spellings
    # read as "_" and middle-dot spellings as "." between
    # words, so "REPLACE\u02cdME" / "REPLACE\u00b7ME" slipped
    # the placeholder gate whose needles use "_" / ".".
    "\u02cd": "_", "\u02f3": "_", "\u02fd": "_",
    "\u2017": "_", "\u203e": "_", "\u02c9": "_",
    "\u00b7": ".", "\u2219": ".", "\u30fb": ".",
})
# Squared / negative-circled / negative-squared capitals: NFKC
# folds circled letters but not these (as checks).
_CONFUSABLES.update({
    chr(base + offset): chr(ord("A") + offset)
    for base in (0x1F130, 0x1F150, 0x1F170)
    for offset in range(26)})
_CONFUSABLES = str.maketrans(_CONFUSABLES)
_WS_FOLD = str.maketrans({
    "\t": " ", "\n": " ", "\x0b": " ", "\x0c": " ", "\r": " ",
    "\u0085": " ", "\u1680": " ", "\u2028": " ", "\u2029": " ",
    "\u2800": " "})  # braille blank: a visible gap, as checks
_WS_RE = re.compile(
    "[\t\n\x0b\x0c\r\u0085\u1680\u2028\u2029\u2800]")
# Combining enclosing marks decorate a letter (keycap/circle/
# square), as checks._ENCLOSING_DELETE.
_ENCLOSING_DELETE = {code: None for code in
                     (*range(0x20D0, 0x20F1), 0x0488, 0x0489)}


def _lookalike_fold(text: str, fold_ws: bool = True) -> str:
    """Same fold as checks._lookalike_fold (NFKC + confusables
    + whitespace variants to a space; fold_ws=False keeps the
    ASCII fast path for spaceless needles)."""
    if text.isascii():
        return text.translate(_WS_FOLD) \
            if fold_ws and _WS_RE.search(text) else text
    # Confusables on both sides of NFKC: it folds some keys
    # away first (double low line / overline become space +
    # combining mark) and produces others.
    folded = unicodedata.normalize(
        "NFKC", text.translate(_CONFUSABLES)).translate(
        _CONFUSABLES).translate(_ENCLOSING_DELETE)
    return folded.translate(_WS_FOLD) \
        if fold_ws and _WS_RE.search(folded) else folded


def _forbidden_norm(text: str) -> str:
    """Canonical not_contains needle normalization, as checks."""
    return _lookalike_fold(_SPLITTER_RE.sub(
        "", _ANSI_SEQ_RE.sub("", _search_norm(text))))


def _forbidden_fold(text: str, fold_ws: bool = True) -> str:
    """Forbidden-search views of search-normalized text, as
    checks._forbidden_fold: as-is (needle contiguous inside an
    OSC payload), ANSI/control-stripped (needle split by an
    erase/hyperlink sequence joins), and control-only-stripped
    (needle split by a bare ESC joins), sentinel-joined so no
    needle matches across views."""
    base = _lookalike_fold(text, fold_ws)
    views = [base]
    if _has_splitter(text):
        views += [
            _lookalike_fold(_SPLITTER_RE.sub(
                "", _ANSI_SEQ_RE.sub("", text)), fold_ws),
            _lookalike_fold(_SPLITTER_RE.sub("", text), fold_ws)]
    if any(char in text for char in _BREAK_CLASS) and any(
            char in text for char in "-\u2010\u2011\u2212"):
        # Dehyphenated views, exactly as checks: the hyphen may
        # be U+2010/U+2011/U+2212, the break may carry NBSP/VT
        # indent or a blank line, and a compound broken at its
        # own hyphen ("well-\nknown") must match the hyphenated
        # needle too. The builtin's plain "-[ \t]*\n[ \t]*"
        # removal PASSed every one of those spellings.
        broken = (r"[-\u2010\u2011\u2212][^\S" + _BREAK_CLASS
                  + r"]*(?:[" + _BREAK_CLASS + r"][^\S"
                  + _BREAK_CLASS + r"]*)+")
        views.append(_lookalike_fold(
            re.sub(broken, "", text), fold_ws))
        views.append(_lookalike_fold(
            re.sub(broken, "-", text), fold_ws))
    if len(views) == 1:
        return base
    return "\u200b".join(dict.fromkeys(views))


def _forbidden_haystack(text: str,
                        fold_ws: bool = True) -> str:
    haystack = _forbidden_fold(_search_norm(text), fold_ws)
    if "\u202d" in text or "\u202e" in text:
        # Logical-order view too, as checks: "SE\u202eCRET"
        # spells the needle to a consumer even though the
        # displayed order does not.
        logical = _forbidden_fold(_logical_norm(text), fold_ws)
        if logical != haystack:
            haystack = haystack + "\u200b" + logical
    return haystack


def _search_norms(text: str) -> tuple:
    """Needle readings (displayed + logical), as
    checks._search_norms: a bidi override in the needle must
    not rewrite the gate to its displayed spelling only."""
    visual = _search_norm(text)
    if "\u202d" not in text and "\u202e" not in text:
        return (visual,)
    return tuple(dict.fromkeys((visual, _logical_norm(text))))


def _forbidden_norms(text: str) -> tuple:
    return tuple(dict.fromkeys(
        _lookalike_fold(_SPLITTER_RE.sub(
            "", _ANSI_SEQ_RE.sub("", variant)))
        for variant in _search_norms(text)))


# Streaming ANSI stripping, as checks._AnsiStripper: a sequence
# split across chunks or an unbounded run of them inside a
# needle at a chunk boundary must not hide the needle.
_ANSI_PARTIAL = (
    r"\x1b(?:\[[0-?]*[ -/]*|\][^\x07\x1b]*|[PX^_][^\x1b]*"
    r"|[ -/]+|)"
    r"|\u009b[0-?]*[ -/]*"
    r"|\u009d[^\u009c\x07]*"
    r"|[\u0090\u0098\u009e\u009f][^\u009c]*")
_ANSI_STREAM_RE = re.compile(
    r"(?P<seq>\x1b(?:\[[0-?]*[ -/]*[@-~]"
    r"|\][^\x07\x1b]*(?:\x07|\x1b\\)"
    r"|[PX^_][^\x1b]*\x1b\\"
    r"|[ -/]+[0-~]"
    r"|[@-Z\\-_0-9=<>c])"
    r"|\u009b[0-?]*[ -/]*[@-~]"
    r"|\u009d[^\u009c\x07]*(?:\u009c|\x07)"
    r"|[\u0090\u0098\u009e\u009f][^\u009c]*\u009c)"
    r"|(?P<partial>" + _ANSI_PARTIAL + r")\Z"
    r"|(?P<ctrl>[\x00-\x08\x0e-\x1f\x7f-\x84\x86-\x9f])")
_SGR_STREAM_RE = re.compile(
    r"(?P<seq>(?:\x1b\[|\u009b)[0-9;:]*m)"
    r"|(?P<partial>\x1b(?:\[[0-9;:]*|)|"
    r"\u009b[0-9;:]*)\Z")
_STREAM_PENDING_CAP = 8192


class _AnsiStripper:
    """Same stateful stripper as checks._AnsiStripper."""

    def __init__(self, sgr_only: bool = False):
        self._sgr_only = sgr_only
        self._pattern = _SGR_STREAM_RE if sgr_only \
            else _ANSI_STREAM_RE
        self._pending = ""
        self._overflow = None
        self._overflow_esc = False

    def feed(self, text: str) -> str:
        if self._overflow is not None:
            text = self._consume_overflow(text)
            if self._overflow is not None:
                return ""
        if self._pending:
            text = self._pending + text
            self._pending = ""
        if self._sgr_only:
            if "\x1b" not in text and "\u009b" not in text:
                return text
        elif not _has_splitter(text):
            return text
        out, pos = [], 0
        for match in self._pattern.finditer(text):
            out.append(text[pos:match.start()])
            pos = match.end()
            if match.lastgroup == "partial":
                self._hold(match.group())
        out.append(text[pos:])
        return "".join(out)

    def _hold(self, partial: str) -> None:
        if len(partial) <= _STREAM_PENDING_CAP:
            self._pending = partial
        elif partial.startswith(("\x1b[", "\u009b")):
            self._overflow = "csi"
        elif partial.startswith("\x1b") and len(partial) > 1 \
                and partial[1] in "]PX^_":
            self._overflow = "string"
        elif partial[0] in "\u0090\u0098\u009d\u009e\u009f":
            self._overflow = "string"
        else:
            self._overflow = "esc_int"

    def _consume_overflow(self, text: str) -> str:
        if self._overflow_esc:
            self._overflow_esc = False
            if text.startswith("\\"):
                self._overflow = None
                return text[1:]
        if self._overflow == "string":
            end = re.search("\x07|\x1b\\\\|\u009c", text)
            if end is None:
                self._overflow_esc = text.endswith("\x1b")
                return ""
            self._overflow = None
            return text[end.end():]
        pattern = r"[0-?]*[ -/]*([@-~])?" \
            if self._overflow == "csi" else r"[ -/]*([0-~])?"
        match = re.match(pattern, text)
        if match.end() == len(text) and not match.group(1):
            return ""
        self._overflow = None
        return text[match.end():]


def _char_weight(ch: str) -> int:
    """Same zero classes as checks._char_weight."""
    if ch in "\t\n":
        return 1
    if "\U0001f3fb" <= ch <= "\U0001f3ff" or ch in "\u2800\ufffc" \
            or _INVISIBLE_RE.match(ch):
        return 0
    return 0 if unicodedata.category(ch) in (
        "Mn", "Me", "Mc", "Cf", "Cc", "Co", "Cn", "Cs") else 1


def _content_length(text: str) -> int:
    """Same grapheme-ish count as checks._content_length,
    ANSI escape sequences excluded (their parameter bytes
    padded a stub past any min_length)."""
    from collections import Counter
    if "\r" in text:
        text = text.replace("\r\n", "\n").replace("\r", "\n")
    if not text.isascii():
        text = unicodedata.normalize("NFC", text)
    if _has_splitter(text):
        text = _ANSI_SEQ_RE.sub("", text)
    if text.isascii():
        # NFC is the identity on ASCII and every printable/space
        # character weighs 1: only controls weigh 0, and ordinary
        # prose carries none. Mirrors checks._content_length --
        # the Counter walk below cost a full pass per character
        # class on every ASCII document.
        present = [ch for ch in set(text)
                   if ord(ch) < 9 or ord(ch) in (11, 12)
                   or 14 <= ord(ch) < 32 or ord(ch) == 127]
        return len(text) - sum(text.count(ch) for ch in present)
    total = sum(count * _char_weight(ch)
                for ch, count in Counter(text).items())
    total -= text.count("\u200d")
    total -= sum(len(run) // 2 for run in re.findall(
        "[\U0001f1e6-\U0001f1ff]+", text))
    return max(0, total)


def _has_visible_content(text: str) -> bool:
    # ANSI sequences are not visible: a colour-code-only file
    # is blank however visible its parameter bytes look.
    if _has_splitter(text):
        text = _ANSI_SEQ_RE.sub("", text)
    return any(_char_weight(ch) and not ch.isspace()
               for ch in set(text))


def _needle_failures(text, c, label):
    failures = []
    haystack = _search_norm(text)
    logical_haystack = _logical_norm(text) \
        if "\u202d" in text or "\u202e" in text else None
    forbidden_haystack = None
    for field_name in ("contains", "not_contains"):
        if isinstance(c.get(field_name), list) \
                and len(c[field_name]) > 1000:
            # Engine cap (_MAX_NEEDLES): 1001 needles PASSed here
            # while claim validation rejects the claim outright,
            # and each needle is searched in the evidence.
            failures.append(
                f"{field_name} lists {len(c[field_name])} needles, "
                f"over the 1000 cap; split the assertion across "
                f"checks")
            continue
        if isinstance(c.get(field_name), list) \
                and not c[field_name]:
            failures.append(
                f"{field_name} is an empty list; it asserts "
                f"nothing")
        for needle in _needles(c.get(field_name)):
            if not isinstance(needle, str) \
                    or not _search_norm(needle).strip() \
                    or (field_name == "not_contains"
                        and not _forbidden_norm(needle).strip()):
                failures.append(
                    f"trivial {field_name} needle {needle!r}")
            elif field_name == "contains" and not any(
                    variant in haystack
                    or (logical_haystack is not None
                        and variant in logical_haystack)
                    for variant in _search_norms(needle)):
                failures.append(
                    f"{label} does not contain {needle!r}")
            elif field_name == "not_contains":
                if forbidden_haystack is None:
                    fold_ws = any(
                        isinstance(n, str)
                        and any(" " in variant
                                for variant
                                in _forbidden_norms(n))
                        for n in _needles(c.get("not_contains")))
                    forbidden_haystack = _forbidden_fold(
                        haystack, fold_ws=fold_ws)
                    if "\u202d" in text or "\u202e" in text:
                        # Logical-order view, as checks:
                        # "SE\u202eCRET" is the forbidden needle
                        # split by an invisible character.
                        logical = _forbidden_fold(
                            _logical_norm(text), fold_ws)
                        if logical != forbidden_haystack:
                            forbidden_haystack += \
                                "\u200b" + logical
                if any(variant in forbidden_haystack
                       for variant in _forbidden_norms(needle)):
                    failures.append(
                        f"{label} contains forbidden {needle!r}")
    return failures


# Command capture caps, mirroring checks._CAPTURE_CAP/_TAIL_CAP:
# the searched regions are the first 16MB of each stream plus its
# last 8KB tail. Searching more than the engine (or holding a
# flooding command's whole output in RAM) would let the fallback
# PASS a contains needle sitting in the drained middle that the
# engine FAILs, and a not_contains gate over a truncated stream
# is unverifiable in both.
_BUILTIN_CAPTURE_CAP = 16 * 1024 * 1024
_BUILTIN_TAIL_CAP = 8192

# ANSI string payloads / SGR conceal, as checks._visible_stream_
# text: invisible output earns no positive contains here either.
_STRING_SEQ_RE = re.compile(
    r"(?:\x1b[\]PX^_]|\u0090|\u0098|\u009d|\u009e|\u009f)"
    r"(?:[^\x07\x1b\u009c]*(?:\x1b(?!\x5c)"
    r"[^\x07\x1b\u009c]*)*)"
    r"(?:\x07|\x1b\\|\u009c|$)")
_SGR_SEQ_RE = re.compile(r"(?:\x1b\[|\u009b)(?P<sgr>[0-9;:]*)m")
# Dynamic-colour OSC (palette redefine 4, default fg/bg
# 10/11, resets 104/110/111): setting the terminal background
# to the foreground's colour hides text exactly like an
# equal SGR fg/bg pair, so these payloads are parsed, not
# just stripped with the other string sequences.
_DYN_OSC_RE = re.compile(
    r"(?:\x1b\]|\u009d)"
    r"(?P<dyn>(?:4|10|11);[^\x07\x1b\u009c]*"
    r"|(?:104|110|111)(?:;[^\x07\x1b\u009c]*)?)"
    r"(?:\x07|\x1b\\|\u009c)")
# One token scan, in stream order: building a token list from
# two finditer passes and sorting it made a flood of colour
# sequences (a megabyte of ESC[31m from a chatty runner, or a
# hostile command) cost seconds of judging after the command
# had already finished, unbounded by its timeout. RIS
# (ESC c, full reset) is a token too: it clears conceal and
# colours, and stays in the output as a splitter (it also
# clears the screen, which summary parsing judges).
_VISIBLE_TOKEN_RE = re.compile(
    _DYN_OSC_RE.pattern + "|" + _STRING_SEQ_RE.pattern + "|"
    + _SGR_SEQ_RE.pattern + r"|(?P<ris>\x1bc)")
# SGR components that can hide text: conceal (8), or a
# foreground and a background that could be equal. When none
# can hide, every token is simply stripped at C speed instead
# of a Python step per sequence. Palette operands can false-
# positive here; that only costs the slow path, never a verdict.
_SGR_CONCEAL_RE = re.compile(
    r"(?:\x1b\[|\u009b)(?:[0-9;:]*;)?0*8(?:;|:|m)")
_SGR_FG_RE = re.compile(
    r"(?:\x1b\[|\u009b)(?:[0-9;:]*;)?"
    r"(?:0*(?:3[0-9]|38|9[0-7]))(?:;|:|m)")
_SGR_BG_RE = re.compile(
    r"(?:\x1b\[|\u009b)(?:[0-9;:]*;)?"
    r"(?:0*(?:4[0-9]|48|10[0-7]))(?:;|:|m)")



# X11 colour names an OSC dynamic-colour spec may carry, at
# their exact RGB values (the names terminals resolve).
_X11_COLOURS = {
    "black": (0, 0, 0), "red": (255, 0, 0),
    "green": (0, 255, 0), "blue": (0, 0, 255),
    "yellow": (255, 255, 0), "cyan": (0, 255, 255),
    "magenta": (255, 0, 255), "white": (255, 255, 255),
    "gray": (190, 190, 190), "grey": (190, 190, 190),
    "orange": (255, 165, 0), "purple": (160, 32, 240),
    "pink": (255, 192, 203), "brown": (165, 42, 42),
}


def _osc_colour(spec: str):
    """RGB tuple for an OSC colour spec, or None.

    rgb:r/g/b (1-4 hex digits per component, scaled),
    rgbi:r/g/b (0-1 floats), #rgb..#rrrrggggbbbb, and the
    common X11 names. A query ("?") or unknown spec is None:
    it changes nothing the model can judge."""
    spec = spec.strip().lower()
    if spec in _X11_COLOURS:
        return ("rgb",) + tuple(str(v) for v in _X11_COLOURS[spec])
    if spec.startswith("#"):
        digits = spec[1:]
        if len(digits) in (3, 6, 9, 12) and all(
                ch in "0123456789abcdef" for ch in digits):
            step = len(digits) // 3
            top = 16 ** step - 1
            return ("rgb",) + tuple(
                str(round(int(digits[i * step:(i + 1) * step], 16)
                          * 255 / top)) for i in range(3))
        return None
    for prefix, scale in (("rgb:", None), ("rgbi:", 255)):
        if spec.startswith(prefix):
            parts = spec[len(prefix):].split("/")
            if len(parts) != 3:
                return None
            values = []
            for part in parts:
                try:
                    if scale is None:
                        if not part or len(part) > 4 or any(
                                ch not in "0123456789abcdef"
                                for ch in part):
                            return None
                        top = 16 ** len(part) - 1
                        values.append(
                            str(round(int(part, 16) * 255 / top)))
                    else:
                        values.append(str(max(0, min(
                            255, round(float(part) * scale)))))
                except ValueError:
                    return None
            return ("rgb",) + tuple(values)
    return None


def _resolve_colour(colour, palette: dict):
    """Comparable key for an explicit colour.

    Palette indices 16-255 have exact RGB definitions (the
    6x6x6 cube and the grey ramp), so ESC[38;5;196m on
    ESC[48;2;255;0;0m is red on red, invisible, however the
    two sides spell it. Indices 0-15 are theme colours and
    stay palette keys (a theme's red need not be #ff0000),
    unless an OSC 4 redefinition pinned the index to an
    exact RGB. RGB components clamp to 255 as terminals do;
    digit runs too long for int() never reach it."""
    if colour is None:
        return None
    kind, values = colour[0], colour[1:]
    if kind == "rgb":
        clamped = []
        for value in values:
            stripped = value.lstrip("0")
            clamped.append(
                "255" if len(stripped) > 3 else
                str(min(255, int(stripped or "0"))))
        return ("rgb",) + tuple(clamped)
    index = values[0].lstrip("0") or "0"
    if len(index) > 3:
        return colour
    number = int(index)
    if number in palette:
        return palette[number]
    if 16 <= number <= 231:
        levels = (0, 95, 135, 175, 215, 255)
        number -= 16
        return ("rgb", str(levels[number // 36]),
                str(levels[(number // 6) % 6]),
                str(levels[number % 6]))
    if 232 <= number <= 255:
        grey = str(8 + 10 * (number - 232))
        return ("rgb", grey, grey, grey)
    return ("pal", index)

def _visible_stream_text(text: str) -> str:
    """Stream text a reviewer could actually see: ANSI string
    payloads, SGR-concealed (ESC[8m ... ESC[28m) spans, and
    spans whose foreground equals their background removed;
    SGR sequences themselves are zero-width and go too.
    Equality is judged on resolved colours: palette cube/grey
    indices against RGB spellings (38;5;196 on 48;2;255;0;0),
    OSC 4 palette redefinitions, OSC 10/11 dynamic default
    fg/bg against either side, and reverse video swapping
    the pair. RIS (ESC c) resets conceal/colours/defaults
    and stays as a splitter. Everything else (erase/cursor
    CSI included, as a splitter) is kept. Positive contains
    and test-count parsing judge this view; forbidden
    searches keep the raw views too, where matching
    invisible text can only fail safe."""
    if "\x1b" not in text and not any(
            ch in text for ch in "\u0090\u0098\u009b\u009d\u009e\u009f"):
        return text
    if not _SGR_CONCEAL_RE.search(text) and not (
            _SGR_FG_RE.search(text) and _SGR_BG_RE.search(text)) \
            and not _DYN_OSC_RE.search(text) \
            and "\x1bc" not in text:
        return _VISIBLE_TOKEN_RE.sub("", text)
    out, pos = [], 0
    concealed = False
    fg = bg = None  # explicit colour keys; None = terminal default
    dyn_fg = dyn_bg = None  # OSC 10/11 defaults, resolved keys
    palette: dict = {}  # OSC 4 index -> resolved RGB key
    reverse = False
    hidden = False
    append = out.append

    def refresh():
        nonlocal hidden
        eff_fg = _resolve_colour(fg, palette) \
            if fg is not None else dyn_fg
        eff_bg = _resolve_colour(bg, palette) \
            if bg is not None else dyn_bg
        if reverse:
            eff_fg, eff_bg = eff_bg, eff_fg
        hidden = concealed or (
            eff_fg is not None and eff_fg == eff_bg)

    for match in _VISIBLE_TOKEN_RE.finditer(text):
        if not hidden and match.start() > pos:
            append(text[pos:match.start()])
        pos = match.end()
        if match.group("ris") is not None:
            concealed = reverse = False
            fg = bg = dyn_fg = dyn_bg = None
            palette = {}
            refresh()
            append("\x1bc")  # splitter; screen judge clears on it
            continue
        dyn = match.group("dyn")
        if dyn is not None:
            code, _, rest = dyn.partition(";")
            specs = rest.split(";")
            if code == "4":
                # Pairs of index;colour; a query pair ("?")
                # pins nothing.
                for i in range(0, len(specs) - 1, 2):
                    index = specs[i].strip().lstrip("0") or "0"
                    colour = _osc_colour(specs[i + 1])
                    if colour is not None and index.isdigit() \
                            and len(index) <= 3:
                        palette[int(index)] = _resolve_colour(
                            colour, {})
            elif code == "104":
                if not rest.strip():
                    palette = {}
                else:
                    for spec in specs:
                        index = spec.strip().lstrip("0") or "0"
                        if index.isdigit() and len(index) <= 3:
                            palette.pop(int(index), None)
            elif code == "10":
                # Further specs set bg, then cursor colour.
                colour = _osc_colour(specs[0]) if specs else None
                if colour is not None:
                    dyn_fg = _resolve_colour(colour, {})
                if len(specs) > 1:
                    colour = _osc_colour(specs[1])
                    if colour is not None:
                        dyn_bg = _resolve_colour(colour, {})
            elif code == "11":
                colour = _osc_colour(specs[0]) if specs else None
                if colour is not None:
                    dyn_bg = _resolve_colour(colour, {})
            elif code == "110":
                dyn_fg = None
            elif code == "111":
                dyn_bg = None
            refresh()
            continue
        params = match.group("sgr")
        if params is None:
            continue  # string payload: never visible
        if params == "8":
            concealed = True
            refresh()
            continue
        if params == "28":
            concealed = False
            refresh()
            continue
        if params in ("0", ""):
            concealed = reverse = False
            fg = bg = None
            refresh()
            continue
        parts = params.split(";") if params else [""]
        index = 0
        while index < len(parts):
            part = parts[index]
            head = part.split(":", 1)[0]
            # Only small codes are judged, so a huge digit run
            # needs no int() -- int() past 4300 digits raised
            # ValueError and crashed the check on a command
            # printing ESC[<5000 digits>m. Leading zeros still
            # count ("0008" conceals).
            stripped = head.lstrip("0")
            code = int(stripped) if head.isdigit() \
                and 0 < len(stripped) <= 3 else \
                -1 if len(stripped) > 3 and head.isdigit() else 0
            if code in (38, 48, 58):
                colour = None
                if ":" in part:
                    sub = part.split(":")[1:]
                    if len(sub) >= 2 and sub[0] == "5":
                        colour = ("pal", sub[1].lstrip("0") or "0")
                    elif len(sub) >= 4 and sub[0] == "2":
                        # 38:2:r:g:b, or 38:2::r:g:b /
                        # 38:2:<space>:r:g:b with a colour
                        # space id before the components.
                        rgb = sub[-3:]
                        colour = ("rgb",) + tuple(
                            v.lstrip("0") or "0" for v in rgb)
                else:
                    nxt = parts[index + 1] \
                        if index + 1 < len(parts) else ""
                    if nxt == "5" and index + 2 < len(parts):
                        colour = ("pal",
                                  parts[index + 2].lstrip("0")
                                  or "0")
                        index += 2
                    elif nxt == "2" and index + 4 < len(parts):
                        colour = ("rgb",) + tuple(
                            v.lstrip("0") or "0"
                            for v in parts[index + 2:index + 5])
                        index += 4
                    elif nxt in ("2", "5"):
                        index += 1
                if code == 38:
                    fg = colour
                elif code == 48:
                    bg = colour
                index += 1
                continue
            if code == 8:
                concealed = True
            elif code == 28:
                concealed = False
            elif code == 7:
                reverse = True
            elif code == 27:
                reverse = False
            elif code == 0:
                concealed = reverse = False
                fg = bg = None
            elif 30 <= code <= 37:
                fg = ("pal", str(code - 30))
            elif 90 <= code <= 97:
                fg = ("pal", str(code - 82))
            elif code == 39:
                fg = None
            elif 40 <= code <= 47:
                bg = ("pal", str(code - 40))
            elif 100 <= code <= 107:
                bg = ("pal", str(code - 92))
            elif code == 49:
                bg = None
            index += 1
        refresh()
    if not hidden and pos < len(text):
        append(text[pos:])
    return "".join(out)


def _stream_contains(haystacks, needle: str,
                     forbidden: bool = False, _cache=None) -> bool:
    """stdout/stderr_contains search over head and tail text.

    Normalized match (NFC, LF line endings, SGR colour codes
    removed) over the VISIBLE stream (_visible_stream_text), so
    CRLF output, decomposed unicode, and per-word colouring
    ("\\x1b[32m5\\x1b[0m passed") verify against the needle a
    human read on screen, while a needle hiding in an OSC title,
    a hyperlink target, a DCS/APC payload, or under SGR conceal
    earns nothing. The tail is searched too: a needle in the
    stream's actual ending was printed, even when the searched
    head hit the capture cap. Forbidden needles
    (stdout/stderr_not_contains) use the full forbidden fold,
    like every other not_contains: a homoglyph, erase-split, or
    hyperlink-split "TODO" printed by a command is still TODO.
    `_cache` (one dict per haystack set, from the caller) memoizes
    the normalized haystack views: rebuilding them per needle
    made 20 forbidden needles over 2MB of non-ASCII output take
    ~53s of judging after the command had already finished."""
    if forbidden:
        for text in haystacks:
            if needle in text:
                return True
        variants = _forbidden_norms(needle)
        if not any(variant.strip() for variant in variants):
            return False
        fold_ws = any(" " in variant for variant in variants)

        def haystack(text):
            if _cache is None:
                return _forbidden_haystack(text, fold_ws=fold_ws)
            key = (id(text), True, fold_ws)
            if key not in _cache:
                _cache[key] = _forbidden_haystack(
                    text, fold_ws=fold_ws)
            return _cache[key]

        return any(variant in haystack(text)
                   for text in haystacks for variant in variants)
    variants = _search_norms(_visible_stream_text(needle))
    if not any(variant.strip() for variant in variants):
        return False

    def haystack_variants(text):
        if _cache is None:
            return _search_norms(_visible_stream_text(text))
        key = (id(text), False, False)
        if key not in _cache:
            _cache[key] = _search_norms(_visible_stream_text(text))
        return _cache[key]

    return any(variant in haystack_variant
               for text in haystacks
               for variant in variants
               for haystack_variant in haystack_variants(text))


def _finite_number(value) -> bool:
    # NaN bounds compare False both ways, so a NaN min/max PASSed
    # every size in the builtin while the engine rejects the claim
    # outright; bools are not numbers here either.
    return isinstance(value, (int, float)) \
        and not isinstance(value, bool) and math.isfinite(value)


def _check_file(c: dict) -> tuple[bool, str]:
    path = c.get("path")
    if not isinstance(path, str) or not path:
        # An int path is a file descriptor to os.path/open: fd 0
        # is the MCP protocol channel, never evidence.
        return False, f"path must be a non-empty string, got {path!r}"
    if "exists" in c and not isinstance(c["exists"], bool):
        return False, f"exists must be a boolean, got {c['exists']!r}"
    for field_name in ("min_bytes", "max_bytes"):
        value = c.get(field_name)
        if value is not None and (isinstance(value, bool)
                                  or not isinstance(value, int)
                                  or value < 0):
            # Engine: integer >= 0. min_bytes: 1.5 PASSed here
            # while claim validation rejects it.
            return False, (f"{field_name} must be an integer "
                           f">= 0, got {value!r}")
    if c.get("exists") is False:
        # Absence means NOTHING at the path (engine semantics):
        # isfile() PASSed exists:false over a directory, a FIFO,
        # or a broken symlink left where the artifact should be gone.
        # And absence proves absence only: combined sha256 /
        # contains / size bounds were silently dropped on a
        # missing file, exactly as in the engine.
        combined = [f for f in ("min_bytes", "max_bytes", "sha256",
                                "contains", "not_contains")
                    if c.get(f) is not None]
        if combined:
            return False, (f"exists: false cannot combine with "
                           f"{'/'.join(combined)} (an absent file "
                           f"has no size, hash, or content to prove)")
        present = os.path.lexists(path)
        return (not present,
                f"{path} exists but claim says it should not"
                if present else f"{path} absent as claimed")
    if not os.path.isfile(path):
        return False, f"missing: {path}"
    stat_size = os.path.getsize(path)
    # Size is bytes actually read, not st_size: procfs stats 0
    # over real content (max_bytes: 0 PASSed), sysfs stats 4096
    # over a few bytes. But an unclaimed read of a huge file is
    # a hang (sparse 1TB), so above the engine's 256MB
    # identity-hash cap with no sha256 claimed, judge by stat.
    size, sha = stat_size, None
    if c.get("sha256") is not None \
            or stat_size <= 256 * 1024 * 1024:
        digest = hashlib.sha256()
        size = 0
        try:
            with open(path, "rb") as fh:
                for chunk in iter(lambda: fh.read(1 << 20), b""):
                    digest.update(chunk)
                    size += len(chunk)
        except OSError as exc:
            return False, (f"{path} exists but cannot be read "
                           f"({type(exc).__name__}: "
                           f"{exc.strerror or exc})")
        sha = digest.hexdigest()
    if size == 0 and c.get("min_bytes") != 0:
        return False, f"{path} is empty (0 bytes)"
    if c.get("min_bytes") is not None and size < c["min_bytes"]:
        return False, f"{path} is {size} bytes, want >= {c['min_bytes']}"
    if c.get("max_bytes") is not None and size > c["max_bytes"]:
        return False, f"{path} is {size} bytes, want <= {c['max_bytes']}"
    if c.get("sha256") is not None:
        if not re.fullmatch(r"[0-9a-fA-F]{64}", str(c["sha256"])):
            return False, f"sha256 {c['sha256']!r} is not 64 hex chars"
        if sha != str(c["sha256"]).lower():
            return False, f"sha256 {sha} != claimed {c['sha256']}"
    if c.get("contains") is not None \
            or c.get("not_contains") is not None:
        # Stream the whole file DECODED and search-normalized,
        # exactly as the engine: raw-byte search let a UTF-16
        # file, a CRLF line ending, a decomposed accent, or a
        # zero-width split carry a forbidden needle straight past
        # not_contains (builtin PASS where the engine FAILs).
        wanted = [n for n in _needles(c.get("contains"))
                  if isinstance(n, str)]
        banned = [n for n in _needles(c.get("not_contains"))
                  if isinstance(n, str)]
        failures = [f"trivial needle {n!r}"
                    for n in _needles(c.get("contains"))
                    if not isinstance(n, str)
                    or not _search_norm(n).strip()]
        failures += [f"trivial needle {n!r}"
                     for n in _needles(c.get("not_contains"))
                     if not isinstance(n, str)
                     or not _forbidden_norm(n).strip()]
        failures += [f"{f} is an empty list; it asserts nothing"
                     for f in ("contains", "not_contains")
                     if isinstance(c.get(f), list) and not c[f]]
        failures += [f"{f} lists {len(c[f])} needles, over the "
                     f"1000 cap; split the assertion across checks"
                     for f in ("contains", "not_contains")
                     if isinstance(c.get(f), list)
                     and len(c[f]) > 1000]
        if failures:
            return False, "; ".join(failures)
        wanted_norm = {n: _search_norms(n) for n in wanted}
        banned_norm = {n: _forbidden_norms(n) for n in banned}
        overlap = max(
            (len(variant) + variant.count("\n")
             for variants in list(wanted_norm.values())
             + list(banned_norm.values())
             for variant in variants),
            default=1) + 64
        found_wanted, found_banned = set(), set()
        tail = forbidden_tail = ""
        # Two statefully-stripped views, as the engine: contains
        # strips only SGR, forbidden strips every ANSI sequence
        # and control splitter; an escape split across chunks or
        # an unbounded run of them inside a needle cannot hide it.
        sgr_stripper = _AnsiStripper(sgr_only=True)
        ansi_stripper = _AnsiStripper() if banned_norm else None
        with open(path, "rb") as fh:
            first = fh.read(1 << 20)
            encoding = "utf-8"
            for bom, enc in ((b"\xff\xfe\x00\x00", "utf-32"),
                             (b"\x00\x00\xfe\xff", "utf-32"),
                             (b"\xff\xfe", "utf-16"),
                             (b"\xfe\xff", "utf-16"),
                             (b"\xef\xbb\xbf", "utf-8-sig")):
                if first.startswith(bom):
                    encoding = enc
                    break
            decoder = codecs.getincrementaldecoder(encoding)(
                errors="replace")
            fold_ws = any(" " in variant
                          for variants in banned_norm.values()
                          for variant in variants)
            bidi_stack = []

            def scan(raw_window, forbidden_raw, in_rlo=False):
                window = _search_norm(raw_window)
                logical_window = _logical_norm(raw_window) \
                    if "\u202d" in raw_window \
                    or "\u202e" in raw_window else None
                for needle, variants in wanted_norm.items():
                    if any(variant in window
                           or (logical_window is not None
                               and variant in logical_window)
                           for variant in variants):
                        found_wanted.add(needle)
                if in_rlo and "\u202e" not in raw_window:
                    # RLO segment opened before the overlap tail:
                    # the window holds it in logical order, so a
                    # needle inside it appears reversed (engine
                    # parity; see checks._file_contains_failures).
                    portion = re.split("[\u202c\n]", raw_window,
                                       maxsplit=1)[0]
                    logical = _search_norm(portion)
                    for needle, variants in wanted_norm.items():
                        if any(variant[::-1] in logical
                               for variant in variants):
                            found_wanted.add(needle)
                    if banned_norm:
                        folded = _forbidden_fold(logical, fold_ws)
                        for needle, variants in \
                                banned_norm.items():
                            if any(variant[::-1] in folded
                                   for variant in variants):
                                found_banned.add(needle)
                if banned_norm:
                    # Full fold even when the windows agree: it
                    # carries the dehyphenated view the plain
                    # lookalike fold lacks.
                    views = _forbidden_fold(window, fold_ws)
                    if forbidden_raw != raw_window:
                        views += "\u200b" + _forbidden_fold(
                            _search_norm(forbidden_raw), fold_ws)
                    # Logical-order view, as checks.
                    for raw in (raw_window,) \
                            if forbidden_raw == raw_window \
                            else (raw_window, forbidden_raw):
                        if "\u202d" in raw or "\u202e" in raw:
                            views += "\u200b" + _forbidden_fold(
                                _logical_norm(raw), fold_ws)
                    for needle, variants in banned_norm.items():
                        if any(variant in views
                               for variant in variants):
                            found_banned.add(needle)

            def make_tail(raw_window, forbidden=False):
                window = raw_window
                if not window.isascii():
                    window = _BIDI_RUN_RE.sub(
                        lambda match: match.group()[-1],
                        _INVISIBLE_TAIL_RE.sub("", window))
                    window = re.sub("\u00ad+", "\u00ad", window)
                # Soft-hyphen break indent collapse, as checks.
                if "\u00ad" in window:
                    window = re.sub(
                        "(\u00ad[^\\S" + _BREAK_CLASS + "]*["
                        + _BREAK_CLASS + "])[^\\S"
                        + _BREAK_CLASS + "]+", r"\1", window)
                    window = re.sub(
                        "\u00ad[^\\S" + _BREAK_CLASS
                        + "]+(?=[" + _BREAK_CLASS + "]|$)",
                        "\u00ad", window)
                if forbidden:
                    # Collapse an unbounded indent run after a
                    # hyphenated break, exactly as checks (the
                    # plain "-[ \t]*" form let a unicode hyphen
                    # or NBSP indent push the word's first half
                    # out of the overlap).
                    window = re.sub(
                        r"([-\u2010\u2011\u2212][^\S"
                        + _BREAK_CLASS + r"]*[" + _BREAK_CLASS
                        + r"])[^\S" + _BREAK_CLASS + r"]+",
                        r"\1", window)
                    window = re.sub(
                        r"[-\u2010\u2011\u2212][^\S"
                        + _BREAK_CLASS + r"]+(?=["
                        + _BREAK_CLASS + r"]|$)", "-", window)
                return window[-overlap:]

            chunk = first
            while chunk:
                decoded = decoder.decode(chunk)
                raw_window = tail + sgr_stripper.feed(decoded)
                forbidden_raw = forbidden_tail + (
                    ansi_stripper.feed(decoded)
                    if ansi_stripper is not None else "")
                scan(raw_window, forbidden_raw,
                     in_rlo=bool(bidi_stack)
                     and bidi_stack[-1] == "\u202e")
                if bidi_stack or "\u202d" in decoded \
                        or "\u202e" in decoded:
                    for match in _BIDI_SPECIAL_RE.finditer(decoded):
                        char = match.group()
                        if char in ("\u202d", "\u202e"):
                            bidi_stack.append(char)
                        else:
                            bidi_stack.clear()
                if len(found_wanted) == len(wanted_norm) \
                        and (not banned or found_banned):
                    break
                tail = make_tail(raw_window)
                forbidden_tail = make_tail(forbidden_raw,
                                           forbidden=True)
                chunk = fh.read(1 << 20)
            else:
                decoded = decoder.decode(b"", final=True)
                raw_window = tail + sgr_stripper.feed(decoded)
                forbidden_raw = forbidden_tail + (
                    ansi_stripper.feed(decoded)
                    if ansi_stripper is not None else "")
                scan(raw_window, forbidden_raw,
                     in_rlo=bool(bidi_stack)
                     and bidi_stack[-1] == "\u202e")
        failures = [f"{path} does not contain {n!r}"
                    for n in wanted if n not in found_wanted]
        failures += [f"{path} contains forbidden {n!r}"
                     for n in banned if n in found_banned]
        if failures:
            return False, "; ".join(failures)
    return True, f"{path} {size} bytes sha256:{sha[:16]}"


# Builtin command supervisor (Linux): the engine runs commands
# under a PR_SET_CHILD_SUBREAPER anchor so a setsid/double-fork
# daemon with scrubbed env and closed pipes reparents to the
# anchor and is terminated after the leader exits, instead of
# writing after a PASS (loop229). The builtin spawned the
# command directly, so that exact daemon escaped the fallback
# verdict. This anchor is the same shape, self-contained (the
# fallback must work when checks.py cannot be imported): it
# relays the leader pid/exit over a pipe, then terminates every
# remaining descendant -- rescanning while it waits, because a
# SIGTERM handler can spawn a fresh daemon as it dies -- and
# relays how many lingering processes it killed. SIGUSR1 from
# the parent forces the same cleanup when the leader ignores
# the timeout SIGTERM. Relay lines carry the spec-pipe auth
# token and the anchor is non-dumpable, as the engine: the
# command could otherwise reopen the relay pipe through
# /proc/<supervisor>/fd, forge an exit/error line, or flood
# the reader thread's buffer without limit. Elsewhere the
# direct spawn stands, like the engine's documented residual.
_BUILTIN_SUPERVISOR_SRC = r"""
import ctypes, json, os, signal, sys, time
spec_fd, relay_fd = int(sys.argv[1]), int(sys.argv[2])
orig_ppid = os.getppid()
try:
    _libc = ctypes.CDLL(None, use_errno=True)
    _libc.prctl(36, 1, 0, 0, 0)
    _libc.prctl(4, 0, 0, 0, 0)
except Exception:
    pass
force = []
for sig in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
    signal.signal(sig, signal.SIG_IGN)
signal.signal(signal.SIGUSR1, lambda *a: force.append(1))
os.set_inheritable(relay_fd, False)
AUTH = [None]

def relay(obj):
    if AUTH[0] is not None:
        obj = dict(obj, auth=AUTH[0])
    data = (json.dumps(obj) + "\n").encode()
    while data:
        data = data[os.write(relay_fd, data):]

chunks = []
while True:
    chunk = os.read(spec_fd, 65536)
    if not chunk:
        break
    chunks.append(chunk)
os.close(spec_fd)
spec = json.loads(b"".join(chunks))
AUTH[0] = spec.get("relay_auth")
saved_out, saved_err = os.dup(1), os.dup(2)
devnull = os.open(os.devnull, os.O_WRONLY)
os.dup2(devnull, 1)
os.dup2(devnull, 2)
child_pid = os.fork()
if child_pid == 0:
    try:
        for sig in (signal.SIGTERM, signal.SIGINT,
                    signal.SIGHUP, signal.SIGPIPE,
                    signal.SIGUSR1):
            signal.signal(sig, signal.SIG_DFL)
        devnull_r = os.open(os.devnull, os.O_RDONLY)
        os.dup2(devnull_r, 0)
        os.dup2(saved_out, 1)
        os.dup2(saved_err, 2)
        if spec["shell"]:
            os.execve("/bin/sh", ["/bin/sh", "-c", spec["argv"]],
                      spec["env"])
        else:
            os.execvpe(spec["argv"][0], spec["argv"], spec["env"])
    except BaseException as exc:
        try:
            relay({"error": [getattr(exc, "errno", None),
                             getattr(exc, "strerror", None)
                             or str(exc),
                             spec["argv"][0]
                             if not spec["shell"] else None]})
        except BaseException:
            pass
        os._exit(127)
os.close(saved_out)
os.close(saved_err)
relay({"pid": child_pid})
leader_exit = [None]

def reap():
    while True:
        try:
            pid, status = os.waitpid(-1, os.WNOHANG)
        except ChildProcessError:
            return
        if pid <= 0:
            return
        if pid == child_pid:
            leader_exit[0] = os.waitstatus_to_exitcode(status)

def descendants():
    ppid = {}
    state = {}
    try:
        names = os.listdir("/proc")
    except OSError:
        return set()
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open("/proc/" + name + "/stat", "rb") as fh:
                raw = fh.read()
            fields = raw[raw.rindex(b")") + 2:].split()
            ppid[int(name)] = int(fields[1])
            state[int(name)] = fields[0]
        except (OSError, ValueError, IndexError):
            continue
    mine = os.getpid()
    found = set()
    frontier = [mine]
    while frontier:
        parent = frontier.pop()
        for pid, parent_pid in ppid.items():
            if parent_pid == parent and pid not in found:
                found.add(pid)
                frontier.append(pid)
    return {pid for pid in found if state.get(pid) != b"Z"}

def cleanup(include_leader):
    killed = set()
    for sig, seconds in ((signal.SIGTERM, 1.0),
                         (signal.SIGKILL, 1.0)):
        deadline = time.time() + seconds
        while True:
            reap()
            targets = descendants()
            if not include_leader:
                targets.discard(child_pid)
            if not targets:
                return killed
            for pid in targets:
                try:
                    os.kill(pid, sig)
                    killed.add(pid)
                except OSError:
                    pass
            if time.time() >= deadline:
                break
            time.sleep(0.02)
    reap()
    return killed

while leader_exit[0] is None and not force:
    reap()
    if leader_exit[0] is not None or force:
        break
    if os.getppid() != orig_ppid:
        # Verifier died: the tree must not outlive it.
        cleanup(True)
        sys.exit(0)
    time.sleep(0.02)
lingering = cleanup(bool(force))
reap()
if leader_exit[0] is None:
    # Force path: the leader was in the cleanup set; give its
    # exit a bounded moment to land so the relay is honest.
    deadline = time.time() + 1.0
    while leader_exit[0] is None and time.time() < deadline:
        reap()
        time.sleep(0.02)
relay({"exit": leader_exit[0],
       "lingering": len(lingering - {child_pid})})
"""


def _spawn_builtin_command(argv, shell, cwd):
    """(proc, relay_state_or_None): supervised on Linux, else
    the direct spawn. Relay state collects {pid, exit, error,
    lingering} lines on a reader thread."""
    env = safe_env()
    if not (sys.platform.startswith("linux")
            and os.path.isdir("/proc") and sys.executable
            and not getattr(sys, "frozen", False)):
        return subprocess.Popen(
            argv, shell=shell, stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            cwd=cwd, env=env, start_new_session=True), None
    spec_r, spec_w = os.pipe()
    relay_r, relay_w = os.pipe()
    # The anchor's own environment must not be the command's:
    # a PYTHONHOME/PYTHONPATH meant for the command would break
    # (or hijack) the anchor. The command env travels in spec.
    anchor_env = {k: v for k, v in env.items()
                  if not k.startswith("PYTHON")}
    try:
        proc = subprocess.Popen(
            [sys.executable, "-I", "-S", "-c",
             _BUILTIN_SUPERVISOR_SRC, str(spec_r), str(relay_w)],
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, cwd=cwd, env=anchor_env,
            start_new_session=True, pass_fds=(spec_r, relay_w))
    except (OSError, ValueError):
        for fd in (spec_r, spec_w, relay_r, relay_w):
            try:
                os.close(fd)
            except OSError:
                pass
        raise
    os.close(spec_r)
    os.close(relay_w)
    relay_auth = os.urandom(16).hex()
    relay = {"pid": None, "exit": None, "error": None,
             "lingering": 0}
    spec = json.dumps(
        {"argv": argv, "shell": shell, "env": env,
         "relay_auth": relay_auth}).encode()
    try:
        while spec:
            spec = spec[os.write(spec_w, spec):]
    except OSError:
        pass  # anchor died before the spec landed; relay EOFs
    finally:
        os.close(spec_w)

    def read_relay():
        buf, discarding = b"", False
        try:
            while True:
                chunk = os.read(relay_r, 65536)
                if not chunk:
                    break
                if discarding:
                    cut = chunk.find(b"\n")
                    if cut == -1:
                        continue
                    discarding = False
                    chunk = chunk[cut + 1:]
                    if not chunk:
                        continue
                buf += chunk
                while b"\n" in buf:
                    line, buf = buf.split(b"\n", 1)
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(obj, dict) \
                            and obj.get("auth") == relay_auth:
                        for key in relay:
                            if key in obj:
                                relay[key] = obj[key]
                if len(buf) > 1048576:
                    # Flood fragment, not a relay line: drop it
                    # up to its newline (bounded memory).
                    buf, discarding = b"", True
        except OSError:
            pass
        finally:
            try:
                os.close(relay_r)
            except OSError:
                pass

    thread = threading.Thread(target=read_relay, daemon=True)
    thread.start()
    relay["thread"] = thread
    return proc, relay


def _check_command(c: dict) -> tuple[bool, str]:
    cmd = c.get("command")
    if isinstance(cmd, list):
        # Only the program name must be non-empty (engine parity:
        # an empty argument is legitimate argv); NUL anywhere is
        # not execve-able.
        if not cmd or not isinstance(cmd[0], str) or not cmd[0] \
                or any(not isinstance(x, str) or "\x00" in x
                       for x in cmd):
            return False, ("command list must start with a "
                           "non-empty program name and contain "
                           "only strings without NUL bytes")
        argv, shell = cmd, False
    elif isinstance(cmd, str) and cmd.strip() and "\x00" not in cmd:
        argv, shell = cmd, True
    else:
        return False, "command must be a non-empty string or list"
    timeout = c.get("timeout", 600)
    if not _finite_number(timeout) or timeout <= 0 \
            or timeout > 86400:
        # Engine cap: timeout: 1000000000 on a sleep parked a
        # worker effectively forever here, claim validation
        # rejects it there.
        return False, f"invalid timeout {timeout!r}"
    # Validate before executing: a malformed expect_exit/cwd used
    # to be discovered only after the command's side effects ran.
    want = c.get("expect_exit", 0)
    if isinstance(want, bool) or not isinstance(want, int) \
            or not -64 <= want <= 255:
        return False, (f"expect_exit must be an integer from "
                       f"-64 to 255, got {want!r}")
    if c.get("cwd") is not None and not isinstance(c["cwd"], str):
        return False, f"cwd must be a string, got {c['cwd']!r}"
    if c.get("cwd") and not os.path.isdir(c["cwd"]):
        kind = "is not a directory" if os.path.exists(c["cwd"]) \
            else "does not exist"
        return False, f"cwd {kind}: {c['cwd']}"
    # Needle type/shape validation BEFORE executing (claim
    # validation rejects these outright; a direct fallback claim
    # must not run the command first and discover them after, and
    # an empty list / invisible-only needle must not vacuously
    # PASS a not_contains gate).
    for field_name in ("stdout_contains", "stderr_contains",
                       "stdout_not_contains", "stderr_not_contains"):
        if field_name not in c:
            continue
        needles = _needles(c[field_name])
        if not needles:
            return False, f"{field_name} must not be empty"
        if len(needles) > 1000:
            return False, (f"{field_name} lists {len(needles)} "
                           f"needles, over the 1000 cap; split the "
                           f"assertion across checks")
        for needle in needles:
            if not isinstance(needle, str) or not (
                    _forbidden_norm(needle)
                    if field_name.endswith("not_contains")
                    else _search_norm(
                        _visible_stream_text(needle))).strip():
                return False, (f"invalid {field_name} needle "
                               f"{needle!r}: must be a non-empty "
                               f"string with visible characters")
    # safe_env: an empty PATH entry would let a stray ./tool in
    # the command's cwd shadow the real tool (see toolpath).
    # stdin is /dev/null, never inherited: fd 0 is the MCP protocol
    # channel, and a command reading stdin (cat) would consume
    # JSON-RPC frames meant for the server (engine does the same).
    # Capped head+tail capture with draining threads, mirroring
    # the engine: capture_output=True held a flooding command's
    # whole output in RAM and searched all of it, so the fallback
    # could PASS where the engine FAILs (needle in the drained
    # middle; not_contains over a truncated stream).
    try:
        proc, relay = _spawn_builtin_command(
            argv, shell, c.get("cwd") or None)
    except (OSError, ValueError) as exc:
        return False, f"command could not run: {exc}"
    sinks = {name: {"data": bytearray(), "tail": bytearray(),
                    "total": 0, "truncated": False,
                    "lock": threading.Lock()}
             for name in ("stdout", "stderr")}

    def drain(stream, sink):
        read = getattr(stream, "read1", stream.read)
        try:
            while True:
                chunk = read(65536)
                if not chunk:
                    break
                with sink["lock"]:
                    sink["total"] += len(chunk)
                    room = _BUILTIN_CAPTURE_CAP - len(sink["data"])
                    if room > 0:
                        sink["data"] += chunk[:room]
                    if len(chunk) > room:
                        sink["truncated"] = True
                    sink["tail"] += chunk
                    if len(sink["tail"]) > _BUILTIN_TAIL_CAP:
                        del sink["tail"][:-_BUILTIN_TAIL_CAP]
        except (OSError, ValueError):
            pass

    threads = [threading.Thread(target=drain, daemon=True,
                                 args=(getattr(proc, name), sinks[name]))
               for name in sinks]
    for thread in threads:
        thread.start()

    def kill_tree():
        try:
            if os.name == "posix":
                os.killpg(proc.pid, 9)
            else:
                proc.kill()
        except (OSError, ProcessLookupError):
            pass

    try:
        proc.wait(timeout=timeout)
    except subprocess.TimeoutExpired:
        if relay is None:
            kill_tree()
            proc.wait()
        else:
            # TERM the group (the anchor ignores it and stays
            # to clean up adopted daemons); if the leader
            # shrugs that off, SIGUSR1 forces the anchor's
            # tree cleanup. SIGKILLing the group first would
            # orphan a setsid daemon to init -- the escape
            # the anchor exists to close.
            try:
                os.killpg(proc.pid, 15)
            except OSError:
                pass
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                try:
                    import signal as _signal
                    os.kill(proc.pid, _signal.SIGUSR1)
                except OSError:
                    pass
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    kill_tree()
                    proc.wait()
        for thread in threads:
            thread.join(timeout=2)
        return False, f"command timed out after {timeout}s"
    if relay is not None:
        relay["thread"].join(timeout=2)
        if relay.get("error"):
            errno, strerror, filename = relay["error"]
            shown = (f"[Errno {errno}] {strerror}: {filename!r}"
                     if filename else str(strerror))
            for thread in threads:
                thread.join(timeout=2)
            return False, f"command could not run: {shown}"
    returncode = relay["exit"] if relay is not None \
        and relay.get("exit") is not None else proc.returncode
    lingering = relay.get("lingering", 0) if relay else 0
    lingering_note = (
        f"; killed {lingering} lingering background "
        f"process(es) after the command exited"
        if lingering else "")
    # Anything backgrounded must not hold the pipes (and the
    # verdict) hostage after the leader exited.
    for thread in threads:
        thread.join(timeout=2)
    if relay is None and any(thread.is_alive()
                             for thread in threads):
        # Direct spawn only: under the supervisor the anchor
        # already terminated every descendant before exiting,
        # and its process group id may since have been reused.
        kill_tree()
        for thread in threads:
            thread.join(timeout=2)
    snapshot = {}
    for name, sink in sinks.items():
        with sink["lock"]:
            snapshot[name] = (bytes(sink["data"]), bytes(sink["tail"]),
                              sink["total"], sink["truncated"])
    texts = {name: snap[0].decode("utf-8", "replace")
             for name, snap in snapshot.items()}
    tails = {name: snap[1].decode("utf-8", "replace")
             for name, snap in snapshot.items()}
    if returncode != want:
        tail = (tails["stderr"] or tails["stdout"]) \
            .strip().splitlines()[-3:]
        return False, f"`{cmd}` exit {returncode}, want {want}: " \
                      + " | ".join(tail) + lingering_note
    failures = []
    for stream_name in ("stdout", "stderr"):
        searched = (texts[stream_name], tails[stream_name])
        truncated = snapshot[stream_name][3]
        total = snapshot[stream_name][2]
        stream_cache: dict = {}
        for needle in _needles(c.get(f"{stream_name}_contains")):
            if not _stream_contains(searched, needle,
                                    _cache=stream_cache):
                note = (f" (searched first "
                        f"{_BUILTIN_CAPTURE_CAP // (1024 * 1024)}MB "
                        f"and last {_BUILTIN_TAIL_CAP // 1024}KB "
                        f"tail of {total} bytes)"
                        if truncated else "")
                failures.append(
                    f"{stream_name} does not contain {needle!r}{note}")
        for needle in _needles(c.get(f"{stream_name}_not_contains")):
            if _stream_contains(searched, needle, forbidden=True,
                                _cache=stream_cache):
                failures.append(
                    f"{stream_name} contains forbidden {needle!r}")
            elif truncated:
                # Absence from the searched head+tail is not
                # absence from the stream: fail unverifiable,
                # never PASS on a prefix (engine parity).
                failures.append(
                    f"{stream_name}_not_contains {needle!r} cannot "
                    f"be verified: {stream_name} was truncated "
                    f"({total} bytes, searched first "
                    f"{_BUILTIN_CAPTURE_CAP // (1024 * 1024)}MB and "
                    f"last {_BUILTIN_TAIL_CAP // 1024}KB tail); "
                    f"reduce the output (quiet flags) so the whole "
                    f"stream is searched")
    if failures:
        return False, "; ".join(failures) + lingering_note
    return True, f"`{cmd}` exit {returncode}{lingering_note}"


def _check_text(c: dict) -> tuple[bool, str]:
    if not isinstance(c.get("path"), str) or not c["path"]:
        return False, "inline 'text' is not evidence; use 'path' (string)"
    if c.get("min_length") is not None and (
            isinstance(c["min_length"], bool)
            or not isinstance(c["min_length"], int)
            or c["min_length"] < 0):
        return False, (f"min_length must be an integer >= 0, "
                       f"got {c['min_length']!r}")
    if c.get("regex") is not None \
            and not isinstance(c["regex"], str):
        return False, f"regex must be a string, got {c['regex']!r}"
    if not os.path.isfile(c["path"]):
        return False, f"missing: {c['path']}"
    with open(c["path"], "rb") as fh:
        raw = fh.read(16 * 1024 * 1024 + 1)
    truncated = len(raw) > 16 * 1024 * 1024
    raw = raw[:16 * 1024 * 1024]
    # BOM-honouring decode, as the engine: a UTF-16 file must
    # not read as mojibake that hides a forbidden needle.
    encoding = "utf-8"
    for bom, enc in ((b"\xff\xfe\x00\x00", "utf-32"),
                     (b"\x00\x00\xfe\xff", "utf-32"),
                     (b"\xff\xfe", "utf-16"),
                     (b"\xfe\xff", "utf-16"),
                     (b"\xef\xbb\xbf", "utf-8-sig")):
        if raw.startswith(bom):
            encoding = enc
            break
    text = raw.decode(encoding, errors="replace")
    failures = _needle_failures(text, c, c["path"])
    # Binary/encoding honesty, as the engine: binary magic, NUL
    # bytes outside a UTF-16/32 BOM, and bytes that do not
    # strictly decode are not a text deliverable (a BOM-less
    # UTF-16 file hid a forbidden needle; latin-1 hid a
    # non-ASCII one). The builtin reads a 16MB prefix; a
    # truncated file's tail is unverifiable here, so it fails
    # closed rather than PASS what the engine might FAIL.
    for magic, kind in ((b"%PDF-", "PDF"), (b"PK\x03\x04", "zip"),
                        (b"\x89PNG\r\n\x1a\n", "PNG"),
                        (b"\xff\xd8\xff", "JPEG"),
                        (b"GIF87a", "GIF"), (b"GIF89a", "GIF")):
        if raw.startswith(magic):
            failures.append(
                f"{c['path']} has binary content ({kind} magic); "
                f"it is not a text deliverable")
            break
    if encoding in ("utf-8", "utf-8-sig") and b"\x00" in raw:
        failures.append(
            f"{c['path']} contains NUL bytes (binary content, "
            f"or UTF-16/32 without a BOM); not plain text")
    try:
        # Incremental without final=True: a multibyte character
        # cut by the 16MB prefix is buffered, not an error.
        codecs.getincrementaldecoder(encoding)(
            errors="strict").decode(raw)
    except UnicodeDecodeError as exc:
        failures.append(
            f"{c['path']} is not valid {encoding} text: {exc}; "
            f"convert it to UTF-8")
    if truncated:
        failures.append(
            "file over 16MB; the builtin verifier cannot verify "
            "the unread tail is text (the engine streams it)")
    if truncated and c.get("not_contains"):
        failures.append("file over 16MB; not_contains cannot be "
                        "verified over the unread tail")
    if not truncated and not _has_visible_content(text) \
            and c.get("min_length") != 0:
        failures.append("text file has no visible content "
                        "(empty, whitespace-only, or invisible "
                        "characters only)")
    if failures:
        return False, "; ".join(failures)
    if c.get("regex"):
        # Isolated with a timeout: catastrophic patterns must FAIL,
        # not hang the MCP server. Search-normalized haystack
        # like the engine (NFC, LF endings, invisible chars
        # removed), and a match of only whitespace/invisible
        # characters proves nothing.
        pattern = unicodedata.normalize("NFC", str(c["regex"]))
        haystack = _search_norm(text)
        try:
            proc = subprocess.run(
                [sys.executable, "-c",
                 "import json,re,sys,unicodedata;"
                 "p,t=json.load(sys.stdin);"
                 "m=re.search(p,t,re.M);"
                 # ANSI-only match proves nothing (as engine).
                 "g=re.sub(r'\\x1b(?:\\[[0-?]*[ -/]*[@-~]"
                 "|\\][^\\x07\\x1b]*(?:\\x07|\\x1b\\\\)"
                 "|[PX^_][^\\x1b]*\\x1b\\\\|[ -/]+[0-~]"
                 "|[@-Z\\\\-_0-9=<>c])','',m.group()) if m else '';"
                 "v=bool(m) and any(not ch.isspace() and ch not in"
                 " '\\u115f\\u1160\\u2800\\u3164\\uffa0' and"
                 " unicodedata.category(ch) not in"
                 " ('Mn','Me','Mc','Cf','Cc','Co','Cn','Cs')"
                 " for ch in g);"
                 "print(2 if v else 1 if m else 0)"],
                input=json.dumps([pattern, haystack]),
                capture_output=True, text=True, timeout=5,
                env=safe_env())
        except subprocess.TimeoutExpired:
            return False, (f"regex {c['regex']!r} did not finish "
                           f"within 5s (catastrophic backtracking?)")
        if proc.returncode != 0 or proc.stdout.strip() == "0":
            return False, f"{c['path']} does not match /{c['regex']}/"
        if proc.stdout.strip() != "2":
            return False, (f"regex {c['regex']!r} matched only "
                           f"whitespace/invisible characters; it "
                           f"proves nothing")
    if c.get("min_length") is not None:
        length = _content_length(text)
        if length < c["min_length"] and not truncated:
            return False, (f"text content length {length} < min "
                           f"{c['min_length']}")
        if length < c["min_length"] and truncated:
            return False, ("file over 16MB; min_length cannot be "
                           "verified over the unread tail in the "
                           "builtin verifier")
    return True, f"{c['path']} text ok"


def _json_equal(a, b) -> bool:
    """Deep equality where bool never equals a number, any depth.
    Iterative, as checks: a 500-deep nested value crashed the
    builtin with RecursionError where the engine compared it."""
    stack = [(a, b)]
    seen = set()
    while stack:
        a, b = stack.pop()
        if isinstance(a, bool) or isinstance(b, bool):
            if not (isinstance(a, bool) and isinstance(b, bool)
                    and a == b):
                return False
            continue
        if (isinstance(a, float) and not math.isfinite(a)) \
                or (isinstance(b, float)
                    and not math.isfinite(b)):
            return False
        if isinstance(a, dict) and isinstance(b, dict):
            if a.keys() != b.keys():
                return False
            pair = (id(a), id(b))
            if pair not in seen:
                seen.add(pair)
                stack.extend((a[k], b[k]) for k in a)
            continue
        if isinstance(a, (list, tuple)) \
                and isinstance(b, (list, tuple)):
            if len(a) != len(b):
                return False
            pair = (id(a), id(b))
            if pair not in seen:
                seen.add(pair)
                stack.extend(zip(a, b))
            continue
        if type(a) is not type(b) and not (
                isinstance(a, (int, float))
                and isinstance(b, (int, float))):
            return False
        if a != b:
            return False
    return True


def _short_repr(value, limit: int = 200, _depth: int = 0) -> str:
    """repr() bounded in depth/items/length, as checks: a deep
    or huge json value crashed or flooded the builtin's verdict
    message with a full repr."""
    if isinstance(value, bool) or value is None \
            or isinstance(value, float):
        return repr(value)
    if isinstance(value, int):
        digits = int(value.bit_length() * 0.30103) + 1
        return (f"<{digits}-digit integer>" if digits > limit
                else repr(value))
    if isinstance(value, str):
        return (repr(value) if len(value) <= limit else
                repr(value[:limit])
                + f"...<+{len(value) - limit} chars>")
    if isinstance(value, (list, tuple)):
        if _depth > 6:
            return "[...]" if isinstance(value, list) else "(...)"
        parts = [_short_repr(item, 60, _depth + 1)
                 for item in value[:8]]
        more = (f", ...<+{len(value) - len(parts)} items>"
                if len(value) > len(parts) else "")
        close = "]" if isinstance(value, list) else ")"
        return ("[" if isinstance(value, list) else "(") \
            + ", ".join(parts) + more + close
    if isinstance(value, dict):
        if _depth > 6:
            return "{...}"
        items = list(value.items())[:8]
        parts = [f"{_short_repr(k, 60, _depth + 1)}: "
                 f"{_short_repr(v, 60, _depth + 1)}"
                 for k, v in items]
        more = (f", ...<+{len(value) - len(parts)} items>"
                if len(value) > len(parts) else "")
        return "{" + ", ".join(parts) + more + "}"
    return repr(value)[:limit]


def _loads_deep(text: str, **kwargs):
    """json.loads for legitimately deep documents/frames.

    On Python 3.10 the C scanner spends the Python recursion
    limit per nesting level, so a 2000-deep JSON array or a
    5000-deep _meta (legal JSON, a few KB) died with
    RecursionError; 3.12 parses both under a separate C limit.
    Raise the limit just for this parse, sized by an upper
    bound on nesting (every bracket char, strings included)
    and capped, then restore it."""
    estimate = text.count("[") + text.count("{")
    limit = sys.getrecursionlimit()
    wanted = min(estimate + 1000, 9000)
    if wanted <= limit:
        return json.loads(text, **kwargs)
    sys.setrecursionlimit(wanted)
    try:
        return json.loads(text, **kwargs)
    finally:
        sys.setrecursionlimit(limit)


def _check_json(c: dict) -> tuple[bool, str]:
    if not isinstance(c.get("path"), str) or not c["path"]:
        return False, "inline 'data' is not evidence; use 'path' (string)"
    if c.get("key") is not None and not isinstance(c["key"], str):
        return False, f"key must be a string, got {c['key']!r}"
    if "exists" in c and not isinstance(c["exists"], bool):
        return False, f"exists must be a boolean, got {c['exists']!r}"
    try:
        with open(c["path"], "rb") as fh:
            raw = fh.read(16 * 1024 * 1024 + 1)
        if len(raw) > 16 * 1024 * 1024:
            return False, f"{c['path']} over the 16MB verification cap"
        encoding = "utf-8"
        for bom, enc in ((b"\xff\xfe\x00\x00", "utf-32"),
                         (b"\x00\x00\xfe\xff", "utf-32"),
                         (b"\xff\xfe", "utf-16"),
                         (b"\xfe\xff", "utf-16"),
                         (b"\xef\xbb\xbf", "utf-8-sig")):
            if raw.startswith(bom):
                encoding = enc
                break
        text = raw.decode(encoding)  # strict: mojibake is not JSON

        def no_duplicates(pairs):
            obj = {}
            for name, val in pairs:
                if name in obj:
                    raise ValueError(f"duplicate key {name!r}")
                obj[name] = val
            return obj

        def finite_float(raw_num):
            val = float(raw_num)
            if not math.isfinite(val):
                raise ValueError(f"number {raw_num!r} is not finite")
            if val == 0.0 and any(
                    ch in "123456789" for ch in
                    raw_num.split("e")[0].split("E")[0]):
                raise ValueError(f"number {raw_num!r} underflows")
            from decimal import Decimal
            if Decimal(raw_num) != Decimal(repr(val)):
                # 1.0000000000000001 collapses to 1.0 (engine
                # parity): equals: 1 PASSed a distinct number.
                raise ValueError(
                    f"number {raw_num!r} loses precision as a "
                    f"float (reads as {val!r})")
            return val

        def no_constant(name):
            raise ValueError(f"{name} is not valid JSON")

        data = _loads_deep(
            text, object_pairs_hook=no_duplicates,
            parse_float=finite_float,
            parse_constant=no_constant)
        # Lone surrogates, as checks._loads_strict: Python/JS
        # keep "\ud800", Go replaces it, Rust rejects it --
        # consumers disagree on the value, so it proves
        # nothing. A valid pair parses to one astral codepoint.
        if re.search(r"\\u[dD][89a-fA-F]", text) \
                or re.search(r"[\ud800-\udfff]", text):
            stack = [data]
            while stack:
                item = stack.pop()
                if isinstance(item, str):
                    if re.search(r"[\ud800-\udfff]", item):
                        raise ValueError(
                            "lone surrogate in JSON string; "
                            "not valid Unicode text")
                elif isinstance(item, dict):
                    stack.extend(item.keys())
                    stack.extend(item.values())
                elif isinstance(item, list):
                    stack.extend(item)
    except Exception as exc:
        return False, f"{c['path']} does not parse: {exc}"
    # not_contains: raw text plus parsed keys/values (a unicode
    # escape must not hide the forbidden needle).
    failures = _needle_failures(
        text, {"not_contains": c.get("not_contains")}, c["path"])
    needles = [n for n in _needles(c.get("not_contains"))
               if isinstance(n, str)]
    stack = [data]
    while stack and needles:
        item = stack.pop()
        if isinstance(item, str):
            haystack = _forbidden_haystack(
                item, fold_ws=any(
                    " " in variant for n in needles
                    for variant in _forbidden_norms(n)))
            needles = [n for n in needles
                       if not any(variant in haystack
                                  for variant
                                  in _forbidden_norms(n))]
        elif isinstance(item, dict):
            stack.extend(item.keys())
            stack.extend(item.values())
        elif isinstance(item, list):
            stack.extend(item)
    failures += [f"{c['path']} contains forbidden {n!r}"
                 for n in _needles(c.get("not_contains"))
                 if isinstance(n, str) and n not in needles]
    if failures:
        return False, "; ".join(dict.fromkeys(failures))
    value = data
    key = c.get("key")
    if key is None and "exists" in c:
        return False, "json exists has no meaning without key"
    if key is not None:
        # Dot path with \\. escaping a literal dot, as the engine.
        parts, buf, i = [], [], 0
        key_str = str(key)
        while i < len(key_str):
            ch = key_str[i]
            if ch == "\\" and i + 1 < len(key_str) \
                    and key_str[i + 1] in ".\\":
                buf.append(key_str[i + 1])
                i += 2
            elif ch == ".":
                parts.append("".join(buf))
                buf = []
                i += 1
            else:
                buf.append(ch)
                i += 1
        parts.append("".join(buf))
        missing = False
        for part in parts:
            if isinstance(value, dict) and part in value:
                value = value[part]
            elif isinstance(value, list) \
                    and re.fullmatch(r"-?[0-9]+", part) \
                    and len(part.lstrip("-")) <= 18 \
                    and -len(value) <= int(part) < len(value):
                value = value[int(part)]
            else:
                missing = True
                break
        if missing:
            if c.get("exists") is False \
                    and "equals" not in c \
                    and c.get("contains") is None:
                return True, f"key {key} absent as claimed"
            return False, f"key {key} missing in {c['path']}"
        if c.get("exists") is False:
            return False, f"key {key} present but claim says absent"
    if "equals" in c and not _json_equal(value, c["equals"]):
        return False, (f"value {_short_repr(value)} != claimed "
                       f"{_short_repr(c['equals'])}")
    if isinstance(c.get("contains"), list) \
            and len(c["contains"]) > 1000:
        return False, (f"contains lists {len(c['contains'])} "
                       f"needles, over the 1000 cap; split the "
                       f"assertion across checks")
    if isinstance(c.get("contains"), list) and not c["contains"]:
        return False, "json contains is an empty list; it " \
                      "asserts nothing"
    for needle in _needles(c.get("contains")):
        if isinstance(value, str):
            ok = isinstance(needle, str) \
                and bool(_search_norm(needle).strip()) \
                and any(variant in haystack_variant
                        for variant in _search_norms(needle)
                        for haystack_variant
                        in _search_norms(value))
        elif isinstance(value, list):
            ok = any(_json_equal(item, needle) for item in value)
        elif isinstance(value, dict):
            ok = isinstance(needle, str) and needle in value
        else:
            ok = False
        if not ok:
            return False, (f"value does not contain "
                           f"{_short_repr(needle)}")
    if key is None and "equals" not in c \
            and c.get("contains") is None \
            and c.get("not_contains") is None \
            and (data is None or data in ({}, [], "")):
        return False, "json document is empty; a bare parse " \
                      "check on a stub proves nothing"
    return True, (f"{key if key is not None else c['path']} = "
                  f"{_short_repr(value)}")


def _check_url(c: dict, no_commands: bool = False) \
        -> tuple[bool, str]:
    """Delegate to the engine url check, like screenshot: the old
    builtin fetch judged the raw bytes as utf-8, so a gzip or
    latin-1 body passed not_contains over text it never decoded,
    a redirect loop passed as an asserted 302, chunked framing
    with an inexact Transfer-Encoding spelling hid a split
    needle, and the raw claimed URL (userinfo/query secrets
    included) was echoed into the result message. Fallback must
    not pass what the engine would fail; if the engine cannot be
    imported this fails closed instead of fetching weaker."""
    try:
        from .checks import run_check, _redact_url
    except Exception as exc:
        return False, f"url check unavailable: {exc}"
    url = c.get("url") or ""
    if not isinstance(url, str) \
            or not re.match(r"https?://", url, re.IGNORECASE):
        return False, ("url must start with http:// or https://, "
                       f"got {_redact_url(url)!r}")
    timeout = c.get("timeout", 15)
    if not _finite_number(timeout) or timeout <= 0 \
            or timeout > 86400:
        return False, f"invalid timeout {timeout!r}"
    # Validate before fetching: expect_status used to be checked
    # only after the request (a side effect on the target) ran.
    want = c.get("expect_status", 200)
    from .checks import _header_assertion_error, _valid_expect_status
    if not _valid_expect_status(want):
        return False, (f"expect_status must be 100-599, a status "
                       f"class like '2xx', or a list of statuses, "
                       f"got {want!r}")
    header_error = _header_assertion_error(c)
    if header_error:
        return False, header_error
    result = run_check(c, no_commands=no_commands)
    if result.passed:
        return True, (f"{result.evidence.get('final_url') or _redact_url(url)} "
                      f"status {result.evidence.get('status')}")
    return False, "; ".join(result.failures) or "url check failed"

def _check_media(c: dict) -> tuple[bool, str]:
    """image/video: existence + ffprobe facts. Blank detection is
    the engine's job: a not_blank/min_stdev claim FAILs closed in
    the builtin (see _BUILTIN_FIELDS) rather than passing a blank."""
    path = c.get("path")
    if not isinstance(path, str) or not path:
        return False, f"path must be a non-empty string, got {path!r}"
    # NaN bounds compare False both ways and PASSed any size;
    # dimensions are positive integers in the engine (min_width:
    # 0 / 0.5 and width: 64.0 PASSed here, rejected there), fps
    # bounds are > 0, durations >= 0, and lo > hi is a claim
    # error, not a check that happens to fail.
    for field_name in ("width", "height", "min_width", "min_height",
                       "max_width", "max_height"):
        value = c.get(field_name)
        if value is not None and (isinstance(value, bool)
                                  or not isinstance(value, int)
                                  or value <= 0):
            return False, (f"{field_name} must be a positive "
                           f"integer, got {value!r}")
    for field_name in ("min_duration", "max_duration",
                       "min_fps", "max_fps"):
        value = c.get(field_name)
        if value is not None and (not _finite_number(value)
                                  or value < 0
                                  or (field_name.endswith("_fps")
                                      and value == 0)):
            return False, (f"{field_name} must be a finite number "
                           f"{'> 0' if field_name.endswith('_fps') else '>= 0'}, "
                           f"got {value!r}")
    for lo_name, hi_name in (("min_duration", "max_duration"),
                             ("min_fps", "max_fps"),
                             ("min_width", "max_width"),
                             ("min_height", "max_height")):
        lo, hi = c.get(lo_name), c.get(hi_name)
        if lo is not None and hi is not None and lo > hi:
            return False, f"{lo_name} {lo} > {hi_name} {hi}"
    if c.get("has_audio") is not None \
            and not isinstance(c["has_audio"], bool):
        return False, f"has_audio must be a boolean, got {c['has_audio']!r}"
    if not os.path.isfile(path) or os.path.getsize(path) == 0:
        return False, f"missing or empty: {path}"
    # Resolve ffprobe safely and run the resolved path: a bare
    # name re-searches PATH inside execvp, where an empty entry
    # means the cwd and a planted ./ffprobe would fake the facts.
    ffprobe = safe_which("ffprobe")
    if not ffprobe:
        return False, f"ffprobe not found on PATH; cannot verify {path}"
    proc = subprocess.run(
        [ffprobe, "-v", "quiet", "-print_format", "json",
         "-show_format", "-show_streams", path],
        capture_output=True, text=True, timeout=60,
        stdin=subprocess.DEVNULL, env=safe_env())
    if proc.returncode != 0:
        return False, f"ffprobe failed on {path}"
    data = json.loads(proc.stdout)
    stream = next((s for s in data.get("streams", [])
                   if s.get("codec_type") == "video"), {})
    width, height = stream.get("width", 0), stream.get("height", 0)
    # Dimension bounds judge displayed dims (SAR + rotation),
    # same semantics as checks._check_video (loop-156): coded
    # portrait rotated to landscape must not satisfy a portrait
    # width/height claim in the fallback either.
    try:
        from .checks import _display_dimensions
        width, height = _display_dimensions(
            stream, int(width or 0), int(height or 0))
    except Exception:
        pass
    duration = float(data.get("format", {}).get("duration", 0) or 0)
    has_audio = any(s.get("codec_type") == "audio"
                    for s in data.get("streams", []))
    bounds = (("min_width", width, "width", ">="),
              ("max_width", width, "width", "<="),
              ("min_height", height, "height", ">="),
              ("max_height", height, "height", "<="),
              ("min_duration", duration, "duration", ">="),
              ("max_duration", duration, "duration", "<="))
    for field_name, actual, label, op in bounds:
        want = c.get(field_name)
        if want is None:
            continue
        if (op == ">=" and actual < want) or (op == "<=" and actual > want):
            return False, f"{path} {label} {actual}, want {op} {want}"
    if c.get("width") is not None and width != c["width"]:
        return False, f"{path} width {width}, want {c['width']}"
    if c.get("height") is not None and height != c["height"]:
        return False, f"{path} height {height}, want {c['height']}"
    if c.get("has_audio") is not None and has_audio != c["has_audio"]:
        return False, f"{path} has_audio={has_audio}, want {c['has_audio']}"
    if c.get("type") == "video" and any(
            c.get(f) is not None for f in
            ("aspect_ratio", "min_fps", "max_fps",
             "video_codec", "audio_codec")):
        # Stream spec, same semantics as checks._check_video.
        try:
            from .checks import (_codec_allowed, _display_dimensions,
                                 _frame_rate)
        except Exception as exc:
            return False, f"stream-spec check unavailable: {exc}"
        # width/height are already the displayed dims (above).
        disp_w, disp_h = width, height
        if c.get("aspect_ratio") is not None:
            raw = c["aspect_ratio"]
            try:
                want = (float(str(raw).split(":")[0])
                        / float(str(raw).split(":")[1])) \
                    if isinstance(raw, str) else float(raw)
            except (ValueError, IndexError, ZeroDivisionError):
                return False, f"bad aspect_ratio {raw!r}"
            if not disp_h or abs(disp_w / disp_h - want) > 0.01 * want:
                return False, (f"{path} aspect {disp_w}x{disp_h}, "
                               f"want {raw}")
        fps = _frame_rate(stream)
        if c.get("min_fps") is not None or c.get("max_fps") is not None:
            if fps <= 0:
                return False, f"{path} frame rate unknown"
            if c.get("min_fps") is not None \
                    and fps < c["min_fps"] * 0.99:
                return False, f"{path} fps {fps:.3f} < {c['min_fps']}"
            if c.get("max_fps") is not None \
                    and fps > c["max_fps"] * 1.01:
                return False, f"{path} fps {fps:.3f} > {c['max_fps']}"
        audio = next((s for s in data.get("streams", [])
                      if s.get("codec_type") == "audio"), {})
        for field_name, actual in (
                ("video_codec", stream.get("codec_name", "")),
                ("audio_codec", audio.get("codec_name", ""))):
            wanted = c.get(field_name)
            if wanted is not None and not (
                    actual and _codec_allowed(actual, wanted)):
                return False, (f"{path} {field_name} {actual!r}, "
                               f"want {wanted!r}")
    return True, f"{path} {width}x{height} {duration:.1f}s"


def _check_screenshot(c: dict, no_commands: bool = False) \
        -> tuple[bool, str]:
    """Delegate to the engine screenshot check (file or url capture,
    blank fails). Fallback must not pass what the engine would fail,
    and safe mode must reach the delegate: without it a url capture
    would run Chromium (subresources/redirects/file:// included)
    in --no-commands."""
    expect = c.get("expect_status")
    if expect is not None:
        # Claim validation rejects these combos; the delegate
        # alone silently ignored expect_status on an existing
        # file and PASSed a status gate nothing probed.
        if isinstance(expect, bool) or not isinstance(expect, int) \
                or not 100 <= expect <= 599:
            return False, (f"screenshot expect_status must be an "
                           f"integer 100-599, got {expect!r}")
        if not c.get("url"):
            return False, ("screenshot expect_status needs a url "
                           "to probe")
        if isinstance(c.get("url"), str) and re.match(
                r"file:", c["url"], re.IGNORECASE):
            return False, ("screenshot expect_status cannot be "
                           "verified for a file: url (no HTTP "
                           "status to probe)")
    timeout = c.get("timeout")
    if timeout is not None and (not _finite_number(timeout)
                                or timeout <= 0
                                or timeout > 86400):
        return False, f"invalid timeout {timeout!r}"
    # Claim validation rejects these; the delegate alone PASSed
    # them: not_blank: false/0 judged a blank screenshot "not
    # blank (stdev 0.0)", and min_width: nan bounded nothing
    # (every comparison with nan is False). Mirror the claim
    # rules for the fields the delegate does not re-validate
    # (viewport/wait_ms/baseline bounds already FAIL there).
    if c.get("not_blank") is not None \
            and c.get("not_blank") is not True:
        return False, ("screenshot not_blank must be true; "
                       "not_blank: false disables the blank-image "
                       "gate and blank evidence cannot pass")
    min_stdev = c.get("min_stdev")
    if min_stdev is not None and (not _finite_number(min_stdev)
                                  or min_stdev < 2.0):
        return False, (f"screenshot min_stdev {min_stdev!r} must "
                       f"be a number >= 2.0 (the blank-image gate "
                       f"default)")
    for field_name in ("width", "height", "min_width",
                       "min_height", "max_width", "max_height"):
        value = c.get(field_name)
        if value is not None and (isinstance(value, bool)
                                  or not isinstance(value, int)
                                  or value <= 0):
            return False, (f"screenshot {field_name} must be a "
                           f"positive integer, got {value!r}")
    try:
        from .checks import run_check
    except Exception as exc:
        return False, f"screenshot check unavailable: {exc}"
    result = run_check(c, no_commands=no_commands)
    if result.passed:
        ev = result.evidence
        return True, (f"screenshot {ev.get('width')}x{ev.get('height')} "
                      f"not blank (stdev {ev.get('luma_stdev')})")
    return False, "; ".join(result.failures) or "screenshot check failed"


_CHECKS = {"file": _check_file, "command": _check_command, "text": _check_text,
           "json": _check_json, "url": _check_url, "image": _check_media,
           "screenshot": _check_screenshot, "video": _check_media}



_LINE_BREAK_RE = re.compile(
    "[\x00-\x1f\x7f-\x9f\u00ad\u061c\u180e\u200b\u200e\u200f"
    "\u2028\u2029\u202a-\u202e\u2060-\u2064\u2066-\u206f\ufeff"
    "\ufff9-\ufffb\U000e0001\U000e0020-\U000e007f]")


def _has_line_break(value: str) -> bool:
    # Mirrors claim._has_line_break, C1 controls (U+009B/U+009D
    # are CSI/OSC terminal escapes) and bidi/invisible format
    # controls included: metadata/name text must not visually
    # reorder or erase the verdict line it prints in.
    return _LINE_BREAK_RE.search(value) is not None


def _builtin_claim_error(claim: dict):
    """Claim-shape validation the engine does in _parse_claim_data
    and the builtin skipped: an unknown top-level field (a typo'd
    gate), non-string or line-forging metadata ("x\\nVerdict:
    PASS" as task), an invalid claim-level max_age_seconds on a
    command-only claim, and >10000 checks all PASSed here while
    claim validation rejects them (the last also ran every check:
    a 100k-check claim was its own denial of service)."""
    valid_top = {"$schema", "task", "claim", "id", "agent",
                 "include", "max_age_seconds", "checks",
                 "fixed_from", "input_lock", "requirements",
                 "requirement_map"}
    unknown = sorted(map(str, set(claim) - valid_top))
    if unknown:
        # Bounded, escaped echo like claim._named_unknowns: the
        # raw join forged verdict lines ("evil\nVerdict: PASS"
        # as a key) and 5,000 unknown keys flooded the result.
        shown = ", ".join(
            "".join(f"\\u{ord(ch):04x}" if _has_line_break(ch)
                    else ch for ch in name[:80])
            + (f"…[{len(name)} chars]" if len(name) > 80 else "")
            for name in unknown[:20])
        if len(unknown) > 20:
            shown += f", and {len(unknown) - 20} more"
        bare = ("; this looks like a single check, not a claim — "
                "wrap it: {\"task\": \"...\", \"checks\": "
                "[<this check>]}"
                if isinstance(claim.get("type"), str)
                and "checks" not in claim else "")
        return (f"unknown top-level field(s): {shown}; valid: "
                f"$schema, task, claim, id, agent, include, "
                f"max_age_seconds, checks, fixed_from, input_lock, "
                f"requirements, requirement_map{bare}")
    for field_name in ("task", "claim", "id", "agent", "$schema",
                       "fixed_from"):
        value = claim.get(field_name)
        if value is not None and not isinstance(value, str):
            return f"'{field_name}' must be a string"
        if isinstance(value, str) and _has_line_break(value):
            return (f"'{field_name}' must be a single line "
                    f"without control characters")
        if isinstance(value, str) and len(value) > 4096:
            return (f"'{field_name}' is {len(value)} characters, "
                    f"over the 4096 cap")
        if field_name in ("task", "claim") \
                and isinstance(value, str) and value \
                and not value.strip():
            return (f"'{field_name}' must not be "
                    f"whitespace-only")
    if "input_lock" in claim:
        # The builtin fallback has no manifest verifier; running
        # the checks without the lock would silently drop the
        # pre-work input guarantee. Refuse loudly instead.
        return ("'input_lock' requires the showproof engine "
                "(the builtin fallback cannot verify the "
                "locked-input manifest); run `showproof check` "
                "on the claim file")
    if os.environ.get("SHOWPROOF_INPUT_LOCK") \
            or os.environ.get("SHOWPROOF_INPUT_LOCK_SHA256"):
        # Same fail-closed rule for the reviewer/CI environment
        # form: a claim with no input_lock field still carries
        # an enforced lock when the environment names one, and
        # the builtin cannot verify it. Dropping the field (or
        # routing through the fallback) must not drop the lock.
        return ("an environment input lock is configured and "
                "requires the showproof engine (the builtin "
                "fallback cannot verify the locked-input "
                "manifest); run `showproof check` on the "
                "claim file")
    max_age = claim.get("max_age_seconds")
    if max_age is not None and (isinstance(max_age, bool)
                                or not isinstance(
                                    max_age, (int, float))
                                or not _finite_number(max_age)
                                or max_age < 0):
        return (f"'max_age_seconds' must be a finite number "
                f">= 0, got {max_age!r}")
    checks = claim.get("checks")
    if isinstance(checks, list) and len(checks) > 10000:
        return f"{len(checks)} checks exceeds the 10000 cap"
    if isinstance(checks, list):
        # Engine total-needles cap (claim._MAX_TOTAL_NEEDLES):
        # per-field caps alone let 2000 checks x 1000 needles
        # through, and the fallback searches every needle.
        total = 0
        for check in checks:
            if not isinstance(check, dict):
                continue
            for field_name in ("contains", "not_contains",
                               "stdout_contains",
                               "stderr_contains",
                               "stdout_not_contains",
                               "stderr_not_contains"):
                value = check.get(field_name)
                if value is not None:
                    total += len(value) \
                        if isinstance(value, list) else 1
        if total > 20000:
            return (f"{total} needles across all checks exceeds "
                    f"the 20000 total-needles cap")
    # Requirements: same fail-closed shape as the engine.
    # Inline lists validate here; a manifest reference needs
    # the claim file (pin verification), so the fallback
    # refuses it rather than PASSing unjudged coverage.
    if "requirements" in claim or "requirement_map" in claim:
        if not isinstance(claim.get("requirements"), list):
            return ("'requirements' file reference needs a "
                    "claim file so the manifest pin can be "
                    "verified; use claim_path, or declare "
                    "requirements inline with requirement_map")
        try:
            from .requirements import (RequirementsError,
                                       normalize_items,
                                       validate_map)
            items = normalize_items(claim["requirements"],
                                    "requirements")
            validate_map(
                items, claim.get("requirement_map"),
                check_names=[c.get("name") for c in checks
                             if isinstance(c, dict)]
                if isinstance(checks, list) else None,
                source="requirements")
        except Exception as exc:
            return str(exc)
    return None


def _builtin_check_error(check: dict):
    """Per-check shape validation shared by every type (engine
    _validate_types): a non-string/line-forging name and a
    present-but-null field (contains: null checked nothing)
    PASSed here; path fields must be non-blank without NUL."""
    name = check.get("name")
    if name is not None and (not isinstance(name, str)
                             or _has_line_break(name)):
        return ("'name' must be a single-line string without "
                "control characters")
    if isinstance(name, str) and not name.strip():
        return "'name' must not be empty or whitespace-only"
    if isinstance(name, str) and len(name) > 1024:
        return f"'name' is {len(name)} characters, over the 1024 cap"
    for field_name, value in check.items():
        if value is None and field_name != "equals":
            return f"'{field_name}' must not be null; omit it instead"
    for field_name in ("path", "before", "after", "cwd",
                       "chromium_path", "baseline"):
        value = check.get(field_name)
        if value is not None and (not isinstance(value, str)
                                  or not value.strip()
                                  or "\x00" in value):
            return (f"{check.get('type')} {field_name} must be a "
                    f"non-empty path string without NUL bytes, "
                    f"got {value!r}")
    return None


def _builtin_req_signals(claim, cov=None):
    """Requirements label/cap signals for the builtin fallback.

    The engine receipt always carries the coverage block, a
    non-claim naming self-declared/not-declared requirements,
    and strength capped by coverage; the fallback returned a
    bare PASS/PARTIAL with none of that, so an inline
    (self-declared, cap 89) or partial (cap below the gate)
    claim read as unqualified proof. Mirror the signals here:
    coverage block, non_claims label, and the strength cap
    that would bind -- on every return path, errors included."""
    if cov is None:
        try:
            from .requirements import coverage as _cov_fn
            cov = _cov_fn(claim if isinstance(claim, dict)
                          else {})
        except Exception:
            declared = isinstance(claim, dict) and (
                "requirements" in claim
                or "requirement_map" in claim)
            cov = {"declared": declared,
                   "status": "invalid" if declared
                   else "not_declared",
                   "total": 0, "proven": 0, "failed": 0,
                   "not_proven": 0, "complete": False,
                   "items": []}
    cap = None
    try:
        from .requirements import strength_cap as _cap_fn
        found = _cap_fn(claim if isinstance(claim, dict)
                        else {})
        if found is not None:
            cap = {"points": found[0], "reason": found[1]}
    except Exception:
        if cov.get("declared"):
            cap = {"points": 49,
                   "reason": "requirements declared but "
                             "invalid/unresolved"}
    if not cov.get("declared"):
        non_claims = ["Requirements not declared: this "
                      "verdict covers only these checks, "
                      "not a spec."]
    elif cov.get("status") == "invalid":
        non_claims = ["Requirements declared but invalid/"
                      "unresolved; coverage cannot be "
                      "judged."]
    elif cov.get("not_proven"):
        ids = ", ".join(row["id"] for row in cov.get("items")
                        or [] if row.get("status")
                        == "not_proven")
        non_claims = [f"Requirements coverage is partial: "
                      f"NOT PROVEN: {ids}. This is not a "
                      f"PASS."]
    elif not cov.get("pinned"):
        non_claims = ["Requirements self-declared in the "
                      "claim, not pinned: list authorship "
                      "is not verified; strength caps at 89."]
    else:
        non_claims = []
    return {"requirements": cov, "non_claims": non_claims,
            "strength_cap": cap}



def _builtin_verify(claim: dict, no_commands: bool = False) -> dict:
    results = []
    checks = claim.get("checks") if isinstance(claim, dict) else None
    if not isinstance(checks, list) or not checks:
        return {"claim": "", "verdict": "FAIL", "passed": 0, "total": 0,
                "checks": [{"type": None, "pass": False,
                            "detail": "claim has no checks"}],
                "no_commands": bool(no_commands),
                **_builtin_req_signals(claim),
                "verifier": "builtin-fallback"}
    claim_error = _builtin_claim_error(claim)
    if claim_error:
        return {"claim": claim.get("task") or claim.get("claim", "")
                if isinstance(claim.get("task")
                              or claim.get("claim", ""), str)
                else "",
                "verdict": "FAIL", "passed": 0,
                "total": len(checks),
                "checks": [{"type": None, "pass": False,
                            "detail": claim_error}],
                "no_commands": bool(no_commands),
                **_builtin_req_signals(claim),
                "verifier": "builtin-fallback"}
    if claim.get("max_age_seconds") is not None and any(
            isinstance(c, dict) and c.get("type") in (
                "file", "image", "screenshot", "video", "video-score",
                "diff", "audio", "document", "data", "text", "json",
                "archive")
            for c in checks):
        # Claim-level freshness would be silently dropped here (only
        # per-check max_age_seconds is caught as an unsupported
        # field): stale evidence PASSed as fresh. Fail closed.
        return {"claim": claim.get("task") or claim.get("claim", ""), "verdict": "FAIL",
                "passed": 0, "total": len(checks),
                "checks": [{"type": None, "pass": False,
                            "detail": "builtin verifier cannot enforce "
                                      "claim-level max_age_seconds "
                                      "freshness; engine unavailable"}],
                "no_commands": bool(no_commands),
                **_builtin_req_signals(claim),
                "verifier": "builtin-fallback"}
    if claim.get("include") is not None:
        # Included checks would be silently dropped here: fail closed.
        return {"claim": claim.get("task") or claim.get("claim", ""), "verdict": "FAIL",
                "passed": 0, "total": len(checks),
                "checks": [{"type": None, "pass": False,
                            "detail": "builtin verifier cannot expand "
                                      "'include'; engine unavailable"}],
                "no_commands": bool(no_commands),
                **_builtin_req_signals(claim),
                "verifier": "builtin-fallback"}
    for check in checks:
        if not isinstance(check, dict):
            results.append({"type": None, "pass": False,
                            "detail": "check must be a mapping"})
            continue
        fn = _CHECKS.get(check.get("type", ""))
        allowed = _BUILTIN_FIELDS.get(check.get("type", ""), set())
        unsupported = (set(check) - allowed) if allowed is not None \
            else set()
        if no_commands and check.get("type") == "command":
            # Safe mode must hold in the fallback too: FAIL blocked,
            # never execute, never skip (a skip could let it PASS).
            ok, detail = False, (
                "blocked by --no-commands: command check was not "
                "executed (safe mode); remove --no-commands only "
                "for a claim you trust")
        elif no_commands and check.get("type") == "screenshot" \
                and check.get("chromium_path"):
            ok, detail = False, (
                "blocked by --no-commands: screenshot chromium_path "
                "names a claim-supplied executable and was not run "
                "(safe mode)")
        elif no_commands and check.get("type") == "screenshot" \
                and check.get("url") and check.get("path"):
            ok, detail = False, (
                "blocked by --no-commands: screenshot url+path "
                "would write the capture to a claim-chosen path "
                "(overwriting whatever is there), and screenshot "
                "url capture is blocked in safe mode either way")
        elif no_commands and check.get("type") == "screenshot" \
                and check.get("url"):
            ok, detail = False, (
                "blocked by --no-commands: screenshot url capture "
                "was not run (safe mode): headless Chromium "
                "fetches subresources, follows its own redirects, "
                "and reads file:// urls in ways safe mode cannot "
                "confine to public addresses")
        elif fn is None and check.get("type") in _BUILTIN_UNIMPLEMENTED:
            # Deliberate fail-closed, not an accident: the type is
            # real (data column_types/not_contains, diff
            # max_changed_fraction, ...) but the builtin cannot
            # verify it, so it must never PASS here.
            fields = ", ".join(sorted(set(check) - {"type", "name"}))
            ok, detail = False, (
                f"builtin verifier cannot verify "
                f"{check.get('type')} check"
                + (f" field(s) {fields}" if fields else "")
                + " (engine unavailable); refusing to pass "
                  "unverified proof")
        elif fn is None:
            ok, detail = False, f"unknown check type: {check.get('type')!r}"
        elif unsupported:
            ok, detail = False, (
                f"builtin verifier cannot verify field(s) "
                f"{', '.join(sorted(unsupported))} for "
                f"{check.get('type')} check (engine unavailable); "
                f"refusing to pass unverified proof")
        elif _builtin_check_error(check):
            ok, detail = False, _builtin_check_error(check)
        else:
            try:
                if check.get("type") in ("screenshot", "url"):
                    ok, detail = fn(check, no_commands=no_commands)
                else:
                    ok, detail = fn(check)
                if ok and check.get("type") in ("image", "video"):
                    # The ffprobe facts above cannot see pixels:
                    # a blank/flat image and a blank video PASSed
                    # here while the engine's default blank gate
                    # FAILs both (not_blank/not_static being
                    # unsupported fields never mattered -- the
                    # gate is on by default). Delegate the final
                    # verdict like screenshot/url; an unimportable
                    # engine fails closed, never passes pixels
                    # nobody looked at.
                    try:
                        from .checks import run_check
                    except Exception as exc:
                        ok, detail = False, (
                            f"builtin verifier cannot verify "
                            f"{check.get('type')} blank/flat gate "
                            f"(engine unavailable: {exc}); "
                            f"refusing to pass unverified proof")
                    else:
                        result = run_check(check)
                        if not result.passed:
                            ok, detail = False, (
                                "; ".join(result.failures)
                                or f"{check.get('type')} check failed")
            except Exception as exc:
                ok, detail = False, f"check error: {exc}"
        results.append({"type": check.get("type"), "pass": ok,
                        "detail": detail})
    # NOT PROVEN requirements append FAIL results here too:
    # partial coverage cannot PASS on the fallback either.
    _partial = False
    _cov = None
    if isinstance(claim.get("requirements"), list):
        try:
            from .requirements import coverage as _req_cov
            _named = [{"name": c.get("name"),
                       "status": "pass" if r["pass"] else "fail"}
                      for c, r in zip(checks, results)
                      if isinstance(c, dict)]
            _cov = _req_cov(claim, _named)
            for _row in _cov["items"]:
                if _row["status"] == "not_proven":
                    results.append({
                        "type": "requirement", "pass": False,
                        "detail": f"requirement {_row['id']} "
                                  f"NOT PROVEN: {_row['text']}"})
            _partial = _cov["status"] == "partial" and all(
                r["pass"] for r in results
                if r.get("type") != "requirement")
        except Exception:
            results.append({
                "type": "requirement", "pass": False,
                "detail": "requirements coverage could not "
                          "be judged; refusing to PASS"})
    passed = sum(r["pass"] for r in results)
    return {"claim": claim.get("task") or claim.get("claim", ""),
            "verdict": ("PARTIAL" if _partial else
                        "PASS" if results
                        and passed == len(results) else "FAIL"),
            "passed": passed, "total": len(results), "checks": results,
            "no_commands": bool(no_commands),
            **_builtin_req_signals(claim, _cov),
            "verifier": "builtin-fallback"}


def _load_claim(args: dict) -> dict:
    # Builtin-fallback claim loading mirrors the engine's error
    # contract (claim.py, settled loop176): every failure names
    # the file once as a "{path}: " prefix, with the engine's
    # wording, so MCP and CLI report the same broken claim the
    # same way. This loader used to drop the filename on most
    # errors (oversize, non-UTF-8, duplicate key, invalid JSON)
    # while YAML errors carried it, and it accepted lone
    # surrogates the engine rejects.
    if args.get("claim") is not None:
        return args["claim"]
    path = args.get("claim_path")
    if path is not None and not isinstance(path, str):
        # An int claim_path is a file descriptor to os.path/open:
        # never let tool arguments address fds.
        raise ValueError("claim_path must be a string path")
    if not path:
        raise ValueError("pass claim_path or an inline claim object")
    if "\x00" in path or re.search(r"[\ud800-\udfff]", path):
        raise ValueError(
            f"{_echo(repr(path))}: claim path contains a NUL "
            f"byte or lone surrogate; not a usable file name")
    if os.path.isdir(path):
        from .report import shell_quote_path
        raise ValueError(
            f"{path}: claim path is a directory, not a claim "
            f"file (pass one claim .json/.yaml file, or use "
            f"`showproof verify-dir {shell_quote_path(path)}` "
            f"for a whole directory)")
    if not os.path.isfile(path):
        # Also covers FIFOs/devices: opening one would hang the
        # server waiting for a writer. The engine says the same.
        if os.path.islink(path):
            raise ValueError(
                f"{path}: claim file not found (dangling symlink)")
        if os.path.lexists(path):
            raise ValueError(
                f"{path}: claim file not found "
                f"(not a regular file)")
        try:
            from .claim import _nearby_claim_suggestion
            suggestion = _nearby_claim_suggestion(path)
        except Exception:
            suggestion = ""
        hint = f"did you mean '{suggestion}'? " if suggestion else ""
        raise ValueError(
            f"{path}: claim file not found"
            f" ({hint}check the path, or write one with "
            f"`showproof init <path>`)")
    oversize = (f"{path}: claim file is over 16MB; "
                f"a claim is a receipt spec, not a data dump")
    try:
        if os.path.getsize(path) > 16 * 1024 * 1024:
            raise ValueError(oversize)
        with open(path, encoding="utf-8-sig") as fh:
            text = fh.read(16 * 1024 * 1024 + 1)
    except UnicodeDecodeError as exc:
        raise ValueError(
            f"{path}: claim file is not UTF-8 text ({exc}); "
            f"save it as UTF-8") from exc
    except OSError as exc:
        raise ValueError(
            f"{path}: claim file is not readable "
            f"({exc.strerror or type(exc).__name__})") from exc
    if len(text) > 16 * 1024 * 1024:
        raise ValueError(oversize)
    if not text.strip():
        # Mirror the engine's wording exactly (loop294 hint).
        raise ValueError(
            f"{path}: empty claim file (write one with "
            f"`showproof init <path>`, or fill in "
            f"task/claim/checks)")
    if "\x00" in text:
        raise ValueError(
            f"{path}: claim file contains a NUL byte "
            f"(UTF-16 or binary file?); save it as UTF-8")

    class _StrictJSON(ValueError):
        """A strict-JSON rejection (duplicate key, non-finite /
        imprecise number, NaN constant, lone surrogate): an
        error in either format, so the sniff branch must not
        fall through to YAML the way a plain parse error does."""

    def no_dupes(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                raise _StrictJSON(
                    f"duplicate key {_echo(repr(key))} "
                    f"in claim JSON")
            out[key] = value
        return out

    # Strict JSON, like the engine and _parse_message: NaN /
    # Infinity / 1e999 are not JSON numbers, and a NaN bound
    # PASSed every size in the builtin verifier.
    def finite_float(raw_num):
        return _strict_float(raw_num, _StrictJSON)

    def no_constant(name):
        raise _StrictJSON(f"{name} is not valid JSON")

    def loads_strict(raw_text):
        data = json.loads(raw_text, object_pairs_hook=no_dupes,
                          parse_float=finite_float,
                          parse_constant=no_constant)
        # Lone surrogates, like the engine: a valid pair parses
        # to one astral codepoint and passes; a lone one is not
        # Unicode text and crashed frame encoding downstream.
        if re.search(r"\\u[dD][89a-fA-F]", raw_text) \
                or re.search(r"[\ud800-\udfff]", raw_text):
            stack = [data]
            while stack:
                value = stack.pop()
                if isinstance(value, str):
                    if re.search(r"[\ud800-\udfff]", value):
                        raise _StrictJSON(
                            "lone surrogate in claim JSON "
                            "string; not valid Unicode text")
                elif isinstance(value, dict):
                    stack.extend(value.keys())
                    stack.extend(value.values())
                elif isinstance(value, list):
                    stack.extend(value)
        return data

    # Extension semantics mirror the engine exactly: a .json file
    # containing YAML is an error there, so it is an error here
    # (the fallback used to YAML-parse it and verify a claim the
    # CLI rejects); .yaml/.yml is YAML; anything else is sniffed.
    ext = os.path.splitext(path)[1].lower()
    if ext in (".yaml", ".yml"):
        try:
            claim = _load_yaml_fallback(text, path)
        except ValueError as exc:
            # Mirror the engine's pretty-JSON-in-YAML hint.
            stripped = text.lstrip("\ufeff \t\r\n")
            if stripped.startswith("{") and "\n" in stripped:
                raise ValueError(
                    f"{exc} (this looks like pretty-printed "
                    f"JSON in a YAML-named file: the format "
                    f"follows the extension, so rename it "
                    f".json, or rewrite it as YAML)") from exc
            raise
    elif ext == ".json":
        try:
            claim = loads_strict(text)
        except _StrictJSON as exc:
            raise ValueError(f"{path}: {exc}") from exc
        except ValueError as exc:
            # Includes the bare ValueError a >4300-digit integer
            # trips inside json.loads. The mistake hint mirrors
            # the engine when it can be imported at all.
            try:
                from .claim import _json_mistake_hint
                hint = _json_mistake_hint(text)
            except ImportError:
                hint = ""
            raise ValueError(
                f"{path}: invalid JSON: {exc}{hint}") from exc
    else:
        try:
            claim = loads_strict(text)
        except _StrictJSON as exc:
            raise ValueError(f"{path}: {exc}") from exc
        except ValueError:
            try:
                claim = _load_yaml_fallback(text, path)
            except ValueError as exc:
                raise ValueError(
                    f"{exc} (not a .json/.yaml claim name, so "
                    f"the format was sniffed; is this a claim "
                    f"file? write one with "
                    f"`showproof init claim.json`)") from exc
    if isinstance(claim, list):
        claim = {"checks": claim}
    if isinstance(claim, dict):
        # Relative evidence paths resolve against the claim file,
        # not the MCP server's cwd (the engine does the same); the
        # old fallback checked whatever same-named file sat in cwd.
        base = os.path.dirname(os.path.abspath(path))
        for check in claim.get("checks") or []:
            if not isinstance(check, dict):
                continue
            # baseline/chromium_path are path fields too: without
            # rebasing, a screenshot baseline resolved against the
            # server cwd and compared against a same-named image
            # there (or none) instead of the claim's baseline.
            for field_name in ("path", "cwd", "before", "after",
                               "baseline", "chromium_path"):
                value = check.get(field_name)
                if not isinstance(value, str) or not value:
                    continue
                if field_name == "chromium_path" and (
                        value.startswith("~")
                        or ("/" not in value
                            and "\\" not in value)):
                    continue  # bare name / ~/...: not claim-relative
                if os.sep == "/" and "\\" in value:
                    if re.match(r"^[A-Za-z]:[\\/]|^\\\\", value):
                        check[field_name] = value.replace("\\", "/")
                        continue
                    value = value.replace("\\", "/")
                if not os.path.isabs(value):
                    check[field_name] = os.path.normpath(
                        os.path.join(base, value))
            url = check.get("url")
            if check.get("type") == "screenshot" \
                    and isinstance(url, str) \
                    and url.lower().startswith("file:"):
                rest = url[5:]
                if rest and not rest.startswith("/") \
                        and not re.match(r"^[A-Za-z]:", rest):
                    # Relative file: URL: the claim's page, not
                    # whatever sits in the server cwd.
                    import urllib.parse
                    suffix = ""
                    for sep in ("?", "#"):
                        at = rest.find(sep)
                        if at != -1:
                            suffix = rest[at:]
                            rest = rest[:at]
                            break
                    absolute = os.path.normpath(os.path.join(
                        base, urllib.parse.unquote(
                            rest.replace("\\", "/"))))
                    check["url"] = "file://" + \
                        urllib.request.pathname2url(absolute) + suffix
    return claim


def _load_yaml_fallback(text: str, path: str):
    """YAML for the builtin fallback verifier.

    Prefer the engine's deterministic subset parser, so a claim
    means the same thing here as in load_claim. The old code went
    straight to yaml.safe_load, which silently kept the last of
    duplicate keys (a reviewer reads the first "checks", the
    verifier ran the second), expanded anchors/aliases (a small
    alias bomb becomes tens of millions of checks), built cyclic
    structures, and turned dates/!!set into Python objects the
    verifier then mishandled. PyYAML is now only a last resort
    for a broken engine install, with the node graph checked
    first: duplicate keys, non-plain tags, cycles, and expanded
    size are all rejected before anything is constructed."""
    try:
        from .claim import _parse_yaml, ClaimError
    except ImportError:
        pass
    else:
        try:
            return _parse_yaml(text, path)
        except ClaimError as exc:
            raise ValueError(str(exc)) from exc
    import yaml  # only needed when the engine cannot be imported
    loader = yaml.SafeLoader(text)
    try:
        node = loader.get_single_node()
    except yaml.YAMLError as exc:
        raise ValueError(f"{path}: invalid YAML: {exc}") from exc
    except RecursionError as exc:
        loader.dispose()
        raise ValueError(
            f"{path}: claim nesting is absurdly deep") from exc
    if node is None:
        raise ValueError(
            f"{path}: empty claim file (nothing but comments "
            f"or blank lines; write one with "
            f"`showproof init <path>`, or fill in "
            f"task/claim/checks)")
    try:
        _check_yaml_node_graph(node, yaml)
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc
    try:
        return loader.construct_document(node)
    except yaml.YAMLError as exc:
        raise ValueError(f"{path}: invalid YAML: {exc}") from exc
    except RecursionError as exc:
        raise ValueError(
            f"{path}: claim nesting is absurdly deep") from exc
    finally:
        loader.dispose()


_YAML_PLAIN_TAGS = {
    "tag:yaml.org,2002:str", "tag:yaml.org,2002:int",
    "tag:yaml.org,2002:float", "tag:yaml.org,2002:bool",
    "tag:yaml.org,2002:null", "tag:yaml.org,2002:seq",
    "tag:yaml.org,2002:map",
}


def _check_yaml_node_graph(root, yaml) -> None:
    """Reject dup keys / exotic tags / cycles / alias bombs in a
    composed PyYAML node graph, counting expanded (post-alias)
    nodes. Shared acyclic subtrees count once per use, which is
    what construction + verification would pay."""
    budget = [1_000_000]
    path = set()

    def walk(node, depth):
        budget[0] -= 1
        if budget[0] < 0:
            raise ValueError(
                "YAML claim expands to over 1000000 values "
                "(anchor/alias expansion?); spell values out")
        if depth > 200:
            raise ValueError("YAML claim nesting is absurdly deep")
        if node.tag not in _YAML_PLAIN_TAGS:
            raise ValueError(
                f"YAML tag {node.tag!r} is outside the claim "
                f"subset")
        if id(node) in path:
            raise ValueError(
                "YAML claim is cyclic (self-referential alias); "
                "spell values out")
        path.add(id(node))
        try:
            if isinstance(node, yaml.MappingNode):
                seen = set()
                for key_node, value_node in node.value:
                    marker = (key_node.tag,
                              getattr(key_node, "value", None))
                    if marker in seen:
                        raise ValueError(
                            f"duplicate key {marker[1]!r} in claim "
                            f"YAML")
                    seen.add(marker)
                    walk(key_node, depth + 1)
                    walk(value_node, depth + 1)
            elif isinstance(node, yaml.SequenceNode):
                for child in node.value:
                    walk(child, depth + 1)
        finally:
            path.discard(id(node))

    walk(root, 0)


class _EngineUnavailable(ImportError):
    """Engine modules cannot be imported at all (builtin fallback time).

    Raised only around the imports themselves: an ImportError from
    inside a running check must NOT trigger the fallback, or every
    check (command checks included) would run a second time.
    """


def _resolve_claim(args: dict):
    """Inline claim or claim file -> validated engine Claim object."""
    try:
        from .claim import load_claim, parse_claim
    except ImportError as exc:
        raise _EngineUnavailable(str(exc)) from exc
    if args.get("claim") is not None:
        claim = parse_claim(args["claim"], source="<inline claim>")
        claim.base_dir = os.getcwd()
        return claim
    if args.get("claim_path"):
        return load_claim(args["claim_path"])
    raise ValueError("pass claim_path or an inline claim object")


def _assert_outputs_safe(args: dict, claim) -> None:
    """Refuse report outputs that would overwrite the proof itself.

    The CLI grew this guard (``--sarif claim.json`` destroyed the
    claim, ``--junit evidence.txt`` replaced the verified evidence,
    ``--bundle <claim dir>`` overwrote an evidence index.html, and
    ``--sarif`` == ``--junit`` silently kept only the second
    report, all exiting PASS); the MCP path called the writers
    directly and kept every one of those holes. Runs before any
    check, so a bad output path is an error with no command side
    effects -- as is a FIFO/directory output, which the writers
    would only reject after the checks already ran."""
    outputs = []
    for flag in ("sarif", "junit"):
        if args.get(flag):
            outputs.append((args[flag], flag))
    if args.get("outdir"):
        outputs += [(os.path.join(args["outdir"], name), "outdir")
                    for name in ("index.html", "receipt.json",
                                 "receipt.md")]
    if not outputs:
        return
    for output, flag in outputs:
        # A component over NAME_MAX (255 bytes) can never be
        # created; without this the writer only failed with
        # ENAMETOOLONG after the checks already ran (command
        # side effects included), despite the documented
        # refuse-before-any-check guard.
        if any(len(os.fsencode(part)) > 255
               for part in output.split(os.sep)):
            raise ValueError(
                f"{flag} output has a path component over "
                f"255 bytes and cannot be created: "
                f"{_echo(output)}")
        if os.path.lexists(output) and not os.path.islink(output) \
                and not os.path.isfile(output):
            raise ValueError(
                f"{flag} output exists and is not a regular file "
                f"(pass a file path, not a directory): "
                f"{output}")
        parent = os.path.dirname(os.path.abspath(output))
        while not os.path.lexists(parent):
            parent = os.path.dirname(parent)
        if not os.path.isdir(parent):
            raise ValueError(
                f"{flag} output parent is not a directory: {output}")
    if args.get("outdir") and os.path.lexists(args["outdir"]) \
            and not os.path.isdir(args["outdir"]):
        raise ValueError(
            f"outdir exists and is not a directory: {args['outdir']}")
    if args.get("outdir"):
        # CLI parity: a regular file sitting at outdir/evidence
        # only failed in the bundle writer, after the checks
        # (command side effects included) already ran. A
        # symlink there is the writer's to replace, as in CLI.
        evidence_dir = os.path.join(args["outdir"], "evidence")
        if os.path.lexists(evidence_dir) \
                and not os.path.islink(evidence_dir) \
                and not os.path.isdir(evidence_dir):
            raise ValueError(
                f"evidence bundle path exists and is not a "
                f"directory: {evidence_dir} (rename or remove "
                f"it, or choose another outdir directory)")
    # Writability shape, refused before any check: a sarif/
    # junit parent (or bundle dir) the server cannot write
    # only failed in the writer with PermissionError, after
    # command checks already ran -- the guard's whole point
    # is no side effects on a bad output path. The writers
    # replace via a temp file beside the target, so the
    # parent directory needs write+execute (the existing
    # file's own mode does not matter); a bundle needs its
    # directory (and evidence/ when present) writable, or
    # the nearest existing ancestor writable when the chain
    # still has to be created.
    def require_writable_dir(path, flag, what):
        ancestor = os.path.abspath(path)
        while not os.path.lexists(ancestor):
            ancestor = os.path.dirname(ancestor)
        if os.path.isdir(ancestor) and not os.access(
                ancestor, os.W_OK | os.X_OK):
            raise ValueError(
                f"{flag} output {what} is not writable: "
                f"{path} (choose a writable directory)")

    for flag in ("sarif", "junit"):
        if args.get(flag):
            require_writable_dir(
                os.path.dirname(os.path.abspath(args[flag])),
                flag, "parent directory")
    if args.get("outdir"):
        require_writable_dir(args["outdir"], "outdir", "directory")
        evidence_dir = os.path.join(args["outdir"], "evidence")
        if os.path.isdir(evidence_dir) \
                and not os.path.islink(evidence_dir):
            require_writable_dir(evidence_dir, "outdir",
                                 "evidence directory")
    if args.get("outdir"):
        # The bundle directory is owned by the bundle writer: it
        # fills it with receipts, evidence/ copies, and per-check
        # copies (check-N/, image-*/screenshot-*/data-*), then the
        # sarif/junit writer runs last and atomically replaces
        # whatever sits at its path. A report aimed inside the
        # bundle (outdir/evidence/<evidence name> was the proven
        # case) overwrote the bundle's evidence copy after the
        # receipt hashed it, so evidence_map/evidence_sha256
        # described bytes no longer in the bundle -- under PASS.
        # A report path equal to the outdir itself likewise only
        # failed in the writer, after checks and bundle ran.
        # Refuse both before any check; reports go beside the
        # bundle, not in it. Parent symlinks are resolved (a
        # symlinked parent into the bundle is still inside),
        # the final component is not (the writer replaces a
        # symlinked entry itself, never its target), and the
        # comparison case/NFC-folds like the CLI guard and the
        # bundle's own dest-name folding, for case-insensitive
        # / normalising filesystems (an NFD-spelled report
        # path into an NFC bundle dir is inside it there;
        # this guard case-folded only and let it through).
        def folded(path):
            return unicodedata.normalize("NFC", path).casefold()

        bundle_real = os.path.realpath(args["outdir"])
        bundle_abs = os.path.abspath(args["outdir"])
        for flag in ("sarif", "junit"):
            value = args.get(flag)
            if not value:
                continue
            absolute = os.path.abspath(value)
            entry = os.path.join(
                os.path.realpath(os.path.dirname(absolute)),
                os.path.basename(absolute))
            folded_entry = folded(entry)
            folded_bundle = folded(bundle_real)
            prefix = folded_bundle if folded_bundle.endswith(os.sep) \
                else folded_bundle + os.sep
            if folded(absolute) == folded(bundle_abs) \
                    or folded_entry == folded_bundle \
                    or folded_entry.startswith(prefix):
                raise ValueError(
                    f"{flag} output must not be the outdir bundle "
                    f"or inside it (the bundle writer owns that "
                    f"directory; a report there would overwrite "
                    f"bundle evidence/receipts): {value}")
    protected = []
    try:
        from .watch import watched_paths
        # Inline claims have no claim file; the placeholder only
        # adds a bogus protected path, evidence paths still count.
        protected = watched_paths(
            args.get("claim_path")
            or os.path.join(os.getcwd(), "<inline claim>"), claim)
    except Exception:
        if args.get("claim_path"):
            protected = [args["claim_path"]]
    protected.append(os.path.join(".showproof", "history.jsonl"))
    # The server's cwd is often the repo root while the claim
    # lives in a subdirectory whose committed history sits
    # beside it: sarif=<claim dir>/.showproof/history.jsonl
    # replaced those recorded verdicts under PASS, because only
    # the cwd-relative history was protected.
    base_dir = getattr(claim, "base_dir", None)
    if base_dir:
        protected.append(os.path.join(
            base_dir, ".showproof", "history.jsonl"))

    def path_key(path):
        # Identity of the directory entry a no-follow writer will
        # replace: parent symlinks resolved, final component not.
        absolute = os.path.abspath(path)
        return os.path.join(os.path.realpath(os.path.dirname(absolute)),
                            os.path.basename(absolute))

    def same(output, other):
        # A symlinked output is unlinked and replaced by the
        # writer, so it only collides with the entry it sits on,
        # never with its target. A non-symlink output also
        # collides via realpath/hardlink aliasing.
        if path_key(output) in (path_key(other),
                                os.path.realpath(other)):
            return True
        if os.path.islink(output):
            return False
        if os.path.realpath(output) == os.path.realpath(other):
            return True
        try:
            return (os.path.exists(output) and os.path.exists(other)
                    and not os.path.islink(other)
                    and os.path.samefile(output, other))
        except OSError:
            return False

    for i, (output, flag) in enumerate(outputs):
        for other in protected:
            if same(output, other):
                raise ValueError(
                    f"{flag} output must not overwrite the claim, "
                    f"evidence it names, or the history file: "
                    f"{output}")
        for other, other_flag in outputs[:i]:
            if flag != other_flag and same(output, other):
                raise ValueError(
                    f"{flag} and {other_flag} outputs are the same "
                    f"file: {output}")


def _engine_verify(args: dict) -> dict:
    """Verify with the real engine: same schema, checks, and report as CLI."""
    # Writers imported before the checks run (like CLI check): a
    # broken report module must fail before command checks cause
    # side effects, not after.
    try:
        from .checks import run_checks
        from .cli import _normalize
        from .report import (compact_summary, load_since_receipt,
                             summarize, write_bundle, write_junit,
                             write_sarif)
    except ImportError as exc:
        raise _EngineUnavailable(str(exc)) from exc
    # Light gate resolves before anything runs, like CLI
    # _apply_light_gate: any min_strength with light is a usage
    # error (gate is exactly 50), never a relabelled bar
    # (direct _engine_verify callers get the same refusal
    # _call validation gives).
    mode = args.get("mode", "full")
    if mode not in ("full", "light"):
        raise ValueError(
            f'mode must be "full" or "light", got {_echo(repr(mode))}')
    light = mode == "light"
    explicit_gate = args.get("min_strength")
    if light and explicit_gate is not None:
        raise ValueError(
            f'mode="light" already sets the strength gate to '
            f'exactly {_LIGHT_MIN_STRENGTH}; drop min_strength, '
            f'or omit mode for the full route '
            f'(min_strength 80)')
    # Delta baseline loads before checks run (usage error first).
    since = load_since_receipt(args["since_receipt"]) \
        if args.get("since_receipt") else None
    claim = _resolve_claim(args)
    if light:
        # Same shape refusal as CLI check --light, before any
        # check runs (inline claims included).
        from .light import light_shape_error
        error = light_shape_error(claim.checks,
                                  label='mode="light"')
        if error:
            raise ValueError(error)
    _assert_outputs_safe(args, claim)
    ceiling = args.get("max_age_seconds")
    outdir = args.get("outdir")
    jobs = args.get("jobs", 1)
    no_commands = args.get("no_commands", False)
    results = [_normalize(r) for r in
               run_checks(claim, bundle_dir=outdir, jobs=jobs,
                          no_commands=no_commands,
                          max_age_ceiling_seconds=ceiling)]
    claim_dict = claim.to_dict()
    if ceiling is not None:
        own = claim_dict.get("max_age_seconds")
        # Stash the claim's own limit so claim_hash does not
        # change with an operator ceiling (see report.claim_hash).
        claim_dict["_claim_max_age_seconds"] = own
        claim_dict["max_age_seconds"] = (
            ceiling if own is None else min(own, ceiling))
    min_strength = explicit_gate
    if light:
        # Private run-state mark, exactly like CLI check --light:
        # every emitter (compact payload, bundle, JUnit, SARIF)
        # labels the receipt light / not full proof from it, and
        # a claim file cannot set it (claim_hash excludes "_").
        claim_dict["_light_mode"] = True
        if min_strength is None:
            min_strength = _LIGHT_MIN_STRENGTH
        # Same red/green verification as CLI check --light,
        # before bundle/payload emitters judge the results.
        from .light import apply_light_red_green
        apply_light_red_green(
            claim_dict, results,
            getattr(claim, "base_dir", ".") or ".")
    def _write_payload():
        if args.get("compact") or since is not None or light:
            # Bundle still written when outdir set; stdout
            # payload stays compact either way.
            if outdir:
                write_bundle(claim_dict, results, outdir,
                             min_strength=min_strength)
            payload = compact_summary(
                claim_dict, results,
                min_strength=min_strength, since=since)
        else:
            payload = write_bundle(
                claim_dict, results, outdir,
                min_strength=min_strength) if outdir \
                else summarize(claim_dict, results,
                               min_strength=min_strength)
        if args.get("junit"):
            write_junit(claim_dict, results, args["junit"],
                        min_strength=min_strength)
            payload["junit"] = args["junit"]
        if args.get("sarif"):
            write_sarif(claim_dict, results, args["sarif"],
                        claim_path=args.get("claim_path"),
                        min_strength=min_strength)
            payload["sarif"] = args["sarif"]
        return payload

    payload = _write_payload()
    # Re-verify the lock after the writers (bundle/junit/
    # sarif run after run_checks' after-checks verification):
    # a mutation landing during them must flip the payload
    # and the written reports, not ride under a PASS.
    try:
        from .cli import _input_lock_failure
        _lock_failure = _input_lock_failure(
            claim_dict, getattr(claim, "base_dir", ".") or ".",
            "after report writers")
    except Exception:
        _lock_failure = None
    if _lock_failure is not None:
        results.append(_lock_failure)
        payload = _write_payload()
        _again = _input_lock_failure(
            claim_dict, getattr(claim, "base_dir", ".") or ".",
            "after report writers")
        if _again is not None:
            _lock_failure.update(_again)
            payload = _write_payload()
    if args.get("max_age_seconds") is not None:
        payload["max_age_seconds"] = args["max_age_seconds"]
    # Echo the mode actually applied, so a caller can prove safe
    # mode was on (not silently dropped) from the receipt alone.
    payload["no_commands"] = bool(no_commands)
    return payload


def _engine_lint_explain(name: str, args: dict) -> dict:
    """lint/explain run NOTHING: static analysis of the claim only,
    mirroring `showproof lint --json` / `showproof explain --json`."""
    claim = _resolve_claim(args)
    try:
        from .explain import explain_claim, lint_claim
    except ImportError as exc:
        raise _EngineUnavailable(str(exc)) from exc
    if name == "showproof_explain":
        return explain_claim(claim)
    warnings = lint_claim(claim)
    payload = {"claim": args.get("claim_path") or "<inline claim>",
               "warnings": warnings, "ok": not warnings}
    strength = None
    try:
        from .strength import proof_strength, strength_gate
        strength = proof_strength(claim)
        payload["proof_strength"] = strength
        if args.get("min_strength") is not None:
            gate = strength_gate(strength, args["min_strength"])
            payload["strength_gate"] = gate
            payload["ok"] = payload["ok"] and gate["passed"]
    except ImportError:
        if args.get("min_strength") is not None:
            # A requested gate must never silently drop: without
            # the scorer there is no honest ok to return.
            raise ValueError(
                "showproof strength scorer unavailable; cannot "
                "honour min_strength -- refusing to silently "
                "drop the gate (reinstall showproof, or call "
                "without min_strength)")
        pass  # score is advisory; warnings are the verdict
    # Same next step CLI lint --json carries: warnings are not a
    # hard gate at strength >= 80, interrogate is next.
    from .explain import lint_next_action
    payload["next_action"] = lint_next_action(
        claim, warnings, args.get("claim_path"),
        strength=strength)
    return payload


def _engine_compare(args: dict) -> dict:
    """Diff two receipts: read-only, like CLI `compare`.

    No builtin fallback: a diff that cannot run the real
    recomputation must error, never approximate a verdict from
    summary fields a forged receipt controls."""
    for field_name in ("old_path", "new_path"):
        if not args.get(field_name):
            raise ValueError(
                f"showproof_compare needs {field_name} (a bundle "
                f"directory or receipt.json file)")
    try:
        from .compare import (CompareError, compare_gate,
                              compare_receipts, load_receipt)
    except ImportError as exc:
        raise ValueError(
            "showproof engine unavailable; cannot compare "
            "receipts without it (reinstall showproof)") from exc
    try:
        report = compare_receipts(
            load_receipt(args["old_path"]),
            load_receipt(args["new_path"]),
            old_source=args["old_path"],
            new_source=args["new_path"])
    except CompareError as exc:
        raise ValueError(str(exc)) from exc
    # ok mirrors the regression gate exactly, so isError keys
    # on it: the hand-rolled subset missed strength_gate_lowered
    # (old bar 80, new receipt ungated at strength 50, every
    # check passing read ok=true -- the bar quietly dropped),
    # swapped timestamps, a missing claim hash, and a changed
    # claim with no recorded strength, all of which the gate
    # refuses as untrustworthy. Plain CLI compare still exits
    # 0 as a report; the MCP ok is the agent-facing verdict.
    code, reason = compare_gate(report)
    report["ok"] = code == 0
    if args.get("fail_on_regression"):
        report["gate"] = {"passed": code == 0,
                          "exit_code": code, "reason": reason}
    return report


def _as_dict(payload) -> dict:
    if isinstance(payload, dict):
        return payload
    if hasattr(payload, "to_dict"):
        return payload.to_dict()
    if hasattr(payload, "__dataclass_fields__"):
        import dataclasses
        return dataclasses.asdict(payload)
    raise ValueError(f"fix engine returned unusable result: {payload!r}")


def _annotate_fix_payload(payload) -> dict:
    """Top-level verdict + per-entry FIXED/RE-ENCODED label.

    The CLI text report prints [RE-ENCODED] for an encode whose
    file still fails its checks (loop-269); the MCP payload
    carried only ok=true + still_failing, so an agent skimming
    fixes[].ok read a capped letterbox re-encode as repaired.
    Mirror format_fix_report's label exactly (still_failing,
    defaulting to the after verdict, or a failed strength gate
    means RE-ENCODED) on both the engine and CLI-fallback
    routes -- the fallback also lacked the top-level verdict
    the engine route sets. A non-object payload is unusable,
    never a verdict."""
    if not isinstance(payload, dict):
        raise ValueError(
            f"fix engine returned unusable result: {payload!r}")
    after = payload.get("after") or payload.get("before") or {}
    if isinstance(after, dict) and after.get("verdict"):
        payload.setdefault("verdict", after["verdict"])
    gate = payload.get("strength_gate") or (
        after.get("strength_gate")
        if isinstance(after, dict) else None)
    gate_failed = bool(isinstance(gate, dict)
                       and not gate.get("passed"))
    fixes = payload.get("fixes")
    if isinstance(fixes, list):
        for entry in fixes:
            if not isinstance(entry, dict):
                continue
            if not entry.get("ok"):
                entry["label"] = "UNFIXABLE"
                continue
            still = entry.get(
                "still_failing",
                not (isinstance(after, dict)
                     and after.get("verdict") == "PASS"))
            entry["label"] = "RE-ENCODED" if (still or gate_failed) \
                else "FIXED"
    return payload


def _engine_fix(args: dict) -> dict:
    """Fix via the engine's fix module, else the `showproof fix` CLI.

    Never invents a result: if neither route exists or the CLI gives no
    JSON, raise so the tool call is an honest error, not a fake PASS.
    """
    claim_path = args.get("claim_path")
    if not claim_path:
        raise ValueError("showproof_fix needs claim_path (fixing writes "
                         "files next to the claim; inline claims cannot "
                         "be fixed)")
    if args.get("outdir"):
        # The after-fix bundle must not overwrite the claim or its
        # evidence (same guard as check); refuse before any repair.
        _assert_outputs_safe(args, _resolve_claim(args))
    try:
        from . import fix as fix_mod
    except ImportError:
        fix_mod = None
    if fix_mod is not None:
        for fn_name in ("fix_claim", "run_fix", "fix"):
            fn = getattr(fix_mod, fn_name, None)
            if callable(fn):
                # Decide the call shape from the signature, never by
                # catching TypeError: a TypeError raised INSIDE the fix
                # would otherwise re-run the whole fix a second time.
                params = inspect.signature(fn).parameters
                var_kw = any(p.kind is inspect.Parameter.VAR_KEYWORD
                             for p in params.values())
                if args.get("min_strength") is not None \
                        and "min_strength" not in params \
                        and not var_kw:
                    # Same rule as safe mode: a gate the engine
                    # cannot honour must not silently drop.
                    raise ValueError(
                        "this showproof fix engine does not support "
                        "min_strength; refusing to fix without the "
                        "gate (upgrade showproof, or call without "
                        "min_strength)")
                if args.get("no_commands") \
                        and "no_commands" not in params and not var_kw:
                    # Safe mode is a gate, not a preference: an
                    # engine that cannot honour it must not run
                    # the claim's commands anyway.
                    raise ValueError(
                        "this showproof fix engine does not support "
                        "no_commands safe mode; refusing to fix an "
                        "untrusted claim without it (upgrade "
                        "showproof, or read every command and call "
                        "without no_commands)")
                kwargs = {}
                for key, value in (("outdir", args.get("outdir")),
                                   ("jobs", args.get("jobs", 1)),
                                   ("min_strength",
                                    args.get("min_strength")),
                                   ("no_commands",
                                    args.get("no_commands", False))):
                    if key in params or var_kw:
                        kwargs[key] = value
                return _annotate_fix_payload(
                    _as_dict(fn(claim_path, **kwargs)))
    cmd = [sys.executable, "-m", "showproof", "fix", claim_path, "--json"]
    if args.get("outdir"):
        cmd += ["--bundle", args["outdir"]]
    if args.get("jobs", 1) != 1:
        cmd += ["--jobs", str(args["jobs"])]
    if args.get("no_commands"):
        cmd.append("--no-commands")
    if args.get("min_strength") is not None:
        cmd += ["--min-strength", str(args["min_strength"])]
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True,
                              timeout=1800, stdin=subprocess.DEVNULL,
                              env=safe_env())
    except subprocess.TimeoutExpired:
        raise ValueError("showproof fix timed out after 1800s")
    try:
        return _annotate_fix_payload(json.loads(proc.stdout))
    except json.JSONDecodeError:
        tail = (proc.stderr or proc.stdout).strip().splitlines()[-3:]
        raise ValueError("showproof fix unavailable or failed "
                         f"(exit {proc.returncode}): " + " | ".join(tail))


def _collect_secret_values(args: dict) -> list:
    """Exact credential values a result must never echo back.

    Labelled patterns (``Bearer ...``) are scrubbed in _redact,
    but a command printing its claim-supplied env value, or the
    server's own SHOWPROOF_CHAIN_KEY it inherited, emits the bare
    value with no label to match. Collect claim env/header values
    and credential-named server environment values (length >= 8,
    so ``true``/``1``-style values never mangle a receipt)."""
    values = set()
    _, is_sensitive, _, labelled = _secret_scrubbers()

    def add(value):
        if isinstance(value, str) and len(value) >= 8:
            values.add(value)
            # "Bearer <token>" header: the token alone is the
            # part a command/header echo would print.
            parts = value.split(None, 1)
            if len(parts) == 2 and len(parts[1]) >= 8:
                values.add(parts[1])

    claim = args.get("claim")
    if not isinstance(claim, dict) and args.get("claim_path"):
        try:
            claim = _load_claim(args)
        except Exception:
            claim = None
    checks = claim.get("checks") if isinstance(claim, dict) else None
    for check in checks or []:
        if not isinstance(check, dict):
            continue
        for field_name in ("env", "headers"):
            mapping = check.get(field_name)
            if isinstance(mapping, dict):
                for value in mapping.values():
                    add(value)
        equals = check.get("equals")
        if isinstance(equals, dict):
            for key, value in equals.items():
                if is_sensitive(key):
                    add(value)
    for key, value in os.environ.items():
        if is_sensitive(key):
            add(value)
    # Every value the claim labels anywhere (URL userinfo/query,
    # command flags, needles, task): a bare quote of it in the
    # result is the same secret. Report's collector is the choke
    # point; standalone, walk claim strings with the strength
    # extractor directly.
    try:
        from .report import _known_secret_values
        values.update(_known_secret_values(claim or {}))
    except Exception:
        if labelled is not None and isinstance(claim, dict):
            stack = [claim]
            seen = set()
            while stack and len(seen) < 20000:
                item = stack.pop()
                if isinstance(item, dict):
                    if id(item) in seen:
                        continue
                    seen.add(id(item))
                    stack.extend(item.values())
                elif isinstance(item, (list, tuple)):
                    if id(item) in seen:
                        continue
                    seen.add(id(item))
                    if item and all(isinstance(v, str)
                                    for v in item):
                        for value in labelled(
                                " ".join(item), min_length=8):
                            add(value)
                    stack.extend(item)
                elif isinstance(item, str):
                    for value in labelled(item, min_length=8):
                        add(value)
    return sorted(values, key=len, reverse=True)


def _scrub_exact_secrets(payload, args: dict):
    values = _collect_secret_values(args)
    if not values:
        return payload
    # Every recognisable form (encoded/escaped/partial), via the
    # strength scrubber; exact replace only as standalone fallback.
    # Receipt strings repeat: cache per distinct string.
    _, _, make_scrubber, _ = _secret_scrubbers()
    variant_scrub = make_scrubber(values) \
        if make_scrubber is not None else None
    import bisect
    by_length = sorted(values, key=len)
    lengths = [len(value) for value in by_length]
    cache: dict = {}

    def scrub(obj, _depth=0):
        if _depth > 50:
            return obj
        if isinstance(obj, str):
            hit = cache.get(obj)
            if hit is not None:
                return hit
            if variant_scrub is not None:
                out = variant_scrub(obj)
            else:
                out = obj
                fit = bisect.bisect_right(lengths, len(obj))
                for value in reversed(by_length[:fit]):
                    if value in out:
                        out = out.replace(value, "***")
            if len(cache) < 8192 and len(obj) <= 4096:
                cache[obj] = out
            return out
        if isinstance(obj, dict):
            return {key: scrub(value, _depth + 1)
                    for key, value in obj.items()}
        if isinstance(obj, (list, tuple)):
            return [scrub(value, _depth + 1) for value in obj]
        return obj

    return scrub(payload)


def _engine_prove(args: dict) -> dict:
    """Full route via the CLI's cmd_prove: lint -> interrogate
    -> check, tool writes the receipt (gate 80 by default).

    No builtin fallback: a prove the engine cannot run is an
    honest error, never a plain check wearing prove's name."""
    claim_path = args.get("claim_path")
    if not claim_path:
        raise ValueError(
            "showproof_prove needs claim_path (prove invalidates "
            "and writes receipts beside the claim file; inline "
            "claims cannot prove)")
    try:
        from .cli import cmd_prove
    except Exception as exc:
        raise ValueError(
            "showproof engine unavailable; showproof_prove "
            "cannot run the full route (reinstall showproof, "
            "or run `showproof prove` on the CLI)") from exc
    import argparse
    import contextlib
    import io
    namespace = argparse.Namespace(
        claim=claim_path, json=False, full=False, bundle=None,
        receipt_out=args.get("receipt_out"),
        max_age_seconds=args.get("max_age_seconds"),
        max_attacks=args.get("max_attacks", 200),
        min_strength=args.get("min_strength", 80),
        no_commands=args.get("no_commands", False),
        jobs=args.get("jobs", 1), no_history=True,
        history_file=None, junit=None, sarif=None,
        github_summary=False)
    stdout, stderr = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(stdout), \
            contextlib.redirect_stderr(stderr):
        code = cmd_prove(namespace)
    receipt_path = namespace.receipt_out
    try:
        with open(receipt_path, encoding="utf-8") as fh:
            receipt = json.load(fh)
    except (OSError, ValueError) as exc:
        raise ValueError(
            f"prove exited {code} but left no readable receipt "
            f"at {receipt_path} ({exc.__class__.__name__}); "
            "done is not proven") from exc
    if not isinstance(receipt, dict):
        raise ValueError("prove receipt is not a JSON object; "
                         "done is not proven")
    receipt = dict(receipt)
    receipt["exit_code"] = code
    receipt["prove_lines"] = [
        line for line in stdout.getvalue().splitlines() if line]
    return receipt



def _call(name: str, args: dict) -> dict:
    if name not in _TOOL_NAMES:
        raise ValueError(
            f"unknown tool: {_echo(name)}"
            f"{_unknown_tool_hint(name)}")
    if not isinstance(args, dict):
        raise ValueError("tool arguments must be an object")
    args = dict(args)  # normalization below must not mutate caller
    # Unknown keys are almost always a typo ("claimpath") that would
    # otherwise surface as a misleading "pass claim_path..." error --
    # or worse, silently drop an intended gate.
    unknown = sorted(set(args) - _TOOL_ARGS[name])
    if unknown:
        def arg_hint(key):
            # CLI spellings agents carry over: --bundle is the
            # MCP outdir, badge/history flags have no MCP form
            # at all (badge --check is CLI-only; MCP verdicts
            # never append history, so there is nothing to
            # redirect). Name the real fix, not a difflib guess.
            folded = key.casefold().replace("-", "_") \
                if isinstance(key, str) else ""
            if folded == "light" and "mode" in _TOOL_ARGS[name]:
                return (' (light mode is mode="light" on '
                        'showproof_check, like CLI check --light)')
            if folded == "mode" and "mode" not in _TOOL_ARGS[name]:
                return (' (mode="light" is showproof_check only; '
                        'fix/lint/explain/compare judge in full)')
            if folded == "bundle" and "outdir" in _TOOL_ARGS[name]:
                return " (CLI --bundle is the MCP outdir argument)"
            if folded.startswith("badge") or folded == "label":
                return (" (badges are CLI-only: `showproof badge "
                        "claim.json --check badge.svg`; no MCP "
                        "badge tool or argument)")
            if folded in ("history_file", "no_history", "history"):
                return (" (MCP verdicts never append to "
                        ".showproof/history.jsonl; no history "
                        "argument exists)")
            return _did_you_mean(key, _TOOL_ARGS[name])

        shown = ", ".join(
            _echo(key) + arg_hint(key) for key in unknown[:8])
        if len(unknown) > 8:
            shown += f", and {len(unknown) - 8} more"
        raise ValueError(
            f"unknown argument(s) for {name}: {shown}; "
            f"valid: {', '.join(sorted(_TOOL_ARGS[name]))}")
    # Explicit null is not omission: min_strength/max_age_seconds/
    # sarif/junit/outdir null silently dropped the gate, ceiling,
    # or writer and ran ungated (jobs/no_commands already refused
    # null, so the surface disagreed with itself and with the
    # inputSchema, which allows no nulls). Omit optional
    # arguments instead of nulling them.
    nulls = sorted(key for key, value in args.items()
                   if value is None)
    if nulls:
        raise ValueError(
            f"argument(s) must not be null: {', '.join(nulls)}; "
            f"omit optional arguments instead")
    # Presence, not truthiness: claim={} plus a claim_path is still
    # "both", not a licence to silently ignore one of them.
    if args.get("claim") is not None \
            and args.get("claim_path") is not None:
        raise ValueError("pass claim_path or an inline claim, not both")
    if args.get("claim") is not None \
            and not isinstance(args["claim"], dict):
        # The two shapes agents actually confuse: a path (or a
        # JSON-encoded claim) in `claim`, the object in
        # `claim_path`. Name the right field; never auto-parse
        # or auto-load, the schema says object vs path.
        hint = ("; pass a claim file path as claim_path, or the "
                "parsed object as claim"
                if isinstance(args["claim"], str) else
                "; wrap the checks: {\"task\": \"...\", "
                "\"checks\": [...]} (a claim file may be a "
                "bare list; an inline claim may not)"
                if isinstance(args["claim"], list) else "")
        raise ValueError("claim must be an inline claim object "
                         "{claim, checks:[...]}, got "
                         f"{type(args['claim']).__name__}{hint}")
    for field_name in ("claim_path", "outdir", "sarif", "junit",
                       "old_path", "new_path", "since_receipt",
                       "receipt_out"):
        value = args.get(field_name)
        if value is not None and (not isinstance(value, str)
                                  or not value.strip()):
            hint = ("; pass the claim object as claim instead"
                    if field_name == "claim_path"
                    and isinstance(value, dict) else "")
            # Type, not repr: echoing a whole claim dict back
            # made a 200KB error frame out of a type mistake.
            got = _echo(value) if isinstance(value, str) \
                else type(value).__name__
            raise ValueError(f"{field_name} must be a non-empty "
                             f"string, got {got}{hint}")
        if value is not None and len(value) > 4096:
            # No usable path is this long (PATH_MAX), and the
            # loaders echo the path in their not-found errors:
            # a 200KB claim_path/old_path produced a 200KB
            # error frame. Refuse up front, bounded, before
            # any check or writer runs.
            raise ValueError(
                f"{field_name} is {len(value)} characters, "
                f"over the 4096 cap; not a usable file path")
        if value is not None and ("\x00" in value
                                  or _SURROGATE_RE.search(value)):
            # Claim paths already refuse these in the loader
            # with a named fix; output/compare paths reached
            # the writers/loaders and died with a bare
            # "embedded null byte" (compare even echoed the
            # raw NUL into its not-found message) -- after
            # command checks had run, for sarif/junit/outdir.
            raise ValueError(
                f"{field_name} contains a NUL byte or lone "
                f"surrogate; not a usable file path")
    # Normalise output spellings once, like the CLI guard:
    # the writers place temp files beside the lexical parent,
    # so sarif="nope/../out.sarif" (no nope/) and a trailing
    # slash ("out.sarif/") only failed in the writer, after
    # command checks already ran, while the CLI normalises
    # both and writes the report. "./-" keeps its spelling:
    # the documented literal file named "-", not stdout.
    for field_name in ("outdir", "sarif", "junit"):
        value = args.get(field_name)
        if value:
            normalised = os.path.normpath(value)
            if normalised != "-" or value == "-":
                args[field_name] = normalised
    # Integral floats (75.0, 2.0) are valid JSON Schema integers
    # and the engine's validate_min_strength accepts them "as
    # JSON numbers sometimes arrive" -- MCP is exactly where
    # they arrive, so rejecting them was schema drift. Any
    # other float is still an error, never a weaker gate.
    jobs = args.get("jobs", 1)
    if isinstance(jobs, float) and jobs.is_integer():
        jobs = args["jobs"] = int(jobs)
    if isinstance(jobs, bool) or not isinstance(jobs, int) \
            or not 1 <= jobs <= 64:
        raise ValueError(
            f"jobs must be an integer 1-64, got {_echo(repr(jobs))}")
    # Strict bool: "false"/0/1 must not silently mean safe mode off
    # (or on) -- a mistyped gate is an error, not a weaker check.
    if "no_commands" in args \
            and not isinstance(args["no_commands"], bool):
        raise ValueError(
            f"no_commands must be a boolean, "
            f"got {_echo(repr(args['no_commands']))}")
    if "fail_on_regression" in args \
            and not isinstance(args["fail_on_regression"], bool):
        raise ValueError(
            f"fail_on_regression must be a boolean, "
            f"got {_echo(repr(args['fail_on_regression']))}")
    if "compact" in args \
            and not isinstance(args["compact"], bool):
        raise ValueError(
            f"compact must be a boolean, "
            f"got {_echo(repr(args['compact']))}")
    if "mode" in args and args["mode"] not in ("full", "light"):
        raise ValueError(
            f'mode must be "full" or "light", '
            f'got {_echo(repr(args["mode"]))}')
    min_strength = args.get("min_strength")
    if isinstance(min_strength, float) \
            and min_strength.is_integer():
        min_strength = args["min_strength"] = int(min_strength)
    if min_strength is not None and (
            isinstance(min_strength, bool)
            or not isinstance(min_strength, int)
            or not 0 <= min_strength <= 100):
        raise ValueError(
            f"min_strength must be an integer 0-100, "
            f"got {_echo(repr(min_strength))}")
    if args.get("mode") == "light" and min_strength is not None:
        raise ValueError(
            f'mode="light" already sets the strength gate to '
            f'exactly {_LIGHT_MIN_STRENGTH}; drop min_strength, '
            f'or omit mode for the full route '
            f'(min_strength 80)')
    max_age = args.get("max_age_seconds")
    if max_age is not None:
        try:
            max_age_number = float(max_age) \
                if isinstance(max_age, (int, float)) \
                and not isinstance(max_age, bool) else None
        except OverflowError:
            max_age_number = None
        if max_age_number is None \
                or not math.isfinite(max_age_number) \
                or max_age_number < 0:
            raise ValueError(
                f"max_age_seconds must be a finite number "
                f">= 0, got {_echo(repr(max_age))}")
    if "max_attacks" in args:
        attacks = args["max_attacks"]
        if isinstance(attacks, float) and attacks.is_integer():
            attacks = args["max_attacks"] = int(attacks)
        if isinstance(attacks, bool) \
                or not isinstance(attacks, int) or attacks < 1:
            raise ValueError(
                f"max_attacks must be a positive integer, "
                f"got {_echo(repr(attacks))}")
    if name == "showproof_prove":
        return _scrub_exact_secrets(_engine_prove(args), args)
    if name == "showproof_compare":
        return _scrub_exact_secrets(_engine_compare(args), args)
    if name == "showproof_fix":
        return _scrub_exact_secrets(_engine_fix(args), args)
    if name in ("showproof_lint", "showproof_explain"):
        return _scrub_exact_secrets(
            _engine_lint_explain(name, args), args)
    try:
        return _scrub_exact_secrets(_engine_verify(args), args)
    except _EngineUnavailable:
        # Engine unavailable: builtin verifier, so a missing piece never
        # silently reads as PASS. But gates/writers the builtin
        # cannot honour must error, never silently drop: a caller
        # who asked for a SARIF file or a freshness limit and got a
        # plain verdict would believe both happened.
        dropped = [key for key in ("sarif", "junit", "max_age_seconds",
                                   "outdir", "min_strength")
                   if args.get(key) is not None]
        if args.get("mode") == "light":
            # The builtin cannot honour the exact gate-50 or the
            # light label; a plain verdict would read as full.
            dropped.append("mode")
        if dropped:
            raise ValueError(
                f"showproof engine unavailable; builtin verifier "
                f"cannot honour {', '.join(dropped)} -- refusing to "
                f"silently drop it (reinstall showproof, or call "
                f"without {', '.join(dropped)})")
        return _scrub_exact_secrets(
            _builtin_verify(_load_claim(args),
                            no_commands=args.get("no_commands", False)),
            args)



def _parse_message(line: str):
    """Strict JSON: duplicate keys and NaN/Infinity are not JSON and
    are smuggling vectors (a reviewer reads the first "name"/"checks",
    a lenient parser keeps the last). Numbers are strict too
    (_strict_float), mirroring claim files: an inline claim must
    mean the same over MCP as on disk."""
    def no_dupes(pairs):
        out = {}
        for key, value in pairs:
            if key in out:
                # Bounded echo, like every other error: a 200KB
                # duplicate key produced a 200KB error frame.
                raise ValueError(
                    f"duplicate key {_echo(repr(key))}")
            out[key] = value
        return out

    def no_constant(name):
        raise ValueError(f"invalid JSON constant {name}")

    return _loads_deep(line, object_pairs_hook=no_dupes,
                       parse_float=_strict_float,
                       parse_constant=no_constant)


def _valid_id(msg_id) -> bool:
    # JSON-RPC ids are strings or numbers, never bool/object/array.
    if isinstance(msg_id, bool):
        return False
    if isinstance(msg_id, str):
        # A lone-surrogate id cannot be echoed back as valid
        # Unicode JSON; reject it like any other bad id rather
        # than emitting a frame strict clients cannot parse.
        return not _SURROGATE_RE.search(msg_id)
    if isinstance(msg_id, int):
        return True
    return isinstance(msg_id, float) and math.isfinite(msg_id)


def _id_key(msg_id):
    """Correlation key for an id: numeric ids compare by value,
    so a call sent with id 1 is cancelled by requestId 1.0 (and
    vice versa) -- keying on json.dumps spelled them apart and
    the cancelled response was sent anyway. String ids stay a
    separate space from numbers ("1" is not 1)."""
    if isinstance(msg_id, float) and msg_id.is_integer():
        msg_id = int(msg_id)
    return (type(msg_id).__name__, msg_id)


def _frame_safe(obj, _depth=0):
    """Copy with non-finite floats as strings and lone
    surrogates replaced: json.dumps would emit bare
    NaN/Infinity or surrogate escapes, neither of which is
    valid JSON text for strict MCP clients (one bad evidence
    number or filename must not kill the session)."""
    if isinstance(obj, float) and not math.isfinite(obj):
        return str(obj)
    if isinstance(obj, str):
        # Evidence filenames with invalid-UTF-8 bytes arrive as
        # surrogateescape strings; dumps would emit lone-
        # surrogate escapes strict frame parsers reject. ASCII
        # text cannot carry a surrogate; most frame strings
        # paid the regex scan to learn that.
        return obj if obj.isascii() \
            else _SURROGATE_RE.sub("\ufffd", obj)
    if _depth > 50:
        return "[nested too deep]"
    if isinstance(obj, dict):
        return {(k if k.isascii()
                 else _SURROGATE_RE.sub("\ufffd", k))
                if isinstance(k, str) else k:
                _frame_safe(v, _depth + 1)
                for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_frame_safe(v, _depth + 1) for v in obj]
    return obj


_SECRET_SCRUBBERS = None


def _secret_scrubbers():
    """(redact_secrets, is_sensitive_key, make_secret_scrubber,
    labelled_secret_values), loaded once per process.

    _scrub_secrets_obj recurses per node and used to re-run this
    loader for every node -- an import lookup per receipt node in
    package mode, and a full strength.py re-exec per node when
    standalone. The tuple never changes within a process."""
    global _SECRET_SCRUBBERS
    if _SECRET_SCRUBBERS is None:
        _SECRET_SCRUBBERS = _load_secret_scrubbers()
    return _SECRET_SCRUBBERS


def _load_secret_scrubbers():
    """(redact_secrets, is_sensitive_key, make_secret_scrubber,
    labelled_secret_values) from strength.py, loaded as a sibling
    when run standalone; coarse regexes if even that fails (a
    labelled credential must not ride out in a result)."""
    try:
        from .strength import (_is_sensitive_key,
                               labelled_secret_values,
                               make_secret_scrubber, redact_secrets)
        return (redact_secrets, _is_sensitive_key,
                make_secret_scrubber, labelled_secret_values)
    except Exception:
        pass
    try:
        import importlib.util as _ilu
        spec = _ilu.spec_from_file_location(
            "showproof_strength",
            os.path.join(os.path.dirname(os.path.abspath(__file__)),
                         "strength.py"))
        module = _ilu.module_from_spec(spec)
        spec.loader.exec_module(module)
        return (module.redact_secrets, module._is_sensitive_key,
                module.make_secret_scrubber,
                module.labelled_secret_values)
    except Exception:
        def redact_secrets(text):
            if not isinstance(text, str):
                return text
            text = re.sub(r"\b(Bearer|Basic)(\s+)[A-Za-z0-9._~+/=-]+",
                          r"\1\2***", text, flags=re.IGNORECASE)
            # Known-token shapes, coarse copy of strength's mask:
            # the fallback must not leak what the real scrubber
            # would have caught.
            text = re.sub(
                r"\bsk-[A-Za-z0-9_-]{8,}|(?:sk|rk)_(?:live|test)_"
                r"[A-Za-z0-9]{8,}|whsec_[A-Za-z0-9]{16,}|"
                r"AIza[0-9A-Za-z_-]{20,}|glpat-[0-9A-Za-z_-]{16,}|"
                r"npm_[0-9A-Za-z]{20,}|pypi-[0-9A-Za-z_-]{16,}|"
                r"hf_[0-9A-Za-z]{20,}|shpat_[0-9a-fA-F]{16,}|"
                r"SG\.[0-9A-Za-z_-]{16,}\.[0-9A-Za-z_-]{16,}|"
                r"gh[pousr]_[A-Za-z0-9]{20,}|"
                r"github_pat_[A-Za-z0-9_]{20,}|"
                r"AKIA[0-9A-Z]{16}|(?-i:ASIA[0-9A-Z]{16})|"
                r"xox[baprs]-[A-Za-z0-9-]{10,}|"
                r"ya29\.[0-9A-Za-z_-]{16,}|"
                r"(?-i:AGE-SECRET-KEY-1[0-9A-Z]{20,})|"
                r"gsk_[A-Za-z0-9]{20,}|xai-[A-Za-z0-9]{20,}|"
                r"pplx-[A-Za-z0-9]{20,}|dop_v1_[a-f0-9]{32,}|"
                r"sq0(?:atp|csp)-[0-9A-Za-z_-]{16,}|"
                r"r8_[A-Za-z0-9]{20,}|"
                r"eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\."
                r"[A-Za-z0-9_-]*",
                "***", text, flags=re.IGNORECASE)
            text = re.sub(r"(://)[^/@\s'\"]*@", r"\1***@", text)
            return re.sub(
                r"([?&;#][\w-]*(?:key|token|secret|password|auth|"
                r"credential|session|cookie|signature|code|sig|jwt)"
                r"[\w-]*=)[^&\s'\"]+",
                r"\1***", text, flags=re.IGNORECASE)

        def is_sensitive(name):
            return bool(re.search(
                r"token|secret|passw|passcode|passphrase|pwd|otp|"
                r"api[-_]?key|auth|credential|private|session|"
                r"cookie|signature",
                str(name), re.IGNORECASE))

        return redact_secrets, is_sensitive, None, None


def _scrub_secrets_obj(obj, _depth=0, _cache=None):
    """Every string through redact_secrets; a string stored under
    a credential-named key replaced outright. Lint/explain already
    did this; check/fix results did not, so a task or check name
    carrying ``Bearer ...`` / ``?api_key=...`` rode out verbatim
    in the receipt agents log and paste. The bare field name
    ``key`` (which JSON key was checked) is not a credential."""
    if _depth > 50:
        return obj
    redact_secrets, is_sensitive, _, _ = _secret_scrubbers()
    # Receipt strings and keys repeat across checks; redact and
    # credential-label verdicts cache per distinct string/key
    # for this one scrub (bounded, short strings only).
    if _cache is None:
        _cache = ({}, {})
    text_cache, key_cache = _cache
    if isinstance(obj, str):
        hit = text_cache.get(obj)
        if hit is None:
            hit = redact_secrets(obj)
            if len(text_cache) < 8192 and len(obj) <= 4096:
                text_cache[obj] = hit
        return hit

    def sensitive(key):
        verdict = key_cache.get(key) \
            if isinstance(key, str) else None
        if verdict is None:
            verdict = is_sensitive(key)
            if isinstance(key, str) and len(key) <= 256 \
                    and len(key_cache) < 4096:
                key_cache[key] = verdict
        return verdict

    if isinstance(obj, dict):
        return {key: ("***" if isinstance(value, str)
                      and str(key).lower() != "key"
                      and sensitive(key)
                      else _scrub_secrets_obj(value, _depth + 1,
                                              _cache))
                for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_scrub_secrets_obj(value, _depth + 1, _cache)
                for value in obj]
    return obj


def _redact(payload):
    """Payload/text with local paths and labelled credentials
    redacted for the MCP client.

    Tool results get logged/pasted by agents, so they follow the
    receipt rule (cwd-relative inside, bare name outside) — this
    covers verify evidence, evidence_map keys, lint/explain source,
    and fix claim files at one choke point. Falls back to loading
    report.py as a sibling when run standalone; if even that fails,
    a coarse absolute-path scrub still beats leaking."""
    try:
        from .report import redact_paths, redact_text
    except Exception:
        try:
            import importlib.util as _ilu
            spec = _ilu.spec_from_file_location(
                "showproof_report",
                os.path.join(os.path.dirname(os.path.abspath(__file__)),
                             "report.py"))
            module = _ilu.module_from_spec(spec)
            spec.loader.exec_module(module)
            redact_paths, redact_text = module.redact_paths, \
                module.redact_text
        except Exception:
            if isinstance(payload, str):
                payload = re.sub(r"(?<![\w.:/~%+=-])/[^\s'\"]+",
                                 lambda m: m.group(0).rsplit("/", 1)[-1],
                                 payload)
            return _scrub_secrets_obj(payload)
    redacted = redact_text(payload) if isinstance(payload, str) \
        else redact_paths(payload)
    return _scrub_secrets_obj(redacted)


def _tool_result(payload: dict) -> dict:
    # Bound last, after redaction/scrubbing of the full strings:
    # the payload is sent twice (text + structuredContent), and
    # explain/lint/compare payloads do not pass summarize().
    payload = _bound_echo(_frame_safe(_redact(payload)))
    # Any non-PASS verdict in the payload makes it an error
    # result -- a top-level "PASS" contradicting a FAILing
    # after-fix verdict must not read as success to a client
    # keying on isError. ("before" FAIL + "after" PASS is a
    # successful fix, not error.) The same honesty extends to
    # the gates under the verdict: a failed strength/regression
    # gate or a still_failing (RE-ENCODED) fix entry is an
    # error even if a contradictory PASS headline rides above
    # it -- the engine keeps these consistent, but isError is
    # the last line an agent reads, so it must not depend on
    # that consistency.
    verdicts = [payload.get("verdict")]
    after = payload.get("after")
    if isinstance(after, dict):
        verdicts.append(after.get("verdict"))
    gates = [payload.get("strength_gate"), payload.get("gate")]
    if isinstance(after, dict):
        gates.append(after.get("strength_gate"))
    gate_failed = any(isinstance(gate, dict)
                      and gate.get("passed") is False
                      for gate in gates)
    fixes = payload.get("fixes")
    still_failing = isinstance(fixes, list) and any(
        isinstance(entry, dict)
        and entry.get("still_failing") is True
        for entry in fixes)
    return {"content": [{"type": "text",
                         "text": json.dumps(payload, indent=2,
                                            allow_nan=False)}],
            # Machine-readable twin of the text block (2025-06-18+);
            # older clients ignore the unknown field.
            "structuredContent": payload,
            "isError": any(verdict is not None and verdict != "PASS"
                           for verdict in verdicts)
                       or payload.get("ok") is False
                       or gate_failed or still_failing}


def _parse_argv(argv) -> int | None:
    """None = serve; an int = exit with that code, serving nothing.

    Argparse, like the `showproof` CLI, so `--help`/`--version`
    (and their unambiguous abbreviations) exit 0 and an unknown
    or positional argument exits 2 -- the old main() ignored argv
    entirely, so `showproof-mcp --help` (or a typo'd flag in an
    MCP client config) started the server and hung on stdin
    instead of answering. Help goes to stdout, errors to stderr;
    neither touches the protocol channel, which is only claimed
    once serving actually starts.
    """
    import argparse

    parser = argparse.ArgumentParser(
        prog="showproof-mcp",
        description="showproof MCP server (stdio): verify an "
                    "agent's done-claim against real evidence "
                    "over newline-delimited JSON-RPC. Run with "
                    "no arguments and point your MCP client at "
                    "this command; it reads requests on stdin "
                    "and writes responses on stdout.",
        epilog="tools: " + ", ".join(tool["name"] for tool in TOOLS)
               + ". Exit codes: 0 clean EOF / --help / --version, "
                 "2 usage error.")
    parser.add_argument("--version", action="version",
                        version=f"showproof-mcp {__version__}")
    try:
        parser.parse_args(argv)
        sys.stdout.flush()
        sys.stderr.flush()
    except SystemExit as exit_exc:
        # --help/--version (0) or a usage error (2): argparse
        # already printed. Return the code instead of raising,
        # like the pre-commit entry points; a write failure
        # (--help >/dev/full, closed pipe) must not turn the
        # answer into a traceback or a lying exit 0.
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except BrokenPipeError:
                return 141
            except OSError:
                return exit_exc.code if isinstance(
                    exit_exc.code, int) and exit_exc.code else 2
        return exit_exc.code if isinstance(exit_exc.code, int) \
            else 2
    except BrokenPipeError:
        return 141
    except OSError:
        return 2
    return None


def main(argv=None) -> int:
    # argv first, before stdout becomes the protocol channel:
    # --help/--version/usage errors answer and exit without
    # serving (and without reading stdin).
    exit_code = _parse_argv(sys.argv[1:] if argv is None else argv)
    if exit_code is not None:
        return exit_code
    # stdout is the protocol channel: anything the engine or a check
    # prints must go to stderr, never corrupt a JSON-RPC frame.
    protocol_out = sys.stdout
    sys.stdout = sys.stderr
    write_lock = threading.Lock()
    inflight = threading.BoundedSemaphore(_MAX_INFLIGHT_CALLS)
    workers: list[threading.Thread] = []
    # Ids of tool calls currently running, and the subset the
    # client cancelled (notifications/cancelled): a cancelled
    # call's response is suppressed, as MCP requires. The work
    # itself cannot be unwound (a command check may already have
    # run), so cancellation is not a side-effect undo -- safe
    # mode is the gate for untrusted claims. Only ids actually
    # in flight are recorded, so cancelling an unknown/future id
    # cannot suppress a later request reusing it.
    inflight_ids: dict = {}
    cancelled_ids: set = set()
    ids_lock = threading.Lock()

    def send(obj: dict) -> None:
        with write_lock:
            protocol_out.write(
                json.dumps(_frame_safe(obj)) + "\n")
            protocol_out.flush()

    def send_error(msg_id, code: int, message: str) -> None:
        # Parse/method errors echo client input back (duplicate
        # key names, unknown methods): redact like a tool result,
        # including exact credential values from the server
        # environment -- an unknown tool/method named with a
        # pasted token echoed it verbatim into client logs,
        # while successful results scrubbed it.
        try:
            message = _bound_echo(
                _scrub_exact_secrets(_redact(message), {}))
        except Exception:
            pass
        send({"jsonrpc": "2.0", "id": msg_id,
              "error": {"code": code, "message": message}})

    def run_tool_call(msg_id, name, arguments) -> None:
        try:
            try:
                result = _tool_result(_call(name, arguments))
            except Exception as exc:  # tool failure: isError, not RPC error
                # Same exact-secret scrub as a successful result:
                # an exception echoing an argument (unknown-arg
                # name, claim path) bypassed it entirely.
                try:
                    text = _bound_echo(_scrub_exact_secrets(
                        _redact(f"error: {exc}"),
                        arguments if isinstance(arguments, dict)
                        else {}))
                except Exception:
                    text = _bound_echo(_redact(f"error: {exc}"))
                result = {"content": [{"type": "text",
                                       "text": text}],
                          "isError": True}
            with ids_lock:
                key = _id_key(msg_id)
                suppressed = key in cancelled_ids
                if inflight_ids.get(key, 0) <= 1:
                    inflight_ids.pop(key, None)
                    cancelled_ids.discard(key)
                else:
                    # Duplicate ids in flight share one
                    # cancellation: discarding it after the
                    # first finisher let the second call with
                    # the cancelled id answer anyway.
                    inflight_ids[key] -= 1
            if not suppressed:
                send({"jsonrpc": "2.0", "id": msg_id,
                      "result": result})
        except (BrokenPipeError, OSError):
            pass  # client went away mid-call; nothing left to tell
        finally:
            inflight.release()

    # Read bytes and decode per line: text-mode stdin with strict
    # errors dies with UnicodeDecodeError on the first invalid
    # UTF-8 byte (one garbage frame kills the whole session);
    # MCP frames are UTF-8, so bad bytes are a parse error.
    stdin = getattr(sys.stdin, "buffer", sys.stdin)

    def read_line() -> bytes:
        raw = stdin.readline(_MAX_MESSAGE_BYTES + 1)
        return raw.encode() if isinstance(raw, str) else raw

    try:
        while True:
            raw_line = read_line()
            if not raw_line:
                break
            if len(raw_line) > _MAX_MESSAGE_BYTES:
                # Drain the rest of the oversized line, then answer:
                # one giant message must not OOM, kill, or hang us.
                while raw_line and not raw_line.endswith(b"\n"):
                    raw_line = read_line()
                send_error(None, -32700,
                           f"message over {_MAX_MESSAGE_BYTES // (1024*1024)}MB")
                continue
            try:
                # One leading BOM is framing noise some Windows
                # clients emit (claim files already load
                # utf-8-sig); it used to parse-error the first
                # frame of the session.
                line = raw_line.decode("utf-8-sig").strip()
            except UnicodeDecodeError as exc:
                send_error(None, -32700,
                           f"Parse error: frame is not UTF-8 ({exc})")
                continue
            if not line:
                continue
            try:
                msg = _parse_message(line)
            except (ValueError, RecursionError) as exc:
                # Malformed / duplicate-key / absurdly nested input
                # gets a parse error, not silence the client hangs on
                # (and never a crashed server).
                send_error(None, -32700, f"Parse error: {exc}")
                continue
            if not isinstance(msg, dict):
                send_error(None, -32600, "Invalid Request: not an object")
                continue
            if "method" not in msg and ("result" in msg
                                        or "error" in msg):
                # A response frame. This server never sends
                # requests (no sampling/roots/elicitation), so
                # there is nothing to correlate -- and JSON-RPC
                # responses must never be answered. Replying
                # -32600 to one invited a ping-pong with a
                # confused client.
                continue
            msg_id = msg.get("id")
            if "id" in msg and msg_id is None:
                # Explicit id: null is a (broken) request, not a
                # notification: MCP ids must not be null, and
                # silently dropping it hung the client waiting
                # for a response that would never come. A
                # missing id is the notification form.
                send_error(None, -32600,
                           "Invalid Request: id must not be null")
                continue
            if msg_id is not None and not _valid_id(msg_id):
                send_error(None, -32600,
                           "Invalid Request: id must be a string or number")
                continue
            method = msg.get("method")
            if not isinstance(method, str) or not method:
                if msg_id is not None:
                    send_error(msg_id, -32600,
                               "Invalid Request: method must be a string")
                continue
            if msg.get("jsonrpc", "2.0") != "2.0":
                if msg_id is not None:
                    send_error(msg_id, -32600,
                               'Invalid Request: jsonrpc must be "2.0"')
                continue
            if "result" in msg or "error" in msg:
                # Both a request and a response: a proxy/client
                # classifying by the result/error member reads
                # this as a response, while method dispatch
                # executed it -- tools/call included, command
                # checks and all. Ambiguous frames never run.
                if msg_id is not None:
                    send_error(msg_id, -32600,
                               "Invalid Request: frame is both a "
                               "request and a response "
                               "(method with result/error)")
                continue
            if msg_id is None:
                # Notification: never answered and NEVER executed. A
                # tools/call without an id used to run its command
                # checks (and fix's file writes) invisibly.
                if method == "notifications/cancelled":
                    note_params = msg.get("params")
                    request_id = note_params.get("requestId") \
                        if isinstance(note_params, dict) else None
                    if _valid_id(request_id):
                        with ids_lock:
                            key = _id_key(request_id)
                            if key in inflight_ids:
                                cancelled_ids.add(key)
                continue
            params = msg.get("params", {})
            if not isinstance(params, dict):
                # params: "x" / [1] used to be silently treated
                # as {} (initialize even answered with a default
                # protocol version), masking a broken client.
                send_error(msg_id, -32602,
                           "Invalid params: params must be an object")
                continue
            if method == "initialize":
                wanted = params.get("protocolVersion") \
                    if isinstance(params, dict) else None
                version = wanted if wanted in _PROTOCOL_VERSIONS \
                    else _PROTOCOL_VERSIONS[-1]
                send({"jsonrpc": "2.0", "id": msg_id, "result": {
                    "protocolVersion": version,
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "showproof",
                                   "version": __version__},
                    "instructions": (
                        "Proof-of-done receipts for AI agents. "
                        "Before claiming a task is done, write a "
                        "claim and verify it with showproof_check; "
                        "only claim done on a PASS verdict "
                        "(a mode=\"light\" PASS is a tiny low-risk "
                        "check, not full proof and not done). Use "
                        "showproof_lint first to strengthen weak "
                        "claims, showproof_explain to preview what "
                        "will run, showproof_fix for failing video "
                        "claims, and showproof_compare to diff "
                        "receipts. For untrusted claims pass "
                        "no_commands=true.")}})
            elif method == "ping":
                send({"jsonrpc": "2.0", "id": msg_id, "result": {}})
            elif method == "tools/list":
                send({"jsonrpc": "2.0", "id": msg_id,
                      "result": {"tools": TOOLS}})
            elif method == "tools/call":
                if not isinstance(params, dict) \
                        or not isinstance(params.get("name"), str):
                    send_error(msg_id, -32602,
                               "Invalid params: tools/call needs "
                               "params.name (string)")
                    continue
                if params["name"] not in _TOOL_NAMES:
                    send_error(
                        msg_id, -32602,
                        f"Unknown tool: {_echo(params['name'])}"
                        f"{_unknown_tool_hint(params['name'])}")
                    continue
                arguments = params.get("arguments", {})
                if not isinstance(arguments, dict):
                    send_error(msg_id, -32602,
                               "Invalid params: arguments must be an object")
                    continue
                if not inflight.acquire(blocking=False):
                    send_error(msg_id, -32000,
                               f"Server busy: {_MAX_INFLIGHT_CALLS} tool "
                               f"calls already in flight; retry")
                    continue
                # Tool calls run on worker threads so a slow check
                # cannot head-of-line block ping/tools/list behind it
                # (clients time those out and kill the server).
                # Responses may therefore arrive out of order, which
                # JSON-RPC allows; ids correlate them.
                with ids_lock:
                    key = _id_key(msg_id)
                    inflight_ids[key] = inflight_ids.get(key, 0) + 1
                worker = threading.Thread(
                    target=run_tool_call,
                    args=(msg_id, params["name"], arguments),
                    daemon=True)
                # Prune finished workers: keeping every Thread (and
                # its arguments -- whole inline claims) for the life
                # of a long-running server is an unbounded leak.
                workers[:] = [w for w in workers if w.is_alive()]
                workers.append(worker)
                worker.start()
            else:
                # Real MCP methods for capabilities this server
                # does not declare (resources/prompts/logging/
                # roots/sampling/elicitation/...) are not typos:
                # suggesting tools/list for roots/list misleads.
                # Name the declared surface instead.
                undeclared = method.startswith(
                    ("resources/", "prompts/", "tasks/")) \
                    or method in ("logging/setLevel",
                                  "completion/complete",
                                  "roots/list",
                                  "sampling/createMessage",
                                  "elicitation/create")
                hint = (" (this server declares the tools "
                        "capability only)" if undeclared
                        else _did_you_mean(method, _METHODS))
                send_error(msg_id, -32601,
                           f"Method not found: {_echo(method)}"
                           f"{hint}")
    except (BrokenPipeError, OSError):
        pass
    finally:
        # EOF: let in-flight calls finish and answer before exiting,
        # so piped one-shot use keeps its old behaviour.
        for worker in workers:
            worker.join()
        sys.stdout = protocol_out
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
