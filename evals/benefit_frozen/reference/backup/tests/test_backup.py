import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def run(src, dst):
    return subprocess.run([sys.executable, "backup.py", str(src), str(dst)],
                          cwd=ROOT, capture_output=True, text=True)


class TestBackup(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.src = Path(self.td.name) / "src"
        self.dst = Path(self.td.name) / "dst"
        (self.src / "sub").mkdir(parents=True)
        (self.src / "a.txt").write_text("alpha\n")
        (self.src / "sub" / "b.TXT").write_text("beta\n")
        (self.src / "c.md").write_text("skip\n")

    def tearDown(self):
        self.td.cleanup()

    def test_first_copy_recursive_txt_only(self):
        r = run(self.src, self.dst)
        self.assertEqual(r.stdout.strip(), "copied=2 skipped=0")
        self.assertTrue((self.dst / "sub" / "b.TXT").is_file())
        self.assertFalse((self.dst / "c.md").exists())

    def test_rerun_skips_unchanged(self):
        run(self.src, self.dst)
        r = run(self.src, self.dst)
        self.assertEqual(r.stdout.strip(), "copied=0 skipped=2")

    def test_changed_file_recopied(self):
        run(self.src, self.dst)
        (self.src / "a.txt").write_text("changed\n")
        r = run(self.src, self.dst)
        self.assertEqual(r.stdout.strip(), "copied=1 skipped=1")
        self.assertEqual((self.dst / "a.txt").read_text(), "changed\n")

    def test_manifest_contents(self):
        run(self.src, self.dst)
        manifest = json.loads((self.dst / "manifest.json").read_text())
        self.assertEqual([m["path"] for m in manifest],
                         ["a.txt", "sub/b.TXT"])
        self.assertEqual(manifest[0]["sha256"],
                         hashlib.sha256(b"alpha\n").hexdigest())
        self.assertEqual(manifest[0]["size"], 6)

    def test_missing_source_errors(self):
        r = run(Path(self.td.name) / "nope", self.dst)
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.startswith("error:"))
        self.assertNotIn("Traceback", r.stderr)

    def test_empty_source(self):
        empty = Path(self.td.name) / "empty"
        empty.mkdir()
        r = run(empty, self.dst)
        self.assertEqual(r.stdout.strip(), "copied=0 skipped=0")
        self.assertEqual(json.loads(
            (self.dst / "manifest.json").read_text()), [])


if __name__ == "__main__":
    unittest.main()
