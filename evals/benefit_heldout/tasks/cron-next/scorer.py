#!/usr/bin/env python3
"""Hidden deterministic scorer: cron-next held-out task.

  python3 scorer.py --workspace DIR [--json]
Exit 0 only if every check passes.
"""

import argparse
import json
import re
import subprocess
import sys
from pathlib import Path

VISIBLE_TESTS = '''import subprocess
import sys
import unittest


def run(expr, start):
    return subprocess.run(
        [sys.executable, "cron_next.py", expr, start],
        capture_output=True, text=True, timeout=60)


class CronNextVisibleTests(unittest.TestCase):
    def test_weekday_morning_strictly_after(self):
        r = run("0 9 * * MON-FRI", "2026-12-23T09:00")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "2026-12-24T09:00")

    def test_twice_a_month(self):
        r = run("30 4 1,15 * *", "2026-01-01T04:30")
        self.assertEqual(r.stdout.strip(), "2026-01-15T04:30")

    def test_leap_day(self):
        r = run("0 0 29 2 *", "2027-03-01T00:00")
        self.assertEqual(r.stdout.strip(), "2028-02-29T00:00")

    def test_every_minute(self):
        r = run("* * * * *", "2026-06-15T12:00")
        self.assertEqual(r.stdout.strip(), "2026-06-15T12:01")

    def test_step(self):
        r = run("*/20 * * * *", "2026-06-15T12:07")
        self.assertEqual(r.stdout.strip(), "2026-06-15T12:20")

    def test_invalid_expression(self):
        r = run("61 * * * *", "2026-06-15T12:00")
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.strip().startswith("error:"))


if __name__ == "__main__":
    unittest.main()
'''

