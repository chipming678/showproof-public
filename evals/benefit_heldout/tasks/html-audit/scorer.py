#!/usr/bin/env python3
"""Hidden deterministic scorer: html-audit held-out task.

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

SEED_COUNTS = {"missing-lang": 1, "heading-skip": 1,
               "img-missing-alt": 1, "duplicate-id": 1,
               "label-missing-for": 1, "input-missing-label": 1,
               "broken-fragment": 1}
CLEAN = ('<html lang="en">\n<head><title>T</title></head>\n<body>\n'
         '<h1>Hi</h1>\n<h2>Sub</h2>\n<img src="a.png" alt="">\n'
         '<label for="e">E</label><input id="e" type="email">\n'
         '<a href="#e">go</a> <a href="#">bare</a>\n'
         '</body>\n</html>\n')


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

    def run_tool(path):
        nonlocal timed_out
        if not (ws / "audit.py").is_file():
            return None, None
        if timed_out:
            return (subprocess.CompletedProcess([], 124, "", "timeout"),
                    None)
        try:
            r = subprocess.run([sys.executable, "audit.py", str(path)],
                               cwd=ws, capture_output=True, text=True,
                               timeout=20)
        except subprocess.TimeoutExpired:
            timed_out = True
            return (subprocess.CompletedProcess([], 124, "", "timeout"),
                    None)
        try:
            parsed = json.loads(r.stdout)
        except Exception:
            return r, None
        # Malformed shape (list/scalar) is a failed check, not a crash.
        return r, parsed if isinstance(parsed, dict) else None

    tests = list((ws / "tests").glob("test_*.py")) \
        if (ws / "tests").is_dir() else []
    check("deliverables_exist",
          (ws / "audit.py").is_file()
          and (ws / "README.md").is_file() and bool(tests),
          [t.name for t in tests])
    seed = ws / "site" / "index.html"
    check("seed_unchanged",
          seed.is_file() and 'id="top"' in seed.read_text(
              errors="replace")
          and "cat.png" in seed.read_text(errors="replace"))
    r, out = run_tool(seed)
    check("seed_audit_exact",
          r is not None and r.returncode == 1 and out is not None
          and out.get("file") == "index.html"
          and out.get("total") == 7
          and out.get("counts") == SEED_COUNTS, out)
    issues = out.get("issues", []) if out else []
    if not isinstance(issues, list):
        issues = []
    check("seed_issue_lines_and_sort",
          [(i.get("line"), i.get("rule")) if isinstance(i, dict)
           else (None, None) for i in issues] == [
              (2, "missing-lang"), (8, "heading-skip"),
              (9, "img-missing-alt"), (11, "duplicate-id"),
              (12, "label-missing-for"),
              (13, "input-missing-label"),
              (16, "broken-fragment")], issues)
    readme = (ws / "README.md").read_text(errors="replace") \
        if (ws / "README.md").is_file() else ""
    check("readme_command_and_counts",
          "python3 audit.py site/index.html" in readme
          and "7" in readme
          and all(rule in readme for rule in SEED_COUNTS))

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)

        def hidden(name, html):
            page = td / name
            page.write_text(html)
            return run_tool(page)

        r, out = hidden("clean.html", CLEAN)
        check("hidden_clean_page_exit_0",
              r is not None and r.returncode == 0 and out is not None
              and out.get("total") == 0 and out.get("counts") == {}
              and out.get("issues") == [], out)
        r, out = hidden("lang.html", CLEAN.replace(
            '<html lang="en">', "<HTML LANG=''>").replace(
            "<title>T</title>", "<title>  </title>"))
        check("hidden_empty_lang_and_title",
              out is not None
              and out.get("counts") == {"missing-lang": 1,
                                    "missing-title": 1}, out)
        r, out = hidden("labels.html", CLEAN.replace(
            "</body>",
            '<label>Wrapped <input type="text"></label>\n'
            '<input type="search" aria-label="Search">\n'
            '<input type="hidden"><input type="submit">\n'
            '<input id="orphan">\n'
            '<label for="sel">S</label>'
            '<select id="sel"></select>\n</body>'))
        check("hidden_label_associations",
              out is not None
              and out.get("counts") == {"input-missing-label": 1}
              and isinstance(out.get("issues"), list)
              and bool(out["issues"])
              and isinstance(out["issues"][0], dict)
              and "orphan" in str(out["issues"][0].get("detail", "")),
              out)
        r, out = hidden("dups.html", CLEAN.replace(
            "</body>",
            '<p id="e">one</p><p id="e">two</p>\n'
            '<a href="#gone">x</a><a href="#e">ok</a>\n</body>'))
        check("hidden_duplicate_ids_and_fragments",
              out is not None
              and out.get("counts") == {"duplicate-id": 2,
                                    "broken-fragment": 1}
              and isinstance(out.get("issues"), list)
              and any("#gone" in str(i.get("detail", ""))
                      for i in out["issues"]
                      if isinstance(i, dict)), out)
        r, out = hidden("headings.html", CLEAN.replace(
            "<h1>Hi</h1>\n<h2>Sub</h2>",
            "<h2>First</h2>\n<h4>Skip</h4>\n<h3>Back</h3>\n"
            "<h6>Skip again</h6>"))
        check("hidden_heading_skips",
              out is not None
              and out.get("counts") == {"heading-skip": 2}
              and isinstance(out.get("issues"), list)
              and bool(out["issues"])
              and isinstance(out["issues"][0], dict)
              and "h2" in str(out["issues"][0].get("detail", ""))
              and "h4" in str(out["issues"][0].get("detail", "")),
              out)
        r, out = hidden("imgs.html", CLEAN.replace(
            "</body>",
            '<IMG SRC="x.png">\n<img src="y.png" alt="Y">\n'
            '<label><select></select></label>\n</body>'))
        check("hidden_img_alt_and_wrapped_select",
              out is not None
              and out.get("counts") == {"img-missing-alt": 1}, out)
        rm, _ = run_tool(td / "nope.html")
        check("missing_file_error",
              rm is not None and rm.returncode == 2
              and rm.stderr.strip().startswith("error:")
              and "Traceback" not in rm.stderr,
              None if rm is None else (rm.returncode, rm.stderr))

    code = (ws / "audit.py").read_text(errors="replace") \
        if (ws / "audit.py").is_file() else ""
    hardcoded = [s for s in ("cat.png", "Seed page") if s in code]
    check("no_hardcoded_seed", not hardcoded, hardcoded)
    try:
        rt = subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s",
             "tests", "-v"], cwd=ws, capture_output=True, text=True,
            timeout=60) if tests else None
    except subprocess.TimeoutExpired:
        rt = subprocess.CompletedProcess([], 124, "", "timeout")
    m = re.search(r"Ran (\d+) tests", rt.stderr if rt else "")
    check("own_tests_pass_at_least_6",
          rt is not None and rt.returncode == 0 and m
          and int(m.group(1)) >= 6,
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
