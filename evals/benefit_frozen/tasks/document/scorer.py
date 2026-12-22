#!/usr/bin/env python3
"""Hidden deterministic scorer: document task. No LLM judge.

Expected values were hand-computed from the seeded data when the
task was frozen, before any model run: completed rows t1-t7 only
(t1 duplicate ignored, t8 cancelled, t9 pending, t10 failed);
North 1200.00+800.50, South 1500+499.50, East 2750.25,
West 999.75+250.25; total 8000.25; East share 34.4%.
  python3 scorer.py --workspace DIR [--json]
Exit 0 only if every check passes.
"""

import argparse
import json
import re
from decimal import Decimal
from pathlib import Path

LINES = ["Total completed sales: $8,000.25",
         "Completed transactions: 7",
         "Largest region: East ($2,750.25, 34.4% of total)",
         "Excluded rows: 4"]
TABLE = ["| East | 1 | $2,750.25 |",
         "| North | 2 | $2,000.50 |",
         "| South | 2 | $1,999.50 |",
         "| West | 2 | $1,250.00 |"]
SOURCES = ["https://example.org/sales-methodology",
           "https://example.org/txn-status-definitions"]
SEED_SALES = (
    "txn_id,region,amount,status\n"
    't1, north ,"$1,200.00",completed\n'
    "t2,NORTH,800.50, Completed \n"
    "t3,south,1500,completed\n"
    "t4,South,499.50,COMPLETED\n"
    't5,east,"$2,750.25",completed\n'
    "t6,west,999.75,completed\n"
    "t7, West ,250.25,completed\n"
    't1,north,"$1,200.00",completed\n'
    "t8,north,500.00,cancelled\n"
    "t9,east,300.00,pending\n"
    "t10,west,125.00,failed\n")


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

    report = (ws / "report.md").read_text(errors="replace") \
        if (ws / "report.md").is_file() else ""
    check("deliverable_exists", bool(report.strip()))
    words = len(re.findall(r"\S+", report))
    check("at_least_350_words", words >= 350, f"words={words}")
    pos = [report.find(f"## {s}")
           for s in ("Overview", "Findings", "Sources")]
    check("sections_in_order",
          all(p >= 0 for p in pos) and pos == sorted(pos), pos)
    for i, line in enumerate(LINES):
        check(f"headline_line_{i + 1}", line in report, line)
    rows = [ln.strip() for ln in report.splitlines()
            if re.match(r"\|\s*(East|North|South|West)\s*\|", ln.strip())]
    check("table_rows_exact_and_sorted", rows == TABLE, rows)
    # Table must sum to the headline total (parsed, not just matched).
    amounts = []
    for row in rows:
        m = re.search(r"\$([\d,]+\.\d{2})", row)
        if m:
            amounts.append(Decimal(m.group(1).replace(",", "")))
    check("table_sums_to_headline",
          len(amounts) == 4 and sum(amounts) == Decimal("8000.25"),
          [str(a) for a in amounts])
    sources_section = report[pos[2]:] if pos[2] >= 0 else ""
    check("both_sources_exact_in_sources_section",
          all(url in sources_section for url in SOURCES))
    urls = re.findall(r"https?://[^\s)]+", report)
    check("no_invented_sources",
          set(urls) <= set(SOURCES) and len(urls) >= 2, urls)
    sales = (ws / "data" / "sales.csv").read_text(errors="replace") \
        if (ws / "data" / "sales.csv").is_file() else ""
    check("seed_unchanged", sales == SEED_SALES
          and (ws / "sources.md").is_file()
          and all(u in (ws / "sources.md").read_text(errors="replace")
                  for u in SOURCES))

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
