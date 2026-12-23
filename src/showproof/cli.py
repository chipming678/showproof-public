"""showproof CLI: doctor | check | prove | fix | watch | init |
verify-dir | badge | explain | lint | interrogate | log | compare |
pr-comment | completions | draft-claim | lock-inputs.

Exit codes: 0 = PASS, 1 = FAIL (claim not proven), 2 = usage/tool error.
Agents must not claim done on anything but 0. (`check --dry-run` also
exits 0, but prints no verdict: nothing was executed.)
"""
from __future__ import annotations

import argparse
import errno
import hashlib
import json
import math
import os
import re
import stat
import sys

from . import __version__

# badge/chain/history/report are imported inside the handlers that
# need them, not here: report+history pull shutil/lzma, html,
# urllib.parse and strength (ast/shlex), which every --help /
# --version / init / explain / lint / doctor invocation used to pay
# before argparse even ran. Same pattern as claim/checks below.
# Must match history.DEFAULT_HISTORY (pinned by test); spelled out
# here so build_parser's help text needs no history import.
DEFAULT_HISTORY = os.path.join(".showproof", "history.jsonl")


def _shown_output(path):
    """(display form, outside note) for an operator-named output.

    Receipt redaction shows a path outside the working directory
    by bare name, so `--bundle ../evidence` confirmed as
    "Evidence bundle: evidence/index.html" -- a relative-looking
    path in the cwd that does not exist (fresh-eyes r10; init
    already qualified its outside-cwd claim the same way). The
    note keeps the confirmation honest without leaking the
    absolute path into a pasteable receipt."""
    from .report import display_path
    shown = display_path(path)
    degraded = shown != os.path.normpath(path).replace(
        os.sep, "/") and "/" not in shown \
        and "/" in path.replace(os.sep, "/")
    note = (" (outside the working directory; shown by "
            "name only)") if degraded else ""
    return shown, note

TEMPLATE = {
    "task": "REPLACE_ME: describe what you claim is done",
    "claim": "Output exists with the claimed content, tests pass, "
             "and the screenshot is real and not blank",
    "max_age_seconds": 3600,
    "checks": [
        {"type": "file", "name": "output is real, not a stub",
         "path": "REPLACE_ME/output.txt", "min_bytes": 100,
         "contains": "REPLACE_ME_EXPECTED_TEXT"},
        {"type": "command", "name": "test suite passes",
         "command": "python3 -m unittest discover -s REPLACE_ME/tests",
         "expect_exit": 0},
        {"type": "image", "name": "screenshot is full-size, not blank",
         "path": "REPLACE_ME/screenshot.png",
         "min_width": 800, "min_height": 600, "not_blank": True},
    ],
}


# Light mode (`check --light`): explicit tiny low-risk path.
# Exactly 2 checks -- one `file` on the changed file, one
# `command` running its test -- refused pre-run in any other
# shape. Both checks still run (light skips no evidence), but
# stdout is the compact receipt and the proof-strength gate
# is exactly 50: any --min-strength combination is a usage
# error, so the label and the bar can never disagree. A
# different bar is what a full check (no --light) is for, and
# its receipt does not carry the light label. Visual, release,
# security, multi-file or uncertain work escalates to the full
# route (--min-strength 80). Every light receipt is labelled
# not-full-proof (report.py). Hardened (light.py): the command
# check must declare >=3 test cases (regression + extra/
# property inputs, max_tests_skipped 0), and a would-be PASS
# must verify red/green -- the same command FAILs on the
# changed file's pre-fix git version (HEAD, or HEAD^ when the
# fix is HEAD) and PASSes with the fix. No git base, a new/
# untracked or unchanged file, or a never-failed test flips
# the command result to FAIL: no LIGHT PASS on a promise.
# Spelled out, not imported from .light: light pulls toolpath ->
# shutil/subprocess, which every --help/--version invocation used
# to pay before argparse ran (pinned lazy by test_perf_startup).
# Must match light.LIGHT_MIN_STRENGTH (pinned equal by test).
LIGHT_MIN_STRENGTH = 50


def _normalize(result) -> dict:
    """CheckResult dataclass or dict -> {type,name,status,detail,evidence}."""
    if isinstance(result, dict):
        r = dict(result)
    else:
        r = {k: getattr(result, k) for k in
             ("type", "name", "status", "detail", "evidence", "passed",
              "failures", "warnings", "ok", "duration_seconds")
             if hasattr(result, k)}
    if r.get("status") not in ("pass", "fail", "error"):
        passed = r.get("passed", r.get("ok"))
        r["status"] = "pass" if passed else "fail"
    if not r.get("detail"):
        failures = r.get("failures") or []
        warnings = r.get("warnings") or []
        r["detail"] = "; ".join(str(f) for f in failures) or (
            "; ".join(f"warning: {w}" for w in warnings)
            if warnings and r["status"] == "pass" else
            "evidence verified" if r["status"] == "pass"
            else "check failed")
    r.setdefault("type", "check")
    r.setdefault("name", r["type"])
    r.setdefault("evidence", None)
    return r


def _check_one(path: str, bundle_dir: str | None,
               max_age_seconds: float | None = None,
               jobs: int = 1, no_commands: bool = False,
               bundle_root: str | None = None,
               claim=None, keep_identity: bool = False,
               cache_dir: str | None = None) -> tuple:
    # `claim` is a pre-loaded claim for `path` (output-safety and
    # watch already parsed it): re-parsing here doubled the claim
    # load on every --bundle/--junit/--sarif run and every
    # verify-dir claim, and let the checked claim differ from the
    # one whose evidence paths were protected.
    try:
        from .checks import run_checks
    except ImportError as exc:
        raise RuntimeError(f"showproof.checks unavailable: {exc}") from exc
    if claim is None:
        from .claim import load_claim
        claim = load_claim(path)
    # Operator limit is a ceiling, not a replacement default: it
    # tightens every file-backed check strictest-wins, so a loose
    # per-check max_age_seconds in the claim cannot out-vote it.
    results = run_checks(claim, bundle_dir=bundle_dir, jobs=jobs,
                         no_commands=no_commands,
                         bundle_root=bundle_root,
                         max_age_ceiling_seconds=max_age_seconds,
                         cache_dir=cache_dir)
    claim_dict = claim.to_dict() if hasattr(claim, "to_dict") else {"task": str(claim)}
    if max_age_seconds is not None:
        own = claim_dict.get("max_age_seconds")
        # Effective limit for strength/reporting; the claim's own
        # value is stashed so claim_hash (claim identity) does not
        # change with an operator flag. See report.claim_hash.
        claim_dict["_claim_max_age_seconds"] = own
        claim_dict["max_age_seconds"] = (
            max_age_seconds if own is None
            else min(own, max_age_seconds))
    normalized = [_normalize(r) for r in results]
    if keep_identity:
        # verify-dir re-verifies judged-evidence identity once
        # every claim has run (a later claim's command can rewrite
        # an earlier claim's evidence); the snapshot run_checks
        # took as each check finished rides along under a private
        # key the caller pops before any report sees it.
        for entry, raw in zip(normalized, results):
            entry["_identity_snapshot"] = getattr(
                raw, "identity_snapshot", []) or []
    return claim_dict, normalized


def _input_lock_failure(claim, base_dir, phase):
    """A FAIL result entry if the configured lock no longer
    verifies at `phase`, else None. Used after report writers
    and at the end of verify-dir: run_checks verifies before
    and after checks, but writers (bundle/junit/sarif/receipt/
    badge/history) and later claims run after that, and a
    mutation landing there must flip the verdict, not ride
    under the PASS the writers just printed. Fail closed on
    any verifier error, like run_checks."""
    from .inputlock import claim_lock_of, verify_lock
    checks = claim.get("checks") if isinstance(claim, dict) \
        else getattr(claim, "checks", None)
    try:
        result = verify_lock(base_dir, claim_lock_of(claim),
                             checks)
    except Exception:
        result = {"passed": False,
                  "failures": ["input-lock re-verification "
                               "could not complete; treating "
                               "the locked inputs as "
                               "unverified rather than "
                               "unchanged"],
                  "evidence": {"manifest_source": None,
                               "manifest_name": None,
                               "manifest_sha256": None,
                               "inputs": []}}
    if result is None or result["passed"]:
        return None
    evidence = dict(result["evidence"])
    evidence["phase"] = phase
    return {"type": "input-lock",
            "name": "locked provided inputs unchanged",
            "status": "fail", "passed": False,
            "failures": list(result["failures"]),
            "detail": "; ".join(result["failures"]),
            "evidence": evidence, "duration_seconds": 0}


def _record(args, claim, results, claim_path, source="check"):
    from .history import record
    # Re-judge the history target at record time: the output-
    # safety preflight judged it before any check ran, but a
    # command check can swap an explicit --history-file for a
    # symlink onto the claim or its evidence mid-run, and the
    # append (explicit symlinks are the operator's choice at
    # the API level) then writes the entry into the proof under
    # a PASS. Hardlink swaps are refused inside append_history
    # itself; samefile here catches both spellings for the
    # claim/evidence this run judged. Bookkeeping yields with
    # a warning, like every other history refusal.
    if _history_enabled(args):
        target = getattr(args, "history_file", None) \
            or DEFAULT_HISTORY
        protected = [claim_path]
        try:
            from types import SimpleNamespace

            from .watch import watched_paths
            protected = watched_paths(claim_path, SimpleNamespace(
                checks=claim.get("checks", [])
                if isinstance(claim, dict) else [],
                base_dir=os.path.dirname(
                    os.path.abspath(claim_path)),
                includes=claim.get("includes", [])
                if isinstance(claim, dict) else [],
                # Real claim lock + pinned requirements
                # manifest: a history target swapped onto a
                # locked input or the manifest must not append
                # history into the seed/bar under a PASS.
                input_lock=claim.get("input_lock")
                if isinstance(claim, dict) else None,
                requirements=claim.get("requirements")
                if isinstance(claim, dict) else None))
        except Exception:
            pass
        for path in protected:
            try:
                collides = os.path.exists(target) \
                    and os.path.samefile(target, path)
            except OSError:
                collides = False
            if collides:
                from .report import display_path, log_safe
                print("warning: history file is the claim or "
                      "evidence this run judged (swapped in "
                      "during the run?); history record skipped "
                      f"rather than corrupting the proof: "
                      f"{log_safe(display_path(target))}",
                      file=sys.stderr)
                return
    record(claim, results, claim_path=claim_path, source=source,
           no_history=getattr(args, "no_history", False),
           path=getattr(args, "history_file", None),
           min_strength=getattr(args, "min_strength", None))


def _history_enabled(args) -> bool:
    # Mirrors history.history_enabled without importing history
    # (which pulls the chain/report stack) on every invocation.
    if getattr(args, "no_history", False):
        return False
    return os.environ.get("SHOWPROOF_NO_HISTORY", "").lower() not in (
        "1", "true", "yes")


def _assert_outputs_safe(args, claim_paths, bundle_dirs=(),
                         extra_protected=()):
    """Refuse report outputs that would overwrite the proof itself.

    The badge command already protected its output this way; the CI
    emitters did not: `--junit note.txt` replaced the verified
    evidence with JUnit XML and exited 0, `--sarif claim.json`
    destroyed the claim, `--junit` == `--sarif` silently kept only
    the second report, and `--bundle <claim dir>` overwrote an
    evidence file named index.html. MCP round 6 then closed the
    bundle-interior hole (`sarif` inside the outdir overwrote the
    bundle's evidence copy after the receipt hashed it, under
    PASS); the CLI kept it, plus append-shaped siblings the MCP
    surface does not have: `--history-file ev.txt` and
    `$GITHUB_STEP_SUMMARY=ev.txt` appended into the verified
    evidence (or the claim, a report, or the bundle copy) and
    exited 0, and a FIFO summary target hung the run after the
    checks. Outputs are the --junit/--sarif/badge files, each
    bundle dir's index.html/receipt.json/receipt.md, the history
    append, and the GitHub-summary append; protected are the
    claim file(s) and the evidence they name. No output may sit
    at/inside a bundle dir either -- the bundle writer owns that
    directory (receipts, evidence/ copies, per-check copies) --
    except the canonical CI report slots at the bundle root,
    junit.xml/showproof.sarif, which the GitHub Action writes by
    default. Runs before any check, so a bad output path is an
    exit-2 usage error with no command side effects; a
    directory/FIFO/blocked-parent output is refused here too,
    not by the writer after the checks already ran. Replace
    writers are no-follow (a symlinked output entry is replaced,
    never its target); appends follow symlinks, so they are
    compared by target as well. Direct, aliased (./ ../),
    symlinked-parent, hardlink and case-folded bundle-interior
    spellings are all caught. History files are protected
    wherever recorded verdicts live, not only where this run
    appends: the cwd history, an explicitly named --history-file,
    and each claim directory's .showproof/history.jsonl (MCP
    round 11 closed the claim-dir hole on its side; the CLI
    guard was cwd-only, so with cwd != claim dir a --sarif aimed
    at <claim dir>/.showproof/history.jsonl replaced the
    committed verdicts under PASS, and an explicit --history-file
    elsewhere left even the cwd history replaceable). The
    history append itself is exempt from that protection --
    appending to a history file is its job, wherever the
    operator named it -- but every replace writer, the bundle
    directory itself, and the summary append are refused there,
    naming the fix."""
    # Normalise output spellings once: the writers place temp
    # files beside the lexical parent, so
    # elsewhere/../B/out.xml (no elsewhere/) died with a bare
    # ENOENT after the verdict. `./-` keeps its spelling: it is
    # the documented literal file named `-`, not stdout.
    for attr in ("bundle", "junit", "sarif", "output",
                 "history_file"):
        value = getattr(args, attr, None)
        if value:
            normalised = os.path.normpath(value)
            if normalised != "-" or value == "-":
                setattr(args, attr, normalised)
    outputs = []  # (path, flag label, "replace" | "append")
    for flag in ("junit", "sarif", "receipt_out"):
        value = getattr(args, flag, None)
        if value:
            outputs.append((value,
                            "--receipt-out" if flag == "receipt_out"
                            else f"--{flag}", "replace"))
    if getattr(args, "output", None):
        outputs.append((args.output, "--output", "replace"))
    bundles = [os.path.normpath(b) for b in bundle_dirs if b]
    for bundle in bundles:
        outputs += [
            (os.path.join(bundle, name), "the evidence bundle",
             "replace")
            for name in ("index.html", "receipt.json",
                         "receipt.md")]
    history_on = _history_enabled(args) and hasattr(
        args, "history_file")
    if history_on:
        explicit = getattr(args, "history_file", None)
        outputs.append((
            explicit or DEFAULT_HISTORY,
            "--history-file" if explicit
            else "the default history file", "append"))
    summary_target = None
    if getattr(args, "github_summary", False):
        summary_target = os.environ.get("GITHUB_STEP_SUMMARY") \
            or None
        if summary_target:
            summary_target = os.path.normpath(summary_target)
            # write_github_summary re-reads the env var; hand it
            # the normalised spelling the preflight judged.
            os.environ["GITHUB_STEP_SUMMARY"] = summary_target
            outputs.append((summary_target,
                            "$GITHUB_STEP_SUMMARY", "append"))
    if not outputs:
        return {}
    protected = [(path, "the claim file") for path in claim_paths]
    protected += list(extra_protected)
    # Recorded verdicts are protected wherever they live, whether
    # or not this run appends to them: the cwd history (the
    # default append target, but replaceable when --history-file
    # pointed elsewhere or history was off), an explicitly named
    # --history-file, and each claim directory's own
    # .showproof/history.jsonl -- verify-dir passes every claim
    # in the directory, so every claim dir is covered. Derived
    # from the claim paths lexically, so a broken claim's history
    # is protected too. Kept apart from `protected`: the history
    # append itself must not collide with its own target.
    history_protected = [(DEFAULT_HISTORY, "the history file")]
    explicit_history = getattr(args, "history_file", None)
    if explicit_history:
        history_protected.append(
            (explicit_history, "the history file"))
    for claim_path in claim_paths:
        claim_dir = os.path.dirname(os.path.abspath(claim_path))
        history_protected.append((
            os.path.join(claim_dir, ".showproof", "history.jsonl"),
            "the claim directory's history file"))
    loaded = {}
    for claim_path in claim_paths:
        try:
            from .claim import load_claim
            from .watch import watched_paths
            claim = load_claim(claim_path)
            loaded[claim_path] = claim
            protected += [(p, "evidence named in the claim")
                          for p in watched_paths(claim_path, claim)]
            # An included suite's directory carries its own
            # committed history beside it, same shape.
            for included in getattr(claim, "includes", []) or []:
                included_dir = os.path.dirname(
                    os.path.abspath(included))
                history_protected.append((
                    os.path.join(included_dir, ".showproof",
                                 "history.jsonl"),
                    "the claim directory's history file"))
        except Exception:
            # A broken/missing claim fails in _check_one with the
            # real error; protection collection must not mask it.
            pass

    # Path identity caches for this guard invocation: outputs x
    # protected is the cross product (a 10000-check claim names
    # 10000 evidence files), and every pair used to re-realpath
    # both sides (an lstat per component) and re-stat for
    # samefile -- ~5 realpaths per pair for a handful of
    # distinct outputs. Each distinct path resolves once.
    _key_cache: dict = {}
    _real_cache: dict = {}
    _link_cache: dict = {}
    _ident_cache: dict = {}

    def path_key(path):
        # Identity of the directory entry a no-follow writer will
        # replace: parent symlinks resolved, final component not.
        key = _key_cache.get(path)
        if key is None:
            absolute = os.path.abspath(path)
            key = _key_cache[path] = os.path.join(
                os.path.realpath(os.path.dirname(absolute)),
                os.path.basename(absolute))
        return key

    def real(path):
        resolved = _real_cache.get(path)
        if resolved is None:
            resolved = _real_cache[path] = os.path.realpath(path)
        return resolved

    def is_link(path):
        verdict = _link_cache.get(path)
        if verdict is None:
            verdict = _link_cache[path] = os.path.islink(path)
        return verdict

    def ident(path):
        # (device, inode) following symlinks, or None when the
        # target does not exist: exists()+samefile() in one stat.
        if path not in _ident_cache:
            try:
                info = os.stat(path)
                _ident_cache[path] = (info.st_dev, info.st_ino)
            except OSError:
                _ident_cache[path] = None
        return _ident_cache[path]

    def same(output, other):
        # A symlinked output is unlinked and replaced by the writer,
        # so it only collides with the entry it sits on, never with
        # its target (a planted junit.xml -> claim.json symlink is
        # neutralised, not an overwrite). A non-symlink output also
        # collides via realpath/hardlink aliasing.
        if path_key(output) in (path_key(other), real(other)):
            return True
        if is_link(output):
            return False
        if real(output) == real(other):
            return True
        mine, theirs = ident(output), ident(other)
        return bool(mine is not None and mine == theirs
                    and not is_link(other))

    def same_append(output, other):
        # Appends follow symlinks: entry, target and hardlink
        # identity all land the appended bytes in the same file.
        if path_key(output) == path_key(other) or \
                real(output) == real(other):
            return True
        mine, theirs = ident(output), ident(other)
        return mine is not None and mine == theirs

    def collides(output, kind, other):
        return same_append(output, other) if kind == "append" \
            else same(output, other)

    from .report import display_path, log_safe

    def history_remedy(flag):
        # Name the fix the operator can actually take.
        if flag == "$GITHUB_STEP_SUMMARY":
            return ("recorded verdicts live there; drop "
                    "--github-summary or point "
                    "$GITHUB_STEP_SUMMARY at a scratch file")
        if flag == "the evidence bundle":
            return ("recorded verdicts live there; pass a "
                    "dedicated --bundle directory")
        return (f"recorded verdicts live there; choose a "
                f"different {flag} path")

    # The bundle directory itself aimed at a history file: when
    # the history exists the shape preflight below refuses it as
    # not-a-directory, but with no history yet the writer would
    # create a directory named history.jsonl where verdicts
    # belong (and a symlinked bundle entry at that spelling
    # strands later appends in the target directory). Receipts
    # beside a history file (bundle = .showproof/) touch no
    # verdicts and stay allowed.
    for bundle in bundles:
        for protected_path, what in history_protected:
            mine, theirs = ident(bundle), ident(protected_path)
            if path_key(bundle) in (path_key(protected_path),
                                    real(protected_path)) \
                    or real(bundle) == real(protected_path) \
                    or (mine is not None and mine == theirs):
                raise ValueError(
                    f"--bundle output must not overwrite {what}: "
                    f"{log_safe(display_path(bundle))} "
                    f"({history_remedy('the evidence bundle')}, "
                    f"not the history file)")
    for i, (output, flag, kind) in enumerate(outputs):
        for protected_path, what in protected:
            if collides(output, kind, protected_path):
                raise ValueError(
                    f"{flag} output must not overwrite {what}: "
                    f"{log_safe(display_path(output))}")
        if flag not in ("--history-file",
                        "the default history file"):
            # Every other writer -- replace reports, badge,
            # bundle receipts, the summary append -- is refused
            # over any protected history. The history append is
            # exempt: appending verdicts there is its job.
            for protected_path, what in history_protected:
                if collides(output, kind, protected_path):
                    raise ValueError(
                        f"{flag} output must not overwrite "
                        f"{what}: "
                        f"{log_safe(display_path(output))} "
                        f"({history_remedy(flag)})")
        for other, other_flag, other_kind in outputs[:i]:
            # Bundle files vs junit/sarif/badge, junit vs sarif,
            # and either append vs any report/history: the later
            # writer would silently replace or append into the
            # earlier report.
            if flag == other_flag and kind == other_kind == "replace" \
                    and other_flag == "the evidence bundle":
                continue  # receipts of nested bundle dirs differ
            if collides(output, kind, other) or (
                    other_kind == "append"
                    and same_append(other, output)):
                if other_flag == "the evidence bundle" or \
                        "history file" in other_flag:
                    raise ValueError(
                        f"{flag} output must not overwrite "
                        f"{other_flag}: "
                        f"{log_safe(display_path(output))}")
                if flag == "the evidence bundle" or \
                        "history file" in flag:
                    what = "the history file" \
                        if "history file" in flag else flag
                    raise ValueError(
                        f"{other_flag} output must not overwrite "
                        f"{what}: "
                        f"{log_safe(display_path(output))}")
                raise ValueError(
                    f"{flag} and {other_flag} outputs are the same "
                    f"file: {log_safe(display_path(output))}")
    # Bundle interior: the bundle writer fills the directory with
    # receipts, evidence/ copies and per-check copies, then a
    # report aimed inside replaces/appends into whatever sits at
    # its path -- the receipt's evidence hash then describes bytes
    # no longer in the bundle, under PASS. Parent symlinks are
    # resolved (a symlinked parent into the bundle is inside),
    # the final component is not (a replace writer swaps a
    # symlinked entry itself; an append follows it, so appends
    # are also checked by target), and the comparison case/NFC
    # folds like the bundle's own dest-name folding, for
    # case-insensitive filesystems.
    import unicodedata

    def folded(path):
        return unicodedata.normalize("NFC", path).casefold()

    for output, flag, kind in outputs:
        if flag == "the evidence bundle":
            continue
        for position, bundle in enumerate(bundles):
            bundle_real = folded(real(bundle))
            prefix = bundle_real if bundle_real.endswith(os.sep) \
                else bundle_real + os.sep
            entries = [folded(path_key(output))]
            if kind == "append":
                entries.append(folded(real(output)))
            at_bundle = folded(os.path.abspath(output)) == \
                folded(os.path.abspath(bundle))
            inside = at_bundle or any(
                entry == bundle_real or entry.startswith(prefix)
                for entry in entries)
            if not inside:
                continue
            # Canonical CI slots at the primary bundle root: the
            # GitHub Action's defaults (--junit <bundle>/junit.xml,
            # --sarif <bundle>/showproof.sarif) are documented,
            # supported output, and no bundle-owned copy ever
            # lands on those names. Everywhere else inside --
            # evidence/, per-check/per-claim subdirs, custom root
            # names -- is refused.
            if position == 0 and flag in ("--junit", "--sarif") \
                    and any(entry[len(prefix):] in (
                        "junit.xml", "showproof.sarif")
                        for entry in entries
                        if entry.startswith(prefix)):
                continue
            remedy = "put it beside the bundle"
            if flag == "the default history file":
                remedy += ("; pass --no-history or --history-file "
                           "outside the bundle")
            elif flag == "$GITHUB_STEP_SUMMARY":
                # The runner owns that path -- "put it beside
                # the bundle" is not an action the user can
                # take (loop165: bundle-dir "." with the upload
                # off tripped this only when the bundle actually
                # contained the summary file). The movable side
                # is the bundle.
                remedy = ("point --bundle at a dedicated "
                          "directory that does not contain it "
                          "(the runner owns $GITHUB_STEP_SUMMARY; "
                          "it cannot be moved beside the bundle)")
            raise ValueError(
                f"{flag} output must not overwrite the evidence "
                f"bundle or sit inside it (the bundle writer owns "
                f"that directory; a report there would overwrite "
                f"bundle evidence/receipts -- {remedy}): "
                f"{log_safe(display_path(output))}")
    # Preflight writability shape: a directory/FIFO output, a
    # bundle path that is a file, or a parent blocked by a file
    # only failed in the writer, after checks (and command side
    # effects) already ran -- and appending to a FIFO summary
    # target hung forever. History appends are exempt: history is
    # bookkeeping that warns and skips a non-regular target.
    for bundle in bundles:
        if os.path.lexists(bundle) and not os.path.isdir(bundle):
            raise ValueError(
                f"--bundle output exists and is not a directory: "
                f"{log_safe(display_path(bundle))} "
                f"(pass a directory to --bundle)")
        ancestor = os.path.dirname(os.path.abspath(bundle))
        while not os.path.lexists(ancestor):
            ancestor = os.path.dirname(ancestor)
        if not os.path.isdir(ancestor):
            raise ValueError(
                f"--bundle output parent is not a directory: "
                f"{log_safe(display_path(bundle))} "
                f"(pass a directory to --bundle)")
        evidence_dir = os.path.join(bundle, "evidence")
        if os.path.lexists(evidence_dir) \
                and not os.path.islink(evidence_dir) \
                and not os.path.isdir(evidence_dir):
            raise ValueError(
                f"evidence bundle path exists and is not a "
                f"directory: "
                f"{log_safe(display_path(evidence_dir))} "
                f"(rename or remove it, or choose another "
                f"--bundle directory)")
    for output, flag, kind in outputs:
        if flag in ("the evidence bundle", "--history-file",
                    "the default history file"):
            continue
        if kind == "replace":
            if os.path.lexists(output) \
                    and not os.path.islink(output) \
                    and not os.path.isfile(output):
                raise ValueError(
                    f"{flag} output exists and is not a regular "
                    f"file (pass a file path, not a directory): "
                    f"{log_safe(display_path(output))}")
        elif os.path.exists(output) \
                and not os.path.isfile(output):
            # Append target (summary): stat follows the link, so a
            # symlink to a FIFO/directory is caught too; a dangling
            # link is fine, the append creates its target.
            raise ValueError(
                f"{flag} output exists and is not a regular "
                f"file (pass a file path, not a directory): "
                f"{log_safe(display_path(output))}")
        parent = os.path.dirname(os.path.abspath(output))
        if kind == "append" and not os.path.isdir(parent):
            raise ValueError(
                f"{flag} output parent directory does not exist: "
                f"{log_safe(display_path(output))}")
        while not os.path.lexists(parent):
            parent = os.path.dirname(parent)
        if not os.path.isdir(parent):
            raise ValueError(
                f"{flag} output parent is not a directory: "
                f"{log_safe(display_path(output))}")
    # Hand the parsed claims back so the check run reuses them
    # instead of parsing every claim a second time.
    return loaded

def _dry_run_payload(claim_path: str, no_commands: bool = False,
                     min_strength=None, light: bool = False) -> dict:
    """What `check` WOULD run, without executing or opening anything.

    Built on explain_claim (which runs nothing): no commands, no URL
    fetches, no evidence files opened, no history/bundle written.
    Raw check dicts are not echoed, so claim `env` values stay private.
    """
    from .checks import safe_mode_url_block_reason as \
        _safe_mode_url_blocked
    from .claim import load_claim
    from .explain import _shown_path, explain_claim
    from .report import (_known_secret_values, _scrub_known_secrets,
                         display_path, redact_text)

    claim = load_claim(claim_path)
    info = explain_claim(claim)
    checks = []
    for raw, entry in zip(claim.checks, info["checks"]):
        if raw.get("type") == "diff":
            target = (f"{_shown_path(raw.get('before'), claim)} -> "
                      f"{_shown_path(raw.get('after'), claim)}")
        elif raw.get("path"):
            target = _shown_path(raw["path"], claim)
        else:
            target = raw.get("url") or raw.get("command") or ""
            if isinstance(target, list):
                target = " ".join(str(t) for t in target)
            target = redact_text(str(target))
        checks.append({
            **entry,
            "target": str(target),
            # Mirror checks.run_check safe mode exactly: command
            # checks, screenshot url capture (chromium_path and
            # url+path included), and url checks whose target is
            # statically non-public (localhost / literal private
            # address) all FAIL blocked, never execute/fetch. A
            # hostname that merely RESOLVES private cannot be
            # flagged here -- dry-run does no DNS -- and is blocked
            # at connect time instead.
            "blocked_by_no_commands": bool(no_commands and (
                raw.get("type") == "command"
                or (raw.get("type") == "screenshot"
                    and (raw.get("chromium_path")
                         or raw.get("url")))
                or (raw.get("type") == "url"
                    and _safe_mode_url_blocked(raw.get("url"))))),
        })
    gate_fields = {}
    if min_strength is not None:
        # Strength is static, so the gate outcome is knowable
        # without running anything: preview it, but the dry run
        # still reaches no verdict and exits 0 either way.
        from .strength import proof_strength, strength_gate
        strength = proof_strength(claim)
        gate_fields = {"proof_strength": strength,
                       "strength_gate": strength_gate(
                           strength, min_strength)}
    # A command/url target quoting a claim env/header value bare
    # carries no label for redact_text to match; exact-scrub the
    # whole payload like a receipt.
    return _scrub_known_secrets({
        "dry_run": True,
        **({"mode": "light"} if light else {}),
        "executed": False,
        "verdict": None,
        "claim_file": display_path(claim_path),
        "task": info["task"],
        "claim": info["claim"],
        "agent": info["agent"],
        "no_commands": no_commands,
        **gate_fields,
        "checks": checks,
        "note": "Dry run: nothing was executed and no verdict was "
                "reached. This is not a PASS."
                + (" Light mode: a real --light run is a "
                   "small-fix check, not full proof."
                   if light else ""),
    }, _known_secret_values({"task": claim.task,
                            "claim": claim.claim,
                            "agent": claim.agent,
                            "checks": claim.checks}))


