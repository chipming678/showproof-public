"""Pin: skill claim examples obey the core SKILL.md field rule.

SKILL.md requires BOTH top-level `task` AND `claim` (a task-only
draft is incomplete), but the recipe claim examples shipped with
only one of the two, so an agent copying an example produced the
incomplete shape the core forbids. Every fenced JSON example in
SKILL.md + recipes must parse against the real claim schema, and
whole-claim examples must carry both fields, non-empty. Templates
must do the same.
"""
import copy
import glob
import json
import os
import re
import unittest

from showproof.claim import parse_claim
from showproof.templates import get_template

ROOT = os.path.join(os.path.dirname(__file__), "..")
SKILL = os.path.join(ROOT, "skills", "showproof")


def _json_examples():
    paths = [os.path.join(SKILL, "SKILL.md")] + sorted(
        glob.glob(os.path.join(SKILL, "recipes", "*.md")))
    for path in paths:
        with open(path, encoding="utf-8") as fh:
            text = fh.read()
        for match in re.finditer(r"```json\n(.*?)```", text, re.S):
            line = text[:match.start()].count("\n") + 1
            yield f"{os.path.basename(path)}:{line}", json.loads(
                match.group(1))


class SkillClaimExamples(unittest.TestCase):
    def test_examples_parse_and_carry_both_fields(self):
        seen_claims = 0
        for where, data in _json_examples():
            with self.subTest(where=where):
                if isinstance(data, dict) and "checks" in data:
                    seen_claims += 1
                    for field_name in ("task", "claim"):
                        self.assertIsInstance(
                            data.get(field_name), str,
                            f"{where}: whole-claim example missing "
                            f"{field_name!r} (SKILL.md requires BOTH)")
                        self.assertTrue(data[field_name].strip())
                    parse_claim(copy.deepcopy(data))
                elif isinstance(data, dict) and "type" in data:
                    # Single-check snippet: must be a valid check
                    # once wrapped in a both-fields claim.
                    parse_claim({"task": "t", "claim": "c",
                                 "checks": [copy.deepcopy(data)]})
                else:
                    self.fail(f"{where}: unrecognised JSON example "
                              f"shape {type(data).__name__}")
        # Guard against the extractor silently finding nothing.
        self.assertGreaterEqual(seen_claims, 5)

    def test_templates_carry_both_fields_and_parse(self):
        for name in ("code", "video", "web", "api", "document",
                     "data"):
            with self.subTest(template=name):
                template = get_template(name)
                self.assertTrue(template["task"].strip())
                self.assertTrue(template["claim"].strip())
                parse_claim(copy.deepcopy(template))


if __name__ == "__main__":
    unittest.main()
