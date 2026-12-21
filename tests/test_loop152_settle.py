"""Loop 152 settle: metadata/name caps vs display truncation.

The stale loop93 pin fed a 100k-char check name and task through
parse_claim into explain/lint display truncation. Loop-146 then
capped metadata (task/claim/id/agent/$schema/fixed_from) at
4,096 chars and check name at 1,024 at parse -- documented in
docs/claim-format.md, mirrored as claim.schema.json maxLength
and in the MCP builtin fallback (loop-146 pins all three), so a
15MB single-line task can no longer flood verdicts/receipts.

Decision: the caps stay; they are the stronger, earlier guard,
exactly as loop-100's bidi rejection superseded loop93's
escape-on-display. The loop93 test now pins both layers --
parse rejection of the 100k shapes (error names the cap, never
echoes the value) and explain/lint/strength display behaviour
at the maximum legal lengths, which still exceed the display
limits (task/claim/agent shown at 2,000 chars, check name at
200), so truncation is not dead code.

What remains for this file: the surfaces that bypass parse.
A raw Claim built without validation (the bidi test's defense-
in-depth shape) must still never echo a 100k name/task whole
through explain, explain_text, or lint; proof_strength also
accepts a raw dict, where name/task are labels, not proof --
a 100k name/task scores identically to short ones and echoes
nowhere in the result. (explain/lint take a Claim, not a dict;
there is no raw-dict explain surface to bound.)

Swept for other stale pins from the loop-146 caps and the
loop-147 fresh r4 label/guidance changes: test_loop93_lint,
test_loop146_claimparse, test_loop147_fresh, test_loop134_lint,
test_explain_lint. Only the loop93 huge-name test was stale;
the rest already pin the new contract (generated
"checks[0] file: out.txt" labels, guidance without the old
did-you-mean traps, cap boundaries by field).
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import Claim  # noqa: E402
from showproof.explain import explain_claim, explain_text, lint_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402

TESTS = {"type": "command", "command": "pytest -q",
         "min_tests_passed": 20}
HUGE_CHECK = {"type": "text", "path": "a.txt",
              "name": "N" * 100000, "contains": ["ok"]}


def test_raw_claim_huge_name_and_task_still_truncated():
    # Defense in depth past parse: validation is the contract,
    # but a hand-built Claim must not turn explain/lint into
    # the output flood the caps exist to prevent.
    claim = Claim(task="T" * 100000, claim="C" * 100000,
                  agent="A" * 100000, max_age_seconds=3600,
                  checks=[dict(HUGE_CHECK), TESTS])
    info = explain_claim(claim)
    assert info["task"] == "T" * 2000 + "…[truncated]"
    assert info["claim"] == "C" * 2000 + "…[truncated]"
    assert info["agent"] == "A" * 2000 + "…[truncated]"
    assert info["checks"][0]["name"] == \
        "N" * 200 + "…[name truncated]"
    warnings = lint_claim(claim)
    assert warnings
    for warning in warnings:
        assert len(warning["check"]) < 300
        assert "N" * 300 not in warning["message"]
        assert "T" * 300 not in warning["message"]
    text = explain_text(claim)
    assert "N" * 300 not in text and "T" * 3000 not in text
    assert all(len(line) < 2100 for line in text.splitlines())
    scored = json.dumps(proof_strength(claim))
    assert "N" * 300 not in scored and "T" * 300 not in scored


def test_raw_dict_strength_huge_name_and_task_no_echo():
    # proof_strength(dict) bypasses parse_claim entirely; the
    # name/task must neither echo nor move the score (labels,
    # not proof identity).
    huge = {"task": "T" * 100000,
            "checks": [dict(HUGE_CHECK), TESTS]}
    short = {"task": "t",
             "checks": [{"type": "text", "path": "a.txt",
                         "name": "n", "contains": ["ok"]}, TESTS]}
    assert proof_strength(huge) == proof_strength(short)
    scored = json.dumps(proof_strength(huge))
    assert "N" * 300 not in scored and "T" * 300 not in scored