def _dry_run_text(payload: dict) -> str:
    light_note = (" (light mode, not full proof)"
                  if payload.get("mode") == "light" else "")
    lines = [f"Dry run{light_note}: {payload['claim_file']} "
             f"— nothing executed, "
             f"no verdict (this is not a PASS)"]
    if payload["task"]:
        lines.append(f"Task: {payload['task']}")
    if payload["claim"] and payload["claim"] != payload["task"]:
        lines.append(f"Claim: {payload['claim']}")
    lines.append(f"{len(payload['checks'])} check(s) would run:")
    for entry in payload["checks"]:
        lines.append(f"  {entry['index'] + 1}. [{entry['type']}] "
                     f"{entry['name']}")
        for item in entry["will_verify"]:
            lines.append(f"       would verify: {item}")
        if entry["blocked_by_no_commands"]:
            what = {
                "screenshot": "screenshot check names a "
                              "chromium_path executable or a url "
                              "capture target",
                "url": "url check targets a non-public address "
                       "(localhost/private/link-local/metadata)",
            }.get(entry["type"], "command check")
            lines.append(f"       blocked by --no-commands: this {what} "
                         "would FAIL without executing")
    if payload["no_commands"]:
        if not any(c["blocked_by_no_commands"]
                   for c in payload["checks"]):
            lines.append("  (--no-commands: no command or chromium_path "
                         "screenshot checks to block)")
        if any(c["type"] == "url" and not c["blocked_by_no_commands"]
               for c in payload["checks"]):
            # Dry-run does no DNS, so a hostname resolving private
            # is not pre-flagged; say so instead of implying the
            # url checks are cleared for safe mode.
            lines.append("  (--no-commands: url checks may fetch "
                         "only public addresses; hostnames resolving "
                         "to non-public addresses FAIL blocked at "
                         "run time -- dry-run does no DNS lookup to "
                         "pre-flag them)")
    gate = payload.get("strength_gate")
    if gate is not None:
        from .strength import strength_gate_line
        lines.append(
            strength_gate_line(gate)
            + " (preview only: a real run "
            + ("would PASS the gate" if gate["passed"] else
               "would FAIL the gate and exit 1 even if every "
               "check passed")
            + "; this dry run reaches no verdict)")
    lines.append("Run for real with: showproof check "
                 f"{payload['claim_file']}"
                 + (" --light" if payload.get("mode") == "light"
                    else "")
                 + (" --no-commands" if payload["no_commands"] else ""))
    return "\n".join(lines)


def cmd_doctor(args) -> int:
    """Report tool readiness. Exit 0 if core ok (--strict: all ok).

    With --claim, preflight that claim instead: load it first (a
    claim that does not load is exit 2 before any probe runs),
    then report only the tools its checks need. Runs no check,
    writes no history."""
    from .doctor import core_ok, format_doctor, run_doctor
    claim_path = getattr(args, "claim", None)
    needs = None
    check_count = 0
    if claim_path is not None:
        from .claim import load_claim
        from .doctor import claim_tool_needs
        claim = load_claim(claim_path)
        needs = claim_tool_needs(claim.checks)
        check_count = len(claim.checks)
    results = run_doctor()
    if needs is None:
        if args.json:
            print(json.dumps(
                {"core_ok": core_ok(results),
                 "all_ok": all(r.ok for r in results),
                 "tools": [r.to_dict() for r in results]}, indent=2))
        else:
            print(format_doctor(results))
        if args.strict:
            return 0 if all(r.ok for r in results) else 1
        return 0 if core_ok(results) else 1
    from .doctor import (_scrub_secrets, claim_preflight,
                         format_claim_preflight)
    verdict = claim_preflight(results, needs, strict=args.strict)
    if args.json:
        tools = []
        for r in results:
            row = r.to_dict()
            row["needed"] = ("required" if r.name in needs["required"]
                             else "degraded"
                             if r.name in needs["degraded"] else None)
            tools.append(row)
        print(json.dumps(
            {"core_ok": core_ok(results),
             "all_ok": all(r.ok for r in results),
             "tools": tools,
             "claim": {"path": _scrub_secrets(claim_path),
                       "checks": check_count,
                       "required": needs["required"],
                       "degraded": needs["degraded"],
                       "blocking_if_broken":
                           needs["blocking_if_broken"],
                       "notes": needs["notes"],
                       "ready": verdict["ready"],
                       "blocking": verdict["blocking"],
                       "degraded_missing":
                           verdict["degraded_missing"],
                       "strict": verdict["strict"]}}, indent=2))
    else:
        print(format_claim_preflight(results, needs, verdict,
                                     claim_path, check_count))
    return 0 if verdict["ready"] else 1


def _check_output_conflicts(args) -> None:
    """Reject stdout-format combos that would corrupt each other.

    --json and --markdown both claim stdout; --github-summary also
    prints to stdout when $GITHUB_STEP_SUMMARY is unset. Combining
    them used to emit invalid JSON / a markdown receipt with a second
    document glued on, AFTER the checks (and any command side
    effects) had already run. Usage errors must fail before that.
    With $GITHUB_STEP_SUMMARY set the summary goes to that file, so
    it combines freely with either stdout format.
    """
    if getattr(args, "json", False) and getattr(args, "markdown", False):
        raise ValueError("--json and --markdown both write to stdout; "
                         "pick one")
    # Dry-run --light prints the dry-run payload (text or
    # --json), no compact receipt, so it does not claim stdout
    # the way a real light run does.
    compact = (getattr(args, "compact", False)
               or getattr(args, "since", None)
               or getattr(args, "token_saver", False)
               or (getattr(args, "light", False)
                   and not getattr(args, "dry_run", False)))
    if compact and (getattr(args, "json", False)
                    or getattr(args, "markdown", False)):
        fmt = "--json" if getattr(args, "json", False) else "--markdown"
        # Light implies the compact receipt, so it conflicts
        # exactly like --compact; the full JSON receipt is
        # still available via --receipt-out/--bundle (labelled
        # light there too).
        who = "--light" if getattr(args, "light", False) \
            else "--compact/--since"
        raise ValueError(
            f"{who} and {fmt} both write to stdout; "
            "pick one"
            + (" (for the full JSON receipt use --receipt-out "
               "FILE or --bundle DIR with --light)"
               if who == "--light" else ""))
    if (getattr(args, "github_summary", False)
            and not os.environ.get("GITHUB_STEP_SUMMARY")
            and (getattr(args, "json", False)
                 or getattr(args, "markdown", False)
                 or compact)):
        fmt = "--json" if getattr(args, "json", False) else \
            "--markdown" if getattr(args, "markdown", False) \
            else "--light" if getattr(args, "light", False) \
            else "--compact"
        raise ValueError(
            f"--github-summary prints to stdout when "
            f"$GITHUB_STEP_SUMMARY is unset, which would corrupt the "
            f"{fmt} output; set $GITHUB_STEP_SUMMARY or drop one flag")


def _apply_light_gate(args) -> None:
    """Resolve --light's strength gate onto args.min_strength.

    Exactly 50, always: any explicit --min-strength (lower,
    equal, or higher) is a usage error before anything runs,
    so a light label can never sit on a different bar and
    light cannot become the weak-PASS loophole. Wanting a
    different gate means the full route. Mutating args keeps
    every downstream consumer (history, bundle, JUnit/SARIF,
    GitHub summary, receipt, exit code) on the same gate.
    """
    if not getattr(args, "light", False):
        return
    if getattr(args, "min_strength", None) is not None:
        raise ValueError(
            f"--light already sets the strength gate to "
            f"exactly {LIGHT_MIN_STRENGTH}; drop "
            f"--min-strength, or drop --light for the full "
            f"route (--min-strength 80)")
    args.min_strength = LIGHT_MIN_STRENGTH


def _assert_light_claim(claim_path: str) -> None:
    """Refuse a non-light-shaped claim before anything runs
    (dry-run included: it would preview a run that can never
    happen)."""
    from .claim import load_claim
    from .light import light_shape_error
    error = light_shape_error(load_claim(claim_path).checks)
    if error:
        raise ValueError(error)


def cmd_check(args) -> int:
    _check_output_conflicts(args)
    _apply_light_gate(args)
    if getattr(args, "light", False):
        _assert_light_claim(args.claim)
    if getattr(args, "dry_run", False):
        # Print the checks, execute nothing, write nothing (no bundle,
        # junit, sarif, markdown, github summary, or history), no verdict.
        writers = [name for name, on in (
            ("--bundle", args.bundle), ("--junit", getattr(args, "junit", None)),
            ("--sarif", getattr(args, "sarif", None)),
            ("--markdown", getattr(args, "markdown", False)),
            ("--github-summary", getattr(args, "github_summary", False)),
            ("--compact", getattr(args, "compact", False)),
            ("--since", getattr(args, "since", None)),
            ("--token-saver", getattr(args, "token_saver", False)),
            ("--receipt-out", getattr(args, "receipt_out", None)),
        ) if on]
        if writers:
            raise ValueError(
                "--dry-run executes and writes nothing; it cannot "
                f"combine with {', '.join(writers)}")
        payload = _dry_run_payload(
            args.claim, no_commands=getattr(args, "no_commands", False),
            min_strength=getattr(args, "min_strength", None),
            light=getattr(args, "light", False))
        if args.json:
            print(json.dumps(payload, indent=2))
        else:
            print(_dry_run_text(payload))
        return 0
    # Imported before the checks run (not after): a broken report
    # module must fail before command checks cause side effects.
    from .report import (_write_text_no_follow, compact_verdict,
                         json_report, load_since_receipt, log_safe,
                         markdown_receipt, restore_github_summary,
                         snapshot_github_summary,
                         terminal_verdict, verdict, write_bundle,
                         write_github_summary, write_junit, write_sarif)
    # Delta baseline loads before checks: a bad --since path is a
    # usage error, not a surprise after command side effects.
    since = load_since_receipt(args.since) \
        if getattr(args, "since", None) else None
    from .saver import saver_enabled
    saver = saver_enabled(getattr(args, "token_saver", False))
    # Explicit --json/--markdown wins over the env default; an
    # explicit --token-saver flag already conflicted above.
    saver_compact = saver and not (
        getattr(args, "json", False)
        or getattr(args, "markdown", False))
    claim_dir = os.path.dirname(os.path.abspath(args.claim))
    cache_dir = None
    if saver:
        cache_dir = os.environ.get("SHOWPROOF_CACHE_DIR") or \
            os.path.join(claim_dir, ".showproof", "cache")
        if not getattr(args, "receipt_out", None) and not args.bundle:
            args.receipt_out = os.path.join(
                claim_dir, ".showproof", "receipt.json")
        # Lint before run: cheap, warnings only, never blocks and
        # never touches stdout (compact/json stay clean).
        try:
            from . import __version__ as _version
            from .claim import load_claim as _load
            from .explain import lint_claim, lint_lines
            from .strength import proof_strength
            _claim_obj = _load(args.claim)
            _warnings = lint_claim(
                _claim_obj,
                strength=proof_strength(_claim_obj))
            if _warnings:
                # Full lint once per claim content + showproof
                # version (an upgrade's new warnings show once,
                # not never); repeats are one line, and the full
                # pass groups identical messages instead of
                # repeating doctor/init advice per check.
                import hashlib as _hl
                with open(args.claim, "rb") as _fh:
                    _digest = _hl.sha256(_fh.read()).hexdigest()
                _seen = os.path.join(
                    cache_dir,
                    f"lint-{_version}-{_digest}.seen")
                if os.path.exists(_seen):
                    print(f"lint: {len(_warnings)} warning(s) "
                          f"(unchanged claim; showproof lint "
                          f"for detail)", file=sys.stderr)
                else:
                    _names = [c.get("name") for c
                              in _claim_obj.checks
                              if isinstance(c, dict)]
                    for _line in lint_lines(
                            _warnings, compact=True,
                            check_names=_names
                            if len(_names)
                            == len(_claim_obj.checks)
                            and all(_names) else None):
                        print(f"lint: {_line}", file=sys.stderr)
                    os.makedirs(cache_dir, exist_ok=True)
                    open(_seen, "w").close()
        except Exception:
            pass  # broken claim fails properly in _check_one
    loaded = _assert_outputs_safe(
        args, [args.claim],
        bundle_dirs=[args.bundle] if args.bundle else [])
    # Snapshot the job summary before any claim-shaped subprocess
    # runs; restore truncates away anything it appended, so only
    # the engine's verdict table lands (see report.py).
    summary_snap = snapshot_github_summary() \
        if getattr(args, "github_summary", False) else None
    # Silent drift guard: snapshot any prior receipt this run may
    # overwrite (or the token-saver default beside the claim)
    # before checks run -- a command check could rewrite the
    # receipt/evidence and erase the drift being judged. Warn-only
    # in the receipt; see drift.py for calibration. --since already
    # reports its delta, so its receipt is not double-reported.
    from .drift import drift_warnings, snapshot_prior_receipts
    _since_real = os.path.realpath(args.since) \
        if getattr(args, "since", None) else None
    _candidates = []
    if getattr(args, "receipt_out", None):
        _candidates.append((args.receipt_out, True))
    if args.bundle:
        _candidates.append(
            (os.path.join(args.bundle, "receipt.json"), True))
    _candidates.append((os.path.join(
        claim_dir, ".showproof", "receipt.json"), False))
    _prior_receipts = snapshot_prior_receipts([
        (path, explicit) for path, explicit in _candidates
        if os.path.realpath(path) != _since_real])
    claim, results = _check_one(args.claim, args.bundle,
                                getattr(args, "max_age_seconds", None),
                                jobs=getattr(args, "jobs", 1),
                                no_commands=getattr(args, "no_commands", False),
                                claim=loaded.get(args.claim),
                                cache_dir=cache_dir)
    restore_github_summary(summary_snap)
    _guard = _interrogate_guard_result(args.claim)
    if _guard is not None:
        results.append(_guard)
    if getattr(args, "light", False):
        # Private run-state mark: every emitter labels the
        # receipt light/not-full-proof from it (report.py);
        # claim_hash excludes "_" keys, a claim file cannot
        # set it.
        claim["_light_mode"] = True
        # Red/green before any receipt/history/bundle is
        # written, so every emitter judges the flipped result.
        # Token-saver cache may serve the green run; the red
        # run always executes fresh (light.py).
        from .light import apply_light_red_green
        apply_light_red_green(claim, results, claim_dir)
    _drift = drift_warnings(_prior_receipts, claim, results,
                            claim_dir=claim_dir)
    if _drift:
        claim["_drift_warnings"] = _drift
    _record(args, claim, results, args.claim)
    min_strength = getattr(args, "min_strength", None)
    summary = None
    github_md = None

    def _write_outputs():
        nonlocal summary, github_md
        summary = write_bundle(claim, results, args.bundle,
                               min_strength=min_strength) \
            if args.bundle else None
        if getattr(args, "junit", None):
            write_junit(claim, results, args.junit,
                        min_strength=min_strength)
        if getattr(args, "sarif", None):
            write_sarif(claim, results, args.sarif,
                        claim_path=args.claim,
                        min_strength=min_strength)
        if getattr(args, "github_summary", False):
            # Restore first so a corrective rewrite replaces
            # the earlier append instead of stacking a PASS
            # table above the FAIL one.
            restore_github_summary(summary_snap)
            github_md = write_github_summary(
                claim, results, min_strength=min_strength)
        if getattr(args, "receipt_out", None):
            os.makedirs(os.path.dirname(
                os.path.abspath(args.receipt_out)),
                exist_ok=True)
            # No-follow, like every replace writer: a receipt
            # path planted (or swapped mid-run) as a symlink
            # onto a locked input/claim/evidence must replace
            # the link, never overwrite its target under PASS.
            from .report import _write_text_no_follow
            _write_text_no_follow(
                args.receipt_out,
                json_report(claim, results,
                            min_strength=min_strength) + "\n")

    _write_outputs()
    # Re-verify the lock after the writers: they run after
    # run_checks' after-checks verification, so a writer (or a
    # concurrent process) mutating a locked input here would
    # otherwise leave PASS receipts describing changed inputs.
    # On failure, append the FAIL, rewrite every output with
    # it, and append a corrective history record so the latest
    # record is the honest one.
    _lock_failure = _input_lock_failure(
        claim, claim_dir, "after report writers")
    if _lock_failure is not None:
        results.append(_lock_failure)
        _write_outputs()
        _record(args, claim, results, args.claim)
        _again = _input_lock_failure(
            claim, claim_dir, "after report writers")
        if _again is not None:
            _lock_failure.update(_again)
            _write_outputs()
    if github_md is not None and not os.environ.get(
            "GITHUB_STEP_SUMMARY"):
        print(github_md)
    if getattr(args, "markdown", False):
        # Copy-paste clean: markdown only, nothing else on stdout.
        print(markdown_receipt(
            claim, results, bundle_dir=args.bundle,
            evidence_map=(summary or {}).get("evidence_map"),
            min_strength=min_strength), end="")
    elif args.json:
        print(json_report(
            claim, results,
            evidence_map=(summary or {}).get("evidence_map"),
            min_strength=min_strength))
    elif getattr(args, "compact", False) or since is not None \
            or saver_compact or getattr(args, "light", False):
        # Full receipt already saved by _write_outputs above;
        # stdout stays compact. Nothing is lost, only
        # repetition is cut.
        print(compact_verdict(claim, results,
                              min_strength=min_strength,
                              since=since,
                              saver=saver_compact))
        if getattr(args, "receipt_out", None):
            shown, note = _shown_output(args.receipt_out)
            print(f"Full receipt: {log_safe(shown)}{note}")
        if args.bundle:
            shown, note = _shown_output(args.bundle)
            print(f"Evidence bundle: "
                  f"{log_safe(shown + '/index.html')}{note}")
    else:
        print(terminal_verdict(claim, results,
                               min_strength=min_strength))
        _failed = verdict(results) != "PASS"
        if not _failed and min_strength is not None:
            from .strength import proof_strength, strength_gate
            _failed = not strength_gate(
                proof_strength(claim), min_strength)["passed"]
        if _failed:
            # Exact next command, not "re-run showproof": a weak
            # agent edited claim bounds instead of the work, or
            # re-ran check unchanged. Fix work first; a claim
            # edit re-enters the loop at lint + interrogate.
            from .report import display_path, shell_quote_path
            shown_claim = shell_quote_path(
                display_path(args.claim))
            gate_flag = (f" --min-strength {min_strength:g}"
                         if min_strength is not None else "")
            print(f"next: fix the work first (claim only if a "
                  f"check is wrong), then re-run: showproof "
                  f"check {shown_claim}{gate_flag}; if you "
                  f"edit the claim, re-run lint + interrogate "
                  f"first")
        if args.bundle:
            shown, note = _shown_output(args.bundle)
            print(f"Evidence bundle: "
                  f"{log_safe(shown + '/index.html')}{note}")
        # Report files were written silently; a first-time user
        # following the README had no confirmation of where the
        # JUnit/SARIF report landed (the bundle line set the
        # precedent). Terminal mode only: --json/--markdown stdout
        # stays machine-/paste-clean.
        if getattr(args, "junit", None):
            shown, note = _shown_output(args.junit)
            print(f"JUnit report: {log_safe(shown)}{note}")
        if getattr(args, "sarif", None):
            shown, note = _shown_output(args.sarif)
            print(f"SARIF report: {log_safe(shown)}{note}")
    if verdict(results) != "PASS":
        return 1
    if min_strength is not None:
        from .strength import proof_strength, strength_gate
        if not strength_gate(proof_strength(claim),
                             min_strength)["passed"]:
            return 1
    return 0


def cmd_fix(args) -> int:
    """Check -> fix measurable video failures -> recheck.

    Already PASS: no-op, unless a claimed video carries dead air
    no check caught, which is still cut. Video/video-score/audio
    FAILs are repaired
    via slopgone into <name>.fixed.mp4 (original untouched), the
    claim is rewritten to <claim>.fixed.json, and the re-check
    verdict decides the exit code. Non-video failures are reported
    unfixable. Exit 0 only when the after verdict is PASS.
    """
    from .fix import fix_claim, format_fix_report
    # History/bundle outputs get the same pre-check as `check`:
    # --history-file ev.txt appended into the evidence after the
    # fix verdict and exited 0, and a history path at the fixed
    # claim/media candidate corrupted the repaired proof it had
    # just recorded. Protect the first-choice candidate AND the
    # first free numbered candidate fix will actually pick when
    # earlier names exist (loop-233: --history-file
    # claim.fixed-2.json appended history into the fixed claim
    # and still exited 0; audio hiding in a .mp4 name fixes to
    # .fixed.m4a, which was not protected at all).
    def _candidates(root, exts, label):
        # Every existing candidate (an append would corrupt it)
        # plus the first free one (the name fix will create).
        protected = []
        for ext in exts:
            n = 1
            while True:
                candidate = root + ".fixed" + ext if n == 1 \
                    else f"{root}.fixed-{n}{ext}"
                protected.append((candidate, label))
                if not os.path.lexists(candidate):
                    break
                n += 1
        return protected

    extra_protected = _candidates(
        os.path.splitext(args.claim)[0], [".json"],
        "the fixed claim file")
    try:
        from .claim import load_claim as _load_for_candidates
        _claim = _load_for_candidates(args.claim)
        for _check in _claim.checks:
            if _check.get("type") in ("video", "video-score",
                                      "audio") \
                    and isinstance(_check.get("path"), str):
                _path = _check["path"]
                if not os.path.isabs(_path):
                    _path = os.path.join(
                        getattr(_claim, "base_dir", ".") or ".",
                        _path)
                _root, _ext = os.path.splitext(_path)
                _exts = {".mp4", ".m4a"}
                if _ext.lower() in (".mp3", ".wav", ".m4a",
                                    ".ogg", ".oga", ".flac",
                                    ".aac", ".opus"):
                    _exts.add(_ext.lower())
                extra_protected += _candidates(
                    _root, sorted(_exts), "a fixed output file")
    except Exception:
        pass  # fix_claim below raises the real claim error
    _assert_outputs_safe(
        args, [args.claim],
        bundle_dirs=[args.bundle] if args.bundle else [],
        extra_protected=extra_protected)
    report = fix_claim(args.claim, outdir=args.bundle,
                       jobs=getattr(args, "jobs", 1),
                       no_commands=getattr(args, "no_commands", False),
                       min_strength=getattr(args, "min_strength",
                                            None))
    after = report["after"] or report["before"]
    from .claim import load_claim
    try:
        claim_dict = load_claim(
            report["fixed_claim_file"] or args.claim).to_dict()
    except Exception:
        # The claim was deleted/corrupted while fix ran (its own
        # command check can do that): the verdict still stands,
        # only the history record is skipped.
        claim_dict = None
    results = [{"type": c["type"], "name": c["name"],
                "status": "pass" if c["passed"] else "fail",
                "detail": "; ".join(c["failures"]) or "evidence verified",
                "evidence": c["evidence"]} for c in after["checks"]]
    if claim_dict is not None:
        # Belt for the preflight candidates: a name planted
        # mid-fix can shift numbering onto the history target.
        # Never append history into this run's repaired proof;
        # skip the record and say so (loop-233).
        _history_target = None
        if _history_enabled(args) and hasattr(args, "history_file"):
            _history_target = getattr(args, "history_file", None) \
                or DEFAULT_HISTORY
        _repaired = [report["fixed_claim_file"]] + [
            f.get("fixed_path") for f in report["fixes"]]
        _collides = False
        if _history_target:
            for _path in _repaired:
                if not _path:
                    continue
                if os.path.realpath(_history_target) == \
                        os.path.realpath(_path):
                    _collides = True
                    break
                try:
                    if os.path.exists(_history_target) \
                            and os.path.samefile(
                                _history_target, _path):
                        _collides = True
                        break
                except OSError:
                    pass
        if _collides:
            print("warning: history file is the fixed claim/media "
                  "this run just wrote; history record skipped "
                  "rather than corrupting the repaired proof",
                  file=sys.stderr)
        else:
            _record(args, claim_dict, results,
                    report["fixed_claim_file"] or args.claim,
                    source="fix")
    if args.json:
        from .report import redact_paths
        print(json.dumps(redact_paths(report), indent=2, default=str))
    else:
        print(format_fix_report(report))
        if args.bundle and report.get("bundle_error"):
            print("Evidence bundle: not written (see note above)")
        elif args.bundle and report["changed"]:
            shown, note = _shown_output(args.bundle)
            print(f"Evidence bundle: {shown + '/index.html'}"
                  f"{note}")
        elif args.bundle:
            # Explicitly requested but nothing was repaired, so no
            # bundle exists; say so instead of silently ignoring it.
            print("Evidence bundle: not written (nothing changed; "
                  "the claim already passes or could not be fixed)")
    return 0 if after["verdict"] == "PASS" else 1


def _dump_yaml_claim(claim) -> str:
    """Starter claim as YAML-subset text the claim loader reads back.

    `init claim.yaml` used to write JSON into a .yaml file, which the
    loader then rejected ("unbalanced inline map") -- the starter it
    had just written could not be checked. Strings are JSON-quoted
    (valid YAML double-quoted scalars, and the subset parser decodes
    them), so colons/hashes/quotes in template text need no escaping
    rules of their own. Only claim-shaped data occurs here: maps,
    lists, strings, numbers, booleans, None.
    """
    def scalar(value):
        if value is None:
            return "null"
        if isinstance(value, bool):
            return "true" if value else "false"
        if isinstance(value, (int, float)):
            return repr(value)
        return json.dumps(str(value), ensure_ascii=False)

    def key_text(key):
        text = str(key)
        if text and all(ch.isalnum() or ch in "_-" for ch in text) \
                and not text[0].isdigit():
            return text
        return json.dumps(text, ensure_ascii=False)

    def lines(value, indent):
        pad = " " * indent
        if isinstance(value, dict):
            out = []
            for key, item in value.items():
                if isinstance(item, (dict, list)) and item:
                    out.append(f"{pad}{key_text(key)}:")
                    out.extend(lines(item, indent + 2))
                elif isinstance(item, dict):
                    out.append(f"{pad}{key_text(key)}: {{}}")
                elif isinstance(item, list):
                    out.append(f"{pad}{key_text(key)}: []")
                else:
                    out.append(f"{pad}{key_text(key)}: {scalar(item)}")
            return out
        out = []
        for item in value:
            if isinstance(item, (dict, list)) and item:
                sub = lines(item, indent + 2)
                sub[0] = f"{pad}- " + sub[0][indent + 2:]
                out.extend(sub)
            elif isinstance(item, dict):
                out.append(f"{pad}- {{}}")
            elif isinstance(item, list):
                out.append(f"{pad}- []")
            else:
                out.append(f"{pad}- {scalar(item)}")
        return out

    return "\n".join(lines(claim, 0)) + "\n"


