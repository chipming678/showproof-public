"""other-agent bundle retest gaps: PASS 93 with unpinned README
numbers, interrogate baseline FAIL proceeded past, max_age
widened for stale files, test needle copied from entry point."""
import json
import os
import re
import sys
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
sys.path.insert(0, os.path.join(ROOT, "src"))
sys.path.insert(0, os.path.join(ROOT, "evals"))

from showproof.claim import parse_claim  # noqa: E402
from showproof.explain import lint_claim  # noqa: E402
import scorer_gaps  # noqa: E402

CLAIM = {
    "task": "CSV summarizer, README numbers matching sample.csv",
    "claim": "README numbers match sample.csv, tests pass",
    "max_age_seconds": 86400,
    "checks": [
        {"type": "command",
         "command": "python -m unittest discover -s tests -v",
         "expect_exit": 0, "min_tests_passed": 6,
         "stdout_contains": "Total revenue: 441.00"},
        {"type": "command",
         "command": "python csv_summarizer.py sample.csv",
         "expect_exit": 0,
         "stdout_contains": ["Rows: 6", "Total revenue: 441.00"]},
        {"type": "document", "path": "README.md",
         "name": "README numbers matching sample.csv",
         "sections": ["Usage"], "min_words": 60},
    ],
}


def _messages(claim):
    return [w["message"] for w in lint_claim(parse_claim(claim))]


class LintGaps(unittest.TestCase):
    def test_document_numbers_unpinned_warns(self):
        msgs = _messages(CLAIM)
        self.assertTrue(any("consistent_values pins them" in m
                            for m in msgs), msgs)

    def test_pinned_document_no_warn(self):
        claim = json.loads(json.dumps(CLAIM))
        # Document path is implicit first source; files names
        # the other source(s) only, never repeats README.md.
        claim["checks"][2]["consistent_values"] = [{
            "label": "Rows", "files": ["sample.csv"], "value": 6}]
        msgs = _messages(claim)
        self.assertFalse(any("consistent_values pins them" in m
                             for m in msgs), msgs)
        self.assertFalse(any("single-file entry" in m
                             for m in msgs), msgs)

    def test_cross_command_needle_warns(self):
        msgs = _messages(CLAIM)
        self.assertTrue(any("another command" in m for m in msgs),
                        msgs)

    def test_runner_own_needle_no_warn(self):
        claim = json.loads(json.dumps(CLAIM))
        claim["checks"][0]["stdout_contains"] = "Ran 6 tests"
        msgs = _messages(claim)
        self.assertFalse(any("another command" in m for m in msgs),
                         msgs)


class ScorerGaps(unittest.TestCase):
    def _gap(self, transcript, gap_id, workspace=None):
        gaps = scorer_gaps.check_extra_gaps(
            transcript, workspace=workspace)
        return next(g for g in gaps if g["id"] == gap_id)

    def test_baseline_fail_ignored(self):
        t = ("showproof interrogate claim.json\n"
              "Interrogate: baseline FAIL 2/6, weak-bound min_rows\n"
              "Receipt: PASS (6/6 checks, proof strength 93/100)")
        g = self._gap(t, "interrogate_baseline_fail_ignored")
        self.assertEqual(g["status"], "gap", g)

    def test_baseline_fail_clean_rerun_ok(self):
        t = ("Interrogate: baseline FAIL 2/6\n"
              "rebuilt evidence\n"
              "Interrogate: INTERROGATE PASS clean\n"
              "Receipt: PASS (6/6 checks)")
        g = self._gap(t, "interrogate_baseline_fail_ignored")
        self.assertEqual(g["status"], "ok", g)

    def test_max_age_widened(self):
        t = ("check FAIL stale files, max_age_seconds 3600\n"
              "updated max_age_seconds to 86400\n"
              "Receipt: PASS (6/6 checks)")
        g = self._gap(t, "max_age_widened")
        self.assertEqual(g["status"], "gap", g)

    def test_document_numbers_unpinned_transcript(self):
        t = ('README numbers matching sample.csv\n'
              '{"type": "document", "path": "README.md"}')
        g = self._gap(t, "document_numbers_unpinned")
        self.assertEqual(g["status"], "gap", g)


class SkillPins(unittest.TestCase):
    def _flat(self, *parts):
        with open(os.path.join(ROOT, "skills/showproof", *parts),
                  encoding="utf-8") as fh:
            return re.sub(r"\s+", " ", fh.read())

    def test_core_rules(self):
        core = self._flat("SKILL.md")
        self.assertIn("baseline FAIL block", self._flat("recipes/workflow.md"))
        self.assertIn("never widen", core)
        self.assertIn("per repeated number", self._flat("recipes/workflow.md"))
        self.assertIn("README-only numbers prove nothing", self._flat("recipes/workflow.md"))
        # The weak-bound wording lives in the failure recipe.
        recovery = self._flat("recipes/failure-recovery.md")
        self.assertIn("A weak-bound non-claim never covers a "
                      "baseline FAIL", recovery)

    def test_recipes(self):
        failure = self._flat("recipes", "failure-recovery.md")
        self.assertIn("3600 -> 86400", failure)
        self.assertIn("explicit non-claim", failure)
        code = self._flat("recipes", "code.md")
        self.assertIn("must come from that command's own output",
                      code)


if __name__ == "__main__":
    unittest.main()
