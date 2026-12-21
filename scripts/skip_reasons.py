#!/usr/bin/env python3
"""List skipped-test reasons deterministically, two ways.

Static (default): AST-scan test files for skip declarations
(``pytest.mark.skipif`` / ``skip`` / ``xfail``, ``pytest.skip``,
``pytest.importorskip``) and aggregate their literal ``reason=``
strings. Counts are *declaration sites*, not skipped tests: one
module-level ``pytestmark`` can skip hundreds of tests. No test
runs, so this is cheap and identical on every machine.

From logs (``--from-log``): parse pytest ``-rs`` summary lines
(``SKIPPED [n] path:line: reason``) from one or more run logs and
aggregate the *exact* reasons of tests actually skipped on that
machine, with real per-reason test counts.

``--check`` fails (exit 1) on a declaration with a missing,
non-literal, or vague reason, so a bare ``"signals"`` cannot creep
back in. Stdlib only. Exit 0 = listed/clean, 1 = check problems,
2 = bad input.
"""
import argparse
import ast
import json
import re
import sys
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

# Reasons that named a topic instead of the missing capability.
# Kept as a denylist so the exact vague spellings fixed once stay
# fixed; the length/single-word rules below catch new ones.
VAGUE = frozenset({
    "signals", "process groups", "shell form", "fd juggling",
    "no zsh", "ffprobe", "ffmpeg/ffprobe", "no fifo", "no fifos",
    "no mkfifo", "no fifo support", "fifo is posix", "no procfs",
    "posix modes", "posix semantics", "exec permission",
    "exec of script", "token in env", "/proc fd link", "later",
    "todo", "skip", "n/a", "not supported", "unavailable",
})
MIN_REASON_LEN = 12
_KINDS = {
    "pytest.mark.skipif": "skipif",
    "pytest.mark.skip": "skip",
    "pytest.mark.xfail": "xfail",
    "pytest.skip": "skip-call",
    "pytest.xfail": "xfail-call",
    "pytest.importorskip": "importorskip",
}
_RS = re.compile(r"^SKIPPED \[(\d+)\] (.+?):(\d+): (.*)$")


@dataclass(frozen=True)
class SkipSite:
    file: str
    line: int
    kind: str
    reason: str | None  # None = missing or non-literal


def _literal(node):
    """String value of a literal/concatenated-literal node, else None."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = _literal(node.left), _literal(node.right)
        if left is not None and right is not None:
            return left + right
    return None


def _dotted(func) -> str:
    parts = []
    while isinstance(func, ast.Attribute):
        parts.append(func.attr)
        func = func.value
    if isinstance(func, ast.Name):
        parts.append(func.id)
    return ".".join(reversed(parts))


def scan_file(path: Path, root: Path) -> list[SkipSite]:
    try:
        tree = ast.parse(path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, SyntaxError):
        return []
    try:
        rel = str(path.relative_to(root))
    except ValueError:
        rel = str(path)
    sites = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        kind = _KINDS.get(_dotted(node.func))
        if kind is None:
            continue
        reason = None
        for kw in node.keywords:
            if kw.arg == "reason":
                reason = _literal(kw.value)
        if reason is None and kind in ("skip", "skip-call", "xfail-call") \
                and node.args:
            reason = _literal(node.args[0])
        if reason is None and kind == "importorskip" and node.args:
            mod = _literal(node.args[0])
            if mod:
                # pytest's own implicit wording; explicit reason= wins.
                reason = f"could not import {mod!r}"
        sites.append(SkipSite(rel, node.lineno, kind, reason))
    return sites


def scan(paths, root: Path) -> list[SkipSite]:
    files = []
    for p in paths:
        p = Path(p)
        if p.is_dir():
            files += sorted(p.rglob("test_*.py"))
        elif p.is_file():
            files.append(p)
    sites = [s for f in sorted(set(files)) for s in scan_file(f, root)]
    return sorted(sites, key=lambda s: (s.file, s.line, s.kind))


def problems(sites) -> list[str]:
    out = []
    for s in sites:
        where = f"{s.file}:{s.line} ({s.kind})"
        if not s.reason:
            out.append(f"{where}: missing or non-literal reason")
        elif s.reason.strip().lower() in VAGUE \
                or len(s.reason.strip()) < MIN_REASON_LEN \
                or len(s.reason.split()) == 1:
            out.append(f"{where}: vague reason {s.reason!r}")
    return out


def parse_rs(text: str):
    """[(count, location, reason)] from pytest -rs summary lines."""
    rows = []
    for line in text.splitlines():
        m = _RS.match(line.strip())
        if m:
            rows.append((int(m.group(1)), f"{m.group(2)}:{m.group(3)}",
                         m.group(4).strip()))
    return rows


def aggregate(pairs):
    """[(reason, count)] from (reason, count) pairs, deterministic:
    most-skipped first, ties broken by reason text."""
    counts = Counter()
    for reason, n in pairs:
        counts[reason] += n
    return sorted(counts.items(), key=lambda kv: (-kv[1], kv[0]))


def _print_aggregate(title, pairs, unit):
    rows = aggregate(pairs)
    total = sum(n for _, n in rows)
    print(f"{title}: {total} {unit}, {len(rows)} distinct reason(s)")
    for reason, n in rows:
        print(f"  {n:5}  {reason}")
    return rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("paths", nargs="*", default=["tests"],
                    help="test files/dirs to scan (default: tests)")
    ap.add_argument("--from-log", nargs="+", metavar="LOG",
                    help="parse -rs SKIPPED lines from these run logs "
                         "instead of scanning sources")
    ap.add_argument("--sites", action="store_true",
                    help="also list every declaration site (file:line)")
    ap.add_argument("--check", action="store_true",
                    help="exit 1 on missing/non-literal/vague reasons")
    ap.add_argument("--json", action="store_true", help="JSON output")
    args = ap.parse_args(argv)
    root = Path.cwd()

    if args.from_log:
        rows = []
        for log in args.from_log:
            try:
                rows += parse_rs(Path(log).read_text(
                    encoding="utf-8", errors="replace"))
            except OSError as exc:
                print(f"error: cannot read {log}: {exc}", file=sys.stderr)
                return 2
        pairs = [(reason, n) for n, _loc, reason in rows]
        if args.json:
            print(json.dumps(
                {"skipped_tests": sum(n for _, n in pairs),
                 "reasons": [{"reason": r, "count": n}
                             for r, n in aggregate(pairs)],
                 "sites": [{"count": n, "location": loc, "reason": r}
                           for n, loc, r in sorted(rows)]},
                indent=2, sort_keys=True))
        else:
            _print_aggregate("actually skipped (-rs logs)", pairs,
                             "skipped test(s)")
        return 0

    sites = scan(args.paths, root)
    if not sites:
        print(f"error: no skip declarations under {args.paths}",
              file=sys.stderr)
        return 2
    bad = problems(sites)
    if args.json:
        print(json.dumps(
            {"declaration_sites": len(sites),
             "reasons": [{"reason": r, "sites": n} for r, n in
                         aggregate([(s.reason or "<missing>", 1)
                                    for s in sites])],
             "problems": bad},
            indent=2, sort_keys=True))
    else:
        _print_aggregate("skip declarations (static scan)",
                         [(s.reason or "<missing>", 1) for s in sites],
                         "declaration site(s)")
        if args.sites:
            for s in sites:
                print(f"  {s.file}:{s.line} [{s.kind}] {s.reason}")
        for p in bad:
            print(f"PROBLEM {p}")
    return 1 if (args.check and bad) else 0


if __name__ == "__main__":
    raise SystemExit(main())