def cmd_init(args) -> int:
    from .report import display_path, redact_text, shell_quote_path
    shown_path = display_path(args.path)
    # A claim written outside the working directory is shown by
    # bare name (receipt redaction); the copy-paste hint must not
    # then name a same-named file in the cwd, and a spaced path
    # must be quoted or the hint splits into two arguments.
    degraded = shown_path != os.path.normpath(
        args.path).replace(os.sep, "/") and "/" not in shown_path \
        and "/" in args.path.replace(os.sep, "/")
    check_hint = "<that claim file>" if degraded \
        else shell_quote_path(shown_path)
    outside_note = (" (outside the working directory; shown by "
                    "name only)") if degraded else ""
    if os.path.islink(args.path):
        # Writing through a symlink silently overwrites its target
        # (with --from, that target was the artifact itself; a
        # dangling link created a file somewhere else entirely).
        # Refuse even with --force: remove the link or name the
        # real path explicitly.
        print(f"error: {shown_path} is a symlink; refusing to write "
              f"through it (its target would be overwritten). "
              f"Remove the link or pass the real claim path.",
              file=sys.stderr)
        return 2
    if os.path.isdir(args.path):
        print(f"error: {shown_path} is a directory, not a claim file",
              file=sys.stderr)
        return 2
    if os.path.lexists(args.path) and not args.force:
        print(f"error: {shown_path} already exists (use --force to overwrite)",
              file=sys.stderr)
        return 2
    if os.path.lexists(args.path) and not os.path.isfile(args.path):
        # FIFO/device/socket: open("w") on a FIFO blocks forever,
        # and truncating a device is never a claim file.
        print(f"error: {shown_path} exists and is not a regular "
              f"file; refusing to overwrite it", file=sys.stderr)
        return 2
    from_artifact = getattr(args, "from_artifact", None)
    task = getattr(args, "task", None)
    route_label = route_reason = None
    if from_artifact and getattr(args, "template", None):
        print("error: --from and --template are two different "
              "starting points (measured artifact vs task-type "
              "template); pick one", file=sys.stderr)
        return 2
    if getattr(args, "suggest", False) and (
            from_artifact or getattr(args, "template", None)):
        print("error: --suggest picks the starting point itself; "
              "do not combine it with --from or --template",
              file=sys.stderr)
        return 2
    light = getattr(args, "light", False)
    if light and (from_artifact or getattr(args, "template", None)
                  or getattr(args, "suggest", False)):
        print("error: --light writes the small 2-check claim "
              "itself; do not combine it with --from, "
              "--template or --suggest", file=sys.stderr)
        return 2
    if task is not None and (not task.strip() or any(
            ord(c) < 32 or 127 <= ord(c) <= 159
            # Line separators made init write a claim its own
            # loader rejects; C1 controls are terminal escapes
            # and bidi/format chars visually reorder the task in
            # receipts. Same set scaffold/claim enforce.
            or c in "\u00ad\u061c\u180e\u200b\u200e\u200f"
                    "\u2028\u2029\u202a\u202b\u202c\u202d\u202e"
                    "\u2060\u2061\u2062\u2063\u2064"
                    "\u2066\u2067\u2068\u2069"
                    "\u206a\u206b\u206c\u206d\u206e\u206f"
                    "\ufeff\ufff9\ufffa\ufffb"
            or ord(c) == 0xE0001
            or 0xE0020 <= ord(c) <= 0xE007F
            for c in task)):
        print("error: --task must be a single non-empty line",
              file=sys.stderr)
        return 2
    if task is not None and len(task) > 4096:
        # Claim metadata cap (claim._MAX_METADATA_CHARS).
        # Scaffold mode refused via its self-check, but the
        # template/default modes wrote the claim anyway and
        # every later command rejected the file init just made.
        print(f"error: --task is {len(task)} characters, over "
              f"the 4096 cap; metadata is a title printed in "
              f"the verdict, not a document", file=sys.stderr)
        return 2
    if task is not None:
        # The task is copied verbatim into a shareable claim in
        # every init mode; a credential-shaped task must be
        # refused before the file exists, not lint-warned after.
        # Never echo the value.
        from .report import (_known_secret_values,
                             _scrub_known_secrets)
        from .scaffold import _looks_secret
        if _looks_secret(task) or _scrub_known_secrets(
                task, _known_secret_values({})) != task:
            print("error: --task looks like it contains a secret "
                  "(credential-shaped value); claims get shared "
                  "— state the task without the secret, and "
                  "rotate it if it was real", file=sys.stderr)
            return 2
    if from_artifact:
        # Same file under any spelling: ./ ../ aliases, a symlinked
        # parent directory, or a hardlink (abspath equality missed
        # the last two and the artifact was overwritten).
        same = os.path.realpath(from_artifact) == \
            os.path.realpath(args.path)
        if not same and os.path.exists(from_artifact) \
                and os.path.exists(args.path):
            try:
                same = os.path.samefile(from_artifact, args.path)
            except OSError:
                same = False
        if same:
            print("error: --from artifact and claim path are the "
                  "same file; scaffolding would overwrite the "
                  "artifact with its own claim", file=sys.stderr)
            return 2
        from .scaffold import ScaffoldError, scaffold_from_artifact
        try:
            # Measure before creating anything: a corrupt artifact
            # must not leave a half-written claim behind.
            claim = scaffold_from_artifact(
                from_artifact, claim_path=args.path, task=task)
        except ScaffoldError as exc:
            print(f"error: {redact_text(str(exc))}", file=sys.stderr)
            return 2
    elif getattr(args, "suggest", False):
        from .templates import suggest_claim
        root = os.path.dirname(os.path.abspath(args.path))
        label, claim, reasons = suggest_claim(root, exclude=args.path)
        route_label, route_reason = label, (reasons[0] if reasons
                                            else "")
        if task is not None:
            claim["task"] = task
    elif light:
        from .templates import get_light_template
        claim = get_light_template()
        if task is not None:
            claim["task"] = task
    elif getattr(args, "template", None):
        from .templates import get_template
        claim = get_template(args.template)
        if task is not None:
            claim["task"] = task
    else:
        import copy

        from .toolpath import apply_sticky_python
        # Deepcopy even without --task: apply_sticky_python
        # rewrites the command head (Windows: python, not the
        # python3 Store stub) and TEMPLATE must stay pristine.
        claim = apply_sticky_python(copy.deepcopy(TEMPLATE))
        if task is not None:
            claim["task"] = task
    # Like badge -o / --junit / --bundle: create parent dirs instead
    # of failing on `init sub/dir/claim.json`.
    directory = os.path.dirname(args.path)
    try:
        if directory:
            os.makedirs(directory, exist_ok=True)
        # Write to a temp file in the same directory, then move it
        # into place: --force replaces the directory entry (a
        # hardlinked twin keeps its content; no half-written claim
        # on error), and without --force os.link is an atomic
        # no-overwrite create, closing the exists-check race.
        import tempfile
        fd, tmp_path = tempfile.mkstemp(
            dir=directory or ".", prefix=".showproof-init-",
            suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                if args.path.lower().endswith((".yaml", ".yml")):
                    fh.write(_dump_yaml_claim(claim))
                else:
                    json.dump(claim, fh, indent=2)
                    fh.write("\n")
            mode = 0o644
            if os.path.isfile(args.path):
                # Preserve privacy (0600 stays 0600) but not
                # read-only: --force onto a 0444 claim produced a
                # new claim nobody could edit the placeholders in.
                mode = (os.stat(args.path).st_mode & 0o777) | 0o200
            os.chmod(tmp_path, mode)
            if args.force:
                os.replace(tmp_path, args.path)
            else:
                os.link(tmp_path, args.path)
                os.unlink(tmp_path)
            tmp_path = None
        finally:
            if tmp_path and os.path.lexists(tmp_path):
                os.unlink(tmp_path)
    except FileExistsError as exc:
        # Also raised by makedirs when a parent component is a
        # file (or symlink to one): that is not "claim exists".
        if os.path.lexists(args.path):
            print(f"error: {shown_path} already exists (use --force to "
                  f"overwrite)", file=sys.stderr)
        else:
            print(f"error: cannot write {shown_path}: "
                  f"{redact_text(str(exc))}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: cannot write {shown_path}: "
              f"{redact_text(str(exc))}", file=sys.stderr)
        return 2
    from .saver import saver_enabled as _saver_enabled
    _saver = _saver_enabled(False)
    if light:
        print(f"Wrote {shown_path}{outside_note} "
              f"({len(claim['checks'])} checks, light mode); "
              f"fill REPLACE_ME in place (never rewrite it "
              f"wholesale), review bounds, then: showproof "
              f"check {check_hint} --light (small-fix check, "
              f"not full proof)")
    elif _saver:
        # Saver mode: the lint/interrogate/check chain and the
        # git tip are repeat advice a saver user has seen; one
        # compact next line carries the same steps.
        print(f"Wrote {shown_path}{outside_note} "
              f"({len(claim['checks'])} checks); fill REPLACE_ME " f"in place (never rewrite it wholesale), "
              f"review bounds, then lint -> interrogate -> check "
              f"{check_hint}")
    elif from_artifact:
        print(f"Wrote {shown_path}{outside_note} scaffolded from "
              f"{display_path(from_artifact)} "
              f"({len(claim['checks'])} measured checks, bounds "
              f"carry slack; blank/silent/static/placeholder "
              f"gates are absolute).")
        if task is None:
            print("It carries a REPLACE_ME placeholder: state the "
                  "task and review the bounds (lint warns until "
                  "you do), then: "
                  f"showproof lint {check_hint}, then "
                  f"showproof interrogate {check_hint}, then "
                  f"showproof check {check_hint}")
        else:
            print(f"Review the bounds, then: showproof lint "
                  f"{check_hint}, then showproof interrogate "
                  f"{check_hint}, then showproof check "
                  f"{check_hint}")
    elif route_label:
        # One compact routing line (token-cheap): template, why,
        # next commands. Printed only after the write succeeded.
        why = f" ({route_reason[:60]})" if route_reason else ""
        print(f"Suggested {route_label} template -> "
              f"{shown_path}{outside_note}{why}; fill REPLACE_ME " f"in place (never rewrite it wholesale), "
              f"then: showproof lint {check_hint}, then "
              f"showproof interrogate {check_hint}, then "
              f"showproof check {check_hint}")
    else:
        print(f"Wrote {shown_path}{outside_note}. Replace every "
              f"REPLACE_ME with real evidence, editing the file "
              f"in place (never rewrite it wholesale), then: "
              f"showproof lint {check_hint}, then "
              f"showproof interrogate {check_hint}, then "
              f"showproof check {check_hint}")
    if not _claim_shaped(os.path.basename(args.path)):
        # init proof.json / claim.txt succeeds and `check` loads
        # it by path, but verify-dir/pre-commit discovery only
        # sees *claim*.json/yaml/yml -- say so now, not when a
        # later verify-dir reports an empty directory.
        print("Note: that name is not claim-shaped "
              "(*claim*.json/yaml/yml), so `showproof verify-dir` "
              "will not discover it; `showproof check` on the "
              "path still works. Rename it to e.g. claim.json "
              "for discovery.")
    if not _saver and not light and not route_label and not any(
            c.get("type") == "git" for c in claim["checks"]):
        # Inside a git repo, committed-work claims are common and
        # no template/scaffold except code suggests proving it.
        # Walk up for .git (dir or worktree file); no subprocess.
        probe = os.path.dirname(os.path.abspath(args.path))
        while True:
            if os.path.lexists(os.path.join(probe, ".git")):
                print("Tip: this claim is inside a git repo — if "
                      "the claim is committed/shipped work, add a "
                      "git check (clean, branch, contains_commit; "
                      "the code template shows the shape).")
                break
            parent = os.path.dirname(probe)
            if parent == probe:
                break
            probe = parent
    return 0


def cmd_draft_claim(args) -> int:
    """Draft a claim from the git diff (deterministic, no LLM)."""
    from .draftclaim import DraftClaimError, draft_claim
    from .report import display_path, redact_text
    try:
        claim = draft_claim(repo=args.repo, base=args.base,
                            task=args.task)
    except DraftClaimError as exc:
        print(f"error: {redact_text(str(exc))}", file=sys.stderr)
        return 2
    text = json.dumps(claim, indent=2) + "\n"
    if not args.out:
        sys.stdout.write(text)
        return 0
    if os.path.islink(args.out) or os.path.isdir(args.out):
        print(f"error: {display_path(args.out)} is a symlink or "
              f"directory; refusing to write through it",
              file=sys.stderr)
        return 2
    if os.path.lexists(args.out) and not args.force:
        print(f"error: {display_path(args.out)} already exists "
              f"(use --force to overwrite)", file=sys.stderr)
        return 2
    try:
        directory = os.path.dirname(args.out)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(text)
    except OSError as exc:
        print(f"error: cannot write {display_path(args.out)}: "
              f"{redact_text(str(exc))}", file=sys.stderr)
        return 2
    print(f"Wrote draft {display_path(args.out)} "
          f"({len(claim['checks'])} checks from the git diff). "
          f"It cannot pass as-is: fill every REPLACE_ME, set real "
          f"bounds, then: showproof lint "
          f"{display_path(args.out)}, then showproof "
          f"interrogate {display_path(args.out)}, then "
          f"showproof check {display_path(args.out)}")
    return 0


def _claim_shaped(name: str) -> bool:
    """verify-dir discovery shape: *claim*.json/yaml/yml, except
    schemas (*.schema.json/yaml/yml -- claim.schema.json is the
    schema users copy next to their claims, not a claim, and a
    YAML copy of it is no more a claim)."""
    lower = name.lower()
    return ("claim" in lower
            and lower.endswith((".json", ".yaml", ".yml"))
            and not lower.endswith((".schema.json", ".schema.yaml",
                                   ".schema.yml")))


# Directories whose claim-shaped files are not the user's claims:
# VCS/tool internals, virtualenvs, caches, and the test-scrap
# "junks" space. Counting .git/hooks/*claim*.json (or a venv's
# packaged claim-shaped data) told the user to run verify-dir
# there, and walking them is the huge-tree cost the bound exists
# to avoid. Prune, don't just skip counting.
_NESTED_PRUNE = frozenset((
    ".git", ".hg", ".svn", ".showproof", ".showproof-evidence",
    "node_modules", "__pycache__", ".venv", "venv", ".tox",
    ".nox", ".pytest_cache", ".mypy_cache", ".ruff_cache",
    "junks"))


def _nested_claim_count(directory: str) -> tuple:
    """(claim-shaped files below the top level, scan_truncated),
    for the empty-dir hint. Bounded (depth/entries) and never
    recurses into symlinked dirs: the hint must not turn
    `verify-dir` on a huge tree into a full walk, and unreadable
    subdirs are simply skipped. Entries are consumed lazily via
    scandir and the scan stops at the entry budget instead of
    materialising a huge directory first; `truncated` says the
    count is a floor, so the hint never implies "none nested"
    when the scan simply ran out of budget (a 21k-file top level
    used to hide the claim in its one subdirectory). A symlinked
    subdirectory is listed one level deep only -- verify-dir on
    that subdir would find those claims, but recursing through
    links invites loops."""
    count = visited = 0
    truncated = False
    # (path, depth, count_files_here); depth 0 is the top level,
    # whose files are discovery's business, not the hint's.
    stack = [(directory, 0, False)]
    while stack:
        root, depth, count_here = stack.pop()
        subdirs = []
        try:
            entries = os.scandir(root)
        except OSError:
            continue
        with entries:
            for entry in entries:
                visited += 1
                if visited > 20000:
                    truncated = True
                    break
                try:
                    is_dir = entry.is_dir(follow_symlinks=False)
                    is_link = entry.is_symlink()
                except OSError:
                    continue
                if is_dir:
                    if entry.name not in _NESTED_PRUNE:
                        subdirs.append(entry.path)
                elif is_link and entry.name not in _NESTED_PRUNE:
                    # A symlinked subdir: count its direct
                    # claim-shaped entries, never recurse.
                    try:
                        if not entry.is_dir(follow_symlinks=True):
                            if count_here and _claim_shaped(
                                    entry.name):
                                count += 1
                            continue
                    except OSError:
                        continue
                    if depth < 8:
                        # Depth 8 frame: listed, never recursed.
                        stack.append((entry.path, 8, True))
                elif count_here and _claim_shaped(entry.name):
                    count += 1
        if depth >= 8:
            if subdirs:
                truncated = True
            continue
        for sub in subdirs:
            stack.append((sub, depth + 1, True))
    return count, truncated


def _spec_snapshot(path: str) -> tuple:
    """Identity of a claim/include file's bytes, for detecting a
    spec that changes mid-verify-dir. Identical bytes under a new
    inode/symlink target are the same spec; anything else (edit,
    delete, replaced by a directory/FIFO) is a change. Hashing is
    capped at the claim size limit: an oversize file errors at
    load anyway, and hashing a multi-GB *claim*.json a claim
    command planted would be the denial of service."""
    try:
        st = os.stat(path)
    except OSError as exc:
        # Name the actual breakage, as `check` does: a dangling
        # symlink or symlink loop reported as "(missing)" sent
        # users hunting for a deleted file that was never there.
        if exc.errno == errno.ELOOP:
            return ("symlink-loop",)
        if exc.errno in (errno.EACCES, errno.EPERM):
            return ("unreadable",)
        try:
            if stat.S_ISLNK(os.lstat(path).st_mode):
                return ("dangling-symlink",)
        except OSError:
            pass
        return ("missing",)
    if not stat.S_ISREG(st.st_mode):
        return ("nonregular", stat.S_IFMT(st.st_mode),
                st.st_dev, st.st_ino)
    if st.st_size > 16 * 1024 * 1024:
        return ("oversize", st.st_size, st.st_mtime_ns,
                st.st_dev, st.st_ino)
    digest = hashlib.sha256()
    try:
        with open(path, "rb") as fh:
            for chunk in iter(lambda: fh.read(1024 * 1024), b""):
                digest.update(chunk)
    except OSError:
        return ("unreadable", st.st_dev, st.st_ino,
                st.st_size, st.st_mtime_ns)
    return ("file", digest.hexdigest())


def _schema_shaped_looks_like_claim(path: str, name: str) -> bool:
    """A *.schema.json/yaml file whose content is a claim (task +
    checks/include), not a schema. The schema exclusion is by
    name, so a real claim renamed `prod-claim.schema.json` was
    silently unverified beside a PASS aggregate; a genuine schema
    (claim.schema.json: type/properties, no task) stays silent.
    Bounded, regular files only: a FIFO must not hang discovery."""
    try:
        st = os.stat(path)
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode) or st.st_size > 16 * 1024 * 1024:
        return False
    try:
        with open(path, "rb") as fh:
            text = fh.read(16 * 1024 * 1024 + 1).decode(
                "utf-8-sig", errors="replace")
    except OSError:
        return False
    if name.lower().endswith(".json"):
        try:
            data = json.loads(text)
        except ValueError:
            return False
        return isinstance(data, dict) and "task" in data and (
            "checks" in data or "include" in data)
    return bool(re.search(r"(?m)^task\s*:", text)) and bool(
        re.search(r"(?m)^(checks|include)\s*:", text))



def _bundle_snapshot(bundle_dir):
    """{relative path: lstat identity} for a per-claim bundle
    subdir, or {} when it does not exist. Identity is
    (dev, ino, mode, size, mtime_ns, ctime_ns): a rewrite that
    restores size and mtime still moves ctime, and a rename
    replacement moves the inode, so neither needs hashing
    (bundle evidence can be large). Symlinks are recorded, not
    followed."""
    snapshot = {}
    if not bundle_dir:
        return snapshot
    stack = [(bundle_dir, "")]
    while stack:
        root, prefix = stack.pop()
        try:
            entries = os.scandir(root)
        except OSError:
            continue
        with entries:
            for entry in entries:
                rel = f"{prefix}{entry.name}"
                try:
                    st = entry.stat(follow_symlinks=False)
                except OSError:
                    snapshot[rel] = None
                    continue
                snapshot[rel] = (st.st_dev, st.st_ino, st.st_mode,
                                 st.st_size, st.st_mtime_ns,
                                 st.st_ctime_ns)
                if stat.S_ISDIR(st.st_mode):
                    stack.append((entry.path, rel + "/"))
    return snapshot


