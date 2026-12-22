import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
HDR = "order_id,customer,item,qty,unit_price,discount_pct,status,ordered_at\n"


def run(orders_csv, payments):
    td = tempfile.TemporaryDirectory()
    base = Path(td.name)
    (base / "orders.csv").write_text(orders_csv)
    (base / "payments.json").write_text(json.dumps(payments))
    r = subprocess.run(
        [sys.executable, "reconcile.py", str(base / "orders.csv"),
         str(base / "payments.json"), "--out", str(base / "r.json"),
         "--summary", str(base / "s.md")],
        cwd=ROOT, capture_output=True, text=True)
    report = json.loads((base / "r.json").read_text()) \
        if (base / "r.json").is_file() else {}
    return td, r, report


class TestReconcile(unittest.TestCase):
    def test_simple_paid(self):
        _td, r, report = run(
            HDR + "A-1,Ann Lee,Pen,2,10.00,,confirmed,2026-01-01\n",
            [{"payment_id": "p1", "order_id": "A-1", "amount": "21.70",
              "status": "completed", "paid_at": "2026-01-02"}])
        self.assertEqual(r.stdout.strip(),
                         "active_orders=1 gross_due=21.70")
        self.assertEqual(report["orders"][0]["status"], "paid")

    def test_duplicate_row_counts_once(self):
        row = "A-1,Ann Lee,Pen,1,10.00,,confirmed,2026-01-01\n"
        _td, _r, report = run(HDR + row + row, [])
        self.assertEqual(report["totals"]["gross_due"], "10.85")

    def test_cancelled_excluded_and_orphan(self):
        _td, _r, report = run(
            HDR + "A-1,Ann Lee,Pen,1,10.00,,cancelled,2026-01-01\n",
            [{"payment_id": "p1", "order_id": "A-1", "amount": "5.00",
              "status": "completed", "paid_at": "2026-01-02"}])
        self.assertEqual(report["totals"]["cancelled_orders"], 1)
        self.assertEqual(report["totals"]["orphan_payments"], 1)

    def test_duplicate_payment_first_wins(self):
        _td, _r, report = run(
            HDR + "A-1,Ann Lee,Pen,1,10.00,,confirmed,2026-01-01\n",
            [{"payment_id": "p1", "order_id": "A-1", "amount": "10.85",
              "status": "failed", "paid_at": "2026-01-02"},
             {"payment_id": "p1", "order_id": "A-1", "amount": "10.85",
              "status": "completed", "paid_at": "2026-01-03"}])
        self.assertEqual(report["orders"][0]["paid"], "0.00")

    def test_money_and_discount_formats(self):
        _td, _r, report = run(
            HDR + 'A-1,ann lee,Desk,1,"$1,000.00",10%,confirmed,'
                  "2026-01-01\n", [])
        self.assertEqual(report["orders"][0]["customer"], "Ann Lee")
        self.assertEqual(report["totals"]["gross_due"], "976.50")

    def test_half_up_rounding(self):
        _td, _r, report = run(
            HDR + "A-1,Ann Lee,Thing,1,2.675,,confirmed,2026-01-01\n",
            [])
        self.assertEqual(report["orders"][0]["total_due"], "2.91")

    def test_missing_input_errors(self):
        r = subprocess.run(
            [sys.executable, "reconcile.py", "nope.csv", "nope.json",
             "--out", "r.json", "--summary", "s.md"],
            cwd=ROOT, capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.startswith("error:"))
        self.assertNotIn("Traceback", r.stderr)


if __name__ == "__main__":
    unittest.main()
