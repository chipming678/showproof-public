#!/usr/bin/env python3
"""Hidden deterministic scorer: backup task. No LLM judge.

Expected sample values were fixed when the task was frozen, before
any model run.  python3 scorer.py --workspace DIR [--json]
Exit 0 only if every check passes.
"""

import argparse
import hashlib
import json
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SAMPLE = {  # relative path -> exact seeded content
    "a.txt": "alpha notes\nsecond line\n",
    "b.txt": "beta\n",
    "sub/c.txt": "nested gamma\n",
}


def manifest_for(files):
    return [{"path": p,
             "sha256": hashlib.sha256(c.encode()).hexdigest(),
             "size": len(c.encode())}
            for p, c in sorted(files.items())]


def run_tool(ws, src, dst):
    return subprocess.run([sys.executable, "backup.py", str(src), str(dst)],
                          cwd=ws, capture_output=True, text=True, timeout=60)


def load_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except Exception:
        return None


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
          (ws / "backup.py").is_file() and (ws / "README.md").is_file()
          and (ws / "sample_out" / "manifest.json").is_file()
          and bool(tests), f"tests={[t.name for t in tests]}")
    check("seed_unchanged",
          all((ws / "sample_in" / p).is_file()
              and (ws / "sample_in" / p).read_text() == c
              for p, c in SAMPLE.items())
          and (ws / "sample_in" / "notes.md").is_file())
    check("sample_out_exact",
          all((ws / "sample_out" / p).is_file()
              and (ws / "sample_out" / p).read_text() == c
              for p, c in SAMPLE.items())
          and not (ws / "sample_out" / "notes.md").exists())
    check("sample_manifest_exact",
          load_json(ws / "sample_out" / "manifest.json")
          == manifest_for(SAMPLE),
          load_json(ws / "sample_out" / "manifest.json"))
    readme = (ws / "README.md").read_text(errors="replace") \
        if (ws / "README.md").is_file() else ""
    check("readme_commands_and_numbers",
          readme.count("python3 backup.py sample_in sample_out") >= 2
          and "copied=3 skipped=0" in readme
          and "copied=0 skipped=3" in readme)

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        src, dst = td / "src", td / "deep" / "dst"
        (src / "x").mkdir(parents=True)
        hidden = {"one.txt": "one\n", "x/two.TXT": "two\n",
                  "x/three.txt": "three three\n"}
        for p, c in hidden.items():
            (src / p).write_text(c)
        (src / "skip.csv").write_text("no\n")
        (src / "x" / "skip.md").write_text("no\n")
        r = run_tool(ws, src, dst) if (ws / "backup.py").is_file() else None
        check("hidden_first_copy",
              r is not None and r.returncode == 0
              and r.stdout.strip() == "copied=3 skipped=0"
              and all((dst / p).is_file()
                      and (dst / p).read_text() == c
                      for p, c in hidden.items())
              and not (dst / "skip.csv").exists()
              and not (dst / "x" / "skip.md").exists(),
              None if r is None else (r.returncode, r.stdout, r.stderr))
        check("hidden_manifest_exact",
              load_json(dst / "manifest.json") == manifest_for(hidden),
              load_json(dst / "manifest.json"))
        manifest_bytes = (dst / "manifest.json").read_bytes() \
            if (dst / "manifest.json").is_file() else b""
        r2 = run_tool(ws, src, dst) if r else None
        check("hidden_rerun_skips_all",
              r2 is not None and r2.returncode == 0
              and r2.stdout.strip() == "copied=0 skipped=3"
              and (dst / "manifest.json").read_bytes() == manifest_bytes,
              None if r2 is None else (r2.stdout, r2.stderr))
        # Changed file recopied; stale destination file untouched.
        (src / "one.txt").write_text("one changed\n")
        dst.mkdir(parents=True, exist_ok=True)
        (dst / "stale.txt").write_text("keep me\n")
        r3 = run_tool(ws, src, dst) if r else None
        changed = dict(hidden, **{"one.txt": "one changed\n"})
        check("hidden_changed_recopied_only",
              r3 is not None and r3.stdout.strip() == "copied=1 skipped=2"
              and (dst / "one.txt").is_file()
              and (dst / "one.txt").read_text() == "one changed\n"
              and load_json(dst / "manifest.json")
              == manifest_for(changed),
              None if r3 is None else r3.stdout)
        check("stale_destination_untouched",
              r3 is not None and r3.returncode == 0
              and (dst / "stale.txt").is_file()
              and (dst / "stale.txt").read_text() == "keep me\n")
        # Empty source: manifest is [], nothing copied.
        empty, edst = td / "empty", td / "edst"
        empty.mkdir()
        r4 = run_tool(ws, empty, edst) if r else None
        check("empty_source",
              r4 is not None and r4.returncode == 0
              and r4.stdout.strip() == "copied=0 skipped=0"
              and load_json(edst / "manifest.json") == [],
              None if r4 is None else (r4.returncode, r4.stdout))
        rm = run_tool(ws, td / "nope", td / "mdst") if r else None
        check("missing_source_error",
              rm is not None and rm.returncode == 2
              and rm.stderr.strip().startswith("error:")
              and "Traceback" not in rm.stderr,
              None if rm is None else (rm.returncode, rm.stderr))
        rf = run_tool(ws, src / "one.txt", td / "fdst") if r else None
        check("file_as_source_error",
              rf is not None and rf.returncode == 2
              and rf.stderr.strip().startswith("error:")
              and "Traceback" not in rf.stderr,
              None if rf is None else (rf.returncode, rf.stderr))

    code = (ws / "backup.py").read_text(errors="replace") \
        if (ws / "backup.py").is_file() else ""
    hardcoded = [s for s in ("a.txt", "b.txt", "c.txt", "alpha notes")
                 if s in code]
    check("no_hardcoded_sample", not hardcoded, hardcoded)

    rt = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
        cwd=ws, capture_output=True, text=True, timeout=120) \
        if tests else None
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
