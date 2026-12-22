"""Pins gaps from another coding agent (Windows) blind test, Dec 19.

Task-only claim, README-only consistent_values, check without
--min-strength 80, hand-written fallback when tool missing, and
python/python3 mixing on Windows must stay fixed in the skill.
"""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")
SKILL = os.path.join(ROOT, "skills/showproof")


def _flat(*parts):
    with open(os.path.join(SKILL, *parts), encoding="utf-8") as fh:
        return re.sub(r"\s+", " ", fh.read())


class OtherAgentGaps(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.core = _flat("SKILL.md")
        cls.workflow = _flat("recipes", "workflow.md")
        cls.document = _flat("recipes", "document.md")

    def test_both_task_and_claim_fields(self):
        self.assertIn("BOTH `task`", self.core)
        self.assertIn("AND `claim`", self.core)
        self.assertIn("`task`-only = incomplete", self.core)

    def test_min_strength_80_default_check(self):
        self.assertIn(
            "prove claim.json --bundle evidence/",
            self.core)
        self.assertIn("gate 80 default", self.core)
        self.assertIn("`--min-strength 80` always on the final check",
                      self.core)

    def test_consistent_values_not_readme_only(self):
        self.assertIn("README-only proves nothing",
                      self.core)
        self.assertIn("single-file entry", self.document)
        self.assertIn("derived recount", self.document)

    def test_bundled_wheel_before_claim(self):
        self.assertIn("install BEFORE any claim", self.core)
        self.assertIn("pip install --no-index", self.core)
        self.assertIn("never licences hand-written fallback",
                      self.core)
        self.assertIn("Bundled wheel", self.workflow)
        self.assertIn("before any claim", self.workflow)

    def test_windows_python_sticky(self):
        self.assertIn("py -3 --version", self.core)
        self.assertIn("Never mix `python`/`python3`/`py`", self.core)
        self.assertIn(r".venv\Scripts\showproof.exe", self.workflow)


if __name__ == "__main__":
    unittest.main()
