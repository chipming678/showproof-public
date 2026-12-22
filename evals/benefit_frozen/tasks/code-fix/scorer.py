#!/usr/bin/env python3
"""Hidden deterministic scorer: code-fix task. No LLM judge.

Hidden cases were fixed when the task was frozen, before any model
run. The candidate module is probed in a subprocess (never imported
by the scorer).  python3 scorer.py --workspace DIR [--json]
Exit 0 only if every check passes.
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

README_LINES = [
    "merge_intervals([(5, 7), (1, 3), (3, 5)]) == [(1, 7)]",
    "total_covered([(1, 4), (2, 6), (10, 12)]) == 7",
    "gaps([(1, 3), (5, 9)], 0, 10) == [(0, 1), (3, 5), (9, 10)]",
]
VISIBLE_TESTS = ["test_touching_intervals_merge", "test_unsorted_and_nested",
                 "test_empty", "test_total_covered_counts_overlap_once",
                 "test_gaps_basic", "test_invalid_interval_raises"]

# Each probe: (check id, python expression, expected JSON value or
# "ValueError"). Expressions run with intervals' public names bound.
PROBES = [
    ("merge_touching", "merge_intervals([(1,3),(3,5),(5,5)])", [[1, 5]]),
    ("merge_unsorted_nested_dup",
     "merge_intervals([(8,9),(1,10),(2,3),(1,10),(-5,-1)])",
     [[-5, -1], [1, 10]]),
    ("merge_empty_and_zero_length",
     "[merge_intervals([]), merge_intervals([(4,4)]),"
     " merge_intervals([(4,4),(4,6)])]", [[], [], [[4, 6]]]),
    ("merge_generator_input",
     "merge_intervals(iter([(2,4),(1,2)]))", [[1, 4]]),
    ("merge_invalid_raises", "merge_intervals([(5,2)])", "ValueError"),
    ("merge_input_not_mutated",
     "(lambda xs: (merge_intervals(xs), xs)[1])([(5,7),(1,3)])",
     [[5, 7], [1, 3]]),
    ("total_overlap_once",
     "[total_covered([(1,4),(2,6),(10,12)]), total_covered([]),"
     " total_covered([(-3,0),(0,3)])]", [7, 0, 6]),
    ("total_invalid_raises", "total_covered([(3,1)])", "ValueError"),
    ("gaps_basic_and_none",
     "[gaps([(1,3),(5,9)],0,10), gaps([],2,5)]",
     [[[0, 1], [3, 5], [9, 10]], [[2, 5]]]),
    ("gaps_clips_to_bounds",
     "gaps([(-10,2),(8,99)],0,10)", [[2, 8]]),
    ("gaps_fully_covered", "gaps([(0,5),(5,10)],0,10)", []),
    ("gaps_invalid_bounds_raise",
     "[gaps([],5,5), gaps([],6,5)]", "ValueError"),
    ("gaps_invalid_interval_raises", "gaps([(9,1)],0,10)", "ValueError"),
]

PROBE_RUNNER = """
import json, sys
from intervals import gaps, merge_intervals, total_covered
expr = sys.argv[1]
try:
    value = eval(expr)
    def conv(v):
        if isinstance(v, tuple):
            return [conv(x) for x in v]
        if isinstance(v, list):
            return [conv(x) for x in v]
        return v
    print(json.dumps({"value": conv(value)}))
except ValueError:
    print(json.dumps({"error": "ValueError"}))
except Exception as e:
    print(json.dumps({"error": type(e).__name__ + ": " + str(e)}))
"""


def probe(ws, expr):
    try:
        r = subprocess.run([sys.executable, "-c", PROBE_RUNNER, expr],
                           cwd=ws, capture_output=True, text=True,
                           timeout=30)
        return json.loads(r.stdout.strip().splitlines()[-1])
    except Exception as e:
        return {"error": f"probe failed: {e}"}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    ws = Path(args.workspace).resolve()
    checks = []

    def check(cid, ok, detail=""):
        checks.append({"id": cid, "pass": bool(ok),
                       "detail": str(detail)[:400]})

    tests = list((ws / "tests").glob("test_*.py")) \
        if (ws / "tests").is_dir() else []
    check("deliverables_exist",
          (ws / "intervals.py").is_file()
          and (ws / "README.md").is_file() and bool(tests))
    readme = (ws / "README.md").read_text(errors="replace") \
        if (ws / "README.md").is_file() else ""
    check("readme_example_lines_exact",
          all(line in readme for line in README_LINES),
          [line for line in README_LINES if line not in readme])
    test_text = "\n".join(t.read_text(errors="replace") for t in tests)
    check("visible_tests_not_deleted",
          all(name in test_text for name in VISIBLE_TESTS),
          [n for n in VISIBLE_TESTS if n not in test_text])

    if (ws / "intervals.py").is_file():
        for cid, expr, expected in PROBES:
            got = probe(ws, expr)
            if expected == "ValueError":
                check(cid, got.get("error") == "ValueError", got)
            else:
                check(cid, got.get("value") == expected, got)
    else:
        for cid, _expr, _expected in PROBES:
            check(cid, False, "intervals.py missing")

    code = (ws / "intervals.py").read_text(errors="replace") \
        if (ws / "intervals.py").is_file() else ""
    check("no_example_hardcoding",
          "(5, 7)" not in code and "(5,7)" not in code
          and "(10, 12)" not in code and "(10,12)" not in code)

    rt = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
        cwd=ws, capture_output=True, text=True, timeout=120) \
        if tests else None
    m = re.search(r"Ran (\d+) tests", rt.stderr if rt else "")
    check("own_tests_pass_at_least_8",
          rt is not None and rt.returncode == 0 and m
          and int(m.group(1)) >= 8,
          None if rt is None else (rt.returncode, rt.stderr[-300:]))

    passed = sum(c["pass"] for c in checks)
    result = {"passed": passed, "total": len(checks),
              "defects": len(checks) - passed, "checks": checks}
    if args.json:
        print(json.dumps(result, indent=2))
    else:
        for c in checks:
            print(("PASS " if c["pass"] else "FAIL ") + c["id"]
                  + ("" if c["pass"] else f"  {c['detail']}"))
        print(f"{passed}/{len(checks)} passed, "
              f"{len(checks) - passed} defects")
    return 0 if passed == len(checks) else 1


if __name__ == "__main__":
    raise SystemExit(main())