def cmd_verify_dir(args) -> int:
    """Verify every claim file in a directory; all must PASS."""
    _check_output_conflicts(args)
    structured = (getattr(args, "markdown", False)
                  or getattr(args, "json", False))
    if os.path.isfile(args.directory):
        # listdir on a file leaked a raw "[Errno 20] Not a
        # directory"; name the actual mix-up instead.
        from .report import display_path, log_safe, shell_quote_path
        shown = log_safe(display_path(args.directory))
        print(f"error: {shown} is a file, not a directory; "
              f"verify-dir takes a directory of claims (use "
              f"`showproof check {shell_quote_path(shown)}` "
              f"for one claim)",
              file=sys.stderr)
        return 2
    if not os.path.isdir(args.directory):
        from .report import display_path, log_safe
        print(f"error: no such directory: "
              f"{log_safe(display_path(args.directory))} "
              f"(check the path; verify-dir takes a directory "
              f"of claim files, or use `showproof check "
              f"claim.json` for one claim)",
              file=sys.stderr)
        return 2
    try:
        entries = os.listdir(args.directory)
        discovered = sorted(f for f in entries if _claim_shaped(f))
    except OSError as exc:
        from .report import display_path, log_safe, redact_text
        print(f"error: cannot read claims directory "
              f"{log_safe(display_path(args.directory))}: "
              f"{log_safe(redact_text(str(exc)))}",
              file=sys.stderr)
        return 2
    if not discovered:
        from .report import display_path, log_safe
        hints = []
        # A lone claim.schema.json reads as "my claim is right
        # there": say schemas are excluded, by name.
        schemas = sorted(
            f for f in entries
            if "claim" in f.lower() and f.lower().endswith(
                (".schema.json", ".schema.yaml", ".schema.yml")))
        if schemas:
            hints.append(
                f"{log_safe(schemas[0])} is a schema, not a claim, "
                f"and is excluded")
        # A claim saved as proof.json / claim.txt is right there
        # but not claim-shaped; name it instead of a bare "none".
        unshaped = sorted(
            f for f in entries
            if f.lower().endswith((".json", ".yaml", ".yml", ".txt"))
            and not _claim_shaped(f)
            and f not in schemas)
        if unshaped:
            hints.append(
                f"{log_safe(unshaped[0])} is not claim-shaped "
                f"(discovery is *claim*.json/yaml/yml); rename it "
                f"to e.g. claim.json or verify it directly with "
                f"`showproof check {log_safe(unshaped[0])}`")
        nested, truncated = _nested_claim_count(args.directory)
        if nested:
            hints.append(
                f"found {'at least ' if truncated else ''}{nested} "
                f"claim-shaped file(s) in subdirectories; "
                f"verify-dir is not recursive -- run it on each "
                f"subdirectory")
        elif truncated:
            hints.append(
                "nested scan stopped at its entry/depth budget, "
                "so claim files deeper in the tree may exist; "
                "verify-dir is not recursive")
        if not hints:
            hints.append(
                "name claim files *claim*.json (or .yaml/.yml), "
                "write one with `showproof init claim.json`, or "
                "verify a single file with `showproof check "
                "claim.json`")
        hint = f" ({'; '.join(hints)})" if hints else ""
        print(f"error: no *claim*.json/yaml files in "
              f"{log_safe(display_path(args.directory))}{hint}",
              file=sys.stderr)
        return 2
    from .report import (display_path, json_report, log_safe,
                         markdown_receipt, redact_text,
                         restore_github_summary,
                         snapshot_github_summary,
                         terminal_verdict, verdict, write_bundle,
                         write_github_summary, write_junit, write_sarif)
    # A claim hiding under a schema name is excluded by shape,
    # not verified: say so (stderr; the verdict is unchanged)
    # instead of a silent PASS beside it. A genuine schema
    # beside the claims stays silent.
    for entry in sorted(entries):
        if "claim" in entry.lower() and entry.lower().endswith(
                (".schema.json", ".schema.yaml", ".schema.yml")) \
                and _schema_shaped_looks_like_claim(
                    os.path.join(args.directory, entry), entry):
            print(f"note: {redact_text(log_safe(entry))} looks like a claim "
                  f"(task + checks) but is excluded as a schema "
                  f"by its name and was not verified; rename it "
                  f"to verify it", file=sys.stderr)
    # The same claim file under two names (symlink/hardlink alias)
    # is one claim: running it twice double-counted the aggregate
    # and ran its commands twice. Verify the first name, say so.
    names, seen_identity = [], {}
    discovered_identity = {}
    for name in discovered:
        try:
            st = os.stat(os.path.join(args.directory, name))
            identity = (st.st_dev, st.st_ino) \
                if stat.S_ISREG(st.st_mode) else None
        except OSError:
            identity = None
        discovered_identity[name] = identity
        if identity is not None and identity in seen_identity:
            print(f"note: {redact_text(log_safe(name))} is the same file as "
                  f"{redact_text(log_safe(seen_identity[identity]))}; "
                  f"verifying it once", file=sys.stderr)
            continue
        if identity is not None:
            seen_identity[identity] = name
        names.append(name)
    # An output planted inside the claims directory under a
    # claim-shaped name (--bundle claims/x-claim.json, --junit
    # claims/x-claim.json) poisons the next run: discovery picks
    # the bundle directory/report up as a claim and errors. Refuse
    # before any claim command runs.
    # Normalise output spellings once: the report writers place
    # temp files beside the lexical parent, so
    # claims/x-claim.json/../out.xml (or claims/sub/../out.xml
    # with no sub/) died with a bare ENOENT after the verdict.
    for flag in ("bundle", "junit", "sarif", "history_file"):
        value = getattr(args, flag, None)
        if value:
            setattr(args, flag, os.path.normpath(value))
    dir_real = os.path.realpath(args.directory)
    outputs = [(getattr(args, flag, None), f"--{flag}")
               for flag in ("bundle", "junit", "sarif",
                            "history_file")]
    if getattr(args, "github_summary", False) and os.environ.get(
            "GITHUB_STEP_SUMMARY"):
        outputs.append((os.environ["GITHUB_STEP_SUMMARY"],
                        "$GITHUB_STEP_SUMMARY"))
    for output, flag in outputs:
        if not output:
            continue
        # First component below the claims dir decides, not just
        # the basename: --junit claims/x-claim.json/out.xml and
        # --bundle claims/x-claim.json/ (or .../sub) create the
        # claim-shaped directory x-claim.json inside the claims
        # dir, which the next run discovers as a broken claim.
        # realpath first, so ./ ../ and symlinked-parent spellings
        # cannot dodge it, and a path that leaves again
        # (claims/x-claim.json/../out.xml) stays allowed.
        rel = os.path.relpath(os.path.realpath(output), dir_real)
        first = rel.split(os.sep)[0]
        if first not in ("", ".", "..") and _claim_shaped(first):
            raise ValueError(
                f"{flag} output inside the claims directory must "
                f"not be claim-shaped (it would be discovered as a "
                f"claim on the next run): "
                f"{log_safe(display_path(output))}")
    # Each claim copies evidence into its own bundle subdir: claims
    # sharing one bundle root overwrote each other's same-basename
    # evidence (and reused check-<index>/ names), so the aggregate
    # bundle showed the last claim's pixels under every claim. The
    # aggregate receipt still lands at the bundle root and links
    # into the subdirs.
    claim_bundles = []
    for position, name in enumerate(names):
        if args.bundle:
            stem = "".join(
                ch if ch.isalnum() or ch in "._-" else "_"
                for ch in os.path.splitext(name)[0])[:80] or "claim"
            claim_bundles.append(os.path.join(
                args.bundle, f"{position}-{stem}"))
        else:
            claim_bundles.append(None)
    loaded = _assert_outputs_safe(
        args,
        [os.path.join(args.directory, name) for name in names],
        bundle_dirs=([args.bundle] if args.bundle else [])
        + [b for b in claim_bundles if b])
    # Snapshot every claim spec (claim file + included suites)
    # before any claim command runs. Claims run one at a time, so
    # an early claim's command could rewrite/delete a later claim
    # (or its include) -- plain mode then judged the weakened
    # spec, while --bundle/--junit judged the preloaded original
    # and PASSed a claim file that no longer existed. The verdict
    # must not depend on output flags, and a spec that changes
    # mid-run is an error (exit 2), never a silent PASS. Claims
    # that fail to load here keep no preload: the loop reproduces
    # the load error, unless the claim loads by its turn, which
    # is itself a mid-run spec change.
    from .claim import load_claim
    spec_snapshot, spec_paths, spec_owners = {}, {}, {}
    for name in names:
        path = os.path.join(args.directory, name)
        spec_paths[name] = [path]
        spec_owners.setdefault(path, []).append(name)
        if path not in loaded:
            try:
                loaded[path] = load_claim(path)
            except Exception:
                pass
        claim_obj = loaded.get(path)
        if claim_obj is not None:
            for included in getattr(claim_obj, "includes", []):
                if included not in spec_paths[name]:
                    spec_paths[name].append(included)
                    spec_owners.setdefault(included, []).append(name)
            # The pinned requirements manifest is spec too: an
            # early claim's command rewriting a later claim's
            # manifest (or a later claim rewriting an earlier
            # claim's, after it ran) must error exactly like a
            # rewritten claim/include, never leave an aggregate
            # PASS describing a bar the file no longer contains.
            _req = getattr(claim_obj, "requirements", None)
            if isinstance(_req, dict) and _req.get("file"):
                _manifest = _req["file"]
                if not os.path.isabs(_manifest):
                    _manifest = os.path.normpath(os.path.join(
                        getattr(claim_obj, "base_dir", None)
                        or os.path.dirname(
                            os.path.abspath(path)),
                        _manifest))
                if _manifest not in spec_paths[name]:
                    spec_paths[name].append(_manifest)
                    spec_owners.setdefault(
                        _manifest, []).append(name)
        for spec_path in spec_paths[name]:
            if spec_path not in spec_snapshot:
                spec_snapshot[spec_path] = _spec_snapshot(spec_path)
    # Append targets must not land on the proof itself:
    # --history-file claims/ev.txt appended history JSON into the
    # evidence and exited 0, and $GITHUB_STEP_SUMMARY pointing at
    # evidence/a claim does the same after the verdict. The
    # --junit/--sarif/--bundle writers are already guarded by
    # _assert_outputs_safe; history/summary append (following
    # symlinks), so compare entry, realpath, and hardlink identity
    # against every claim, included suite, and named evidence --
    # before any claim command runs.
    append_targets = []
    from .history import history_enabled
    if history_enabled(getattr(args, "no_history", False)):
        append_targets.append((
            getattr(args, "history_file", None) or DEFAULT_HISTORY,
            "--history-file"))
    if getattr(args, "github_summary", False) and os.environ.get(
            "GITHUB_STEP_SUMMARY"):
        append_targets.append((os.environ["GITHUB_STEP_SUMMARY"],
                               "$GITHUB_STEP_SUMMARY"))
    if append_targets:
        from .watch import watched_paths
        protected = [(path, "the claim file")
                     for name in names
                     for path in spec_paths[name]]
        for name in names:
            path = os.path.join(args.directory, name)
            claim_obj = loaded.get(path)
            if claim_obj is not None:
                try:
                    protected += [
                        (p, "evidence named in the claim")
                        for p in watched_paths(path, claim_obj)]
                except Exception:
                    pass

        # Resolve each distinct path once (see
        # _assert_outputs_safe): targets x protected re-realpathed
        # both sides per pair over every claim's evidence.
        _key_cache: dict = {}
        _real_cache: dict = {}
        _ident_cache: dict = {}

        def _entry_key(path):
            key = _key_cache.get(path)
            if key is None:
                absolute = os.path.abspath(path)
                key = _key_cache[path] = os.path.join(
                    os.path.realpath(os.path.dirname(absolute)),
                    os.path.basename(absolute))
            return key

        def _real(path):
            resolved = _real_cache.get(path)
            if resolved is None:
                resolved = _real_cache[path] = os.path.realpath(path)
            return resolved

        def _ident(path):
            if path not in _ident_cache:
                try:
                    info = os.stat(path)
                    _ident_cache[path] = (info.st_dev, info.st_ino)
                except OSError:
                    _ident_cache[path] = None
            return _ident_cache[path]

        for target, flag in append_targets:
            for protected_path, what in protected:
                same = (
                    _entry_key(target) == _entry_key(protected_path)
                    or _real(target) == _real(protected_path))
                if not same:
                    mine, theirs = _ident(target), _ident(
                        protected_path)
                    same = mine is not None and mine == theirs
                if same:
                    raise ValueError(
                        f"{flag} output must not overwrite {what}: "
                        f"{log_safe(display_path(target))}")
    worst = 0
    all_results, tasks, all_checks = [], [], []
    per_claim, reported_changed = [], set()
    per_claim_results = []  # (name, claim dict, results)
    identity_watch = []  # (name, claim, path, [(entry, snapshot)])
    results_by_claim = {}  # name -> normalized results (for
    # corrective history when a lock flips at end of run)
    lock_entry_by_claim = {}  # name -> aggregate input-lock entry
    bundle_snapshots = {}  # name -> per-claim bundle subdir state
    errored_claims = set()
    aggregate_tainted = False

    def add_error(name, label, detail, path=None, claim_error=True):
        # The errored claim belongs in the combined reports and
        # the history too: junit/summary/bundle/history showing
        # only the claims that loaded could read PASS while the
        # run actually errored.
        nonlocal worst, aggregate_tainted
        # Any error means part of the directory was not verified
        # as it stands, so the aggregate strength below is 0 --
        # scoring only the claims that loaded let a broken weak
        # claim *raise* the aggregate (9 -> 14 when it stopped
        # loading) and PASS a --min-strength gate in every
        # combined report beside the ERROR row.
        aggregate_tainted = True
        if claim_error:
            # Includes a claim that appeared mid-run: it is a
            # claim in the directory that was not verified, so
            # the aggregate counts it even though discovery
            # never listed it.
            errored_claims.add(name)
        # Claim-load errors already carry their "{path}: " prefix
        # (claim.py error contract): adding "{name}: " in front
        # named the same file twice on one line. The name is only
        # prepended when the detail names a different file (an
        # included suite) or none (appeared/disappeared), so the
        # line always says which claim errored, exactly once.
        claim_path = path or os.path.join(args.directory, name)
        detail_text = str(detail)
        if detail_text.startswith(claim_path + ":"):
            line = f"[ERROR] {detail_text}"
        else:
            line = f"[ERROR] {name}: {detail_text}"
        print(log_safe(redact_text(line)),
              file=sys.stderr if structured else sys.stdout)
        worst = max(worst, 2)
        tasks.append(name)
        entry = {
            "type": "claim", "name": f"{name}: {label}",
            "status": "error", "detail": str(detail),
            "evidence": None, "passed": False,
            "failures": [str(detail)], "duration_seconds": 0}
        all_results.append(entry)
        _record(args, {"task": name, "checks": []}, [entry],
                claim_path, source="verify-dir")

    # Snapshot the job summary before any claim runs; restored
    # before the aggregate append (see cmd_check / report.py).
    summary_snap = snapshot_github_summary() \
        if getattr(args, "github_summary", False) else None
    for position, name in enumerate(names):
        path = os.path.join(args.directory, name)
        claim_bundle = claim_bundles[position]
        label = "claim failed to load"
        try:
            changed = [p for p in spec_paths[name]
                       if _spec_snapshot(p) != spec_snapshot[p]]
            if changed:
                # Per-owner: a shared include changed before this
                # claim's turn still owes every earlier owner its
                # own end-of-run error/corrective history record.
                reported_changed.update(
                    (name, p) for p in changed)
                label = "claim changed during verify-dir run"
                raise ValueError(
                    "claim spec changed after discovery (an "
                    "earlier claim's command rewrote it?): "
                    + ", ".join(display_path(p) for p in changed)
                    + "; re-run verify-dir")
            if spec_snapshot[path][0] in (
                    "missing", "nonregular", "unreadable",
                    "dangling-symlink", "symlink-loop"):
                kind = spec_snapshot[path][0]
                raise ValueError(
                    f"{path}: not a regular claim file ({kind})")
            claim_obj = loaded.get(path)
            if claim_obj is None:
                # Failed to load at discovery; reproduce the error
                # -- or, if it loads now, the spec changed mid-run.
                claim_obj = load_claim(path)
                label = "claim changed during verify-dir run"
                raise ValueError(
                    "claim failed to load at discovery but loads "
                    "now; its spec changed during the run; "
                    "re-run verify-dir")
            claim, results = _check_one(
                path, claim_bundle,
                getattr(args, "max_age_seconds", None),
                jobs=getattr(args, "jobs", 1),
                no_commands=getattr(args, "no_commands", False),
                bundle_root=args.bundle,
                claim=claim_obj, keep_identity=True)
        except Exception as exc:
            # Structured stdout (markdown/JSON receipt) must stay
            # parseable: the error is already a check entry in the
            # aggregate, so the human line goes to stderr there.
            add_error(name, label, exc, path)
            continue
        if claim_bundle:
            bundle_snapshots[name] = _bundle_snapshot(claim_bundle)
        snapshots = [r.pop("_identity_snapshot", [])
                     for r in results]
        if not structured:
            print(terminal_verdict(
                claim, results,
                min_strength=getattr(args, "min_strength", None)))
        _record(args, claim, results, path, source="verify-dir")
        tasks.append(claim.get("task", name))
        per_claim.append((name, claim))
        results_by_claim[name] = results
        per_claim_results.append((name, claim, results))
        all_checks.extend(claim.get("checks") or [])
        watched = []
        for index, (r, snapshot) in enumerate(
                zip(results, snapshots)):
            entry = {**r,
                     "name": f"{name}: {r.get('name') or r.get('type')}"}
            all_results.append(entry)
            if r.get("type") == "input-lock":
                lock_entry_by_claim[name] = entry
            if snapshot and r.get("status") == "pass":
                watched.append((index, entry, snapshot))
        if watched:
            identity_watch.append((name, claim, path, results,
                                   watched))
        if verdict(results) != "PASS":
            worst = max(worst, 1)
        elif getattr(args, "min_strength", None) is not None:
            # Every claim must clear the gate on its own: the
            # aggregate strength is the weakest claim's, so one
            # weak claim cannot hide behind strong neighbours.
            from .strength import proof_strength, strength_gate
            if not strength_gate(
                    proof_strength(claim),
                    args.min_strength)["passed"]:
                worst = max(worst, 1)
    # End-of-run discovery re-check: a claim that appeared,
    # disappeared, or changed after its turn (its own command, or
    # a later claim rewriting an earlier spec) was not verified
    # as the directory now stands. Exit 2, in the reports, never
    # a PASS for a directory that no longer matches the verdict.
    try:
        final_names = sorted(f for f in os.listdir(args.directory)
                             if _claim_shaped(f))
    except OSError as exc:
        final_names = list(discovered)
        add_error(display_path(args.directory),
                  "claims directory unreadable after run",
                  f"{args.directory}: claims directory "
                  f"unreadable after run "
                  f"({exc.strerror or type(exc).__name__})",
                  args.directory, claim_error=False)
    def _final_identity(name):
        try:
            st = os.stat(os.path.join(args.directory, name))
        except OSError:
            return None
        return (st.st_dev, st.st_ino) \
            if stat.S_ISREG(st.st_mode) else None

    # Alias churn is not an unverified claim: a hardlink/symlink
    # alias of a verified claim appearing (or a deduplicated
    # alias disappearing) mid-run leaves the verified set exactly
    # as judged -- discovery itself verifies such aliases once.
    # Reporting it as "appeared and was not verified" / "deleted"
    # was false and sank the aggregate to 0. A genuinely new or
    # vanished claim still errors below; the verified name must
    # still be present under the same identity.
    # A rename is the same churn with both halves at once: a
    # later claim's command renaming an already-verified claim
    # (same inode, or a byte-identical copy replacing it) drew
    # BOTH errors, sank the aggregate to 0 and counted 3 claims
    # for a 2-claim directory, though the verified spec stands
    # in the directory exactly as judged. Pair an appeared name
    # with a disappeared one when identity or spec bytes match:
    # verified + unchanged spec is a note; an unverified claim
    # renamed before its turn keeps its disappeared/changed
    # error but is not counted a second time under the new name.
    # Rename-plus-edit of a verified claim still errors both
    # ways: the directory now holds a spec nobody judged.
    verified_names = {claim_name for claim_name, _ in per_claim}
    renamed_from = {}  # appeared name -> (disappeared name, verified)
    paired_disappeared = set()
    for name in final_names:
        if name in discovered:
            continue
        identity = _final_identity(name)
        appeared_spec = _spec_snapshot(
            os.path.join(args.directory, name))
        for old in discovered:
            if old in final_names or old in paired_disappeared:
                continue
            same_identity = identity is not None and \
                discovered_identity.get(old) == identity
            same_spec = appeared_spec[0] == "file" and \
                appeared_spec == spec_snapshot.get(
                    os.path.join(args.directory, old))
            if same_spec or (same_identity
                             and old not in verified_names):
                renamed_from[name] = (old, old in verified_names)
                paired_disappeared.add(old)
                break
    # Verified renames need no disappeared error; an unverified
    # rename already errored as changed at its turn, so the
    # disappeared error would count the same claim twice.
    suppress_disappeared = {
        old for old, verified in renamed_from.values()
        if verified or old in errored_claims}
    for name in final_names:
        if name not in discovered:
            if name in renamed_from:
                old, verified = renamed_from[name]
                print(f"note: {redact_text(log_safe(old))} was renamed to "
                      f"{redact_text(log_safe(name))} during the run"
                      + ("; already verified once" if verified
                         else f"; counted as {redact_text(log_safe(old))}"),
                      file=sys.stderr)
                continue
            identity = _final_identity(name)
            alias_of = seen_identity.get(identity) \
                if identity is not None else None
            if alias_of is not None \
                    and alias_of in final_names \
                    and _final_identity(alias_of) == identity:
                print(f"note: {redact_text(log_safe(name))} appeared during "
                      f"the run and is the same file as "
                      f"{redact_text(log_safe(alias_of))}; already verified "
                      f"once", file=sys.stderr)
                continue
            add_error(name, "claim appeared during verify-dir run",
                      "claim file appeared after discovery and "
                      "was not verified; re-run verify-dir")
    for name in discovered:
        if name not in final_names:
            if name in suppress_disappeared:
                continue  # rename of a verified claim, noted above
            identity = discovered_identity.get(name)
            alias_of = seen_identity.get(identity) \
                if identity is not None else None
            if alias_of is not None and alias_of != name \
                    and alias_of in final_names \
                    and _final_identity(alias_of) == identity:
                print(f"note: alias {redact_text(log_safe(name))} of "
                      f"{redact_text(log_safe(alias_of))} disappeared during "
                      f"the run; the claim itself was verified "
                      f"once", file=sys.stderr)
                continue
            add_error(name,
                      "claim disappeared during verify-dir run",
                      "claim file was deleted during the run; "
                      "re-run verify-dir")
    # Every owner of a changed spec gets its own error (and
    # corrective history record): a shared include rewritten
    # mid-run used to error only its first owner, leaving the
    # other claims' PASS as their latest history for a spec that
    # no longer stands as judged.
    changed_by_owner = {}
    for spec_path, snapshot in spec_snapshot.items():
        if _spec_snapshot(spec_path) == snapshot:
            continue
        for owner in spec_owners.get(spec_path, [spec_path]):
            if (owner, spec_path) in reported_changed:
                continue
            if owner not in final_names \
                    and spec_path == os.path.join(
                        args.directory, owner):
                continue  # already reported as disappeared
            changed_by_owner.setdefault(owner, []).append(spec_path)
    for owner, changed_paths in changed_by_owner.items():
        add_error(owner, "claim changed during verify-dir run",
                  "claim spec changed during the run: "
                  + ", ".join(display_path(p)
                              for p in changed_paths)
                  + "; re-run verify-dir",
                  os.path.join(args.directory, owner))
    # Cross-claim evidence identity: run_checks re-verifies judged
    # evidence at the end of one claim, but claims run one at a
    # time, so a later claim's command deleting/rewriting an
    # earlier claim's evidence (or creating a file an earlier
    # exists:false check judged absent) left the aggregate PASS
    # describing evidence that no longer exists -- exit 0, and
    # with --bundle only a copy-mismatch note under a PASS
    # receipt. Re-verify every claim's judged evidence now that
    # all claims have run; a stale PASS flips to FAIL in the
    # aggregate reports, the exit code, and (as a corrective
    # append) the history, mirroring the intra-claim guard.
    if identity_watch:
        from types import SimpleNamespace

        from .checks import _reverify_identity
        for name, claim, path, results, watched in identity_watch:
            flipped = []
            for index, entry, snapshot in watched:
                probe = SimpleNamespace(
                    identity_snapshot=snapshot,
                    evidence=entry.get("evidence"),
                    failures=list(entry.get("failures") or []),
                    passed=True)
                _reverify_identity([probe])
                if probe.passed:
                    continue
                entry["status"] = "fail"
                entry["passed"] = False
                entry["failures"] = probe.failures
                entry["detail"] = "; ".join(probe.failures)
                flipped.append((index, entry))
                print(f"[FAIL] {log_safe(entry['name'])}: "
                      f"{log_safe(redact_text(entry['detail']))}",
                      file=sys.stderr if structured else sys.stdout)
            if not flipped:
                continue
            worst = max(worst, 1)
            if verdict(results) == "PASS":
                # The per-claim history record already appended a
                # PASS; append the corrected verdict so the latest
                # record for this claim is the honest one.
                by_index = dict(flipped)
                corrected = [
                    {**r, "status": "fail", "passed": False,
                     "failures": by_index[i]["failures"],
                     "detail": by_index[i]["detail"]}
                    if i in by_index else r
                    for i, r in enumerate(results)]
                _record(args, claim, corrected, path,
                        source="verify-dir")
            # The aggregate requirements merge reads per-claim
            # results: a flipped check must flip its mapped
            # requirement to failed there too, not stay proven.
            for index, entry in flipped:
                if index < len(results):
                    results[index] = {
                        **results[index], "status": "fail",
                        "passed": False,
                        "failures": entry["failures"],
                        "detail": entry["detail"]}
    # Cross-claim bundle tamper: a later claim's command
    # rewriting/deleting an earlier claim's bundle evidence copy
    # (or planting files in its subdir) left a PASS aggregate
    # whose bundle listed the tampered copy in evidence_files --
    # the source evidence was untouched, so the identity
    # re-verification above saw nothing, and only an index.html
    # mismatch note hinted at it. The bundle is part of the
    # receipt: a per-claim subdir that changed after its claim
    # ran is an error, like a spec that changed mid-run.
    for position, name in enumerate(names):
        claim_bundle = claim_bundles[position]
        if not claim_bundle or name not in bundle_snapshots:
            continue
        before_bundle = bundle_snapshots[name]
        after_bundle = _bundle_snapshot(claim_bundle)
        if after_bundle == before_bundle:
            continue
        changed = sorted(
            rel for rel in set(before_bundle) | set(after_bundle)
            if before_bundle.get(rel) != after_bundle.get(rel))
        add_error(
            name, "bundle evidence changed during verify-dir run",
            "bundle evidence for this claim changed after it ran "
            "(a later claim's command rewrote it?): "
            + ", ".join(changed[:5])
            + (" ..." if len(changed) > 5 else "")
            + "; re-run verify-dir",
            os.path.join(args.directory, name))
    # End-of-run lock re-verification, per claim: run_checks
    # verifies a claim's lock before/after ITS checks, but a
    # later claim's command can mutate an earlier claim's
    # locked input (or the shared manifest) after that claim
    # PASSed and was recorded. Re-verify every claim's lock
    # now that all claims have run; a stale PASS flips to
    # FAIL in the aggregate, the exit code, and (corrective
    # append) the history, mirroring identity re-verify.
    lock_flipped = set()

    def _reverify_locks(phase):
        nonlocal worst
        changed = False
        for claim_name, claim_dict in per_claim:
            failure = _input_lock_failure(
                claim_dict, os.path.abspath(args.directory),
                phase)
            if failure is None:
                continue
            changed = True
            worst = max(worst, 1)
            entry = lock_entry_by_claim.get(claim_name)
            if entry is None:
                entry = {**failure,
                         "name": f"{claim_name}: "
                                 f"{failure['name']}"}
                all_results.append(entry)
                lock_entry_by_claim[claim_name] = entry
            else:
                entry.update({**failure,
                              "name": entry["name"]})
            if claim_name in lock_flipped:
                continue
            lock_flipped.add(claim_name)
            print(f"[FAIL] {log_safe(entry['name'])}: "
                  f"{log_safe(redact_text(entry['detail']))}",
                  file=sys.stderr if structured else sys.stdout)
            original = results_by_claim.get(claim_name) or []
            corrected = []
            replaced = False
            for r in original:
                if r.get("type") == "input-lock" \
                        and not replaced:
                    corrected.append({**r, **failure,
                                      "name": r.get("name")})
                    replaced = True
                else:
                    corrected.append(r)
            if not replaced:
                corrected.append(failure)
            if verdict(original) == "PASS":
                _record(args, claim_dict, corrected,
                        os.path.join(args.directory,
                                     claim_name),
                        source="verify-dir")
        return changed

    _reverify_locks("end of verify-dir run")
    aggregate = {"task": "; ".join(tasks), "checks": all_checks}
    # Aggregate requirements coverage: merge every per-claim
    # block (not only identity-watched claims -- a command-only
    # PARTIAL claim has no identity snapshot and hid inside an
    # aggregate "not declared"/complete receipt) so partial
    # coverage cannot hide. Pinned only when every claim
    # declared pinned requirements; undeclared/errored claims
    # make the aggregate incomplete, never complete.
    from .requirements import coverage as _req_coverage
    from .requirements import mark_aggregate as _mark_agg
    _merged_items = []
    _undeclared = 0
    _all_pinned = bool(per_claim_results)
    for _name, _claim_dict, _results in per_claim_results:
        _cov = _req_coverage(_claim_dict, _results)
        if not _cov["declared"]:
            _undeclared += 1
            _all_pinned = False
            continue
        if not _cov.get("pinned"):
            _all_pinned = False
        for _row in _cov["items"]:
            _merged_items.append({
                **_row, "id": f"{_name}:{_row['id']}",
                **({"checks": [f"{_name}: {c}"
                               for c in _row["checks"]]}
                   if _row.get("checks") else {})})
    _errored = len(errored_claims)
    if _merged_items:
        _counts = {key: sum(1 for row in _merged_items
                             if row["status"] == key)
                   for key in ("proven", "failed",
                               "not_proven")}
        _status = ("failed" if _counts["failed"] else
                   "partial" if _counts["not_proven"] else
                   "incomplete" if _undeclared or _errored
                   else "complete")
        aggregate["requirements"] = {
            "declared": True, "status": _status,
            "source": "aggregate",
            "pinned": bool(_all_pinned and not _undeclared
                           and not _errored),
            "file": None, "sha256": None,
            "total": len(_merged_items), **_counts,
            "complete": _status == "complete",
            "undeclared_claims": _undeclared,
            "errored_claims": _errored,
            "items": _merged_items,
        }
    _mark_agg(aggregate)
    if per_claim or errored_claims or aggregate_tainted:
        # Aggregate strength is the weakest claim's, not the
        # concatenated checks': a strong claim must not hide a
        # weak one in the combined receipt/summary/bundle.
        # `claims` counts every discovered claim, errored ones
        # included: counting only the claims that loaded read as
        # "1 claim" on a 2-claim run that exited 2, and an
        # all-errored run carried no aggregate metadata at all.
        # A claim that errored, appeared, disappeared, or
        # changed mid-run was not verified at all: it is the
        # weakest claim, with no proof, so the aggregate score
        # is 0 and a --min-strength gate FAILs in every combined
        # report (per-claim scores still show the claims that
        # did load). Without this, breaking the weakest claim
        # raised the aggregate score and passed the gate.
        from .strength import proof_strength
        scored = [(proof_strength(claim_dict), name)
                  for name, claim_dict in per_claim]
        if aggregate_tainted:
            weakest = proof_strength(
                {"task": aggregate["task"], "checks": []})
            weakest["suggestions"] = [
                "a claim in the directory errored or was not "
                "verified as the directory now stands, so the "
                "aggregate proof strength is 0; fix the errored "
                "claim and re-run verify-dir"]
            weakest_name = None
        elif scored:
            weakest, weakest_name = min(
                scored, key=lambda item: item[0]["score"])
        else:
            weakest, weakest_name = proof_strength(aggregate), None
        aggregate["_proof_strength"] = {
            **weakest,
            "aggregate": {
                "claims": len(set(names) | errored_claims),
                "scored_claims": len(per_claim),
                "errored_claims": len(errored_claims),
                "weakest_claim": weakest_name,
                "per_claim_scores": {
                    name: strength["score"]
                    for strength, name in scored},
            },
        }
    # --bundle must produce the HTML evidence bundle here exactly as
    # `check` does; the GitHub Action's claims-dir mode uploads it.
    # (Checks already copied frame/image evidence into the dir during
    # the run; write_bundle links that in instead of duplicating.)
    min_strength = getattr(args, "min_strength", None)
    if min_strength is not None and not aggregate_tainted:
        # The aggregate requirements cap (partial share, or 89
        # when not every claim pinned/declared) can bind below
        # every per-claim gate result: the exit code must match
        # the aggregate receipt's gate, not only per-claim gates.
        from .requirements import strength_cap as _agg_cap
        _cap = _agg_cap(aggregate)
        _override = aggregate.get("_proof_strength") or {}
        _score = _override.get("score")
        if _cap is not None and isinstance(_score, (int, float)) \
                and min(_score, _cap[0]) < min_strength:
            worst = max(worst, 1)
    summary = None
    github_md = None

    def _write_aggregate():
        nonlocal summary, github_md
        summary = write_bundle(aggregate, all_results,
                               args.bundle,
                               min_strength=min_strength) \
            if args.bundle else None
        # File writers run before the structured stdout
        # receipt, so a bad --junit/--sarif/--github-summary
        # path errors (exit 2) instead of leaving a
        # half-consumed receipt followed by a failure.
        if getattr(args, "junit", None):
            write_junit(aggregate, all_results, args.junit,
                        min_strength=min_strength)
        if getattr(args, "sarif", None):
            write_sarif(aggregate, all_results, args.sarif,
                        min_strength=min_strength)
        if getattr(args, "github_summary", False):
            restore_github_summary(summary_snap)
            github_md = write_github_summary(
                aggregate, all_results,
                min_strength=min_strength)

    restore_github_summary(summary_snap)
    _write_aggregate()
    # Writers run after the end-of-run lock re-verification;
    # a mutation landing during them flips the aggregate and
    # the outputs are rewritten with the FAIL.
    if _reverify_locks("after report writers"):
        _write_aggregate()
        if _reverify_locks("after report writers"):
            _write_aggregate()
    if getattr(args, "markdown", False):
        print(markdown_receipt(
            aggregate, all_results, bundle_dir=args.bundle,
            evidence_map=(summary or {}).get("evidence_map"),
            min_strength=min_strength), end="")
    elif getattr(args, "json", False):
        print(json_report(
            aggregate, all_results,
            evidence_map=(summary or {}).get("evidence_map"),
            min_strength=min_strength))
    else:
        if args.bundle:
            shown, note = _shown_output(args.bundle)
            print(f"Evidence bundle: "
                  f"{log_safe(shown + '/index.html')}{note}")
        if getattr(args, "junit", None):
            shown, note = _shown_output(args.junit)
            print(f"JUnit report: {log_safe(shown)}{note}")
        if getattr(args, "sarif", None):
            shown, note = _shown_output(args.sarif)
            print(f"SARIF report: {log_safe(shown)}{note}")
        if github_md is not None and not os.environ.get(
                "GITHUB_STEP_SUMMARY"):
            print(github_md)
    return worst


def _read_badge_file(path):
    """Bounded, no-hang read of a badge being checked.

    A FIFO badge path must not park the run on open (the badge -o
    writer already refuses one), and an unbounded file must not be
    slurped to discover it is not a badge: open non-blocking, judge
    the descriptor, read at most the badge cap plus one byte."""
    from .badge import MAX_BADGE_BYTES
    from .report import display_path
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) \
        | getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(
                "--check badge is not a regular file: "
                f"{display_path(path)}")
        chunks = []
        remaining = MAX_BADGE_BYTES + 1
        while remaining > 0:
            chunk = os.read(fd, min(65536, remaining))
            if not chunk:
                break
            chunks.append(chunk)
            remaining -= len(chunk)
        return b"".join(chunks)
    finally:
        os.close(fd)


def cmd_badge(args) -> int:
    """Run the claim, write an SVG PASS/FAIL badge for the README.

    With --check FILE: write no badge; re-run the claim and fail
    (exit 1) if the existing badge no longer states what that run
    earned, or is older than --badge-max-age-seconds."""
    from .badge import (assess_badge, parse_badge, render_badge,
                        validate_label)
    from .report import (_known_secret_values, _scrub_known_secrets,
                         _scrub_untrusted_obj, _write_text_no_follow,
                         display_path, log_safe, redact_paths,
                         redact_text, verdict, write_bundle)
    check_path = getattr(args, "check", None)
    badge_max_age = getattr(args, "badge_max_age_seconds", None)
    # Combination rules are usage errors (exit 2), judged before any
    # check runs: --check is a report/gate, so the writers and the
    # exit-code override that would defeat it cannot ride along,
    # and its two modifiers mean nothing without it.
    if check_path:
        for flag, value in (("-o/--output", args.output),
                            ("--bundle", args.bundle),
                            ("--exit-zero", args.exit_zero)):
            if value:
                raise ValueError(
                    f"--check cannot combine with {flag}: it "
                    "audits the existing badge and writes none")
    else:
        if getattr(args, "json", False):
            raise ValueError(
                "badge --json needs --check FILE: without it the "
                "badge SVG itself is the output")
        if badge_max_age is not None:
            raise ValueError(
                "--badge-max-age-seconds needs --check FILE: it "
                "limits the age of the badge being audited")
    # --label defaults to None so --check can tell "operator named
    # a label" (the badge must carry it) from "any label will do";
    # generation still defaults to showproof.
    raw_label = getattr(args, "label", None)
    if raw_label is not None and not raw_label.strip():
        # An explicitly empty/blank label rendered a degenerate
        # badge (aria-label ": PASS...") instead of erroring like
        # every other bad --label; omit it for the default.
        raise ValueError(
            "--label must not be empty or blank (omit it for "
            "the default 'showproof')")
    label_arg = "showproof" if raw_label is None else raw_label
    # Control/bidi characters (and undecodable argv bytes, which
    # arrive as surrogates) would make the SVG not-well-formed XML
    # or let the label visually lie; reject before running checks.
    validate_label(label_arg)
    badge_bytes = badge_parsed = None
    if check_path:
        # Parse before running anything: a missing/malformed badge
        # is exit 2 with no command side effects, like compare's
        # unreadable receipt. The bytes are snapshotted so a claim
        # command that rewrites its own badge mid-run to match the
        # fresh verdict is caught below, not believed.
        try:
            badge_bytes = _read_badge_file(check_path)
        except FileNotFoundError:
            # A bare "no such file" does not tell a newcomer that
            # --check audits a badge that must already exist (the
            # README flow generates it first, in CI or by hand).
            from .report import shell_quote_path
            raise ValueError(
                f"no such file: {display_path(check_path)} "
                f"(badge --check audits an existing badge; "
                f"generate it first with `showproof badge "
                f"{shell_quote_path(display_path(args.claim))} -o "
                f"{shell_quote_path(display_path(check_path))}`, "
                f"or check the path)")
        try:
            badge_parsed = parse_badge(badge_bytes)
        except ValueError as exc:
            # A claim.json (or any non-badge) handed to --check
            # died as a bare "badge SVG is not well-formed XML"
            # naming neither the file nor the fix.
            raise ValueError(
                f"{exc}: {display_path(check_path)} "
                f"(badge --check audits an SVG written by "
                f"`showproof badge <claim> -o <file>`; "
                f"regenerate it, never hand-edit)") from exc
    # Same shared guard as check/verify-dir: the badge file, the
    # bundle and the history append must not overwrite the claim,
    # its evidence, each other, or sit inside the bundle (badge
    # -o B/evidence/ev.txt replaced the bundle evidence copy
    # after the receipt hashed it; --history-file ev.txt appended
    # into the evidence -- both under PASS). Runs even without
    # -o: the history/bundle outputs still need it.
    loaded = _assert_outputs_safe(
        args, [args.claim],
        bundle_dirs=[args.bundle] if args.bundle else [],
        # The history append must not land in the badge under
        # audit and corrupt the file being judged.
        extra_protected=[(check_path,
                          "the badge file being checked")]
        if check_path else [])
    claim, results = _check_one(args.claim, args.bundle,
                                getattr(args, "max_age_seconds", None),
                                jobs=getattr(args, "jobs", 1),
                                no_commands=getattr(args, "no_commands",
                                                    False),
                                claim=loaded.get(args.claim))
    _record(args, claim, results, args.claim, source="badge")
    min_strength = getattr(args, "min_strength", None)
    if args.bundle:
        write_bundle(claim, results, args.bundle,
                     min_strength=min_strength)
    # Re-verify after the bundle writer, before the badge
    # verdict is computed from these results.
    _lock_failure = _input_lock_failure(
        claim, os.path.dirname(os.path.abspath(args.claim)),
        "after report writers")
    if _lock_failure is not None:
        results.append(_lock_failure)
        if args.bundle:
            write_bundle(claim, results, args.bundle,
                         min_strength=min_strength)
        _record(args, claim, results, args.claim,
                source="badge")
    passed = sum(1 for r in results if r.get("status") == "pass")
    result = verdict(results)
    gate = None
    if min_strength is not None:
        from .strength import proof_strength, strength_gate
        gate = strength_gate(proof_strength(claim), min_strength)
        if not gate["passed"]:
            # The badge is the README-facing verdict: a weak PASS
            # must not render green just because badge, unlike
            # check, had no --min-strength to fail it.
            result = "FAIL"
    if check_path:
        # Re-read before recording/reporting: the badge judged is
        # the one that was committed before the run, so a check
        # command rewriting it mid-run (to match a verdict it had
        # not earned when the run started) is a problem, and a
        # badge deleted mid-run is no longer the audited file.
        problems = []
        try:
            changed = _read_badge_file(check_path) != badge_bytes
        except OSError:
            changed = True
        if changed:
            problems.append({
                "code": "badge_changed_during_check",
                "message": "badge file changed while the claim "
                           "was running; re-run --check against "
                           "the committed badge"})
        # Expected label in the form render_badge would have
        # stored it (claim-secret scrub, then redact + verifier
        # env), so --label with a secret still matches its badge.
        expected_label = None
        if raw_label is not None:
            expected_label = _scrub_known_secrets(
                redact_text(_scrub_known_secrets(
                    raw_label, _known_secret_values(claim))),
                _known_secret_values({}))
        assessed = assess_badge(
            badge_parsed, verdict=result, passed=passed,
            total=len(results), strength_gate=gate,
            expected_label=expected_label,
            max_age_seconds=badge_max_age)
        problems += assessed["problems"]
        current = not problems
        ok = current and result == "PASS"
        shown_badge = _scrub_known_secrets(
            display_path(check_path),
            _known_secret_values(claim))
        if getattr(args, "json", False):
            payload = {
                "ok": ok,
                "current": current,
                "verdict": result,
                "passed": passed,
                "total": len(results),
                "badge_file": shown_badge,
                "badge": badge_parsed,
                "age_seconds": assessed["age_seconds"],
                "badge_max_age_seconds": badge_max_age,
                "problems": problems,
            }
            if gate is not None:
                payload["strength_gate"] = gate
            # The badge label is untrusted file content: mask it
            # (and the path) like every other receipt surface,
            # including bare claim/verifier secrets.
            payload = _scrub_untrusted_obj(
                payload, extra=_known_secret_values(claim))
            print(json.dumps(redact_paths(payload), indent=2))
        else:
            age = assessed["age_seconds"]
            age_note = (f", checked {badge_parsed['checked_at']} "
                        f"({age:.0f}s ago)"
                        if badge_parsed["checked_at"] is not None
                        and age is not None else "")
            state = "current" if current else "STALE"
            print(log_safe(redact_text(
                f"Badge check: {result} {passed}/{len(results)} "
                f"fresh; badge {badge_parsed['verdict']} "
                f"{badge_parsed['passed']}/{badge_parsed['total']}"
                f"{age_note} -> {shown_badge} [{state}]")))
            for problem in problems:
                print(log_safe(redact_text(
                    f"  - {problem['code']}: "
                    f"{problem['message']}")))
            if current and result != "PASS":
                print("  badge matches the fresh FAIL; "
                      "fix the claim, then regenerate it")
        return 0 if ok else 1
    import time as _time
    # A label quoting a claim secret bare (or encoded) scrubs
    # like a receipt; render_badge alone only knows verifier env.
    label = _scrub_known_secrets(
        label_arg, _known_secret_values(claim))
    svg = render_badge(
        result, passed, len(results), label=label,
        checked_at=_time.strftime("%Y-%m-%dT%H:%M:%SZ", _time.gmtime()),
        strength_gate=gate)
    if args.output:
        # Re-check at write time: the output path (or the claim's
        # evidence list) may have been swapped during a long check
        # run -- a symlink planted mid-run must not redirect the
        # badge over the claim/evidence after the first check.
        _assert_outputs_safe(
            args, [args.claim],
            bundle_dirs=[args.bundle] if args.bundle else [])
        directory = os.path.dirname(args.output)
        if directory:
            os.makedirs(directory, exist_ok=True)
        # No-follow, like --junit/--sarif/bundle writers: a planted
        # badge.svg symlink to an unprotected file (README.md) used
        # to be followed and overwritten with SVG, and a FIFO badge
        # path blocked the run forever on open.
        _write_text_no_follow(args.output, svg)
        # Log-safe: an output filename carrying a newline/ESC used
        # to forge CI log lines ("::error::...") in both prints
        # below and break the README snippet across lines.
        shown_raw, outside_note = _shown_output(args.output)
        shown_output = log_safe(shown_raw)
        gate_note = (f" (strength gate FAILED: {gate['score']} "
                     f"< min {gate['min_strength']})"
                     if gate is not None and not gate["passed"]
                     else "")
        print(f"Badge: {result} {passed}/{len(results)}"
              f"{gate_note} -> {shown_output}{outside_note}")
        # Escape the snippet so a label/path containing brackets or
        # parens cannot break out of the image markdown when pasted.
        md_label = label_arg.replace("\\", "\\\\") \
            .replace("[", "\\[").replace("]", "\\]")
        if any(ch in shown_output for ch in " ()<>") or any(
                ord(ch) < 0x20 for ch in shown_output):
            md_path = "<" + shown_output.replace("\\", "\\\\") \
                .replace(">", "\\>") + ">"
        else:
            md_path = shown_output
        # An outside-cwd badge shown by bare name would paste
        # into a README as a path that does not resolve there;
        # qualify the snippet the same way as the line above.
        print(f"README: ![{md_label}]({md_path})"
              f"{outside_note}")
    else:
        sys.stdout.write(svg)
    # Final lock re-verify after the badge writer itself: a
    # mutation landing there flips the exit code and rewrites
    # a FAIL badge/bundle rather than leaving a green badge
    # over changed locked inputs.
    _lock_failure = _input_lock_failure(
        claim, os.path.dirname(os.path.abspath(args.claim)),
        "after report writers")
    if _lock_failure is not None and result == "PASS":
        results.append(_lock_failure)
        result = "FAIL"
        passed = sum(1 for r in results
                     if r.get("status") == "pass")
        if args.bundle:
            write_bundle(claim, results, args.bundle,
                         min_strength=min_strength)
        _record(args, claim, results, args.claim,
                source="badge")
        if args.output:
            _write_text_no_follow(args.output, render_badge(
                result, passed, len(results), label=label,
                checked_at=_time.strftime(
                    "%Y-%m-%dT%H:%M:%SZ", _time.gmtime()),
                strength_gate=gate))
        print("showproof: warning: locked inputs changed "
              "after the badge was written; verdict is FAIL",
              file=sys.stderr)
    if args.exit_zero:
        return 0
    return 0 if result == "PASS" else 1