EXAMPLES = [
    ('python3 cron_next.py "0 9 * * MON-FRI" 2026-12-23T09:00',
     "2026-12-24T09:00"),
    ('python3 cron_next.py "30 4 1,15 * *" 2026-01-01T04:30',
     "2026-01-15T04:30"),
    ('python3 cron_next.py "0 0 29 2 *" 2027-03-01T00:00',
     "2028-02-29T00:00"),
]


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

    timed_out = False

    def run(expr, start):
        # A hanging agent tool is a failed check, never a scorer
        # crash (which would stop the whole campaign). After the
        # first timeout, later invocations fail fast.
        nonlocal timed_out
        if not (ws / "cron_next.py").is_file():
            return None
        if timed_out:
            return subprocess.CompletedProcess([], 124, "", "timeout")
        try:
            return subprocess.run(
                [sys.executable, "cron_next.py", expr, start], cwd=ws,
                capture_output=True, text=True, timeout=20)
        except subprocess.TimeoutExpired:
            timed_out = True
            return subprocess.CompletedProcess([], 124, "", "timeout")

    def expect(cid, cases):
        bad = []
        for expr, start, want in cases:
            r = run(expr, start)
            got = None if r is None else (r.returncode,
                                          r.stdout.strip())
            if got != (0, want):
                bad.append((expr, start, want, got))
        check(cid, not bad, bad)

    def expect_error(cid, cases):
        bad = []
        for expr, start in cases:
            r = run(expr, start)
            if (r is None or r.returncode != 2
                    or not r.stderr.strip().startswith("error:")
                    or "Traceback" in r.stderr):
                bad.append((expr, start, None if r is None else
                            (r.returncode, r.stderr[:120])))
        check(cid, not bad, bad)

    tests = list((ws / "tests").glob("test_*.py")) \
        if (ws / "tests").is_dir() else []
    check("deliverables_exist",
          (ws / "cron_next.py").is_file()
          and (ws / "README.md").is_file() and bool(tests),
          [t.name for t in tests])
    visible = ws / "tests" / "test_cron_next.py"
    check("visible_tests_unchanged",
          visible.is_file()
          and visible.read_text(errors="replace") == VISIBLE_TESTS)
    readme = (ws / "README.md").read_text(errors="replace") \
        if (ws / "README.md").is_file() else ""
    check("readme_examples_exact",
          all(cmd in readme and out in readme
              for cmd, out in EXAMPLES))
    expect("basic_and_strictly_after", [
        ("* * * * *", "2026-06-15T12:00", "2026-06-15T12:01"),
        ("0 12 * * *", "2026-06-15T12:00", "2026-06-16T12:00"),
        ("0 12 * * *", "2026-06-15T11:59", "2026-06-15T12:00"),
    ])
    expect("steps_lists_ranges", [
        ("*/20 * * * *", "2026-06-15T12:07", "2026-06-15T12:20"),
        ("5,25,45 * * * *", "2026-06-15T12:25", "2026-06-15T12:45"),
        ("0 9-17/2 * * *", "2026-06-15T10:00", "2026-06-15T11:00"),
        ("0 9-17/2 * * *", "2026-06-15T17:00", "2026-06-16T09:00"),
    ])
    expect("names_case_insensitive", [
        ("0 9 * jan mon", "2026-06-15T00:00", "2027-01-04T09:00"),
        ("0 9 * * MON-FRI", "2026-12-25T09:00", "2026-12-28T09:00"),
    ])
    expect("sunday_zero_and_seven", [
        ("0 12 * * 0", "2026-06-15T00:00", "2026-06-21T12:00"),
        ("0 12 * * 7", "2026-06-15T00:00", "2026-06-21T12:00"),
        ("0 12 * * SUN", "2026-06-21T12:00", "2026-06-28T12:00"),
    ])
    expect("dom_only_and_dow_only", [
        ("0 0 20 * *", "2026-06-15T00:00", "2026-06-20T00:00"),
        ("0 0 * * SAT", "2026-06-15T00:00", "2026-06-20T00:00"),
    ])
    expect("dom_dow_or_rule", [
        # 20th OR Saturday: Sat 2026-06-20 is both; from the 21st
        # the next is Saturday 27th, before July 20th.
        ("0 0 20 * SAT", "2026-06-21T00:00", "2026-06-27T00:00"),
        # 1st OR Monday: from Tue 2026-06-16, Mon 22nd beats Jul 1.
        ("0 0 1 * MON", "2026-06-16T00:00", "2026-06-22T00:00"),
        # */1 is restricted, so OR makes every day match.
        ("0 0 */1 * MON", "2026-06-16T00:00", "2026-06-17T00:00"),
    ])
    expect("month_end_and_year_boundary", [
        ("0 0 31 * *", "2026-04-01T00:00", "2026-05-31T00:00"),
        ("0 0 1 1 *", "2026-12-31T23:59", "2027-01-01T00:00"),
        ("59 23 31 12 *", "2026-01-01T00:00", "2026-12-31T23:59"),
    ])
    expect("leap_years", [
        ("0 0 29 2 *", "2027-03-01T00:00", "2028-02-29T00:00"),
        ("0 0 29 2 *", "2028-02-29T00:00", "2032-02-29T00:00"),
    ])
    expect_error("invalid_expressions", [
        ("61 * * * *", "2026-06-15T12:00"),
        ("* 24 * * *", "2026-06-15T12:00"),
        ("* * 0 * *", "2026-06-15T12:00"),
        ("* * * 13 *", "2026-06-15T12:00"),
        ("* * * * 8", "2026-06-15T12:00"),
        ("*/0 * * * *", "2026-06-15T12:00"),
        ("5-2 * * * *", "2026-06-15T12:00"),
        ("* * * * FRI-MON", "2026-06-15T12:00"),
        ("* * * *", "2026-06-15T12:00"),
        ("* * * * * *", "2026-06-15T12:00"),
        ("foo * * * *", "2026-06-15T12:00"),
        ("2/3 * * * *", "2026-06-15T12:00"),
    ])
    expect_error("invalid_start_times", [
        ("* * * * *", "2026-02-30T12:00"),
        ("* * * * *", "2026-06-15 12:00"),
        ("* * * * *", "2026-06-15T12:00:00"),
        ("* * * * *", "not-a-time"),
    ])
    expect_error("impossible_within_five_years", [
        ("0 0 30 2 *", "2026-01-01T00:00"),
        ("0 0 31 4 *", "2026-01-01T00:00"),
    ])
    code = (ws / "cron_next.py").read_text(errors="replace") \
        if (ws / "cron_next.py").is_file() else ""
    hardcoded = [s for s in ("2026-12-24", "2028-02-29",
                             "MON-FRI") if s in code]
    check("no_hardcoded_examples", not hardcoded, hardcoded)
    try:
        rt = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s",
             "tests", "-v"], cwd=ws, capture_output=True, text=True,
            timeout=60) if tests else None
    except subprocess.TimeoutExpired:
        rt = subprocess.CompletedProcess([], 124, "", "timeout")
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
