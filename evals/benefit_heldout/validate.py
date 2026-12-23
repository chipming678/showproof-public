#!/usr/bin/env python3
"""Pre-freeze / pre-launch validation for the held-out tasks.

Checks, without any model call:
- registry shape: 4 tasks, unique ids, checks/max_turns sane,
  seed/task/scorer/reference paths exist, locked files in seed;
- held-out disjointness: no task id shared with the tuned
  evals/benefit_frozen registry, and no held-out task id or
  fixture string appears in skills/showproof/ (contamination);
- every hidden scorer passes its reference 100% (and the check
  count matches the registry), scores near-zero on an empty
  workspace, does not pass a seed-only workspace, and does not
  crash on a broken-tool workspace;
- freeze manifest matches the tree (freeze.py --check).

  python3 evals/benefit_heldout/validate.py [--skip-scorers]
"""

import argparse
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]

# Strings that would prove the skill was tuned to these tasks.
CONTAMINATION = ["cron-next", "cron_next", "inventory-snapshot",
                 "release-notes", "build_notes", "html-audit",
                 "SKU-100", "CH-9"]


def registry():
    return json.loads((HERE / "tasks.json").read_text())


def score(task, workspace):
    scorer = (HERE / task["scorer"]).resolve()
    r = subprocess.run(
        [sys.executable, str(scorer), "--workspace",
         str(workspace), "--json"], capture_output=True,
        text=True, timeout=600)
    try:
        return r.returncode, json.loads(r.stdout)
    except Exception:
        return r.returncode, None


def problems(skip_scorers=False):
    found = []
    tasks = registry()["tasks"]
    if len(tasks) != 4:
        found.append(f"expected 4 tasks, got {len(tasks)}")
    ids = [t["id"] for t in tasks]
    if len(set(ids)) != len(ids):
        found.append(f"duplicate task ids: {ids}")
    tuned = json.loads((REPO / "evals" / "benefit_frozen" /
                        "tasks.json").read_text())["tasks"]
    overlap = set(ids) & {t["id"] for t in tuned}
    if overlap:
        found.append(f"held-out ids overlap tuned tasks: {overlap}")
    skill_text = ""
    for path in sorted((REPO / "skills" / "showproof").rglob("*")):
        if path.is_file():
            skill_text += path.read_text(errors="replace")
    for needle in CONTAMINATION:
        if needle in skill_text:
            found.append(f"skill mentions held-out fixture: {needle}")
    for task in tasks:
        for key in ("task", "scorer"):
            if not (HERE / task[key]).is_file():
                found.append(f"{task['id']}: missing {task[key]}")
        for key in ("seed", "reference"):
            if not (HERE / task[key]).is_dir():
                found.append(f"{task['id']}: missing {task[key]}")
        seed = (HERE / task["seed"]).resolve()
        for locked in task["locked_seed_files"]:
            if not (seed / locked).is_file():
                found.append(f"{task['id']}: locked seed file "
                             f"missing: {locked}")
        if task["checks"] < 10 or not 8 <= task["max_turns"] <= 16:
            found.append(f"{task['id']}: implausible checks/turns")
    if skip_scorers:
        return found
    with tempfile.TemporaryDirectory() as td:
        td = Path(td)
        empty = td / "empty"
        empty.mkdir()
        broken = td / "broken"
        (broken / "tests").mkdir(parents=True)
        for name in ("cron_next.py", "snapshot.py",
                     "build_notes.py", "audit.py"):
            (broken / name).write_text("raise SystemExit(3)\n")
        (broken / "tests" / "test_x.py").write_text(
            "import unittest\nclass T(unittest.TestCase):\n"
            "    def test_x(self):\n        pass\n")
        for task in tasks:
            reference = (HERE / task["reference"]).resolve()
            code, result = score(task, reference)
            if (code != 0 or result is None
                    or result["passed"] != result["total"]
                    or result["total"] != task["checks"]):
                found.append(f"{task['id']}: reference not 100% "
                             f"({code}, {result})")
            for label, workspace in (("empty", empty),
                                     ("broken", broken)):
                code, result = score(task, workspace)
                if result is None or code != 1 \
                        or result["passed"] > 1:
                    found.append(f"{task['id']}: {label} workspace "
                                 f"scored {code}, {result}")
            seed_ws = td / f"seed-{task['id']}"
            shutil.copytree((HERE / task["seed"]).resolve(), seed_ws)
            code, result = score(task, seed_ws)
            if result is None or code != 1 \
                    or result["passed"] >= result["total"]:
                found.append(f"{task['id']}: seed-only workspace "
                             f"scored {code}, {result}")
    return found


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-scorers", action="store_true")
    args = ap.parse_args()
    found = problems(skip_scorers=args.skip_scorers)
    freeze = subprocess.run(
        [sys.executable, str(HERE / "freeze.py"), "--check"],
        capture_output=True, text=True, timeout=120)
    if freeze.returncode != 0:
        found.append("freeze check failed: "
                     + (freeze.stdout + freeze.stderr).strip())
    if found:
        print("VALIDATION FAILED", file=sys.stderr)
        for problem in found:
            print(f"  {problem}", file=sys.stderr)
        return 1
    print("held-out validation ok: 4 tasks, scorers pass "
          "reference / fail empty+seed+broken, no skill "
          "contamination, freeze matches")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
