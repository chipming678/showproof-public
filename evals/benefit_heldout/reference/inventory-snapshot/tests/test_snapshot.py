import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


def run(events, catalog):
    td = tempfile.mkdtemp()
    Path(td, "events.jsonl").write_text(events)
    Path(td, "catalog.json").write_text(json.dumps(catalog))
    r = subprocess.run([sys.executable, "snapshot.py",
                        f"{td}/events.jsonl", f"{td}/catalog.json",
                        f"{td}/out.json"],
                       capture_output=True, text=True, timeout=60)
    out = json.loads(Path(td, "out.json").read_text()) \
        if r.returncode == 0 else None
    return r, out


CAT = {"A": {"name": "a", "reorder_below": 2}}


class SnapshotTests(unittest.TestCase):
    def test_receive_ship(self):
        r, out = run('{"event_id":"1","ts":"2026-01-01T00:00:00",'
                     '"sku":"A","type":"receive","qty":5}\n'
                     '{"event_id":"2","ts":"2026-01-02T00:00:00",'
                     '"sku":"A","type":"ship","qty":2}\n', CAT)
        self.assertEqual(out["skus"][0]["on_hand"], 3)
        self.assertEqual(r.stdout.strip(),
                         "skus=1 on_hand=3 ignored=0")

    def test_duplicate_ignored(self):
        line = ('{"event_id":"1","ts":"2026-01-01T00:00:00",'
                '"sku":"A","type":"receive","qty":5}\n')
        _, out = run(line + line, CAT)
        self.assertEqual(out["ignored"]["duplicate_events"], 1)
        self.assertEqual(out["skus"][0]["on_hand"], 5)

    def test_shortfall_floors_at_zero(self):
        _, out = run('{"event_id":"1","ts":"2026-01-01T00:00:00",'
                     '"sku":"A","type":"ship","qty":4}\n', CAT)
        self.assertEqual(out["skus"][0]["on_hand"], 0)
        self.assertEqual(out["skus"][0]["shortfall"], 4)

    def test_unknown_and_invalid(self):
        _, out = run('garbage\n{"event_id":"1",'
                     '"ts":"2026-01-01T00:00:00","sku":"Z",'
                     '"type":"receive","qty":1}\n', CAT)
        self.assertEqual(out["ignored"]["invalid_events"], 1)
        self.assertEqual(out["ignored"]["unknown_events"], 1)

    def test_reorder_flag(self):
        _, out = run("", CAT)
        self.assertTrue(out["skus"][0]["reorder"])

    def test_missing_input_errors(self):
        r = subprocess.run([sys.executable, "snapshot.py", "nope",
                            "nope", "out.json"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.startswith("error:"))


if __name__ == "__main__":
    unittest.main()