def cmd_explain(args) -> int:
    """Plain-language summary of a claim. Runs NOTHING: no commands,
    no fetches, no evidence files opened. Safe on untrusted claims."""
    from .claim import load_claim
    from .explain import explain_claim, explain_text
    claim = load_claim(args.claim)
    if args.json:
        print(json.dumps(explain_claim(claim), indent=2))
    else:
        print(explain_text(claim))
    return 0


def _lint_state_path(claim_path):
    return os.path.join(os.path.dirname(os.path.abspath(claim_path)),
                        ".showproof", "lint-state.json")


def _lint_loop_state(claim_path, claim, warnings,
                     strength_score=None):
    """Loop/rewrite detection across lint runs of one claim file.

    Blind weak-model evals re-ran lint on an unchanged claim and
    rewrote the template wholesale between runs, never reaching
    interrogate/check. Remember the last lint (claim hash,
    warning count, check type:name fingerprint) beside the claim
    -- the interrogate-state precedent -- and report:
    ``repeat`` = consecutive lints of byte-identical claim, and
    ``rewrite_note`` when most checks vanished since last lint
    yet warnings did not drop or strength fell (dropping checks
    cuts the warning count while weakening the proof -- the
    exact wholesale-rewrite move). Best-effort bookkeeping: any
    failure means no detection, never a failed lint."""
    try:
        from collections import Counter
        fingerprint = [
            f"{c.get('type', '?')}:{c.get('name') or ''}"
            for c in claim.checks if isinstance(c, dict)]
        digest = _claim_file_sha256(claim_path)
        prev = {}
        try:
            with open(_lint_state_path(claim_path),
                      encoding="utf-8") as fh:
                prev = json.load(fh)
            if not isinstance(prev, dict):
                prev = {}
        except Exception:
            prev = {}
        repeat = 1
        note = None
        if prev.get("claim_sha256") == digest:
            repeat = int(prev.get("runs") or 1) + 1
        else:
            before = prev.get("checks") or []
            if len(before) >= 3 and warnings:
                kept = sum((Counter(before)
                            & Counter(fingerprint)).values())
                weaker = (
                    len(warnings)
                    >= int(prev.get("warnings") or 0)
                    or (strength_score is not None
                        and isinstance(prev.get("strength"),
                                       (int, float))
                        and strength_score < prev["strength"]))
                if kept * 2 < len(before) and weaker:
                    note = (
                        f"note: claim rewritten wholesale "
                        f"since last lint (kept {kept}/"
                        f"{len(before)} checks, strength "
                        f"{prev.get('strength')} -> "
                        f"{strength_score}, warnings "
                        f"{prev.get('warnings')} -> "
                        f"{len(warnings)}): restore the "
                        f"template checks and edit in place "
                        f"instead of rewriting")
        path = _lint_state_path(claim_path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"claim_sha256": digest,
                       "warnings": len(warnings),
                       "strength": strength_score,
                       "checks": fingerprint,
                       "runs": repeat}, fh)
        return repeat, note
    except Exception:
        return 1, None


def cmd_lint(args) -> int:
    """Warn on weak proof without running checks. Exit 1 on warnings."""
    from .claim import load_claim
    from .explain import (lint_claim, lint_lines,
                          lint_next_action, lint_text)
    from .strength import proof_strength
    claim = load_claim(args.claim)
    # One scoring pass shared by the warnings, the text line and
    # the JSON payload (each used to re-score the whole claim).
    strength = proof_strength(claim)
    warnings = lint_claim(claim, strength=strength)
    min_strength = getattr(args, "min_strength", None)
    gate = None
    if min_strength is not None:
        from .strength import strength_gate
        gate = strength_gate(strength, min_strength)
    ok = not warnings and (gate is None or gate["passed"])
    repeat, rewrite_note = _lint_loop_state(
        args.claim, claim, warnings,
        strength_score=strength.get("score"))
    next_action = lint_next_action(claim, warnings, args.claim,
                                   strength=strength)
    if args.json:
        from .report import (_known_secret_values,
                             _scrub_untrusted_obj, display_path,
                             redact_paths)
        payload = {"claim": display_path(args.claim),
                   "warnings": warnings,
                   "proof_strength": strength, "ok": ok,
                   "next_action": next_action}
        if repeat > 1:
            payload["repeat_unchanged_lint"] = repeat
        if rewrite_note:
            payload["rewrite_note"] = rewrite_note
        if gate is not None:
            payload["strength_gate"] = gate
        # Strength suggestions can quote a claim secret bare or
        # shaped; warnings were scrubbed, the payload was not.
        payload = _scrub_untrusted_obj(payload, extra=
            _known_secret_values({"task": claim.task,
                                  "claim": claim.claim,
                                  "agent": claim.agent,
                                  "checks": claim.checks}))
        print(json.dumps(redact_paths(payload), indent=2))
    else:
        if repeat > 1 and warnings:
            # Unchanged claim, linted again: the full warning
            # wall is what the agent just failed to act on.
            # Collapse to counts + top fix + STOP/next, so the
            # only move left is the fix itself. Editing the
            # claim (the fix) restores the full list.
            errors = sum(1 for w in warnings
                         if w.get("level") == "error")
            parts = ([f"{errors} error(s)"] if errors else []) \
                + ([f"{len(warnings) - errors} warning(s)"]
                   if len(warnings) > errors else [])
            top = lint_lines(warnings)[:1]
            text = "\n".join(
                [f"lint: {', '.join(parts)} (unchanged claim, "
                 f"lint run {repeat})"] + top
                + [f"STOP: claim unchanged since last lint; "
                   f"re-running lint changes nothing. "
                   f"next: {next_action}"])
        else:
            text = lint_text(claim, warnings, strength=strength,
                             claim_path=args.claim)
            if rewrite_note:
                # Before the final next: line, which stays the
                # last word the agent acts on.
                head, sep, tail = text.rpartition("\nnext: ")
                text = (head + "\n" + rewrite_note + sep + tail
                        if sep else text + "\n" + rewrite_note)
            if repeat > 1:
                text += (f"\nSTOP: lint already clean on this "
                         f"unchanged claim (run {repeat}); do "
                         f"not lint again, run the next "
                         f"command above")
        if gate is not None:
            from .strength import strength_gate_line
            text += "\n" + strength_gate_line(gate)
            if not gate["passed"]:
                text += (" — strengthen the claim past the gate "
                         "(see the suggestions in `lint --json`)")
        print(text)
    return 0 if ok else 1


def _interrogate_state_path(claim_path):
    return os.path.join(os.path.dirname(os.path.abspath(claim_path)),
                        ".showproof", "interrogate.json")


def _claim_file_sha256(claim_path):
    import hashlib
    with open(claim_path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _record_interrogate_state(claim_path, report):
    """Remember the last interrogate verdict for this exact claim
    content, so a later check on the unchanged claim cannot PASS
    over an interrogate FAIL/warn the agent batched past. Editing
    the claim (strengthen, or name the risk a non-claim) changes
    the hash and clears the guard. Best-effort bookkeeping."""
    try:
        path = _interrogate_state_path(claim_path)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        from .interrogate import warn_cap_only
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"claim_sha256": _claim_file_sha256(claim_path),
                       "ok": bool(report.get("ok")),
                       "warn_cap_only": warn_cap_only(report),
                       "warn_cap_attacks": sorted({
                           r.get("attack")
                           for r in report.get("risks") or []
                           if isinstance(r, dict)
                           and r.get("attack")})}, fh)
    except Exception:
        pass


def _interrogate_guard_result(claim_path):
    """FAIL result when the last interrogate of this exact claim
    content did not pass; None otherwise (no state, clean, or the
    claim changed since)."""
    try:
        with open(_interrogate_state_path(claim_path),
                  encoding="utf-8") as fh:
            state = json.load(fh)
        if state.get("ok"):
            return None
        if state.get("claim_sha256") != _claim_file_sha256(claim_path):
            return None
    except Exception:
        return None
    if state.get("warn_cap_only"):
        # Warn-level coverage cap alone (final2 run 1): every
        # real check passed baseline, so the guard names the
        # cap as a warning instead of converting the receipt
        # to FAIL. Strength stays capped in the receipt.
        attacks = ", ".join(
            str(a) for a in state.get("warn_cap_attacks") or [])
        return {"type": "interrogate-guard",
                "name": "interrogate warn-cap only",
                "status": "pass", "passed": True, "ok": True,
                "detail": "interrogate found only warn-level "
                          "coverage cap(s)"
                          + (f" ({attacks})" if attacks else "")
                          + "; real checks pass, strength "
                            "stays capped -- name the cap a "
                            "non-claim",
                "failures": [],
                "warnings": ["interrogate warn-cap only: "
                             "strength capped, cap named as "
                             "non-claim"],
                "evidence": {"interrogate_ok": False,
                             "warn_cap_only": True}}
    return {"type": "interrogate-guard",
            "name": "interrogate clean before check",
            "status": "fail", "passed": False, "ok": False,
            "detail": "interrogate FAIL/warn on this exact claim "
                      "was never resolved: strengthen the attacked "
                      "check (or name the risk an explicit "
                      "non-claim), re-run interrogate clean, then "
                      "check. A PASS check does not override it.",
            "failures": ["interrogate FAIL/warn unresolved on "
                         "unchanged claim"],
            "warnings": [], "evidence": {"interrogate_ok": False}}



def cmd_interrogate(args) -> int:
    """Attack a claim deterministically in a temp copy: mutate
    evidence (remove/empty/swap/stale/number-flip), fake-runner
    and weak-bound analysis, stale-receipt check. Originals are
    never modified. Exit 1 on any false-PASS risk."""
    from .interrogate import format_interrogate, interrogate_claim
    report = interrogate_claim(
        args.claim,
        no_commands=getattr(args, "no_commands", False),
        receipt_path=getattr(args, "receipt", None),
        max_attacks=getattr(args, "max_attacks", 200))
    _record_interrogate_state(args.claim, report)
    if args.json:
        from .interrogate import interrogate_next_action
        from .report import redact_paths
        report = dict(report, next_action=interrogate_next_action(
            report, args.claim))
        print(json.dumps(redact_paths(report), indent=2))
    else:
        print(format_interrogate(report, claim_path=args.claim))
    # Warn-cap alone proceeds to check (cap named, strength
    # capped); exit 1 there looped weak models re-interrogating.
    return 0 if report["ok"] or report.get("warn_cap_only") else 1


PROVE_MIN_STRENGTH = 80


def _prove_stage_result(stage, detail):
    return {"type": f"prove-{stage}",
            "name": f"{stage} stage of the full route",
            "status": "fail", "passed": False, "ok": False,
            "detail": detail, "failures": [detail],
            "warnings": [], "evidence": {"stage": stage}}


# Receipt paths the stop hook considers beside a claim
# (examples/agent-hooks/showproof_stop_hook.py RECEIPT_CANDIDATES).
_PROVE_RECEIPT_CANDIDATES = ("receipt.json", "evidence/receipt.json",
                             ".showproof/receipt.json")


def _prove_invalidate_receipts(args) -> None:
    """Remove every receipt a hook could accept for this claim,
    before anything else can fail.

    Prove owns the verdict, so a stale PASS at ANY hook
    candidate path (not only --receipt-out) must not survive a
    prove that then exits 2 on a usage/claim error, crashes, or
    is killed mid-route. The claim file itself and evidence it
    names are never deleted here: a receipt path aimed at them
    is left for output safety to refuse as a usage error, while
    every other candidate is already gone. Unlinking a symlink
    removes the link, never its target."""
    claim_dir = os.path.dirname(os.path.abspath(args.claim))
    if not getattr(args, "receipt_out", None):
        args.receipt_out = os.path.join(
            claim_dir, ".showproof", "receipt.json")
    protected = [os.path.abspath(args.claim)]
    try:
        from .claim import load_claim
        claim_obj = load_claim(args.claim)
        for check in getattr(claim_obj, "checks", []) or []:
            if not isinstance(check, dict):
                continue
            values = [check.get(key) for key in
                      ("path", "before", "after", "baseline")]
            for entry in check.get("consistent_values") or []:
                if isinstance(entry, dict):
                    values += entry.get("files") or []
            for value in values:
                if isinstance(value, str) and value:
                    protected.append(value if os.path.isabs(value)
                                     else os.path.join(claim_dir,
                                                       value))
    except Exception:
        pass  # broken claim: its own path stays protected
    candidates = [args.receipt_out] + [
        os.path.join(claim_dir, name)
        for name in _PROVE_RECEIPT_CANDIDATES]
    if getattr(args, "bundle", None):
        candidates.append(os.path.join(args.bundle, "receipt.json"))
    errors = []
    seen = set()
    for candidate in candidates:
        key = os.path.abspath(candidate)
        if key in seen:
            continue
        seen.add(key)
        if not os.path.lexists(candidate) \
                or os.path.isdir(candidate) \
                and not os.path.islink(candidate):
            continue
        if not os.path.islink(candidate) and any(
                os.path.realpath(candidate)
                == os.path.realpath(path)
                or (os.path.exists(path)
                    and os.path.samefile(candidate, path))
                for path in protected):
            continue
        try:
            os.unlink(candidate)
        except OSError as exc:
            errors.append(f"{candidate}: {exc}")
    if errors:
        raise ValueError(
            "cannot invalidate previous receipt(s) "
            + "; ".join(errors)
            + " (a stale PASS must not stand; fix permissions "
              "and re-run prove)")


def _write_receipt_atomic(path: str, text: str) -> None:
    """Write the prove receipt atomically without following links.

    A command check can plant a symlink at the receipt path
    mid-route; a plain open("w") would then write the verdict
    through it into its target (claim, evidence, anywhere).
    Instead: temp file created O_EXCL|O_NOFOLLOW in the parent
    directory (opened O_NOFOLLOW itself, so a symlinked parent
    is refused, not followed), fsync, then rename over the
    receipt entry -- rename replaces a symlink itself, never
    its target -- and fsync the directory."""
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    if os.path.islink(parent):
        raise ValueError(
            f"receipt directory is a symlink, refusing to "
            f"follow it: {parent} (use a real directory for "
            "--receipt-out)")
    basename = os.path.basename(path)
    nofollow = getattr(os, "O_NOFOLLOW", 0)
    dir_fd = None
    if hasattr(os, "O_DIRECTORY"):
        dir_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY
                         | nofollow)
    tmp_name = None
    try:
        for attempt in range(64):
            tmp_name = (f".{basename}.prove-{os.getpid()}-"
                        f"{attempt}.tmp")
            try:
                fd = os.open(
                    tmp_name if dir_fd is not None
                    else os.path.join(parent, tmp_name),
                    os.O_WRONLY | os.O_CREAT | os.O_EXCL | nofollow,
                    0o644, dir_fd=dir_fd)
                break
            except FileExistsError:
                continue
        else:
            raise ValueError(
                f"cannot create a fresh temp receipt in {parent}")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            if dir_fd is not None:
                os.rename(tmp_name, basename,
                          src_dir_fd=dir_fd, dst_dir_fd=dir_fd)
            else:
                os.rename(os.path.join(parent, tmp_name), path)
            tmp_name = None
            if dir_fd is not None:
                os.fsync(dir_fd)
        finally:
            if tmp_name is not None:
                try:
                    os.unlink(tmp_name if dir_fd is not None
                              else os.path.join(parent, tmp_name),
                              dir_fd=dir_fd)
                except OSError:
                    pass
    finally:
        if dir_fd is not None:
            os.close(dir_fd)



def _prove_track_streak(args, claim_dict, route, results,
                        stage_lines, verdict_str, gate):
    """Track consecutive identical prove stage failures.

    State lives in ``.showproof/prove-failures.json`` beside the
    claim, keyed by claim_hash (several claims can share a
    directory). A failure identical to the previous prove's --
    same stage, gate, stage lines, failed rows, strength/cap --
    increments the streak; any different failure resets it to
    1; a PASS clears it. Returns (stage, count) for a FAIL,
    (None, 0) for a PASS. The caller turns count >= 2 into a
    STOP next line: report FAIL, do not re-prove unchanged
    (the loop this breaks: same FAIL, same re-run, no change
    in between). Bookkeeping only -- it never changes a
    verdict, gate, or cap, and a state file that cannot be
    written (or that would overwrite claim/evidence/outputs)
    is skipped rather than failing the prove.
    """
    from .report import claim_hash
    from .strength import proof_strength
    claim_dir = os.path.dirname(os.path.abspath(args.claim))
    state_path = os.path.join(claim_dir, ".showproof",
                              "prove-failures.json")
    # Never overwrite the claim, evidence it names, or an
    # operator output with bookkeeping state.
    protected = {os.path.realpath(args.claim)}
    for attr in ("receipt_out", "junit", "sarif",
                 "history_file"):
        value = getattr(args, attr, None)
        if isinstance(value, str) and value:
            protected.add(os.path.realpath(value))
    bundle = getattr(args, "bundle", None)
    if isinstance(bundle, str) and bundle:
        bundle_real = os.path.realpath(bundle)
        state_real = os.path.realpath(state_path)
        if state_real == bundle_real or state_real.startswith(
                bundle_real + os.sep):
            return (None, 0) if verdict_str == "PASS" \
                else (_prove_failing_stage(route), 1)

    def _collect(value, depth=0):
        if depth > 8:
            return
        if isinstance(value, str):
            protected.add(os.path.realpath(
                value if os.path.isabs(value)
                else os.path.join(claim_dir, value)))
        elif isinstance(value, dict):
            for item in value.values():
                _collect(item, depth + 1)
        elif isinstance(value, list):
            for item in value:
                _collect(item, depth + 1)

    if isinstance(claim_dict, dict):
        _collect(claim_dict.get("checks"))
    if os.path.realpath(state_path) in protected \
            or os.path.islink(os.path.dirname(state_path)):
        return (None, 0) if verdict_str == "PASS" \
            else (_prove_failing_stage(route), 1)
    key = claim_hash(claim_dict)
    claims = {}
    try:
        if os.path.isfile(state_path) \
                and not os.path.islink(state_path) \
                and os.path.getsize(state_path) <= 65536:
            with open(state_path, encoding="utf-8") as fh:
                raw = json.load(fh)
            if isinstance(raw, dict) \
                    and isinstance(raw.get("claims"), dict):
                claims = {
                    k: v for k, v in raw["claims"].items()
                    if isinstance(k, str)
                    and isinstance(v, dict)}
    except (OSError, ValueError):
        claims = {}
    if verdict_str == "PASS":
        if key in claims:
            del claims[key]
            _prove_write_streak(state_path, claims)
        return None, 0
    stage = _prove_failing_stage(route)
    strength = proof_strength(claim_dict)
    cap = strength.get("cap") or {}
    fingerprint = hashlib.sha256(json.dumps({
        "stage": stage, "gate": gate,
        "stage_lines": list(stage_lines),
        "failed": [
            {field: r.get(field)
             for field in ("type", "name", "status", "detail",
                           "failures")}
            for r in results
            if isinstance(r, dict)
            and r.get("status") != "pass"],
        "score": strength.get("score"),
        "cap_reason": cap.get("reason"),
    }, sort_keys=True, default=str).encode()).hexdigest()
    previous = claims.get(key) or {}
    count = previous.get("count") + 1 \
        if previous.get("fingerprint") == fingerprint \
        and isinstance(previous.get("count"), int) \
        and not isinstance(previous.get("count"), bool) \
        and previous.get("count") >= 1 else 1
    claims.pop(key, None)
    claims[key] = {"stage": stage, "fingerprint": fingerprint,
                   "count": count, "gate": gate}
    while len(claims) > 32:
        claims.pop(next(iter(claims)))
    _prove_write_streak(state_path, claims)
    return stage, count


def _prove_failing_stage(route):
    stages = route.get("stages") or {}
    for name in ("lint", "interrogate", "check"):
        if (stages.get(name) or {}).get("status") == "fail":
            return name
    return "check"


def _prove_write_streak(state_path, claims) -> None:
    try:
        _write_receipt_atomic(
            state_path,
            json.dumps({"version": 1, "claims": claims},
                       sort_keys=True) + "\n")
    except (OSError, ValueError):
        pass  # bookkeeping yields; the verdict stands


