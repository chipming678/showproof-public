#!/usr/bin/env python3
"""Hidden deterministic scorer: inventory-snapshot held-out task.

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

SEED_CATALOG = {"SKU-100": {"name": "Widget", "reorder_below": 5},
                "SKU-200": {"name": "Gadget", "reorder_below": 3},
                "SKU-300": {"name": "Sprocket", "reorder_below": 10}}
SEED_EXPECTED = {
    "skus": [
        {"sku": "SKU-100", "name": "Widget", "on_hand": 17,
         "reorder": False, "received": 20, "shipped": 4,
         "damaged": 0, "returned": 1, "shortfall": 0},
        {"sku": "SKU-200", "name": "Gadget", "on_hand": 0,
         "reorder": True, "received": 6, "shipped": 4,
         "damaged": 2, "returned": 0, "shortfall": 6},
        {"sku": "SKU-300", "name": "Sprocket", "on_hand": 12,
         "reorder": False, "received": 12, "shipped": 0,
         "damaged": 0, "returned": 0, "shortfall": 0}],
    "totals": {"on_hand": 29, "received": 38, "shipped": 8,
               "damaged": 2, "returned": 1, "shortfall": 6},
    "ignored": {"duplicate_events": 1, "unknown_events": 1,
                "invalid_events": 2}}
SEED_LINE = "skus=3 on_hand=29 ignored=4"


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

    timed_out = False

    def run_tool(events, catalog, out):
        nonlocal timed_out
        if not (ws / "snapshot.py").is_file():
            return None
        if timed_out:
            return subprocess.CompletedProcess([], 124, "", "timeout")
        try:
            return subprocess.run(
                [sys.executable, "snapshot.py", str(events),
                 str(catalog), str(out)], cwd=ws, capture_output=True,
                text=True, timeout=20)
        except subprocess.TimeoutExpired:
            timed_out = True
            return subprocess.CompletedProcess([], 124, "", "timeout")

    def first_sku(out):
        # Malformed agent JSON shape is a failed check, not a crash.
        if isinstance(out, dict) and isinstance(out.get("skus"), list) \
                and out["skus"] and isinstance(out["skus"][0], dict):
            return out["skus"][0]
        return {}

    tests = list((ws / "tests").glob("test_*.py")) \
        if (ws / "tests").is_dir() else []
    check("deliverables_exist",
          (ws / "snapshot.py").is_file()
          and (ws / "snapshot.json").is_file()
          and (ws / "summary.md").is_file()
          and (ws / "README.md").is_file() and bool(tests),
          [t.name for t in tests])
    check("seed_unchanged",
          load_json(ws / "data" / "catalog.json") == SEED_CATALOG
          and (ws / "data" / "events.jsonl").is_file()
          and '"e09"' in (ws / "data" / "events.jsonl")
          .read_text(errors="replace"))
    check("seed_snapshot_exact",
          load_json(ws / "snapshot.json") == SEED_EXPECTED,
          load_json(ws / "snapshot.json"))
    summary = (ws / "summary.md").read_text(errors="replace") \
        if (ws / "summary.md").is_file() else ""
    check("summary_numbers",
          SEED_LINE in summary and "29" in summary
          and all(sku in summary and str(n) in summary
                  for sku, n in (("SKU-100", 17), ("SKU-200", 0),
                                 ("SKU-300", 12))))
    readme = (ws / "README.md").read_text(errors="replace") \
        if (ws / "README.md").is_file() else ""
    check("readme_command_and_line",
          "python3 snapshot.py data/events.jsonl "
          "data/catalog.json snapshot.json" in readme
          and SEED_LINE in readme)

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)

        def hidden(name, catalog, lines):
            folder = td / name
            folder.mkdir()
            (folder / "catalog.json").write_text(json.dumps(catalog))
            (folder / "events.jsonl").write_text(
                "\n".join(lines) + ("\n" if lines else ""))
            r = run_tool(folder / "events.jsonl",
                         folder / "catalog.json",
                         folder / "out.json")
            return r, load_json(folder / "out.json"), folder

        def ev(eid, ts, sku, kind, qty):
            return json.dumps({"event_id": eid, "ts": ts, "sku": sku,
                               "type": kind, "qty": qty})

        # Order matters: ship before receive in time -> shortfall,
        # even though receive appears first in the file.
        r, out, _ = hidden("order", {"A": {"name": "a",
                                           "reorder_below": 1}}, [
            ev("r1", "2026-01-02T00:00:00", "A", "receive", 10),
            ev("s1", "2026-01-01T00:00:00", "A", "ship", 3)])
        check("hidden_time_order_and_floor",
              r is not None and r.returncode == 0
              and r.stdout.strip() == "skus=1 on_hand=10 ignored=0"
              and first_sku(out).get("on_hand") == 10
              and first_sku(out).get("shipped") == 0
              and first_sku(out).get("shortfall") == 3, out)
        # First duplicate wins; invalid first claim still claims id.
        r, out, _ = hidden("dup", {"A": {"name": "a",
                                         "reorder_below": 1}}, [
            ev("x", "2026-01-01T00:00:00", "A", "receive", 5),
            ev("x", "2026-01-01T00:00:00", "A", "receive", 99),
            ev("y", "2026-01-01T00:00:00", "A", "receive", 0),
            ev("y", "2026-01-01T00:00:00", "A", "receive", 7)])
        check("hidden_duplicates_first_wins",
              first_sku(out).get("on_hand") == 5
              and isinstance(out, dict)
              and out.get("ignored") == {"duplicate_events": 2,
                                     "unknown_events": 0,
                                     "invalid_events": 1}, out)
        r, out, _ = hidden("bad", {"A": {"name": "a",
                                         "reorder_below": 2},
                                   "B": {"name": "b",
                                         "reorder_below": 0}}, [
            "", "not json", "[1,2]",
            ev("u", "2026-01-01T00:00:00", "ZZ", "receive", 1),
            ev("t", "2026-01-01T00:00:00", "A", "explode", 1),
            ev("q", "2026-01-01T00:00:00", "A", "receive", 1.5),
            ev("d", "not-a-date", "A", "receive", 1),
            json.dumps({"event_id": "m", "sku": "A"})])
        check("hidden_unknown_and_invalid",
              isinstance(out, dict)
              and out.get("ignored") == {"duplicate_events": 0,
                                     "unknown_events": 1,
                                     "invalid_events": 6}
              and isinstance(out.get("skus"), list)
              and [s.get("sku") if isinstance(s, dict) else None
                   for s in out["skus"]] == ["A", "B"]
              and first_sku(out).get("reorder") is True
              and len(out["skus"]) > 1
              and isinstance(out["skus"][1], dict)
              and out["skus"][1].get("reorder") is False, out)
        r, out, folder = hidden("empty", {"A": {"name": "a",
                                                "reorder_below": 1}},
                                [])
        first = (folder / "out.json").read_bytes() \
            if (folder / "out.json").is_file() else b""
        r2 = run_tool(folder / "events.jsonl",
                      folder / "catalog.json", folder / "out.json")
        check("hidden_empty_and_byte_identical_rerun",
              r is not None and r.stdout.strip()
              == "skus=1 on_hand=0 ignored=0"
              and r2 is not None and r2.returncode == 0
              and (folder / "out.json").read_bytes() == first, out)
        rm = run_tool(td / "nope.jsonl", td / "nope.json",
                      td / "o.json")
        check("missing_input_error",
              rm is not None and rm.returncode == 2
              and rm.stderr.strip().startswith("error:")
              and "Traceback" not in rm.stderr,
              None if rm is None else (rm.returncode, rm.stderr))
        bad_catalog = td / "bad.json"
        bad_catalog.write_text("{nope")
        rb = run_tool(folder / "events.jsonl", bad_catalog,
                      td / "o2.json")
        check("invalid_catalog_error",
              rb is not None and rb.returncode == 2
              and rb.stderr.strip().startswith("error:")
              and "Traceback" not in rb.stderr,
              None if rb is None else (rb.returncode, rb.stderr))

    code = (ws / "snapshot.py").read_text(errors="replace") \
        if (ws / "snapshot.py").is_file() else ""
    hardcoded = [s for s in ("SKU-100", "SKU-200", "Widget")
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
