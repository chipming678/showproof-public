#!/usr/bin/env python3
"""Inventory snapshot from a catalog and a JSONL event log."""
import json
import sys
from datetime import datetime
from pathlib import Path

TYPES = {"receive", "ship", "damage", "return"}


def valid_event(obj):
    if not isinstance(obj, dict):
        return False
    if not all(k in obj for k in
               ("event_id", "ts", "sku", "type", "qty")):
        return False
    if obj["type"] not in TYPES:
        return False
    qty = obj["qty"]
    if not isinstance(qty, int) or isinstance(qty, bool) or qty <= 0:
        return False
    try:
        datetime.strptime(obj["ts"], "%Y-%m-%dT%H:%M:%S")
    except (ValueError, TypeError):
        return False
    return True


def main(argv):
    if len(argv) != 4:
        print("error: usage: snapshot.py EVENTS CATALOG OUT",
              file=sys.stderr)
        return 2
    events_path, catalog_path, out_path = argv[1:4]
    try:
        catalog = json.loads(Path(catalog_path).read_text())
        lines = Path(events_path).read_text().splitlines()
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    ignored = {"duplicate_events": 0, "unknown_events": 0,
               "invalid_events": 0}
    seen_ids = set()
    events = []
    for line in lines:
        if not line.strip():
            continue
        try:
            obj = json.loads(line)
        except ValueError:
            ignored["invalid_events"] += 1
            continue
        event_id = obj.get("event_id") if isinstance(obj, dict) \
            else None
        if event_id is not None and event_id in seen_ids:
            ignored["duplicate_events"] += 1
            continue
        if event_id is not None:
            seen_ids.add(event_id)
        if not valid_event(obj):
            ignored["invalid_events"] += 1
            continue
        if obj["sku"] not in catalog:
            ignored["unknown_events"] += 1
            continue
        events.append(obj)
    stats = {sku: {"sku": sku, "name": info["name"], "on_hand": 0,
                   "reorder": False, "received": 0, "shipped": 0,
                   "damaged": 0, "returned": 0, "shortfall": 0}
             for sku, info in catalog.items()}
    for event in sorted(events,
                        key=lambda e: (e["ts"], str(e["event_id"]))):
        row = stats[event["sku"]]
        qty = event["qty"]
        if event["type"] == "receive":
            row["on_hand"] += qty
            row["received"] += qty
        elif event["type"] == "return":
            row["on_hand"] += qty
            row["returned"] += qty
        else:
            removed = min(qty, row["on_hand"])
            row["on_hand"] -= removed
            row["shortfall"] += qty - removed
            key = "shipped" if event["type"] == "ship" else "damaged"
            row[key] += removed
    skus = [stats[sku] for sku in sorted(stats)]
    for row in skus:
        row["reorder"] = row["on_hand"] < \
            catalog[row["sku"]]["reorder_below"]
    totals = {k: sum(r[k] for r in skus) for k in
              ("on_hand", "received", "shipped", "damaged",
               "returned", "shortfall")}
    result = {"skus": skus, "totals": totals, "ignored": ignored}
    Path(out_path).write_text(
        json.dumps(result, indent=2, sort_keys=False) + "\n")
    print(f"skus={len(skus)} on_hand={totals['on_hand']} "
          f"ignored={sum(ignored.values())}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