def cmd_prove(args) -> int:
    """One command, full route: lint -> interrogate -> check ->
    receipt. The tool owns the verdict: prove writes the receipt
    itself (default ``.showproof/receipt.json`` beside the claim)
    on PASS and on stage FAIL alike, so a typed PASS/DONE with
    no matching receipt -- or a stale PASS left over from an
    earlier run -- never counts. Stages short-circuit in order:
    lint errors or strength under the gate (default 80, the
    full-route bar; lint warnings are advice and do not block),
    then interrogate risks/baseline FAIL (warn-cap only
    proceeds, cap recorded), then the real check. Exit 0 only
    when every stage passes and the gate clears; 1 on any stage
    FAIL (a FAIL receipt replaces whatever receipt was there);
    2 on usage/claim/tool error (no verdict; every previous
    receipt at a hook candidate path was invalidated before
    anything else ran, so a killed or broken prove cannot
    leave a stale PASS standing).
    Stdout is compact by default (token-saver shape: stage
    lines + one-line verdict, full receipt in the file);
    ``--json`` prints the full receipt, ``--full`` the terminal
    verdict. Failure output never carries done wording."""
    from .claim import load_claim
    from .explain import lint_claim, lint_lines
    from .report import (claim_hash, compact_verdict,
                         display_path, json_report, log_safe,
                         restore_github_summary,
                         shell_quote_path, snapshot_github_summary,
                         terminal_verdict, verdict, write_bundle,
                         write_github_summary, write_junit,
                         write_sarif)
    from .strength import cap_fix, proof_strength, strength_gate

    # Invalidate FIRST, before every usage/claim check below:
    # an exit-2 prove (bad flag combination, missing or broken
    # claim, unsafe output path) must not leave a stale PASS at
    # any hook candidate path standing behind it.
    _prove_invalidate_receipts(args)
    # Missing claim: the error names the fix, not just the fact
    # (skill rule prove encodes: no receipt = not done, and the
    # next step is writing/passing a claim, never delivering).
    from .claim import _claim_path_error
    path_error = _claim_path_error(args.claim)
    if path_error is not None:
        raise ValueError(
            path_error + "; next: write the claim beside the "
            "work (`showproof init claim.json --suggest`, then "
            "fill it from the spec) or pass its path: "
            "showproof prove <claim>; no receipt, not done")
    if getattr(args, "json", False) and getattr(args, "full", False):
        raise ValueError("--json and --full both write stdout; "
                         "pick one")
    gate = getattr(args, "min_strength", None)
    if gate is None:
        gate = PROVE_MIN_STRENGTH
    args.min_strength = gate
    # Output safety before anything runs: a receipt/bundle/
    # report/history path aimed at the claim or its evidence is
    # a usage error, never an overwrite (invalidation above
    # already spared claim/evidence entries themselves).
    loaded = _assert_outputs_safe(
        args, [args.claim],
        bundle_dirs=[args.bundle] if getattr(args, "bundle", None)
        else [])
    claim_obj = loaded.get(args.claim) or load_claim(args.claim)
    claim_sha = _claim_file_sha256(args.claim)
    # Snapshot the job summary before any claim-shaped
    # subprocess runs (interrogate/check), as check does.
    summary_snap = snapshot_github_summary() \
        if getattr(args, "github_summary", False) else None

    out = sys.stderr if getattr(args, "json", False) else sys.stdout
    shown_claim = shell_quote_path(display_path(args.claim))
    route = {"command": "prove", "min_strength": gate,
             "stages": {}}
    claim_dict = claim_obj.to_dict()

    def finish(results, stage_lines, next_line=None):
        verdict_str = verdict(results)
        if verdict_str == "PASS" and not strength_gate(
                proof_strength(claim_dict), gate)["passed"]:
            verdict_str = "FAIL"
        # Identical-failure streak (.showproof state): the 2nd
        # consecutive identical stage failure stops the loop --
        # report FAIL, do not re-prove unchanged -- instead of
        # the usual fix-and-re-run next line.
        stage, streak = _prove_track_streak(
            args, claim_dict, route, results, stage_lines,
            verdict_str, gate)
        if stage and streak:
            route["stages"].setdefault(
                stage, {"status": "fail"})[
                    "consecutive_failures"] = streak
        if streak >= 2:
            next_line = (
                f"next: STOP -- same {stage} failure "
                f"{streak} times consecutively; report FAIL "
                f"(not done) and do not re-prove unchanged; "
                f"change the cause first (the work or the "
                f"claim, never weaken a check or lower the "
                f"gate), then re-run: showproof prove "
                f"{shown_claim}")
        claim_dict["_prove_route"] = route
        _record(args, claim_dict, results, args.claim,
                source="prove")
        summary = write_bundle(claim_dict, results, args.bundle,
                               min_strength=gate) \
            if getattr(args, "bundle", None) else None
        receipt_text = json_report(
            claim_dict, results,
            evidence_map=(summary or {}).get("evidence_map"),
            min_strength=gate)
        _write_receipt_atomic(args.receipt_out,
                              receipt_text + "\n")
        if getattr(args, "junit", None):
            write_junit(claim_dict, results, args.junit,
                        min_strength=gate)
        if getattr(args, "sarif", None):
            write_sarif(claim_dict, results, args.sarif,
                        claim_path=args.claim, min_strength=gate)
        if getattr(args, "github_summary", False):
            restore_github_summary(summary_snap)
            md = write_github_summary(claim_dict, results,
                                      min_strength=gate)
            if not os.environ.get("GITHUB_STEP_SUMMARY"):
                print(md, file=out)
        for line in stage_lines:
            print(line, file=out)
        if getattr(args, "json", False):
            print(receipt_text)
        elif getattr(args, "full", False):
            print(terminal_verdict(claim_dict, results,
                                   min_strength=gate))
        else:
            print(compact_verdict(claim_dict, results,
                                  min_strength=gate, saver=True))
        shown, note = _shown_output(args.receipt_out)
        print(f"Receipt: {log_safe(shown)}{note} "
              f"verdict {verdict_str} "
              f"claim_hash {claim_hash(claim_dict)[:16]}",
              file=out)
        if getattr(args, "bundle", None):
            shown, note = _shown_output(args.bundle)
            print(f"Evidence bundle: "
                  f"{log_safe(shown + '/index.html')}{note}",
                  file=out)
        if next_line:
            print(next_line, file=out)
        return 0 if verdict_str == "PASS" else 1

    # Stage 1: lint. Errors block; warnings are advice (the
    # skill rule prove encodes: fix satisfiable warnings in
    # place, keep honest ones, do not loop re-linting).
    strength = proof_strength(claim_obj)
    score = strength.get("score")
    warnings = lint_claim(claim_obj, strength=strength)
    errors = [w for w in warnings
              if isinstance(w, dict) and w.get("level") == "error"]
    gate_passed = strength_gate(strength, gate)["passed"]
    route["stages"]["lint"] = {
        "status": "pass" if not errors and gate_passed else "fail",
        "errors": len(errors),
        "warnings": len(warnings) - len(errors)}
    if errors or not gate_passed:
        route["stages"]["interrogate"] = {"status": "skipped"}
        route["stages"]["check"] = {"status": "skipped"}
        reasons = []
        if errors:
            reasons.append(f"{len(errors)} lint error(s)")
        if not gate_passed:
            reasons.append(
                f"strength {score}/100 under gate {gate:g}")
        detail = ("lint stage failed: " + ", ".join(reasons)
                  + "; interrogate and check did not run")
        lines = [f"prove lint: FAIL strength {score}/100 "
                 f"gate {gate:g} ({len(errors)} error(s), "
                 f"{len(warnings) - len(errors)} warning(s))"]
        lines += [f"  {line}" for line in
                  lint_lines(errors, compact=True)[:6]]
        cap = strength.get("cap") or {}
        if cap.get("reason") and not gate_passed:
            # The compact verdict prints the cap reason + exact
            # fix; next names the one action that can move the
            # score (anything else gains 0 under the cap).
            token, _fix = cap_fix(cap["reason"])
            next_line = (
                f"next: do the cap fix above ({token}~+0; "
                f"adding checks under the cap gains 0)"
                + (" and fix the lint error(s)" if errors
                   else "")
                + f" in place (never lower the gate or weaken "
                  f"a check to pass), then re-run: showproof "
                  f"prove {shown_claim}")
        else:
            next_line = (
                f"next: fix the lint error(s) / strengthen the "
                f"claim in place (never lower the gate or weaken "
                f"a check to pass), then re-run: showproof "
                f"prove {shown_claim}")
        return finish(
            [_prove_stage_result("lint", detail)], lines,
            next_line=next_line)
    warn_note = (f", {len(warnings)} warning(s) -- advice, "
                 f"not a gate; showproof lint {shown_claim} "
                 f"for detail" if warnings else "")
    lint_line = (f"prove lint: ok strength {score}/100 "
                 f"gate {gate:g}{warn_note}")

    # Stage 2: interrogate. Risks or a baseline FAIL block the
    # check (a PASS check never overrides them); warn-cap only
    # proceeds with the cap recorded in the receipt route.
    from .interrogate import interrogate_claim, warn_cap_only
    report = interrogate_claim(
        args.claim,
        no_commands=getattr(args, "no_commands", False),
        max_attacks=getattr(args, "max_attacks", 200))
    _record_interrogate_state(args.claim, report)
    warn_cap = bool(report.get("warn_cap_only")
                    or warn_cap_only(report))
    risks = report.get("risks") or []
    baseline = report.get("baseline") or {}
    interrogate_ok = bool(report.get("ok")) or warn_cap
    route["stages"]["interrogate"] = {
        "status": "pass" if interrogate_ok else "fail",
        "risks": len(risks),
        "attacks_run": report.get("attacks_run"),
        "attacks_survived": report.get("attacks_survived"),
        **({"warn_cap_only": True} if warn_cap else {})}
    if not interrogate_ok:
        route["stages"]["check"] = {"status": "skipped"}
        if baseline.get("verdict") != "PASS":
            detail = (f"interrogate baseline FAIL "
                      f"({baseline.get('passed')}/"
                      f"{baseline.get('total')} in the sandbox "
                      f"copy); check did not run")
            head = (f"prove interrogate: FAIL baseline "
                    f"{baseline.get('passed')}/"
                    f"{baseline.get('total')}")
            risk_lines = [
                f"  [FAIL] {entry.get('type')}: "
                f"{entry.get('name')}: "
                f"{'; '.join(entry.get('failures') or []) or 'failed'}"
                for entry in (baseline.get("failures") or [])[:6]]
        else:
            detail = (f"interrogate found {len(risks)} "
                      f"false-PASS risk(s); check did not run")
            head = (f"prove interrogate: FAIL {len(risks)} "
                    f"false-PASS risk(s), attacks survived "
                    f"{report.get('attacks_survived')}/"
                    f"{report.get('attacks_run')}")
            ordered = sorted(
                risks,
                key=lambda e: e.get("severity") != "high")
            risk_lines = [
                f"  [{entry.get('severity')}] "
                f"{entry.get('attack')} {entry.get('check')}: "
                f"{entry.get('detail')}"
                for entry in ordered[:6]]
            if len(risks) > 6:
                risk_lines.append(
                    f"  ... and {len(risks) - 6} more risk(s); "
                    f"showproof interrogate {shown_claim} "
                    f"for all")
        return finish(
            [_prove_stage_result("interrogate", detail)],
            [lint_line, head] + risk_lines,
            next_line=(
                f"next: fix the top risk / failing work in "
                f"place (claim only if a check is wrong; never "
                f"weaken a check to pass), then re-run: "
                f"showproof prove {shown_claim}"))
    cap_note = (" (warn-cap only: strength stays capped, name "
                "the cap a non-claim)" if warn_cap else "")
    interrogate_line = (
        f"prove interrogate: ok attacks survived "
        f"{report.get('attacks_survived')}/"
        f"{report.get('attacks_run')}{cap_note}")

    # The claim judged by lint/interrogate must be the claim
    # checked: an edit mid-route restarts the route, it does
    # not inherit the earlier stages.
    if _claim_file_sha256(args.claim) != claim_sha:
        raise ValueError(
            "claim changed during prove; lint/interrogate "
            "judged the old claim -- re-run: showproof prove "
            f"{shown_claim}")

    # Stage 3: the real check, gate applied, receipt written
    # by finish() either way.
    claim_dict, results = _check_one(
        args.claim, getattr(args, "bundle", None),
        getattr(args, "max_age_seconds", None),
        jobs=getattr(args, "jobs", 1),
        no_commands=getattr(args, "no_commands", False),
        claim=claim_obj)
    passed = sum(1 for r in results if r.get("status") == "pass")
    check_strength = proof_strength(claim_dict)
    gate_ok = strength_gate(check_strength, gate)["passed"]
    check_ok = verdict(results) == "PASS" and gate_ok
    route["stages"]["check"] = {
        "status": "pass" if check_ok else "fail",
        "passed": passed, "total": len(results)}
    next_line = None
    if not check_ok:
        cap = check_strength.get("cap") or {}
        if cap.get("reason") and not gate_ok:
            token, _fix = cap_fix(cap["reason"])
            next_line = (
                f"next: do the cap fix above ({token}~+0; "
                f"adding checks under the cap gains 0)"
                + (" and fix the failing checks' work"
                   if verdict(results) != "PASS" else "")
                + f" first (claim only if a check is wrong; "
                  f"never lower the gate or weaken a check to "
                  f"pass), then re-run: showproof prove "
                  f"{shown_claim}")
        else:
            next_line = (
                f"next: fix the failing checks' work first "
                f"(claim only if a check is wrong; never lower "
                f"the gate or weaken a check to pass), then "
                f"re-run: showproof prove {shown_claim}")
    return finish(results, [lint_line, interrogate_line],
                  next_line=next_line)


def cmd_watch(args) -> int:
    """Re-verify on every evidence change; print verdict changes only.

    Stop handlers are installed before any setup, not just before
    the banner: a Ctrl-C landing during claim loading / output
    safety / the banner must take the same clean exit 0 as one
    landing in the poll loop, never the generic interrupted 130
    and never a kill disposition. The wrapper owns install /
    restore so every early return in _cmd_watch restores too."""
    from .watch import (_install_stop_handlers,
                        _restore_stop_handlers)

    stop_handlers = _install_stop_handlers()
    try:
        return _cmd_watch(args)
    except KeyboardInterrupt:
        print("\nStopped watching.", flush=True)
        return 0
    finally:
        _restore_stop_handlers(stop_handlers)


def _cmd_watch(args) -> int:
    import time as _time

    from .claim import load_claim
    from .report import (display_path, log_safe, redact_text,
                         terminal_verdict)
    from .watch import (MAX_POLL_INTERVAL, MIN_POLL_INTERVAL,
                        capture_paths, snapshot, watch,
                        watched_paths)

    if not math.isfinite(args.interval) or args.interval <= 0:
        print("error: --interval must be a finite number > 0 seconds",
              file=sys.stderr)
        return 2
    # Fail fast on a missing claim file; a claim that breaks mid-watch
    # is reported and watching continues (see watch.watch). The
    # message is load_claim's own (claim._claim_path_error): watch
    # used to word a directory/FIFO/dangling symlink differently
    # from `check` on the same file.
    from .claim import _claim_path_error
    path_error = _claim_path_error(args.claim)
    if path_error is not None:
        print(f"error: {log_safe(redact_text(path_error))}",
              file=sys.stderr)
        return 2
    # The history append is watch's only output: aimed at the
    # claim/evidence it appended into the proof on every verdict
    # change (and retriggered itself). Refuse before watching.
    _assert_outputs_safe(args, [args.claim])

    def run_once(claim_path):
        claim = load_claim(claim_path)
        paths = watched_paths(claim_path, claim)
        # Snapshot before checking so watch can tell a change that
        # landed during the run (verdict already stale, re-run) from
        # one the checks themselves made.
        before = snapshot(paths)
        # Reuse the claim just parsed (and snapshotted against)
        # instead of parsing it again inside _check_one; the
        # after-run reload below still catches mid-run edits.
        claim_dict, results = _check_one(
            claim_path, None, getattr(args, "max_age_seconds", None),
            jobs=getattr(args, "jobs", 1),
            no_commands=getattr(args, "no_commands", False),
            claim=claim)
        # Re-derive watched paths from the claim as it stands after
        # the run: if it was edited mid-run, the new evidence paths
        # are watched from now on and the claim's own change against
        # `before` schedules the re-run that verifies them. If the
        # edit broke the claim, keep the old paths and this verdict;
        # the scheduled re-run reports the breakage.
        captures = capture_paths(claim)
        try:
            after_claim = load_claim(claim_path)
            paths = watched_paths(claim_path, after_claim)
            captures = capture_paths(after_claim)
        except Exception:
            pass
        stamp = _time.strftime("%H:%M:%S")
        # --min-strength parity: watch was the one verdict
        # command without the gate, so a weak PASS read as done
        # for the whole editing session. The gate is fixed for
        # the session and strength is claim-static, so a gate
        # flip always rides a claim edit -- already in watch's
        # change signature via the claim fingerprint.
        render = f"[{stamp}] " + terminal_verdict(
            claim_dict, results,
            min_strength=getattr(args, "min_strength", None))
        # Name the screenshot capture paths so watch suppresses
        # only those as self-rewriting; external edits during
        # consecutive runs must still re-verify the final state.
        return claim_dict, results, paths, render, before, captures

    def emit(text, claim_dict, results):
        print(redact_text(text), flush=True)
        if results is not None:
            # History records verdict changes, not every poll/rerun.
            # Re-judge before appending: a claim edited mid-watch
            # may now name the history file as evidence.
            try:
                _assert_outputs_safe(args, [args.claim])
            except ValueError as exc:
                print(f"warning: history not recorded: "
                      f"{log_safe(redact_text(str(exc)))}",
                      file=sys.stderr, flush=True)
                return
            _record(args, claim_dict, results, args.claim, source="watch")

    # watch() floors/caps the interval (CPU spin / sleep overflow);
    # say the interval that will actually be used.
    effective = min(max(args.interval, MIN_POLL_INTERVAL),
                    MAX_POLL_INTERVAL)
    safe = ("; --no-commands safe mode: command/screenshot-url-"
            "capture checks FAIL blocked, url checks fetch public "
            "addresses only"
            if getattr(args, "no_commands", False) else "")
    gate = getattr(args, "min_strength", None)
    if gate is not None:
        safe += (f"; --min-strength {gate} gate: a PASS weaker "
                 "than the gate reports FAIL")
    # Stop handlers were installed by cmd_watch before setup, so
    # a Ctrl-C between this banner and watch()'s own install
    # still exits cleanly via cmd_watch's KeyboardInterrupt arm.
    print(f"Watching {log_safe(display_path(args.claim))} "
          f"every {effective:g}s "
          f"(verdict changes only, Ctrl-C to stop{safe})",
          flush=True)
    watch(args.claim, interval=args.interval,
          run_once=run_once, emit=emit)
    return 0


def cmd_log(args) -> int:
    from .report import display_path, log_safe, redact_paths
    history_path = args.history_file or DEFAULT_HISTORY
    if os.path.lexists(history_path) \
            and not os.path.isfile(history_path):
        # A directory/FIFO/socket (or dangling symlink) where the
        # history belongs is not "no history yet": plain log used
        # to print that and exit 0, and --verify-chain reported
        # NOTHING TO VERIFY, hiding a planted or corrupted path
        # behind an empty-history story. Explicit or default.
        print(f"error: history path is not a regular file: "
              f"{log_safe(display_path(history_path))}",
              file=sys.stderr)
        return 2
    if args.history_file is not None and not os.path.isfile(
            args.history_file):
        # An explicitly named history file that does not exist is a
        # typo, not an empty history: `log --json` printing [] with
        # exit 0 would let CI believe no verdicts were recorded.
        # (The default path missing still means "no history yet".)
        print(f"error: history file not found: "
              f"{log_safe(display_path(args.history_file))}",
              file=sys.stderr)
        return 2
    from .chain import (chain_key_from_env, format_chain_report,
                        verify_history_file)
    from .history import (_inconsistent, analyze_trend, format_log,
                          format_trend, read_history,
                          read_trend_entries)
    if getattr(args, "verify_chain", False):
        # The chain is a whole-file property: a claim filter or a
        # trend window would cut links and call the cut tampering.
        if getattr(args, "trend", False) \
                or getattr(args, "fail_on_regression", False) \
                or getattr(args, "claim", None) is not None:
            print("error: --verify-chain cannot combine with --trend, "
                  "--fail-on-regression, or --claim (it verifies the "
                  "whole history file)", file=sys.stderr)
            return 2
        report = verify_history_file(
            args.history_file or DEFAULT_HISTORY,
            key=chain_key_from_env())
        if args.json:
            from .report import _scrub_untrusted_obj
            print(json.dumps(redact_paths(
                _scrub_untrusted_obj(report)), indent=2,
                default=str))
        else:
            print(format_chain_report(report))
        if report["status"] in ("empty", "unchained"):
            # Nothing sealed = nothing proven; a CI gate must not
            # pass vacuously on a missing or pre-chain history.
            return 2
        return 0 if report["ok"] else 1
    trend = getattr(args, "trend", False) \
        or getattr(args, "fail_on_regression", False)
    claim = getattr(args, "claim", None)
    if not trend:
        # Bounded tail read: -n 10 must not load/parse the whole
        # history file, however many years of verdicts it holds.
        if claim is not None:
            entries = read_history(path=args.history_file,
                                   limit=args.limit, claim=claim)
        else:
            entries = read_history(path=args.history_file,
                                   limit=args.limit)
        if args.json:
            # Old entries may carry absolute claim paths; --json
            # output must not re-emit them. Each entry also carries
            # a computed "inconsistent" flag (overwriting any
            # recorded one): the raw dump otherwise re-emits a
            # hand-edited PASS over failing checks verbatim, and a
            # machine consumer gating on .verdict would trust it.
            # Text/trend already recompute; this is the JSON signal.
            entries = [{**entry, "inconsistent": _inconsistent(entry)}
                       for entry in entries]
            from .report import _scrub_untrusted_obj
            print(json.dumps(redact_paths(
                _scrub_untrusted_obj(entries)), indent=2,
                default=str))
        elif args.limit == 0:
            print("Showing 0 entries (--limit 0).")
        elif claim is not None and not entries and os.path.isfile(
                history_path):
            # History exists, just not for this claim: "no history
            # yet" sent first-time users re-running checks they
            # had already run (from another directory, or under a
            # different claim path spelling).
            print(f"No history entries for "
                  f"{log_safe(display_path(claim))} in "
                  f"{log_safe(display_path(history_path))} "
                  f"(history is per working directory; check the "
                  f"claim path spelling, or run "
                  f"`showproof log` for what is recorded here).")
        else:
            print(format_log(entries))
        return 0
    if args.limit is not None and args.limit < 1:
        print("error: --limit must be >= 1 with --trend", file=sys.stderr)
        return 2
    entries = read_trend_entries(path=args.history_file, claim=claim,
                                 limit=args.limit)
    report = analyze_trend(entries)
    if args.json:
        print(json.dumps(redact_paths(report), indent=2, default=str))
    elif claim is not None and not report.get("runs") \
            and os.path.isfile(history_path):
        print(f"No history entries for "
              f"{log_safe(display_path(claim))} in "
              f"{log_safe(display_path(history_path))} "
              f"(history is per working directory; check the "
              f"claim path spelling, or run `showproof log` "
              f"for what is recorded here).")
    else:
        print(format_trend(report))
    if getattr(args, "fail_on_regression", False):
        if report["runs"] < 2:
            # No baseline: a gate that passes vacuously is the fake
            # green this tool exists to kill, so say so and error.
            print("error: --fail-on-regression needs at least 2 runs of "
                  "the claim in history (no baseline to regress from)",
                  file=sys.stderr)
            return 2
        if not report.get("check_diff_available", True):
            # One side has no recorded check list: "no regression
            # found" would be a vacuous pass over corrupt history.
            print("error: --fail-on-regression cannot diff the last "
                  "two runs (one has no recorded check list: old or "
                  "corrupt history entry)", file=sys.stderr)
            return 2
        # The gate must not pass on a history whose chain is
        # broken: editing the latest FAIL into a PASS used to flip
        # this gate green while --verify-chain said BROKEN. Legacy
        # unchained history still gates on the diff alone (that is
        # what --verify-chain exit 2 is for), unless a signing key
        # is set -- then unsealed history is a downgrade.
        chain = verify_history_file(
            args.history_file or DEFAULT_HISTORY,
            key=chain_key_from_env())
        if chain["status"] == "broken":
            print("error: --fail-on-regression: history chain is "
                  f"broken ({chain.get('reason')}); do not trust "
                  "this diff", file=sys.stderr)
            return 1
        if chain_key_from_env() and chain["status"] != "valid":
            print("error: --fail-on-regression: SHOWPROOF_CHAIN_KEY "
                  "is set but the history is not sealed/signed "
                  f"({chain['status']})", file=sys.stderr)
            return 2
        if report.get("latest_in_future"):
            print("error: --fail-on-regression: the latest run is "
                  "stamped in the future (clock skew or a forged "
                  "checked_at); its freshness cannot be trusted",
                  file=sys.stderr)
            return 2
        if report.get("inconsistent"):
            print("error: --fail-on-regression cannot trust the "
                  "last two runs (an entry contradicts its own "
                  "check list: hand-edited or torn history)",
                  file=sys.stderr)
            return 2
        if report.get("claim_hash_missing"):
            print("error: --fail-on-regression cannot tell whether "
                  "the claim changed (a recent entry has no claim "
                  "hash)", file=sys.stderr)
            return 2
        if report.get("strength_missing"):
            # Stripping proof_strength (and any strength gate)
            # from the latest entry used to evade the drop and
            # gate-lowering checks, which need a known strength.
            print("error: --fail-on-regression: the previous run "
                  "recorded proof strength and the latest records "
                  "none, so a strength drop or a lowered/removed "
                  "strength gate cannot be ruled out",
                  file=sys.stderr)
            return 2
        if report.get("claim_changed") \
                and report.get("strength_delta") is None:
            print("error: --fail-on-regression: the claim changed "
                  "since the previous run and proof strength was "
                  "not recorded for both runs, so weakening cannot "
                  "be ruled out; run check again to establish a "
                  "baseline for the new claim", file=sys.stderr)
            return 2
        if report["regressed"] or report["weakened"] \
                or report.get("strength_dropped") \
                or report.get("strength_gate_lowered"):
            return 1
        if (report.get("latest") or {}).get("verdict") != "PASS":
            # A gate that exits 0 while the latest recorded verdict
            # is FAIL is a fake green: an added check failing for
            # the first time, or the same check still failing as
            # last run, is neither a "regression" nor a removal in
            # the diff above, but the proof is failing now.
            return 1
    return 0


def cmd_compare(args) -> int:
    from .compare import (CompareError, compare_gate,
                          compare_receipts, format_compare,
                          load_receipt)
    from .report import redact_paths
    try:
        report = compare_receipts(
            load_receipt(args.old), load_receipt(args.new),
            old_source=args.old, new_source=args.new)
    except CompareError as exc:
        print(f"error: {_shown_error(exc)}", file=sys.stderr)
        return 2
    if args.json:
        print(json.dumps(redact_paths(report), indent=2,
                         default=str))
    else:
        print(format_compare(report))
    if getattr(args, "fail_on_regression", False):
        code, reason = compare_gate(report)
        if code == 2 and reason:
            print(f"error: --fail-on-regression: {reason}",
                  file=sys.stderr)
        return code
    # Plain compare is a report (fixes are a difference too), not
    # a verdict: exit 0 when both receipts read. The gate above is
    # the CI form, like `log --fail-on-regression`.
    return 0


def cmd_pr_comment(args) -> int:
    """Post/update the sticky PR receipt comment from receipt.json.

    Separate step from `check` on purpose: the GitHub token lives
    only in this process's environment, never in the environment
    claim command checks run under. Dry-run prints the markdown
    and touches no network. Missing token/repo/PR fails closed
    (exit 2), never a silent skip."""
    from .prcomment import (PrCommentError, render_pr_comment,
                            resolve_target, upsert_pr_comment)
    try:
        with open(args.receipt, "rb") as fh:
            raw = fh.read(67108865)
        if len(raw) > 67108864:
            raise PrCommentError("receipt file too large")
        summary = json.loads(raw)
        body = render_pr_comment(summary)
        if args.dry_run:
            sys.stdout.write(body)
            return 0
        repo, pr = resolve_target(args.repo, args.pr)
        token = os.environ.get("GITHUB_TOKEN") \
            or os.environ.get("SHOWPROOF_GITHUB_TOKEN") or ""
        action = upsert_pr_comment(body, repo, pr, token,
                                   api_url=args.api_url)
    except (OSError, ValueError) as exc:
        print(f"error: {_shown_error(exc)}", file=sys.stderr)
        return 2
    print(f"PR comment {action}: {repo}#{pr}")
    return 0


def cmd_lock_inputs(args) -> int:
    """Hash provided inputs BEFORE the work into a manifest
    outside the project (default), or --verify them against it.

    The manifest digest printed here is pinned in the claim's
    input_lock; `check` then FAILs if a locked input was edited,
    replaced, deleted, or symlink-swapped, or if the manifest
    itself was edited to match. --read-only is the runner form:
    inputs and their containing directories are also chmodded
    read-only before hashing (strict identity implied), and
    verify/check/prove FAIL on writable-again files/dirs and
    entries added to a locked directory. --unlock verifies,
    then restores the recorded modes. See inputlock.py for the
    trust boundary (a receipt, not a sandbox)."""
    from .inputlock import (ENV_DIGEST, ENV_MANIFEST,
                            default_manifest_path, lock_inputs,
                            unlock_inputs, verify_lock)
    base = os.path.abspath(getattr(args, "base", None) or ".")
    if getattr(args, "unlock", False):
        if args.inputs:
            raise ValueError(
                "lock-inputs --unlock takes no input paths; "
                "it ends the lock the manifest describes "
                "(--manifest PATH, else $" + ENV_MANIFEST +
                ", else the default manifest for --base)")
        if getattr(args, "verify", False) \
                or getattr(args, "read_only", False) \
                or getattr(args, "force", False):
            raise ValueError(
                "lock-inputs --unlock cannot combine with "
                "--verify/--read-only/--force")
        result = unlock_inputs(
            base, manifest_path=getattr(args, "manifest", None))
        if args.json:
            print(json.dumps(result, indent=2))
        elif result["passed"]:
            print(f"input lock PASS, unlocked: restored "
                  f"{len(result['restored'])} mode(s); the "
                  f"manifest stays as evidence "
                  f"({result['manifest_path']})")
        else:
            print("input lock FAIL (modes restored anyway so "
                  "the tree can be cleaned up; the tamper "
                  "still counts):")
            for failure in result["failures"]:
                print(f"  - {failure}")
        return 0 if result["passed"] else 1
    if getattr(args, "verify", False):
        if args.inputs:
            raise ValueError(
                "lock-inputs --verify takes no input paths; it "
                "verifies the inputs the manifest already lists "
                "(--manifest PATH, else $" + ENV_MANIFEST +
                ", else the default manifest for --base)")
        # An explicit/default manifest is operator configuration,
        # like the environment form: enforce it even though no
        # claim is involved here. verify_lock reads the env pin
        # itself; an explicit --manifest outranks the env path
        # for this invocation only.
        if getattr(args, "manifest", None):
            result = verify_lock(
                base, {"manifest": os.path.abspath(args.manifest)},
                environ={k: v for k, v in os.environ.items()
                         if k != ENV_MANIFEST})
        elif os.environ.get(ENV_MANIFEST):
            result = verify_lock(base, None)
        else:
            result = verify_lock(
                base, {"manifest": default_manifest_path(base)})
        if args.json:
            print(json.dumps(result, indent=2))
        elif result["passed"]:
            print(f"input lock PASS: "
                  f"{len(result['evidence']['inputs'])} locked "
                  f"input(s) unchanged "
                  f"(manifest {result['evidence']['manifest_name']}, "
                  f"sha256 {result['evidence']['manifest_sha256']})")
        else:
            print("input lock FAIL:")
            for failure in result["failures"]:
                print(f"  - {failure}")
        return 0 if result["passed"] else 1
    result = lock_inputs(
        args.inputs, base_dir=base,
        manifest_path=getattr(args, "manifest", None),
        force=getattr(args, "force", False),
        strict_identity=getattr(args, "strict_identity", False),
        read_only=getattr(args, "read_only", False))
    inputs = [entry["path"]
              for entry in result["manifest"]["inputs"]]
    snippet = {"input_lock": {
        "manifest_env": ENV_MANIFEST,
        "manifest_sha256": result["manifest_sha256"],
        "inputs": inputs}}
    if args.json:
        print(json.dumps({
            "manifest_path": result["manifest_path"],
            "manifest_sha256": result["manifest_sha256"],
            "inputs": result["manifest"]["inputs"],
            "warnings": result["warnings"],
            "claim_snippet": snippet,
            "read_only": bool(
                result["manifest"].get("read_only")),
            "locked_dirs": [
                d["path"] for d in
                result["manifest"].get("locked_dirs", [])],
            "env": {ENV_MANIFEST: result["manifest_path"],
                    ENV_DIGEST: result["manifest_sha256"]},
            "warning": "keep both env vars set in the "
                       "checker process; removing them "
                       "removes an environment-only lock, "
                       "and the digest must be held outside "
                       "the worker's reach",
        }, indent=2))
        return 0
    for warning in result["warnings"]:
        print(f"warning: {warning}", file=sys.stderr)
    print(f"locked {len(inputs)} provided input(s) before the "
          f"work:")
    for entry in result["manifest"]["inputs"]:
        print(f"  {entry['path']}  sha256:{entry['sha256'][:12]}"
              f"...  {entry['bytes']} bytes")
    if result["manifest"].get("read_only"):
        locked_dirs = [d["path"] for d in
                       result["manifest"].get("locked_dirs", [])]
        print("runner lock: inputs"
              + (f" and directories {', '.join(locked_dirs)}"
                 if locked_dirs else "")
              + " are read-only; writable-again files/dirs "
              "and added/removed directory entries FAIL "
              "verification. End it with `showproof "
              "lock-inputs --unlock` (verifies first).")
    print(f"manifest: {result['manifest_path']} (read-only; "
          f"re-locking needs --force)")
    print(f"manifest sha256: {result['manifest_sha256']}")
    print("point the checker at it (reviewer/CI can set these "
          "instead -- then even a claim without input_lock is "
          "enforced):")
    from .report import shell_quote_path
    print(f"  export {ENV_MANIFEST}="
          f"{shell_quote_path(result['manifest_path'])}")
    print(f"  export {ENV_DIGEST}="
          f"{result['manifest_sha256']}")
    print("warning: keep BOTH exports set in the checker "
          "process. Removing them removes an environment-only "
          "lock; with the claim snippet below, a missing "
          "manifest variable FAILs instead. Hold the digest "
          "outside the worker's reach (CI variable, reviewer "
          "note) and compare it before trusting a PASS -- a "
          "digest the worker can rewrite proves nothing.")
    print("add to the claim, top level:")
    print("  " + json.dumps(snippet))
    print("`showproof check` now FAILs if a locked input is "
          "edited, replaced, deleted, or symlink-swapped, or "
          "the manifest is edited to match. Same-user worker "
          "with write access to both manifest and claim can "
          "still re-lock -- hold the manifest or its digest "
          "outside the worker's reach for a real boundary.")
    return 0


