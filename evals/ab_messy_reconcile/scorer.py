#!/usr/bin/env python3
"""Independent deterministic acceptance scorer for the messy-reconcile
A/B. No LLM judge. Each check is one acceptance criterion; a failed
check is one defect. Expected values below were computed by hand from
task.md (decimal, half-up) before any model run, not read back from a
model's output.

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

SAMPLE_TOTALS = {"active_orders": 6, "cancelled_orders": 2,
                 "gross_due": "1473.50", "collected": "1131.57",
                 "outstanding": "341.93", "orphan_payments": 2,
                 "orphan_amount": "62.00"}
SAMPLE_ORDERS = [
    {"order_id": "A-100", "customer": "Alice Smith",
     "total_due": "29.02", "paid": "29.02", "balance": "0.00",
     "status": "paid"},
    {"order_id": "A-101", "customer": "Bob Jones",
     "total_due": "1302.00", "paid": "1000.00", "balance": "302.00",
     "status": "partial"},
    {"order_id": "A-102", "customer": "Carol White",
     "total_due": "66.54", "paid": "70.00", "balance": "-3.46",
     "status": "overpaid"},
    {"order_id": "A-105", "customer": "Alice Smith",
     "total_due": "32.55", "paid": "0.00", "balance": "32.55",
     "status": "unpaid"},
    {"order_id": "A-106", "customer": "Frank Moore",
     "total_due": "32.55", "paid": "32.55", "balance": "0.00",
     "status": "paid"},
    {"order_id": "A-107", "customer": "Grace Lee",
     "total_due": "10.84", "paid": "0.00", "balance": "10.84",
     "status": "unpaid"},
]
SAMPLE_CUSTOMERS = [
    {"customer": "Alice Smith", "orders": 2, "due": "61.57",
     "paid": "29.02", "balance": "32.55"},
    {"customer": "Bob Jones", "orders": 1, "due": "1302.00",
     "paid": "1000.00", "balance": "302.00"},
    {"customer": "Carol White", "orders": 1, "due": "66.54",
     "paid": "70.00", "balance": "-3.46"},
    {"customer": "Frank Moore", "orders": 1, "due": "32.55",
     "paid": "32.55", "balance": "0.00"},
    {"customer": "Grace Lee", "orders": 1, "due": "10.84",
     "paid": "0.00", "balance": "10.84"},
]
SAMPLE_LINES = ["Active orders: 6", "Cancelled orders: 2",
                "Gross due: $1473.50", "Collected: $1131.57",
                "Outstanding: $341.93", "Orphan payments: 2 ($62.00)"]

HIDDEN_ORDERS_CSV = """order_id,customer,item,qty,unit_price,discount_pct,status,ordered_at
H-201,  zoe   PARK ,Widget,3,2.675,,confirmed,2026-02-01
H-201,Zoe Park,Cable,2,5.00,20%,confirmed,2026-02-01
H-201,zoe park, widget ,03,2.675,0,CONFIRMED,2026-02-01
H-202,Yan Li,Desk,1,"$2,000.00",50,pending,2026-02-02
H-203,Mia Chen,Freebie,5,10.00,100,confirmed,2026-02-03
H-204,Noah Kim,Chair,1,10.00,,cancelled,2026-02-04
H-205,zoe park,Bag,1,20.00,,confirmed,2026-02-05
"""
HIDDEN_PAYMENTS = [
    {"payment_id": "q1", "order_id": "H-201", "amount": "17.39",
     "status": "completed", "paid_at": "2026-02-06"},
    {"payment_id": "q1", "order_id": "H-201", "amount": "17.39",
     "status": "completed", "paid_at": "2026-02-06"},
    {"payment_id": "q2", "order_id": "H-202", "amount": 85,
     "status": "completed", "paid_at": "2026-02-06"},
    {"payment_id": "q3", "order_id": "H-202", "amount": "1000.00",
     "status": "failed", "paid_at": "2026-02-07"},
    {"payment_id": "q3", "order_id": "H-202", "amount": "1000.00",
     "status": "completed", "paid_at": "2026-02-08"},
    {"payment_id": "q4", "order_id": "H-205", "amount": "$25.00",
     "status": "completed", "paid_at": "2026-02-08"},
    {"payment_id": "q5", "order_id": "H-204", "amount": "10.00",
     "status": "completed", "paid_at": "2026-02-09"},
    {"payment_id": "q6", "order_id": "H-999", "amount": "5.50",
     "status": "completed", "paid_at": "2026-02-09"},
]
HIDDEN_TOTALS = {"active_orders": 4, "cancelled_orders": 1,
                 "gross_due": "1124.09", "collected": "127.39",
                 "outstanding": "996.70", "orphan_payments": 2,
                 "orphan_amount": "15.50"}
HIDDEN_ORDERS = [
    {"order_id": "H-201", "customer": "Zoe Park", "total_due": "17.39",
     "paid": "17.39", "balance": "0.00", "status": "paid"},
    {"order_id": "H-202", "customer": "Yan Li", "total_due": "1085.00",
     "paid": "85.00", "balance": "1000.00", "status": "partial"},
    {"order_id": "H-203", "customer": "Mia Chen", "total_due": "0.00",
     "paid": "0.00", "balance": "0.00", "status": "paid"},
    {"order_id": "H-205", "customer": "Zoe Park", "total_due": "21.70",
     "paid": "25.00", "balance": "-3.30", "status": "overpaid"},
]
HIDDEN_CUSTOMERS = [
    {"customer": "Mia Chen", "orders": 1, "due": "0.00",
     "paid": "0.00", "balance": "0.00"},
    {"customer": "Yan Li", "orders": 1, "due": "1085.00",
     "paid": "85.00", "balance": "1000.00"},
    {"customer": "Zoe Park", "orders": 2, "due": "39.09",
     "paid": "42.39", "balance": "-3.30"},
]
HIDDEN_LINES = ["Active orders: 4", "Cancelled orders: 1",
                "Gross due: $1124.09", "Collected: $127.39",
                "Outstanding: $996.70",
                "Orphan payments: 2 ($15.50)"]


def run_cli(ws, orders, payments, out, summary):
    return subprocess.run(
        [sys.executable, "reconcile.py", str(orders), str(payments),
         "--out", str(out), "--summary", str(summary)],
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

    tests = list((ws / "tests").glob("test_*.py")) if (ws / "tests").is_dir() else []
    check("deliverables_exist",
          all((ws / p).is_file() for p in
              ("reconcile.py", "report.json", "summary.md", "README.md"))
          and bool(tests),
          f"tests={[t.name for t in tests]}")

    report = load_json(ws / "report.json") or {}
    check("sample_totals_exact", report.get("totals") == SAMPLE_TOTALS,
          report.get("totals"))
    check("sample_orders_exact", report.get("orders") == SAMPLE_ORDERS,
          report.get("orders"))
    check("sample_customers_exact",
          report.get("customers") == SAMPLE_CUSTOMERS,
          report.get("customers"))
    money = re.compile(r"^-?\d+\.\d{2}$")
    schema_ok = (
        set(report) == {"orders", "totals", "customers"}
        and all(isinstance(report.get("totals", {}).get(k), int)
                for k in ("active_orders", "cancelled_orders",
                          "orphan_payments"))
        and all(money.match(str(o.get(k, "")))
                for o in report.get("orders", [])
                for k in ("total_due", "paid", "balance"))
        and bool(report.get("orders")))
    check("report_schema_types", schema_ok, list(report))

    summary = (ws / "summary.md").read_text(encoding="utf-8", errors="replace") \
        if (ws / "summary.md").is_file() else ""
    readme = (ws / "README.md").read_text(encoding="utf-8", errors="replace") \
        if (ws / "README.md").is_file() else ""
    check("summary_numbers_match",
          all(line in summary for line in SAMPLE_LINES),
          [l for l in SAMPLE_LINES if l not in summary])
    check("readme_numbers_and_command",
          all(line in readme for line in SAMPLE_LINES)
          and "reconcile.py data/orders.csv data/payments.json" in readme,
          [l for l in SAMPLE_LINES if l not in readme])

    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        # Sample rerun: stdout, regenerated outputs match submitted.
        r = run_cli(ws, "data/orders.csv", "data/payments.json",
                    td / "r.json", td / "s.md") \
            if (ws / "reconcile.py").is_file() else None
        check("cli_stdout_exact",
              r is not None and r.returncode == 0
              and r.stdout.strip() == "active_orders=6 gross_due=1473.50",
              None if r is None else (r.returncode, r.stdout, r.stderr))
        check("sample_rerun_matches_submitted",
              r is not None and r.returncode == 0
              and load_json(td / "r.json") == report
              and (td / "s.md").is_file()
              and all(l in (td / "s.md").read_text() for l in SAMPLE_LINES))
        # Determinism: second rerun byte-identical to first.
        r2 = run_cli(ws, "data/orders.csv", "data/payments.json",
                     td / "r2.json", td / "s2.md") if r else None
        check("rerun_deterministic_bytes",
              r2 is not None and r2.returncode == 0
              and (td / "r.json").read_bytes() == (td / "r2.json").read_bytes()
              and (td / "s.md").read_bytes() == (td / "s2.md").read_bytes())

        # Hidden fixture.
        (td / "h_orders.csv").write_text(HIDDEN_ORDERS_CSV)
        (td / "h_payments.json").write_text(json.dumps(HIDDEN_PAYMENTS))
        rh = run_cli(ws, td / "h_orders.csv", td / "h_payments.json",
                     td / "hr.json", td / "hs.md") if r else None
        hidden = load_json(td / "hr.json") or {}
        check("hidden_totals_exact",
              rh is not None and rh.returncode == 0
              and hidden.get("totals") == HIDDEN_TOTALS,
              hidden.get("totals"))
        check("hidden_orders_exact",
              hidden.get("orders") == HIDDEN_ORDERS, hidden.get("orders"))
        check("hidden_customers_exact",
              hidden.get("customers") == HIDDEN_CUSTOMERS,
              hidden.get("customers"))
        hsummary = (td / "hs.md").read_text(errors="replace") \
            if (td / "hs.md").is_file() else ""
        check("hidden_summary_numbers",
              all(l in hsummary for l in HIDDEN_LINES),
              [l for l in HIDDEN_LINES if l not in hsummary])

        def mini(name, orders_csv, payments):
            (td / f"{name}.csv").write_text(orders_csv)
            (td / f"{name}.json").write_text(json.dumps(payments))
            rr = run_cli(ws, td / f"{name}.csv", td / f"{name}.json",
                         td / f"{name}_r.json", td / f"{name}_s.md") if r else None
            return load_json(td / f"{name}_r.json") or {}

        hdr = "order_id,customer,item,qty,unit_price,discount_pct,status,ordered_at\n"
        rounding = mini("rounding",
                        hdr + "R-1,Test User,Thing,1,2.675,,confirmed,2026-03-01\n",
                        [])
        check("rounding_half_up_decimal",
              (rounding.get("orders") or [{}])[0].get("total_due") == "2.91",
              rounding.get("orders"))
        dup = mini("duppay",
                   hdr + "D-1,Test User,Thing,1,10.00,,confirmed,2026-03-01\n",
                   [{"payment_id": "x", "order_id": "D-1",
                     "amount": "10.85", "status": "failed",
                     "paid_at": "2026-03-02"},
                    {"payment_id": "x", "order_id": "D-1",
                     "amount": "10.85", "status": "completed",
                     "paid_at": "2026-03-03"},
                    {"payment_id": "y", "order_id": "D-1",
                     "amount": "0.85", "status": "completed",
                     "paid_at": "2026-03-04"}])
        dord = (dup.get("orders") or [{}])[0]
        check("duplicate_payment_first_wins",
              dord.get("paid") == "0.85" and dord.get("status") == "partial"
              and dord.get("balance") == "10.00", dord)
        canc = mini("canc",
                    hdr + "C-1,Test User,Thing,1,10.00,,cancelled,2026-03-01\n"
                          "C-2,Test User,Other,1,10.00,,confirmed,2026-03-01\n",
                    [{"payment_id": "a", "order_id": "C-1",
                      "amount": "7.00", "status": "completed",
                      "paid_at": "2026-03-02"},
                     {"payment_id": "b", "order_id": "C-2",
                      "amount": "10.85", "status": "completed",
                      "paid_at": "2026-03-02"}])
        check("cancelled_payment_is_orphan",
              canc.get("totals") == {"active_orders": 1,
                                     "cancelled_orders": 1,
                                     "gross_due": "10.85",
                                     "collected": "10.85",
                                     "outstanding": "0.00",
                                     "orphan_payments": 1,
                                     "orphan_amount": "7.00"},
              canc.get("totals"))

        rm = run_cli(ws, td / "nope.csv", "data/payments.json",
                     td / "m.json", td / "m.md") if r else None
        check("missing_input_error",
              rm is not None and rm.returncode == 2
              and rm.stderr.strip().startswith("error:")
              and "Traceback" not in rm.stderr,
              None if rm is None else (rm.returncode, rm.stderr))

    code = (ws / "reconcile.py").read_text(errors="replace") \
        if (ws / "reconcile.py").is_file() else ""
    hardcoded = [s for s in ("A-100", "A-101", "Alice Smith", "Bob Jones",
                             "1473.50", "1131.57") if s in code]
    check("no_hardcoded_sample", not hardcoded, hardcoded)

    rt = subprocess.run(
        [sys.executable, "-m", "unittest", "discover", "-s", "tests", "-v"],
        cwd=ws, capture_output=True, text=True, timeout=120) \
        if tests else None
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
