import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

CLEAN = ('<html lang="en"><head><title>T</title></head><body>'
         '<h1>Hi</h1><img src="a.png" alt="">'
         '<label for="e">E</label><input id="e" type="email">'
         '<a href="#e">go</a></body></html>')


def audit(html):
    td = Path(tempfile.mkdtemp())
    page = td / "page.html"
    page.write_text(html)
    r = subprocess.run([sys.executable, "audit.py", str(page)],
                       capture_output=True, text=True, timeout=60)
    return r, json.loads(r.stdout) if r.stdout else None


class AuditTests(unittest.TestCase):
    def test_clean_page(self):
        r, out = audit(CLEAN)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(out["total"], 0)

    def test_missing_lang_and_title(self):
        _, out = audit("<html><body><h1>x</h1></body></html>")
        self.assertEqual(out["counts"].get("missing-lang"), 1)
        self.assertEqual(out["counts"].get("missing-title"), 1)

    def test_duplicate_id_and_fragment(self):
        _, out = audit(CLEAN.replace(
            "</body>", '<p id="e">d</p><a href="#zz">z</a></body>'))
        self.assertEqual(out["counts"].get("duplicate-id"), 1)
        self.assertEqual(out["counts"].get("broken-fragment"), 1)

    def test_img_alt(self):
        _, out = audit(CLEAN.replace('alt=""', ""))
        self.assertEqual(out["counts"].get("img-missing-alt"), 1)

    def test_wrapped_and_aria_labels_ok(self):
        html = ('<html lang="en"><head><title>T</title></head><body>'
                '<label>Name <input type="text"></label>'
                '<input type="text" aria-label="Search">'
                '<input type="hidden"></body></html>')
        _, out = audit(html)
        self.assertEqual(out["total"], 0, out)

    def test_heading_skip(self):
        _, out = audit(CLEAN.replace("<h1>Hi</h1>",
                                     "<h1>Hi</h1><h3>Sub</h3>"))
        self.assertEqual(out["counts"].get("heading-skip"), 1)

    def test_missing_file_errors(self):
        r = subprocess.run([sys.executable, "audit.py", "nope.html"],
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.startswith("error:"))


if __name__ == "__main__":
    unittest.main()