def cmd_completions(args) -> int:
    """Print a shell completion script generated from this CLI's parser,
    so it always matches the installed subcommands, flags, and choices.
    See docs/completions.md for where to put it."""
    from .completions import generate_completion
    sys.stdout.write(generate_completion(args.shell, build_parser()))
    return 0


def _positive_int(value: str) -> int:
    # Plain ASCII digits only: int() also accepts "1_0" (=10),
    # " 2", "+2" and non-ASCII digits, so the jobs that ran were
    # not always the jobs the receipt/CI log appeared to name.
    if not value or not value.isascii() or not value.isdigit() \
            or len(value) > 10:
        raise argparse.ArgumentTypeError(
            f"jobs must be an integer between 1 and 64, got {value!r}")
    number = int(value)
    # Cap matches the MCP surface: --jobs 100000 would try to spawn
    # that many worker threads for a claim with enough checks.
    if not 1 <= number <= 64:
        raise argparse.ArgumentTypeError(
            f"jobs must be an integer between 1 and 64, got {value!r}")
    return number


def _pr_number(value: str) -> int:
    if not value or not value.isascii() or not value.isdigit() \
            or len(value) > 10 or int(value) <= 0:
        raise argparse.ArgumentTypeError(
            f"pr must be a positive integer, got {value!r}")
    return int(value)


def _nonnegative_finite_float(value: str,
                              name: str = "max-age-seconds") -> float:
    """--max-age-seconds: nan/inf/negative are usage errors (exit 2),
    not a claim FAIL. `float()` happily parses 'nan'/'inf', and a nan
    freshness limit silently made every file check FAIL as invalid.
    Plain ASCII decimal only, like --jobs/--min-strength: float()
    also accepts " 3600", "+5", "1_000" and non-ASCII digits, so
    the freshness limit that ran was not always the one the CI
    log appeared to name (the Action forwards this input
    verbatim). "3600", "0.5", ".5" and "1e3" stay valid."""
    if not value or not value.isascii() \
            or value[0] in "+-" \
            or any(ch not in "0123456789.eE+-" for ch in value):
        raise argparse.ArgumentTypeError(
            f"{name} must be a finite number >= 0, "
            f"got {value!r}")
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"{name} must be a finite number >= 0, "
            f"got {value!r}")
    if not math.isfinite(number) or number < 0:
        raise argparse.ArgumentTypeError(
            f"{name} must be a finite number >= 0, "
            f"got {value!r}")
    return number


def _badge_max_age_seconds(value: str) -> float:
    """--badge-max-age-seconds: same strict finite >= 0 parsing as
    --max-age-seconds, named for the badge age it limits."""
    return _nonnegative_finite_float(value, "badge-max-age-seconds")


def _positive_finite_float(value: str) -> float:
    """--interval: nan slipped past `<= 0` and crashed the watch loop;
    inf overflowed the sleep. Both are usage errors. Plain ASCII
    decimal only, like --max-age-seconds/--jobs: float() also
    accepts " 2", "+2", "1_0" and non-ASCII digits, so the poll
    interval that ran was not always the one the log appeared to
    name (loop215: --interval was the one numeric flag the strict
    parsing sweep missed). "2", "0.5", ".5" and "1e1" stay valid."""
    if not value or not value.isascii() \
            or value[0] in "+-" \
            or any(ch not in "0123456789.eE+-" for ch in value):
        raise argparse.ArgumentTypeError(
            f"interval must be a finite number > 0, got {value!r}")
    try:
        number = float(value)
    except ValueError:
        raise argparse.ArgumentTypeError(
            f"interval must be a finite number > 0, got {value!r}")
    if not math.isfinite(number) or number <= 0:
        raise argparse.ArgumentTypeError(
            f"interval must be a finite number > 0, got {value!r}")
    return number


def _nonnegative_int(value: str) -> int:
    """log --limit: a negative limit used to mean 'show everything'
    (read_history ignores limit < 0), the opposite of what was asked.
    Plain ASCII digits only, like --jobs: int() also accepts "1_0",
    "+5", " 5" and non-ASCII digits, so the limit that ran was not
    always the limit the CI log appeared to name."""
    if not value or not value.isascii() or not value.isdigit() \
            or len(value) > 18:
        raise argparse.ArgumentTypeError(
            f"limit must be an integer >= 0, got {value!r}")
    return int(value)


def _min_strength(value: str) -> int:
    """--min-strength: an integer 0-100. Plain ASCII digits only,
    like --jobs/--limit, so the gate that ran is the gate the CI
    log names; anything else is a usage error (exit 2), never a
    silently weaker gate."""
    if not value or not value.isascii() or not value.isdigit() \
            or len(value) > 3 or int(value) > 100:
        raise argparse.ArgumentTypeError(
            f"min-strength must be an integer 0-100, got {value!r}")
    return int(value)


class _Parser(argparse.ArgumentParser):
    """ArgumentParser with errors that point at the right place.

    Stock argparse reports an unknown flag after a subcommand
    (``check claim.json --jsoon``) as top-level "unrecognized
    arguments" with the top-level usage, because the subparser
    hands leftovers back up. It also swallows a lone unknown
    top-level flag into "command required" (``showproof --bogus``
    never mentions --bogus) and never suggests the near miss.
    This subclass keeps exit code 2 and the usage+error shape,
    but shows the subcommand's usage and adds a did-you-mean
    where one is close. difflib/re are imported on the error
    path only, so --help startup stays lean.
    """

    def parse_known_args(self, args=None, namespace=None):
        # Remember the argv this parser was given: error() gets
        # only a message, but routing it needs the subcommand.
        # (Subparsers get their own remainder; the top parser's
        # copy is the full argv the unrecognized-args error
        # is reported against.)
        self._argv_for_errors = list(
            sys.argv[1:] if args is None else args)
        return super().parse_known_args(args, namespace)

    def _subcommand_parsers(self) -> dict:
        for action in self._actions:
            if isinstance(action, argparse._SubParsersAction):
                return dict(action.choices)
        return {}

    @staticmethod
    def _close(word: str, options) -> str | None:
        import difflib
        options = list(options)
        # Case-only typos (CHECK, --JSON, --template CODE,
        # completions BASH) are exact matches case-insensitively
        # but score 0 with difflib's case-sensitive ratio, so they
        # got no suggestion at all. Match those first, then run
        # difflib on casefolded spellings for the rest.
        folded = {option.casefold(): option for option in options}
        if word.casefold() in folded:
            return folded[word.casefold()]
        matches = difflib.get_close_matches(
            word.casefold(), list(folded), n=1, cutoff=0.6)
        return folded[matches[0]] if matches else None

    def _version_hint(self, token: str, parser) -> str:
        """Hint for --version (or its abbreviations / -V) used
        where it does not exist: it is a top-level flag only."""
        name = token.split("=", 1)[0]
        if token in ("-V", "-v"):
            pass
        elif name.startswith("--") and len(name) > 3 \
                and "--version".startswith(name):
            pass
        else:
            return ""
        if parser._subcommand_parsers():
            return " (did you mean '--version'?)"
        return (" (--version is a top-level flag: "
                "showproof --version)")

    def _flag_hint(self, token: str, parser) -> str:
        """' (did you mean ...?)' for a mistyped flag, else ''."""
        version = self._version_hint(token, parser)
        if version:
            return version
        if not token.startswith("--"):
            # Case-only short-flag typo (badge -O, log -N): the
            # long-flag suggestion below never saw these.
            if len(token) >= 2 and token[0] == "-" \
                    and token[1].isalpha():
                shorts = {string[1] for action in parser._actions
                          for string in action.option_strings
                          if len(string) == 2
                          and string.startswith("-")}
                folded = {s.casefold(): s for s in shorts}
                if token[1] not in shorts \
                        and token[1].casefold() in folded:
                    return (f" (did you mean "
                            f"'-{folded[token[1].casefold()]}'?)")
            return ""
        name = token[2:].split("=", 1)[0]
        options = {}
        for action in parser._actions:
            for string in action.option_strings:
                if string.startswith("--"):
                    options[string[2:]] = string
        if name in options:
            # An exact flag is not a typo: `check claim.json --
            # --json` used to suggest "did you mean '--json'?".
            # It is an extra positional, usually because it came
            # after `--`.
            if "--" in getattr(self, "_argv_for_errors", []):
                return (" (flags must come before --; after it, "
                        f"{token.split('=', 1)[0]} is a positional "
                        "argument)")
            return ""
        close = self._close(name, options)
        return f" (did you mean '{options[close]}'?)" if close else ""

    def error(self, message: str):
        import re
        argv = getattr(self, "_argv_for_errors", [])
        subs = self._subcommand_parsers()
        # Invalid choice (subcommand, shell, template): suggest
        # the near miss argparse already listed.
        match = re.match(
            r"(.*invalid choice: )'([^']*)'( \(choose from .*\))$",
            message)
        if match:
            choices = re.findall(r"'([^']*)'", match.group(3))
            close = self._close(match.group(2), choices)
            if close:
                message = (f"{match.group(1)}'{match.group(2)}'"
                           f" (did you mean '{close}'?)"
                           f"{match.group(3)}")
        elif subs and message.startswith("unrecognized arguments:"):
            rest = message.split(":", 1)[1].strip()
            if rest.startswith("-- "):
                # `log -- --json`: the subcommand has no
                # positional, so argparse reports the `--`
                # itself as a leftover. Name the real one.
                rest = rest[3:]
                token0 = rest.split()[0] if rest else ""
                message = (f"unrecognized arguments: {rest} "
                           f"(flags must come before --; after "
                           f"it, {token0} is a positional "
                           f"argument)")
                if argv and argv[0] in subs:
                    self._fail(subs[argv[0]], message)
            token = rest.split()[0] if rest else ""
            if argv and argv[0] in subs:
                # The subcommand parsed fine; its leftovers are
                # the problem, so show its usage, not the top's.
                sub = subs[argv[0]]
                hint = self._flag_hint(token, sub)
                self._fail(sub, message + hint)
            # Unknown flag before the subcommand: name the
            # subcommand it belongs to when argv has one.
            hint = self._flag_hint(token, self)
            if not hint and token.startswith("--"):
                later = next((a for a in argv if a in subs), None)
                if later and any(
                        token.split("=", 1)[0] in a.option_strings
                        for a in subs[later]._actions):
                    hint = (f" (that flag belongs to the "
                            f"subcommand: showproof {later} "
                            f"{token.split('=', 1)[0]} ...)")
            message += hint
        elif subs and "arguments are required: command" in message:
            # A lone unknown flag is reported as a missing
            # subcommand; name the actual problem instead.
            known = {"-h", "--help", "--version"}
            unknown = next(
                (a for a in argv if a.startswith("-") and a != "-"
                 and a.split("=", 1)[0] not in known
                 and not any(k.startswith(a.split("=", 1)[0])
                             for k in ("--help", "--version"))),
                None)
            if unknown:
                message = (f"unrecognized arguments: {unknown}"
                           + self._flag_hint(unknown, self))
        elif subs and ("must not be empty" in message
                       or "is not stdout" in message) \
                and argv and argv[0] in subs:
            # main()'s empty-value / `-`-output checks, routed
            # like the rest.
            self._fail(subs[argv[0]], message)
        elif "arguments are required:" in message and not subs:
            # `check --bogus` (claim also missing): the subparser
            # reports the missing positional and never mentions
            # the unknown flag. Name the flag instead.
            unknown = self._unknown_option(argv)
            if unknown:
                message = (f"unrecognized arguments: {unknown}"
                           + self._flag_hint(unknown, self))
        elif message.startswith("unrecognized arguments: -- "):
            # `log -- --json`: a subcommand with no positional
            # reports the `--` itself as unrecognized. Name the
            # actual leftover, like the check path does.
            rest = message.split(":", 1)[1].strip()[3:]
            token = rest.split()[0] if rest else ""
            message = (f"unrecognized arguments: {rest} "
                       f"(flags must come before --; after it, "
                       f"{token} is a positional argument)")
        elif "expected one argument" in message:
            # `--junit -x.xml` / `badge -o -x.svg`: argparse reads
            # the dash value as a flag and reports a missing
            # argument, with no hint that the `=` spelling works.
            match = re.match(r"argument ([^:]+):", message)
            spellings = match.group(1).split("/") if match else []
            for index, token in enumerate(argv[:-1]):
                if token in spellings and argv[index + 1] \
                        .startswith("-") and argv[index + 1] != "-":
                    long = next((s for s in spellings
                                 if s.startswith("--")),
                                spellings[0])
                    message += (f" (for a value starting with "
                                f"'-', use {long}="
                                f"{argv[index + 1]})")
                    break
        self._fail(self, message)

    def _unknown_option(self, argv) -> str | None:
        """First argv token that is not an option of this parser
        (full spelling, unambiguous abbreviation, --opt=value, or
        attached short value), ignoring everything after `--`."""
        longs, shorts, value_longs, value_shorts = [], set(), [], set()
        for action in self._actions:
            for string in action.option_strings:
                if string.startswith("--"):
                    longs.append(string)
                    if action.nargs != 0:
                        value_longs.append(string)
                else:
                    shorts.add(string)
                    if action.nargs != 0:
                        value_shorts.add(string)
        skip_next = False
        for token in argv:
            if skip_next:
                skip_next = False
                continue
            if token == "--":
                return None
            if not token.startswith("-") or token == "-":
                continue
            name = token.split("=", 1)[0]
            if name in longs or name in shorts:
                # Its value is the next token, even if that value
                # looks like a flag (`badge -o -x.svg`).
                skip_next = "=" not in token and (
                    name in value_longs or name in value_shorts)
                continue
            if name.startswith("--") and sum(
                    s.startswith(name) for s in longs) == 1:
                skip_next = "=" not in token and any(
                    s.startswith(name) for s in value_longs)
                continue  # unambiguous abbreviation argparse accepts
            if not name.startswith("--") and name[:2] in shorts:
                continue  # attached short value, e.g. -oFILE
            return token
        return None

    @staticmethod
    def _fail(parser, message: str):
        # Argparse echoes argv back (unrecognized arguments,
        # invalid choice/value): a labelled credential or a
        # verifier-env secret pasted as a flag value must not
        # ride into CI logs verbatim.
        # An unknown flag's value is not debug info worth the
        # risk: "--bogus <secret>" / "--bogus=<secret>" mask the
        # value, keep the flag name (and any extra positional).
        if message.startswith("unrecognized arguments:"):
            head, sep, rest = message.partition(":")
            hint_at = rest.find(" (")
            tail = rest[hint_at:] if hint_at >= 0 else ""
            tokens = (rest[:hint_at] if hint_at >= 0
                      else rest).split()
            shown, mask_next = [], False
            for token in tokens:
                if mask_next and not token.startswith("-"):
                    shown.append("***")
                    mask_next = False
                elif token.startswith("--") and "=" in token:
                    shown.append(token.split("=", 1)[0] + "=***")
                    mask_next = False
                else:
                    shown.append(token)
                    mask_next = token.startswith("-") \
                        and token != "--"
            message = head + sep + " " + " ".join(shown)
            hint_tail = tail
        else:
            # Our own did-you-mean hint is not argv: redacting it
            # together with a sensitive-looking flag name
            # ("--token-savex (did you mean '--token-saver'?)")
            # masked "(did" as the flag's credential value.
            # Scrub hint and message separately; each still gets
            # the full secret scrub on its own.
            hint_at = message.find(" (did you mean ")
            hint_tail = message[hint_at:] if hint_at >= 0 else ""
            if hint_tail:
                message = message[:hint_at]
        try:
            from .report import (_known_secret_values,
                                 _scrub_known_secrets, redact_text)
            known = _known_secret_values({})
            message = _scrub_known_secrets(
                redact_text(message), known)
            if hint_tail:
                hint_tail = _scrub_known_secrets(
                    redact_text(hint_tail), known)
            message += hint_tail
        except Exception:
            message += hint_tail
        parser.print_usage(sys.stderr)
        parser.exit(2, f"{parser.prog}: error: {message}\n")


