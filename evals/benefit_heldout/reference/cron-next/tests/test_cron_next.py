import subprocess
import sys
import unittest


def run(expr, start):
    return subprocess.run(
        [sys.executable, "cron_next.py", expr, start],
        capture_output=True, text=True, timeout=60)


class CronNextVisibleTests(unittest.TestCase):
    def test_weekday_morning_strictly_after(self):
        r = run("0 9 * * MON-FRI", "2026-12-23T09:00")
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(r.stdout.strip(), "2026-12-24T09:00")

    def test_twice_a_month(self):
        r = run("30 4 1,15 * *", "2026-01-01T04:30")
        self.assertEqual(r.stdout.strip(), "2026-01-15T04:30")

    def test_leap_day(self):
        r = run("0 0 29 2 *", "2027-03-01T00:00")
        self.assertEqual(r.stdout.strip(), "2028-02-29T00:00")

    def test_every_minute(self):
        r = run("* * * * *", "2026-06-15T12:00")
        self.assertEqual(r.stdout.strip(), "2026-06-15T12:01")

    def test_step(self):
        r = run("*/20 * * * *", "2026-06-15T12:07")
        self.assertEqual(r.stdout.strip(), "2026-06-15T12:20")

    def test_invalid_expression(self):
        r = run("61 * * * *", "2026-06-15T12:00")
        self.assertEqual(r.returncode, 2)
        self.assertTrue(r.stderr.strip().startswith("error:"))


if __name__ == "__main__":
    unittest.main()
