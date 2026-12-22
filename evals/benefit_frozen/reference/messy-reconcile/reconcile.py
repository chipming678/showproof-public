#!/usr/bin/env python3
"""Messy order/payment reconciliation (reference implementation)."""

import argparse
import csv
import json
import sys
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

CENT = Decimal("0.01")
TAX_RATE = Decimal("0.085")


def money(value):
    return Decimal(str(value).strip().replace("$", "").replace(",", ""))


def fmt(value):
    return f"{value.quantize(CENT, rounding=ROUND_HALF_UP):.2f}"


def norm_customer(name):
    return " ".join(word.capitalize()
                    for word in str(name).split())


def parse_discount(raw):
    raw = str(raw or "").strip().rstrip("%").strip()
    return Decimal(raw) if raw else Decimal(0)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("orders")
    ap.add_argument("payments")
    ap.add_argument("--out", required=True)
    ap.add_argument("--summary", required=True)
    args = ap.parse_args(argv)
    for path in (args.orders, args.payments):
        if not Path(path).is_file():
            print(f"error: missing input file: {path}", file=sys.stderr)
            return 2

    orders = {}       # order_id -> {customer, subtotal}
    cancelled = set()
    seen_rows = set()
    with open(args.orders, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            if not row or not (row.get("order_id") or "").strip():
                continue
            order_id = row["order_id"].strip()
            customer = norm_customer(row["customer"])
            item = row["item"].strip().lower()
            qty = int(str(row["qty"]).strip())
            price = money(row["unit_price"])
            discount = parse_discount(row["discount_pct"])
            status = row["status"].strip().lower()
            key = (order_id, customer, item, qty, price, discount, status)
            if key in seen_rows:
                continue
            seen_rows.add(key)
            if status == "cancelled":
                cancelled.add(order_id)
                continue
            line_net = (qty * price * (100 - discount) / 100).quantize(
                CENT, rounding=ROUND_HALF_UP)
            entry = orders.setdefault(
                order_id, {"customer": customer, "subtotal": Decimal(0)})
            entry["subtotal"] += line_net
    # An order with any active row is active even if another row was
    # cancelled under the same id; cancelled counts distinct ids with
    # no active rows.
    cancelled -= set(orders)

    totals_due = {}
    for order_id, entry in orders.items():
        tax = (entry["subtotal"] * TAX_RATE).quantize(
            CENT, rounding=ROUND_HALF_UP)
        totals_due[order_id] = entry["subtotal"] + tax

    paid = {order_id: Decimal(0) for order_id in orders}
    orphan_count = 0
    orphan_amount = Decimal(0)
    seen_payments = set()
    payments = json.loads(Path(args.payments).read_text(encoding="utf-8"))
    for payment in payments:
        pid = payment["payment_id"]
        if pid in seen_payments:
            continue
        seen_payments.add(pid)
        if str(payment["status"]).strip().lower() != "completed":
            continue
        amount = money(payment["amount"])
        order_id = str(payment["order_id"]).strip()
        if order_id in paid:
            paid[order_id] += amount
        else:
            orphan_count += 1
            orphan_amount += amount

    order_rows = []
    for order_id in sorted(orders):
        due, got = totals_due[order_id], paid[order_id]
        if got == due:
            status = "paid"
        elif got > due:
            status = "overpaid"
        elif got > 0:
            status = "partial"
        else:
            status = "unpaid"
        order_rows.append({
            "order_id": order_id,
            "customer": orders[order_id]["customer"],
            "total_due": fmt(due), "paid": fmt(got),
            "balance": fmt(due - got), "status": status})

    gross = sum(totals_due.values(), Decimal(0))
    collected = sum(paid.values(), Decimal(0))
    totals = {"active_orders": len(orders),
              "cancelled_orders": len(cancelled),
              "gross_due": fmt(gross), "collected": fmt(collected),
              "outstanding": fmt(gross - collected),
              "orphan_payments": orphan_count,
              "orphan_amount": fmt(orphan_amount)}

    customers = {}
    for row in order_rows:
        entry = customers.setdefault(row["customer"], {
            "customer": row["customer"], "orders": 0,
            "due": Decimal(0), "paid": Decimal(0)})
        entry["orders"] += 1
        entry["due"] += Decimal(row["total_due"])
        entry["paid"] += Decimal(row["paid"])
    customer_rows = [{
        "customer": e["customer"], "orders": e["orders"],
        "due": fmt(e["due"]), "paid": fmt(e["paid"]),
        "balance": fmt(e["due"] - e["paid"])}
        for e in (customers[name] for name in sorted(customers))]

    report = {"orders": order_rows, "totals": totals,
              "customers": customer_rows}
    Path(args.out).write_text(json.dumps(report, indent=2) + "\n",
                              encoding="utf-8")
    summary = "\n".join([
        f"Active orders: {totals['active_orders']}",
        f"Cancelled orders: {totals['cancelled_orders']}",
        f"Gross due: ${totals['gross_due']}",
        f"Collected: ${totals['collected']}",
        f"Outstanding: ${totals['outstanding']}",
        f"Orphan payments: {orphan_count} (${totals['orphan_amount']})",
    ]) + "\n"
    Path(args.summary).write_text(summary, encoding="utf-8")
    print(f"active_orders={len(orders)} gross_due={totals['gross_due']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
