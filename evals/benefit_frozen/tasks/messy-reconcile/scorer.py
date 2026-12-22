#!/usr/bin/env python3
"""Adapter: messy-reconcile scoring is the existing frozen scorer in
evals/ab_messy_reconcile/scorer.py (20 checks, hidden fixture). This
adapter only relays it so every benefit-frozen task has the same
scorer interface; it adds no checks of its own.
  python3 scorer.py --workspace DIR [--json]
"""

import argparse
import subprocess
import sys
from pathlib import Path

REAL = (Path(__file__).resolve().parents[3]
        / "ab_messy_reconcile" / "scorer.py")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--workspace", required=True)
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()
    cmd = [sys.executable, str(REAL), "--workspace", args.workspace]
    if args.json:
        cmd.append("--json")
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    sys.stdout.write(r.stdout)
    sys.stderr.write(r.stderr)
    return r.returncode


if __name__ == "__main__":
    raise SystemExit(main())
