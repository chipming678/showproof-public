import subprocess
import sys
import unittest


def run(expr, start):
    return subprocess.run([sys.executable, "cron_next.py", expr, start],
                          capture_output=True, text=True, timeout=60)


class ExtraTests(unittest.TestCase):
    def test_dom_dow_or_rule(self):
        # 2026-06-15 is a Monday; dom=20 OR dow=SAT -> Sat 2026-06-20
        # is both; earlier Saturday is 2026-06-20? Mondays: dom rule
        # fires 20th, dow rule fires Saturdays 20th/27th.
        r = run("0 0 20 * SAT", "2026-06-15T00:00")
        self.assertEqual(r.stdout.strip(), "2026-06-20T00:00")

    def test_sunday_as_seven(self):
        r = run("0 12 * * 7", "2026-06-15T00:00")
        self.assertEqual(r.stdout.strip(), "2026-06-21T12:00")

    def test_impossible_date_errors(self):
        r = run("0 0 30 2 *", "2026-01-01T00:00")
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.startswith("error:"))


if __name__ == "__main__":
    unittest.main()