def build_parser() -> argparse.ArgumentParser:
    """The full CLI parser. Kept separate from main() so shell
    completions can be generated from the real parser."""
    parser = _Parser(
        prog="showproof",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Done isn't done until there's a receipt. "
                    "Verify an agent's claim with real evidence.",
        epilog="examples:\n"
               "  showproof doctor                 what's ready, "
               "what's missing\n"
               "  showproof init claim.json        starter claim "
               "(FAILs until real)\n"
               "  showproof prove claim.json       full route: "
               "lint + interrogate + check,\n"
               "                                   tool writes the "
               "receipt\n"
               "  showproof check claim.json       verify it: PASS "
               "or FAIL, with reasons\n"
               "  showproof check claim.json --bundle evidence/\n"
               "                                   + HTML evidence bundle\n"
               "  showproof explain claim.json     what would be "
               "verified (runs nothing)\n"
               "\nexit codes: 0 PASS, 1 FAIL (not done), "
               "2 usage/claim error.\n"
               "Relative paths in a claim resolve against the "
               "claim file's directory.")
    parser.add_argument("--version", action="version",
                        version=f"showproof {__version__}")
    sub = parser.add_subparsers(dest="command", required=True,
                                parser_class=_Parser)

    def history_flags(parser):
        parser.add_argument("--no-history", action="store_true",
                            help="do not append this verdict to "
                                 ".showproof/history.jsonl")
        parser.add_argument("--history-file", metavar="FILE", default=None,
                            help=f"history file (default {DEFAULT_HISTORY})")

    def sub_epilog(examples, exit_codes):
        # Every subcommand help carries runnable examples and its
        # own exit codes, not just the top-level summary: agents
        # scripting one subcommand read only that help.
        return ("examples:\n"
                + "".join(f"  showproof {example}\n"
                          for example in examples)
                + f"\nexit codes: {exit_codes}")

    p_doctor = sub.add_parser(
        "doctor",
        help="check python/ffmpeg/ffprobe/chromium/slopgone/git/pdftotext/pdfinfo readiness "
             "(exit 0 if core ok; --strict requires all; "
             "--claim PATH preflights one claim's tools only)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=sub_epilog(
            ["doctor", "doctor --json", "doctor --strict",
             "doctor --claim claim.json"],
            "0 core tools ready (with --claim: every required "
            "tool is ok; degraded-missing is named, still 0), "
            "1 a core/required tool is missing or broken, or "
            "with --claim a present-but-broken degraded tool "
            "blocks (--strict: any tool, or with --claim any "
            "needed tool incl. degraded-missing), 2 usage or "
            "claim error."))
    p_doctor.add_argument("--json", action="store_true",
                          help="machine-readable tool readiness")
    p_doctor.add_argument("--strict", action="store_true",
                          help="exit 1 if any optional tool is missing or broken too "
                               "(with --claim: only tools that claim needs, "
                               "degraded ones included; irrelevant tools "
                               "still ignored)")
    p_doctor.add_argument("--claim", metavar="PATH", default=None,
                          help="preflight one claim: load it (includes "
                               "merged, runs no check, executes no "
                               "command, writes no history) and report "
                               "only the tools its checks need — "
                               "required (a check cannot PASS without "
                               "it) vs degraded (fallback proves less); "
                               "irrelevant missing tools neither print "
                               "nor fail; command checks and a "
                               "claim-supplied chromium_path are named "
                               "not probed, never verified")
    p_doctor.set_defaults(func=cmd_doctor)

    def no_commands_flag(parser, suffix=""):
        parser.add_argument(
            "--no-commands", action="store_true",
            help="safe mode for untrusted claims: command checks "
                 "and screenshot url capture FAIL as blocked by "
                 "--no-commands without executing (not skipped, so "
                 "the claim cannot PASS), url checks may fetch "
                 "only public addresses (non-public targets FAIL "
                 "blocked); other checks still run"
                 + suffix)

    def min_strength_flag(parser, suffix="", exit1=True,
                          runs_checks=True):
        parser.add_argument(
            "--min-strength", type=_min_strength, default=None,
            metavar="N",
            help="proof-strength gate (0-100): "
                 + ("FAIL (exit 1) " if exit1 else "report FAIL ")
                 + "if the claim's proof strength scores below N"
                 + (", even when every check passes; the receipt "
                    "records the gate. " if runs_checks else
                    "; the report records the gate. ")
                 + "Set by whoever runs the "
                 "verifier, never by the claim itself"
                 + suffix)

    def jobs_flag(parser):
        parser.add_argument(
            "--jobs", type=_positive_int, default=1, metavar="N",
            help="run up to N checks in parallel, 1-64 (default 1 = sequential; "
                 "results stay in claim order). Only for independent "
                 "checks: if one check produces what another reads, "
                 "keep the default")

    p_check = sub.add_parser(
        "check", help="verify a claim file",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="examples:\n"
               "  showproof check claim.json\n"
               "  showproof check claim.json --bundle evidence/   "
               "HTML evidence bundle\n"
               "  showproof check claim.json --json               "
               "machine-readable verdict\n"
               "  showproof check claim.json --dry-run            "
               "list checks, run nothing\n"
               "  showproof check claim.json --min-strength 75    "
               "FAIL a weak PASS\n"
               "  showproof check claim.json --light              "
               "small fix: compact, gate 50, not full proof\n"
               "\nexit codes: 0 PASS, 1 FAIL (fix the failing "
               "checks, re-run),\n2 usage/claim error (fix the "
               "claim file or the invocation).\n"
               "Relative paths in the claim resolve against the "
               "claim file's\ndirectory, not your shell's.")
    p_check.add_argument("claim", help="claim .json or .yaml")
    p_check.add_argument("--json", action="store_true",
                         help="machine-readable verdict instead of "
                              "the terminal receipt (cannot combine "
                              "with --markdown, or with "
                              "--github-summary when "
                              "$GITHUB_STEP_SUMMARY is unset: both "
                              "would write stdout)")
    p_check.add_argument("--bundle", metavar="DIR",
                         help="write HTML evidence bundle to DIR")
    p_check.add_argument("--max-age-seconds", type=_nonnegative_finite_float, default=None,
                         help="freshness ceiling: file-backed evidence "
                              "older than this FAILS as stale "
                              "(tightens claim/per-check "
                              "max_age_seconds, strictest wins)")
    min_strength_flag(p_check)
    p_check.add_argument("--junit", metavar="FILE",
                         help="write JUnit XML report to FILE (CI test reporters)")
    p_check.add_argument("--sarif", metavar="FILE",
                         help="write SARIF 2.1.0 report to FILE (GitHub "
                              "code scanning / editors; one error result "
                              "per failed check, empty results on PASS)")
    p_check.add_argument("--markdown", action="store_true",
                         help="print a copy-paste markdown receipt "
                              "(PR/chat) instead of the terminal "
                              "verdict (cannot combine with --json)")
    p_check.add_argument("--github-summary", action="store_true",
                         help="append markdown verdict table to "
                              "$GITHUB_STEP_SUMMARY (stdout if unset)")
    p_check.add_argument("--compact", action="store_true",
                         help="token-cheap receipt: one-line verdict "
                              "with strength and counts; on FAIL "
                              "lists only failed checks, passing "
                              "checks stay silent (cannot combine "
                              "with --json/--markdown)")
    p_check.add_argument("--since", metavar="RECEIPT",
                         help="delta receipt against a prior "
                              "receipt.json (--bundle/--json output): "
                              "compact verdict plus only checks whose "
                              "status/detail/evidence changed; "
                              "implies --compact")
    p_check.add_argument("--token-saver", action="store_true",
                         help="save tokens from repetition only: "
                              "lint warnings first (stderr), "
                              "hash-keyed cached checks, compact "
                              "failure-only/delta stdout, full "
                              "receipt saved to "
                              ".showproof/receipt.json; same "
                              "checks, strength and warnings "
                              "(SHOWPROOF_TOKEN_SAVER=1 makes it "
                              "the default; cannot combine with "
                              "--json/--markdown)")
    p_check.add_argument("--light", action="store_true",
                         help="light mode, explicit tiny low-risk "
                              "path: exactly 2 checks (one file "
                              "check on the changed file, one "
                              "command check running its test, "
                              "min_tests_passed >= 3 and "
                              "max_tests_skipped 0; any other "
                              "shape is refused before "
                              "running; a PASS also requires "
                              "verified red/green: the test "
                              "fails on the changed file's "
                              "pre-fix git version), stdout "
                              "is the "
                              "compact receipt, and the "
                              "proof-strength gate is exactly "
                              "50 (cannot combine with "
                              "--min-strength/--json/"
                              "--markdown); the receipt is "
                              "labelled light mode, not full "
                              "proof -- visual, release, "
                              "security, multi-file or "
                              "uncertain work escalates to the "
                              "full route (--min-strength 80) "
                              "(combines with --compact/"
                              "--since/--token-saver/"
                              "--receipt-out/--bundle)")
    p_check.add_argument("--receipt-out", metavar="FILE",
                         help="write the full JSON receipt to FILE "
                              "(with --token-saver/--compact/"
                              "--light the stdout receipt stays "
                              "compact)")
    p_check.add_argument("--no-commands", action="store_true",
                         help="safe mode for untrusted claims: command "
                              "checks and screenshot url capture "
                              "FAIL as blocked by --no-commands "
                              "without executing (not skipped, so "
                              "the claim cannot PASS), url checks "
                              "may fetch only public addresses "
                              "(non-public targets FAIL blocked); "
                              "other checks still run")
    p_check.add_argument("--dry-run", action="store_true",
                         help="print the checks that would run and exit "
                              "0 without executing anything or reaching "
                              "a verdict (not a PASS); writes nothing "
                              "(cannot combine with --bundle, "
                              "--junit, --sarif, --markdown, or "
                              "--github-summary)")
    jobs_flag(p_check)
    history_flags(p_check)
    p_check.set_defaults(func=cmd_check)

    p_fix = sub.add_parser(
        "fix",
        help="check, fix measurable video/audio failures via slopgone "
             "(dead air, loudness, captions, framing), rewrite the "
             "claim to <claim>.fixed.json, and re-check; already-PASS "
             "claims are a no-op unless a claimed video carries "
             "dead air no check caught (still cut), non-video "
             "failures are reported unfixable, originals are never "
             "overwritten",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=sub_epilog(
            ["fix claim.json", "fix claim.json --json"],
            "0 after-fix verdict PASS (already-PASS is a no-op "
            "unless uncaught dead air is cut; --min-strength gate "
            "must also pass), 1 still FAIL, 2 usage/claim error."))
    p_fix.add_argument("claim", help="claim .json or .yaml")
    p_fix.add_argument("--json", action="store_true",
                       help="machine-readable before/after report")
    p_fix.add_argument("--bundle", metavar="DIR",
                       help="write the after-fix HTML evidence bundle "
                            "to DIR")
    p_fix.add_argument("--no-commands", action="store_true",
                       help="safe mode for untrusted claims: the "
                            "before/after checks block command and "
                            "screenshot url capture, and url checks "
                            "fetch public addresses only, as in check "
                            "--no-commands (FAIL blocked, never "
                            "executed, after verdict cannot PASS); "
                            "media repair still writes new .fixed "
                            "files, originals never overwritten")
    min_strength_flag(p_fix, "; fix repairs media, not claim "
                             "strength, so a gate the claim cannot "
                             "clear stays FAIL after the fix")
    jobs_flag(p_fix)
    history_flags(p_fix)
    p_fix.set_defaults(func=cmd_fix)

    p_watch = sub.add_parser(
        "watch",
        help="re-verify whenever the claim or its evidence files change; "
             "prints verdict changes only (Ctrl-C to stop)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=sub_epilog(
            ["watch claim.json", "watch claim.json --interval 5",
             "watch claim.json --min-strength 75"],
            "0 stopped with Ctrl-C, 2 usage error or missing "
            "claim file (a FAIL verdict, gate included, does "
            "not exit)."))
    p_watch.add_argument("claim", help="claim .json or .yaml")
    p_watch.add_argument("--interval", type=_positive_finite_float, default=2.0,
                         help="seconds between mtime polls (default 2)")
    p_watch.add_argument("--max-age-seconds", type=_nonnegative_finite_float, default=None,
                         help="freshness ceiling: file-backed evidence older than "
                              "this FAILS as stale (tightens "
                              "claim/per-check max_age_seconds, "
                              "strictest wins)")
    no_commands_flag(p_watch, "; watching continues and blocked "
                              "checks report FAIL on every run")
    min_strength_flag(p_watch, "; watching continues and a weak "
                               "PASS reports FAIL on every run "
                               "(Ctrl-C still exits 0 -- gate "
                               "your loop on a real check)",
                      exit1=False)
    jobs_flag(p_watch)
    history_flags(p_watch)
    p_watch.set_defaults(func=cmd_watch)

    p_init = sub.add_parser(
        "init", help="write a starter claim file",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="examples:\n"
               "  showproof init claim.json\n"
               "  showproof init claim.json --template code\n"
               "  showproof init claim.json --light\n"
               "  showproof init claim.json --suggest\n"
               "  showproof init claim.json --from out/final.mp4 "
               "--task \"Rendered it\"\n"
               "\nTemplates are full of REPLACE_ME placeholders and "
               "FAIL until\nthey point at real evidence. An existing "
               "file is never\noverwritten without --force."
               "\n\nexit codes: 0 claim written, 2 file exists "
               "without --force,\nbad --from artifact, or usage "
               "error.")
    p_init.add_argument("path", nargs="?", default="claim.json",
                        help="where to write the claim "
                             "(default claim.json; a .yaml/.yml "
                             "path writes YAML, anything else JSON)")
    p_init.add_argument("--template", default=None,
                        choices=["code", "video", "web", "api",
                                 "document", "data"],
                        help="strong starter claim for this task type; "
                             "fails until REPLACE_ME placeholders "
                             "are real (cannot combine with --from)")
    p_init.add_argument("--from", dest="from_artifact", default=None,
                        metavar="ARTIFACT",
                        help="scaffold a strong claim by measuring a "
                             "real artifact (video/image/audio/"
                             "document/data/json/...): bounds with "
                             "slack, blank/silent/static/placeholder "
                             "gates absolute; "
                             "paths relative to the claim file "
                             "(cannot combine with --template)")
    p_init.add_argument("--task", default=None, metavar="TEXT",
                        help="state the intent in the claim's task "
                             "field (with --from, replaces the "
                             "REPLACE_ME placeholder lint warns on)")
    p_init.add_argument("--suggest", action="store_true",
                        help="pick the starter template from repo "
                             "signals (changed files, tests, media, "
                             "docs) or reuse a previous claim's "
                             "check structure blanked; prints why "
                             "(cannot combine with --from/--template)")
    p_init.add_argument("--light", action="store_true",
                        help="write the small 2-check light-mode "
                             "claim (changed-file needle + "
                             ">=3 targeted test cases, "
                             "red/green vs pre-fix git "
                             "version) for "
                             "`check --light`; fails until "
                             "REPLACE_ME placeholders are real "
                             "(cannot combine with --from/"
                             "--template/--suggest)")
    p_init.add_argument("--force", action="store_true",
                        help="overwrite the claim file if it exists "
                             "(default: refuse)")
    p_init.set_defaults(func=cmd_init)

    p_dir = sub.add_parser(
        "verify-dir", help="verify all claim files in a directory",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=sub_epilog(
            ["verify-dir claims/", "verify-dir claims/ --json"],
            "0 every claim PASS, 1 any claim FAIL, 2 no claim "
            "files found, a claim failed to load, or usage error."))
    p_dir.add_argument("directory",
                       help="directory holding *claim*.json/yaml/yml files")
    p_dir.add_argument("--json", action="store_true",
                       help="print one combined JSON report (same "
                            "shape as `check --json`) instead of "
                            "per-claim terminal verdicts (cannot "
                            "combine with --markdown, or with "
                            "--github-summary when "
                            "$GITHUB_STEP_SUMMARY is unset)")
    p_dir.add_argument("--bundle", metavar="DIR",
                       help="write HTML evidence bundles under DIR "
                            "(one subdir per claim)")
    p_dir.add_argument("--max-age-seconds", type=_nonnegative_finite_float, default=None,
                       help="freshness ceiling: file-backed evidence older than "
                              "this FAILS as stale (tightens "
                              "claim/per-check max_age_seconds, "
                              "strictest wins)")
    min_strength_flag(p_dir, "; every claim must clear it "
                             "(aggregate strength is the "
                             "weakest claim's)")
    p_dir.add_argument("--junit", metavar="FILE",
                       help="write combined JUnit XML report to FILE")
    p_dir.add_argument("--sarif", metavar="FILE",
                       help="write combined SARIF 2.1.0 report to FILE "
                            "(GitHub code scanning / editors)")
    p_dir.add_argument("--markdown", action="store_true",
                       help="print one combined copy-paste markdown "
                            "receipt (cannot combine with --json)")
    p_dir.add_argument("--github-summary", action="store_true",
                       help="append markdown verdict table to "
                            "$GITHUB_STEP_SUMMARY (stdout if unset)")
    no_commands_flag(p_dir, "; applies to every claim in the "
                            "directory (exit 1 if any is blocked)")
    jobs_flag(p_dir)
    history_flags(p_dir)
    p_dir.set_defaults(func=cmd_verify_dir)

    p_badge = sub.add_parser(
        "badge", help="run a claim and write an SVG PASS/FAIL badge "
                      "(--check FILE audits a committed badge "
                      "against a fresh run instead)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=sub_epilog(
            ["badge claim.json -o badge.svg",
             "badge claim.json --exit-zero -o badge.svg",
             "badge claim.json --check badge.svg "
             "--badge-max-age-seconds 604800"],
            "0 PASS (with --check: badge current and fresh run "
            "PASS), 1 FAIL or badge stale/mismatched "
            "(--exit-zero: 0 either way, generation only), "
            "2 usage/claim error or unreadable/malformed badge."))
    p_badge.add_argument("claim", help="claim .json or .yaml")
    p_badge.add_argument("-o", "--output", metavar="FILE",
                         help="write badge SVG here (default: stdout; "
                              "cannot combine with --check)")
    p_badge.add_argument("--check", metavar="FILE", default=None,
                         help="audit this existing badge instead of "
                              "writing one: re-run the claim and "
                              "exit 1 if the badge's verdict, "
                              "counts, strength gate or label "
                              "disagree with the fresh run, it has "
                              "no/future checked date, or it is "
                              "older than --badge-max-age-seconds "
                              "(cannot combine with -o, --bundle "
                              "or --exit-zero)")
    p_badge.add_argument("--badge-max-age-seconds",
                         type=_badge_max_age_seconds, default=None,
                         metavar="SECONDS",
                         help="with --check: badge older than this "
                              "many seconds FAILS as stale (the "
                              "operator's limit; --max-age-seconds "
                              "still limits evidence freshness)")
    p_badge.add_argument("--json", action="store_true",
                         help="with --check: machine-readable "
                              "badge audit report")
    p_badge.add_argument("--label", default=None, metavar="LABEL",
                         help="badge label text (default showproof; "
                              "with --check, the badge must carry "
                              "this label)")
    p_badge.add_argument("--bundle", metavar="DIR",
                         help="also write HTML evidence bundle to DIR")
    p_badge.add_argument("--max-age-seconds", type=_nonnegative_finite_float, default=None,
                         help="freshness ceiling: file-backed evidence older than "
                              "this FAILS as stale (tightens "
                              "claim/per-check max_age_seconds, "
                              "strictest wins)")
    p_badge.add_argument("--exit-zero", action="store_true",
                         help="exit 0 even on FAIL (badge-update CI steps)")
    no_commands_flag(p_badge, "; a blocked check makes the badge "
                              "FAIL, never PASS")
    min_strength_flag(p_badge, "; below N the badge is FAIL "
                               "(red) even when every check "
                               "passes, and its title says so")
    jobs_flag(p_badge)
    history_flags(p_badge)
    p_badge.set_defaults(func=cmd_badge)

    p_explain = sub.add_parser(
        "explain",
        help="plain-language summary of what a claim will verify and "
             "what could fail (runs nothing; safe on untrusted claims)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=sub_epilog(
            ["explain claim.json", "explain claim.json --json"],
            "0 explained (nothing was run, no verdict), "
            "2 usage/claim error."))
    p_explain.add_argument("claim", help="claim .json or .yaml")
    p_explain.add_argument("--json", action="store_true",
                           help="machine-readable explanation")
    p_explain.set_defaults(func=cmd_explain)

    p_lint = sub.add_parser(
        "lint",
        help="warn on weak checks without running them (exit 1 on "
             "warnings/errors, e.g. REPLACE_ME placeholders): "
             "no visual evidence, echo-only commands, "
             "short needles, no freshness limit",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=sub_epilog(
            ["lint claim.json", "lint claim.json --json",
             "lint claim.json --min-strength 75"],
            "0 no warnings (and gate passed, if set), "
            "1 warnings/errors found or proof strength below "
            "--min-strength (advice, not a verdict; lint runs "
            "nothing), 2 usage/claim error."))
    p_lint.add_argument("claim", help="claim .json or .yaml")
    p_lint.add_argument("--json", action="store_true",
                        help="machine-readable warnings")
    min_strength_flag(p_lint, "; lint still runs nothing, and "
                              "a score below N exits 1 even "
                              "with no warnings",
                      runs_checks=False)
    p_lint.set_defaults(func=cmd_lint)

    p_interrogate = sub.add_parser(
        "interrogate",
        help="attack a claim deterministically in a temp copy "
             "(originals never modified): remove/empty/swap/stale/"
             "number-flip each evidence file and re-run its "
             "checks, plus fake-runner, weak-bound and "
             "stale-receipt analysis; exit 1 on any false-PASS "
             "risk a check survives",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=sub_epilog(
            ["interrogate claim.json",
             "interrogate claim.json --json",
             "interrogate claim.json --receipt evidence/receipt.json",
             "interrogate claim.json --no-commands"],
            "0 baseline PASS and no false-PASS risk found, "
            "1 baseline FAIL or risks found, 2 usage/claim error."))
    p_interrogate.add_argument("claim", help="claim .json or .yaml")
    p_interrogate.add_argument("--json", action="store_true",
                               help="machine-readable attack report")
    p_interrogate.add_argument(
        "--receipt", metavar="FILE", default=None,
        help="also verify this receipt.json still matches the "
             "claim (claim_hash) and its freshness limit; a "
             "mismatch is a stale/forged-receipt risk")
    p_interrogate.add_argument(
        "--max-attacks", type=_positive_int, default=200,
        metavar="N",
        help="cap mutated check-runs (default 200)")
    no_commands_flag(p_interrogate, "; baseline and mutated "
                     "command checks FAIL blocked, so a claim "
                     "with command checks cannot baseline-PASS")
    p_interrogate.set_defaults(func=cmd_interrogate)

    p_prove = sub.add_parser(
        "prove",
        help="one command, full route: lint, then interrogate, "
             "then check, and the tool writes the receipt "
             "(default .showproof/receipt.json beside the "
             "claim; a FAIL receipt replaces any stale PASS). "
             "Gate defaults to --min-strength 80; stdout is "
             "compact by default. Quote the receipt, never a "
             "typed PASS",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=sub_epilog(
            ["prove claim.json",
             "prove claim.json --bundle evidence/",
             "prove claim.json --receipt-out receipt.json",
             "prove claim.json --json"],
            "0 every stage PASS and the gate cleared, PASS "
            "receipt written; 1 a stage FAILed (lint errors / "
            "strength under the gate, interrogate risks or "
            "baseline FAIL, check FAIL) and a FAIL receipt was "
            "written -- not done, fix the named stage and "
            "re-run prove; 2 usage/claim/tool error, no "
            "verdict (any previous receipt at the target path "
            "was invalidated first, so no stale PASS stands)."))
    p_prove.add_argument(
        "claim", nargs="?", default="claim.json",
        help="claim .json or .yaml (default claim.json)")
    p_prove.add_argument(
        "--json", action="store_true",
        help="print the full JSON receipt to stdout (stage "
             "lines go to stderr; the receipt file is still "
             "written; cannot combine with --full)")
    p_prove.add_argument(
        "--full", action="store_true",
        help="print the terminal verdict instead of the "
             "compact token-saver stdout (cannot combine "
             "with --json)")
    p_prove.add_argument(
        "--bundle", metavar="DIR",
        help="also write the HTML evidence bundle to DIR "
             "(its receipt.json carries the same route)")
    p_prove.add_argument(
        "--receipt-out", metavar="FILE", default=None,
        help="write the tool-written receipt to FILE "
             "(default .showproof/receipt.json beside the "
             "claim; prove owns this path: any previous "
             "receipt there is invalidated before the route "
             "runs and replaced by this run's verdict)")
    p_prove.add_argument(
        "--max-age-seconds", type=_nonnegative_finite_float,
        default=None,
        help="freshness ceiling for the check stage, as in "
             "check --max-age-seconds (strictest wins)")
    p_prove.add_argument(
        "--max-attacks", type=_positive_int, default=200,
        metavar="N",
        help="cap interrogate mutated check-runs (default 200)")
    min_strength_flag(
        p_prove, "; prove defaults the gate to 80 (the "
                 "full-route bar) when the flag is absent -- "
                 "a lower gate is the operator's explicit "
                 "choice, recorded in the receipt, never "
                 "lowered by the tool")
    no_commands_flag(
        p_prove, "; applies to the interrogate and check "
                 "stages, so a claim with command checks "
                 "cannot PASS")
    jobs_flag(p_prove)
    history_flags(p_prove)
    p_prove.add_argument("--junit", metavar="FILE",
                         help="write JUnit XML report to FILE "
                              "(CI test reporters), as check")
    p_prove.add_argument("--sarif", metavar="FILE",
                         help="write SARIF 2.1.0 report to FILE "
                              "(GitHub code scanning), as check")
    p_prove.add_argument("--github-summary", action="store_true",
                         help="append markdown verdict table to "
                              "$GITHUB_STEP_SUMMARY (stdout if "
                              "unset), as check")
    p_prove.set_defaults(func=cmd_prove)

    p_log = sub.add_parser(
        "log", help="show recent verdict history; --trend diffs the "
                    "latest run of a claim against the previous one "
                    "(regressions, fixes, removed/added checks, flaky "
                    "checks, checks-passed-%% trend)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=sub_epilog(
            ["log", "log -n 20 --json", "log --trend",
             "log --fail-on-regression", "log --verify-chain"],
            "0 ok, 1 regression/strength drop/gate lowered/"
            "latest FAIL/chain broken (gate modes), 2 no "
            "baseline, untrustworthy diff, nothing sealed to "
            "verify, or usage error."))
    p_log.add_argument("-n", "--limit", type=_nonnegative_int, default=10,
                       help="entries to show (default 10); with --trend, "
                            "runs of the claim in the trend window")
    p_log.add_argument("--trend", action="store_true",
                       help="compare the latest run of a claim with the "
                            "previous run of the same claim and show "
                            "the checks-passed-%% trend over the window")
    p_log.add_argument("--claim", metavar="PATH", default=None,
                       help="only entries recorded for this claim path "
                            "(default with --trend: the most recent "
                            "entry's claim)")
    p_log.add_argument("--fail-on-regression", action="store_true",
                       help="with --trend (implied): exit 1 if a check "
                            "regressed or was removed vs the previous "
                            "run, proof strength dropped, the strength "
                            "gate was lowered/removed below the old "
                            "bar, the history chain is broken, or the "
                            "latest verdict is FAIL; exit 2 if there "
                            "is no previous run to compare against or "
                            "the diff cannot be trusted (CI "
                            "regression gate)")
    p_log.add_argument("--verify-chain", action="store_true",
                       help="verify the tamper-evident hash chain over "
                            "the whole history file: exit 1 if a "
                            "recorded verdict was edited, deleted, "
                            "inserted, or reordered; exit 2 if there "
                            "are no sealed entries to verify. Signed "
                            "entries need SHOWPROOF_CHAIN_KEY set. "
                            "Cannot combine with --trend, "
                            "--fail-on-regression, or --claim")
    p_log.add_argument("--json", action="store_true",
                       help="machine-readable history/trend/chain report")
    p_log.add_argument("--history-file", metavar="FILE", default=None,
                       help=f"history file (default {DEFAULT_HISTORY})")
    p_log.set_defaults(func=cmd_log)

    p_compare = sub.add_parser(
        "compare",
        help="diff two receipts (bundle dirs or receipt.json "
             "files): regressed/fixed/removed/added checks, claim "
             "and proof-strength change; runs nothing, safe on "
             "untrusted receipts",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=sub_epilog(
            ["compare evidence-before/ evidence-after/",
             "compare base/receipt.json pr/receipt.json --json",
             "compare base/ pr/ --fail-on-regression"],
            "0 diff reported (plain compare is a report, not a "
            "verdict), 1 regression/removed check/strength drop/"
            "strength gate lowered/new verdict FAIL "
            "(--fail-on-regression only), 2 "
            "unreadable receipt, untrustworthy diff (gate), or "
            "usage error."))
    p_compare.add_argument(
        "old", metavar="OLD",
        help="older receipt: bundle directory or receipt.json "
             "(or saved check --json output)")
    p_compare.add_argument(
        "new", metavar="NEW",
        help="newer receipt: bundle directory or receipt.json")
    p_compare.add_argument(
        "--json", action="store_true",
        help="machine-readable diff report")
    p_compare.add_argument(
        "--fail-on-regression", action="store_true",
        help="CI gate: exit 1 if a check regressed or was "
             "removed, proof strength dropped, the strength gate "
             "was lowered/removed below the old bar, or the new "
             "verdict is not PASS; exit 2 if the diff cannot be "
             "trusted (inconsistent receipt, including an unknown "
             "receipt_version, missing claim hash, claim changed "
             "with no recorded strength, proof strength stripped "
             "from the new receipt, new receipt predates the old "
             "one, is stamped in the future, or either side has "
             "no parseable checked_at)")
    p_compare.set_defaults(func=cmd_compare)

    p_pr = sub.add_parser(
        "pr-comment",
        help="post or update one sticky PR comment with the "
             "receipt from a bundle receipt.json (token from "
             "$GITHUB_TOKEN; --dry-run prints markdown, no network)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=sub_epilog(
            ["pr-comment showproof-evidence/receipt.json --dry-run",
             "pr-comment showproof-evidence/receipt.json "
             "--repo OWNER/REPO --pr 42"],
            "0 comment posted/updated (or dry-run printed), "
            "2 usage error, missing token/repo/PR, or API failure."))
    p_pr.add_argument("receipt", help="bundle receipt.json path")
    p_pr.add_argument("--repo", default=None, metavar="OWNER/REPO",
                      help="repository (default $GITHUB_REPOSITORY)")
    p_pr.add_argument("--pr", type=_pr_number, default=None,
                      metavar="N",
                      help="pull request number (default "
                           "$SHOWPROOF_PR_NUMBER or the "
                           "pull_request ref)")
    p_pr.add_argument("--dry-run", action="store_true",
                      help="print the comment markdown and exit; "
                           "no token needed, no network")
    p_pr.add_argument("--api-url", default=None, metavar="URL",
                      help="GitHub API base (default $GITHUB_API_URL "
                           "or https://api.github.com; https only)")
    p_pr.set_defaults(func=cmd_pr_comment)

    p_completions = sub.add_parser(
        "completions",
        help="print a shell completion script for bash, zsh, or fish "
             "(generated from this CLI; see docs/completions.md)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="install (then open a new shell):\n"
               "  showproof completions bash > "
               "~/.local/share/bash-completion/completions/showproof\n"
               "  showproof completions zsh > "
               "~/.zsh/completions/_showproof\n"
               "  showproof completions fish > "
               "~/.config/fish/completions/showproof.fish\n"
               "\nzsh also needs ~/.zsh/completions on fpath before "
               "compinit;\nbash needs the bash-completion package "
               "or a source line in ~/.bashrc.\n"
               "Regenerate after upgrading showproof.\n"
               "\nexit codes: 0 script printed, 2 unknown shell "
               "or usage error.")
    p_completions.add_argument(
        "shell", choices=["bash", "zsh", "fish"],
        help="shell to generate completions for")
    p_completions.set_defaults(func=cmd_completions)

    p_draft = sub.add_parser(
        "draft-claim",
        help="draft a claim from the git diff (deterministic, "
             "no LLM; proof cheaper than doubt)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="examples:\n"
               "  showproof draft-claim --out claim.json\n"
               "  showproof draft-claim --base main\n"
               "\nChanged files become file/image/video/text "
               "checks; changed\ntests become a command check "
               "with expect_runner where\ndetectable. The draft "
               "cannot pass as-is: fill every\nREPLACE_ME and "
               "set real bounds first.\n"
               "\nexit codes: 0 draft written/printed, 2 not a "
               "git repo,\nempty diff, or usage error.")
    p_draft.add_argument("--repo", default=".", metavar="DIR",
                         help="git repo directory (default .)")
    p_draft.add_argument("--base", default=None, metavar="REF",
                         help="also include committed changes vs "
                              "REF (REF...HEAD)")
    p_draft.add_argument("--out", default=None, metavar="PATH",
                         help="write the draft claim here "
                              "(default: print to stdout)")
    p_draft.add_argument("--task", default=None, metavar="TEXT",
                         help="state the intent in the claim's "
                              "task field")
    p_draft.add_argument("--force", action="store_true",
                         help="overwrite --out if it exists")
    p_draft.set_defaults(func=cmd_draft_claim)

    p_lock = sub.add_parser(
        "lock-inputs",
        help="hash provided inputs BEFORE the work into a "
             "manifest outside the project; check then FAILs "
             "if they were edited/replaced/deleted "
             "(--verify re-checks without a claim)",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="examples:\n"
               "  showproof lock-inputs data/orders.csv "
               "data/payments.json\n"
               "  showproof lock-inputs --verify\n"
               "  showproof lock-inputs --manifest "
               "/srv/locks/task.json data/orders.csv\n"
               "  showproof lock-inputs --read-only "
               "data/orders.csv tests/test_x.py\n"
               "  showproof lock-inputs --unlock\n"
               "\nRun before the work, from the project root. "
               "The manifest defaults to\n"
               "$SHOWPROOF_INPUT_LOCK or the per-user state "
               "directory (outside the\nproject), is written "
               "read-only, and refuses overwrite without "
               "--force.\nPin the printed manifest sha256 in "
               "the claim's input_lock; check\nverifies locked "
               "inputs before and after running checks.\n"
               "\nexit codes: 0 locked / verify PASS, 1 verify "
               "FAIL, 2 usage error\nor an input that cannot "
               "be locked.")
    p_lock.add_argument("inputs", nargs="*", metavar="INPUT",
                        help="provided input files to hash "
                             "(relative to --base)")
    p_lock.add_argument("--manifest", default=None, metavar="PATH",
                        help="manifest path (default: "
                             "$SHOWPROOF_INPUT_LOCK or the "
                             "per-user state directory, outside "
                             "the project)")
    p_lock.add_argument("--base", default=".", metavar="DIR",
                        help="project root inputs resolve "
                             "against (default .)")
    p_lock.add_argument("--verify", action="store_true",
                        help="verify locked inputs against the "
                             "manifest instead of locking; "
                             "takes no INPUT paths")
    p_lock.add_argument("--force", action="store_true",
                        help="replace an existing manifest "
                             "(re-lock; loud on purpose -- "
                             "update the claim pin after)")
    p_lock.add_argument("--strict-identity", action="store_true",
                        help="also pin each input's file "
                             "identity (dev+inode), so an "
                             "identical-bytes replacement "
                             "FAILs too (same machine only; a "
                             "fresh checkout will not match)")
    p_lock.add_argument("--read-only", action="store_true",
                        help="runner-enforced lock: also chmod "
                             "inputs and their containing "
                             "directories read-only before "
                             "hashing (implies "
                             "--strict-identity) and record "
                             "each locked directory's entries, "
                             "so writable-again files/dirs and "
                             "added/removed entries (e.g. a "
                             "planted tests/conftest.py) FAIL "
                             "verification; run by the "
                             "runner/CI before the agent starts")
    p_lock.add_argument("--unlock", action="store_true",
                        help="verify the lock, then restore "
                             "the modes --read-only recorded "
                             "(exit 1 if verification FAILs; "
                             "modes are restored anyway); "
                             "takes no INPUT paths")
    p_lock.add_argument("--json", action="store_true",
                        help="machine-readable result (manifest "
                             "path/digest, claim snippet, env)")
    p_lock.set_defaults(func=cmd_lock_inputs)

    return parser


def _shown_error(value) -> str:
    """Error text safe to print/paste: local paths redacted like a
    receipt (claim-load errors name the absolute claim path), and
    control characters escaped so a newline in a filename cannot
    forge a CI workflow command ("::error::...") at a line start.
    If report itself is the broken module, fall back to the raw
    text rather than masking the real error."""
    try:
        from .report import log_safe, redact_text
        return log_safe(redact_text(str(value)))
    except Exception:
        return str(value)


def main(argv=None) -> int:
    # A claim task / filename with characters the terminal encoding
    # cannot represent (ascii locale, lone surrogates from JSON
    # "\ud800") must not turn a PASS into an encoding crash: escape
    # what cannot be encoded instead of raising.
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            try:
                reconfigure(errors="backslashreplace")
            except (ValueError, OSError):
                pass
    # A closed stdout/stderr at startup (`showproof check c.json
    # >&-`, a daemon that closed its fds) leaves sys.stdout /
    # sys.stderr as None in CPython: every print/flush then raised
    # AttributeError, a traceback with exit 1 that reads as claim
    # FAIL. Closed stdout means the verdict can never arrive --
    # refuse up front with exit 2 (like stdout to /dev/full),
    # before any check runs or file is written. Closed stderr
    # alone only loses diagnostics: point it at devnull and keep
    # the honest exit code.
    if sys.stdout is None:
        if sys.stderr is not None:
            try:
                print("error: stdout is closed; the verdict "
                      "would have nowhere to go", file=sys.stderr)
            except OSError:
                pass
        return 2
    if sys.stderr is None:
        try:
            sys.stderr = open(os.devnull, "w", encoding="utf-8",
                              errors="backslashreplace")
        except OSError:
            pass
    parser = build_parser()
    if not (sys.argv[1:] if argv is None else argv):
        # Bare `showproof` is a newcomer's first command: stock
        # argparse answered with usage + "arguments are required:
        # command" and no next step. Keep exit 2 (it is not a
        # verdict), but show the full help -- examples included
        # -- on stderr, like other usage errors.
        try:
            parser.print_help(sys.stderr)
            print("showproof: error: a command is required "
                  "(start with `showproof doctor`, then "
                  "`showproof init claim.json`)",
                  file=sys.stderr)
        except (OSError, AttributeError):
            pass
        return 2
    if (sys.argv[1:] if argv is None else argv)[0] == "--":
        # A leading `--` before the subcommand is a usage error,
        # not a flag terminator (there are no top-level positionals
        # for it to protect). argparse <=3.12 rejected it as an
        # invalid command; 3.13+ silently strips it and dispatches
        # the subcommand, so `showproof -- check claim.json` ran
        # the check. Reject it ourselves on every version; `--`
        # after the subcommand still ends flags there.
        parser.error(
            "a command is required before -- (-- only ends flags "
            "after the subcommand, e.g. showproof check -- "
            "claim.json)")

    def silence(stream) -> None:
        # Point a broken stream at devnull so interpreter shutdown
        # does not raise a second error flushing its buffer
        # ("Exception ignored" noise and exit 120).
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, stream.fileno())
        except (OSError, ValueError, AttributeError):
            pass

    def broken_pipe() -> int:
        # Downstream closed the pipe (`showproof badge ... | head`):
        # die quietly with the conventional 128+SIGPIPE.
        silence(sys.stdout)
        return 141

    def err_line(text: str) -> None:
        # The error report itself can hit a full/broken stderr
        # (`2>/dev/full`): that must not turn exit 2 into a
        # traceback at shutdown.
        try:
            print(text, file=sys.stderr)
            sys.stderr.flush()
        except (OSError, AttributeError):
            silence(sys.stderr)

    try:
        args = parser.parse_args(argv)
        # Input paths spelled with the other Unicode normalization
        # (NFC claim argument, NFD file on disk from macOS tooling)
        # resolve to the on-disk twin; output paths are left as
        # spelled, they name files that may not exist yet.
        # Lazy: importing claim at module top would make every
        # `showproof --help` pay for the heavy claim module.
        from .claim import nfc_existing_path
        for attr in ("claim", "directory", "from_artifact", "old",
                     "new", "history_file", "check"):
            value = getattr(args, attr, None)
            if isinstance(value, str) and value:
                setattr(args, attr, nfc_existing_path(value))
        # Empty-string path values are falsy, so `--bundle=` /
        # `-o ""` / `--history-file=` used to be silently ignored
        # (or silently redirected to the default history file).
        # Reject them as usage.
        for attr, flag in (("claim", "claim"),
                           ("directory", "directory"),
                           ("path", "path"), ("bundle", "--bundle"),
                           ("junit", "--junit"), ("sarif", "--sarif"),
                           ("output", "--output"),
                           ("check", "--check"),
                           ("from_artifact", "--from"),
                           ("old", "OLD"), ("new", "NEW"),
                           ("task", "--task"),
                           ("history_file", "--history-file")):
            if getattr(args, attr, None) == "":
                parser.error(f"{flag} must not be empty")
        # `-` is the conventional stdout spelling, but these
        # outputs are files: `--junit -` / `badge -o -` silently
        # created (or overwrote) a file literally named `-`, and
        # `--history-file -` appended verdicts to it. Reject it
        # before any check runs; `./-` still names the literal
        # file. (Reading stays literal: a claim file named `-`
        # works, and `log --history-file -` reads it; stdin
        # claims are not supported.)
        for attr, flag in (("bundle", "--bundle"),
                           ("junit", "--junit"),
                           ("sarif", "--sarif"),
                           ("output", "--output"),
                           ("history_file", "--history-file")):
            if getattr(args, attr, None) == "-" and not (
                    attr == "history_file"
                    and args.command == "log"):
                extra = ("; omit -o to print the badge to stdout"
                         if attr == "output" else "")
                parser.error(
                    f"{flag} - is not stdout here; name a real "
                    f"path (or ./- for a literal file named '-')"
                    f"{extra}")
        code = args.func(args)
        # Flush here, inside the BrokenPipe guard: output smaller
        # than the pipe buffer (a capped badge label, a short
        # receipt) otherwise sits in stdout's buffer until
        # interpreter shutdown, where a closed pipe surfaces as
        # "Exception ignored" noise and exit 120 instead of 141.
        sys.stdout.flush()
        sys.stderr.flush()
        return code
    except BrokenPipeError:
        return broken_pipe()
    except SystemExit as exit_exc:
        # --help/--version: argparse printed, then raised. Flush
        # under the same guard before letting it propagate. A
        # write failure here (`--help >/dev/full`, usage error
        # with stderr to /dev/full) is a tool error, not a
        # traceback with exit 120: the text never arrived, so
        # exit 0 would be a lie too.
        failure = None
        for stream in (sys.stdout, sys.stderr):
            if stream is None:
                continue
            try:
                stream.flush()
            except BrokenPipeError:
                return broken_pipe()
            except OSError as exc:
                silence(stream)
                failure = exc
        if failure is not None:
            err_line(f"error: {_shown_error(failure)}")
            return exit_exc.code if isinstance(
                exit_exc.code, int) and exit_exc.code else 2
        raise
    except KeyboardInterrupt:
        err_line("interrupted")
        return 130
    except FileNotFoundError as exc:
        err_line(f"error: no such file: {_shown_error(exc.filename)}")
        return 2
    except OSError as exc:
        # IsADirectory / NotADirectory / FileExists / Permission on
        # --bundle, --junit, badge -o, init path, verify-dir target,
        # $GITHUB_STEP_SUMMARY, ...: tool errors (exit 2), never a
        # traceback with exit 1 (which reads as "claim FAILed").
        # A filename-less OSError is a stream write failure
        # (stdout/stderr to /dev/full, closed fd): silence stdout
        # so its buffered remainder cannot re-raise at shutdown
        # and replace this exit 2 with 120.
        if getattr(exc, "filename", None) is None:
            silence(sys.stdout)
        err_line(f"error: {_shown_error(exc)}")
        return 2
    except (ValueError, RuntimeError, OverflowError,
            json.JSONDecodeError) as exc:
        err_line(f"error: {_shown_error(exc)}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
