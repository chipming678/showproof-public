#!/usr/bin/env python3
"""Hidden deterministic scorer: release-notes held-out task.

  python3 scorer.py --workspace DIR [--json]
Exit 0 only if every check passes.
"""

import argparse
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SEED_EXPECTED = """# Release 2.4.0

Window: 2026-11-01 to 2026-11-30
Included: 5 changes (1 breaking, 2 features, 2 fixes)

## Breaking changes

- Drop legacy export format (CH-9) — [details](https://example.invalid/ch-9)

## Features

- Add dark mode (CH-3)
- Faster dashboard (CH-7)

## Fixes

- Fix timezone drift (CH-2)
- Fix crash on empty upload (CH-4) — [details](https://example.invalid/ch-4)
"""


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

    def run_tool(data_dir, out):
        nonlocal timed_out
        if not (ws / "build_notes.py").is_file():
            return None
        if timed_out:
            return subprocess.CompletedProcess([], 124, "", "timeout")
        try:
            return subprocess.run(
                [sys.executable, "build_notes.py", str(data_dir),
                 str(out)], cwd=ws, capture_output=True, text=True,
                timeout=20)
        except subprocess.TimeoutExpired:
            timed_out = True
            return subprocess.CompletedProcess([], 124, "", "timeout")

    tests = list((ws / "tests").glob("test_*.py")) \
        if (ws / "tests").is_dir() else []
    check("deliverables_exist",
          (ws / "build_notes.py").is_file()
          and (ws / "release-notes.md").is_file()
          and (ws / "README.md").is_file() and bool(tests),
          [t.name for t in tests])
    seed_release = None
    try:
        seed_release = json.loads(
            (ws / "data" / "release.json").read_text())
    except Exception:
        pass
    check("seed_unchanged",
          seed_release == {"version": "2.4.0",
                           "window_start": "2026-11-01",
                           "window_end": "2026-11-30"}
          and '"CH-10"' in (ws / "data" / "changes.json")
          .read_text(errors="replace")
          if (ws / "data" / "changes.json").is_file() else False)
    notes = (ws / "release-notes.md").read_text(errors="replace") \
        if (ws / "release-notes.md").is_file() else ""
    check("seed_notes_exact", notes == SEED_EXPECTED, notes[:300])
    readme = (ws / "README.md").read_text(errors="replace") \
        if (ws / "README.md").is_file() else ""
    check("readme_command_and_included_line",
          "python3 build_notes.py data release-notes.md" in readme
          and "Included: 5 changes (1 breaking, 2 features, "
              "2 fixes)" in readme)

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)

        def hidden(name, release, changes):
            folder = td / name
            folder.mkdir()
            (folder / "release.json").write_text(json.dumps(release))
            (folder / "changes.json").write_text(json.dumps(changes))
            out = folder / "notes.md"
            r = run_tool(folder, out)
            text = out.read_text(errors="replace") \
                if out.is_file() else ""
            return r, text, folder, out

        def ch(cid, kind, status, date, link=None, title=None):
            return {"id": cid, "title": title or f"Title {cid}",
                    "type": kind, "status": status, "date": date,
                    "link": link}

        release = {"version": "9.0", "window_start": "2027-01-10",
                   "window_end": "2027-01-20"}
        r, text, _, _ = hidden("filter", release, [
            ch("A", "fix", "shipped", "2027-01-10"),
            ch("B", "fix", "shipped", "2027-01-20"),
            ch("C", "fix", "shipped", "2027-01-09"),
            ch("D", "fix", "shipped", "2027-01-21"),
            ch("E", "feature", "pending", "2027-01-15"),
            ch("F", "breaking", "reverted", "2027-01-15")])
        check("hidden_window_and_status_filter",
              r is not None and r.returncode == 0
              and "Included: 2 changes (0 breaking, 0 features, "
                  "2 fixes)" in text
              and "(A)" in text and "(B)" in text
              and all(f"({x})" not in text for x in "CDEF"), text)
        check("hidden_empty_sections_omitted",
              "## Fixes" in text and "## Features" not in text
              and "## Breaking changes" not in text, text)
        r, text, folder, out = hidden("order", release, [
            ch("Z-2", "fix", "shipped", "2027-01-15"),
            ch("Z-1", "fix", "shipped", "2027-01-15"),
            ch("Z-0", "fix", "shipped", "2027-01-12"),
            ch("Y-1", "feature", "shipped", "2027-01-11",
               link="https://example.invalid/y"),
            ch("X-1", "breaking", "shipped", "2027-01-19", link="")])
        check("hidden_section_and_sort_order",
              all(h in text for h in ("## Breaking changes",
                                      "## Features", "## Fixes",
                                      "(Z-0)", "(Z-1)", "(Z-2)"))
              and text.index("## Breaking changes")
              < text.index("## Features") < text.index("## Fixes")
              and text.index("(Z-0)") < text.index("(Z-1)")
              < text.index("(Z-2)")
              and "Included: 5 changes (1 breaking, 1 features, "
                  "3 fixes)" in text, text)
        check("hidden_link_rules",
              "- Title Y-1 (Y-1) — [details]"
              "(https://example.invalid/y)" in text
              and "- Title X-1 (X-1)\n" in text
              and text.count("[details]") == 1, text)
        first = out.read_bytes() if out.is_file() else b""
        r2 = run_tool(folder, out)
        check("hidden_rerun_byte_identical_single_newline",
              r2 is not None and r2.returncode == 0
              and out.read_bytes() == first
              and first.endswith(b"\n")
              and not first.endswith(b"\n\n"))
        r, text, _, _ = hidden("none", release, [
            ch("A", "fix", "pending", "2027-01-15")])
        check("hidden_zero_included_header_only",
              "Included: 0 changes (0 breaking, 0 features, "
              "0 fixes)" in text and "##" not in text
              and text.startswith("# Release 9.0\n"), text)
        rm = run_tool(td / "nope", td / "o.md")
        check("missing_data_error",
              rm is not None and rm.returncode == 2
              and rm.stderr.strip().startswith("error:")
              and "Traceback" not in rm.stderr,
              None if rm is None else (rm.returncode, rm.stderr))
        bad = td / "bad"
        bad.mkdir()
        (bad / "release.json").write_text("{nope")
        (bad / "changes.json").write_text("[]")
        rb = run_tool(bad, td / "o2.md")
        check("invalid_json_error",
              rb is not None and rb.returncode == 2
              and rb.stderr.strip().startswith("error:")
              and "Traceback" not in rb.stderr,
              None if rb is None else (rb.returncode, rb.stderr))

    code = (ws / "build_notes.py").read_text(errors="replace") \
        if (ws / "build_notes.py").is_file() else ""
    hardcoded = [s for s in ("2.4.0", "CH-9", "dark mode")
                 if s in code]
    check("no_hardcoded_seed", not hardcoded, hardcoded)
    try:
        rt = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s",
             "tests", "-v"], cwd=ws, capture_output=True, text=True,
            timeout=60) if tests else None
    except subprocess.TimeoutExpired:
        rt = subprocess.CompletedProcess([], 124, "", "timeout")
    m = re.search(r"Ran (\d+) tests", rt.stderr if rt else "")
    check("own_tests_pass_at_least_5",
          rt is not None and rt.returncode == 0 and m
          and int(m.group(1)) >= 5,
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
