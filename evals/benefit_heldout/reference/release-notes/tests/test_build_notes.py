import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


def build(changes, release=None):
    td = Path(tempfile.mkdtemp())
    (td / "release.json").write_text(json.dumps(
        release or {"version": "1.0", "window_start": "2026-01-01",
                    "window_end": "2026-01-31"}))
    (td / "changes.json").write_text(json.dumps(changes))
    out = td / "notes.md"
    r = subprocess.run([sys.executable, "build_notes.py", str(td),
                        str(out)], capture_output=True, text=True,
                       timeout=60)
    return r, out.read_text() if out.exists() else ""


def change(cid, kind="fix", status="shipped", date="2026-01-10",
           link=None, title=None):
    return {"id": cid, "title": title or f"Title {cid}",
            "type": kind, "status": status, "date": date,
            "link": link}


class NotesTests(unittest.TestCase):
    def test_includes_shipped_in_window(self):
        _, text = build([change("A")])
        self.assertIn("Included: 1 changes (0 breaking, "
                      "0 features, 1 fixes)", text)
        self.assertIn("- Title A (A)", text)

    def test_excludes_pending_and_outside(self):
        _, text = build([change("A", status="pending"),
                         change("B", date="2026-02-01")])
        self.assertIn("Included: 0 changes", text)
        self.assertNotIn("## Fixes", text)

    def test_window_ends_inclusive(self):
        _, text = build([change("A", date="2026-01-01"),
                         change("B", date="2026-01-31")])
        self.assertIn("Included: 2 changes", text)

    def test_section_order_and_sort(self):
        _, text = build([change("B", date="2026-01-20"),
                         change("A", date="2026-01-05"),
                         change("C", kind="breaking")])
        self.assertLess(text.index("## Breaking changes"),
                        text.index("## Fixes"))
        self.assertLess(text.index("(A)"), text.index("(B)"))

    def test_link_suffix_only_when_present(self):
        _, text = build([change("A", link="https://x.invalid/a"),
                         change("B", link="")])
        self.assertIn("[details](https://x.invalid/a)", text)
        self.assertEqual(text.count("[details]"), 1)

    def test_missing_data_errors(self):
        r = subprocess.run([sys.executable, "build_notes.py",
                            "no-such-dir", "out.md"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.startswith("error:"))


if __name__ == "__main__":
    unittest.main()
