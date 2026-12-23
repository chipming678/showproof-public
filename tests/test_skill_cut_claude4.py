"""Claude4 skill cut: handful of plain steps, no hard rule lost.

Core SKILL.md went 8997 -> 4639 bytes: 7 numbered steps a weak
model can follow top to bottom. Logic moved into `prove`
(claim.json default, lint->interrogate->check sequencing, gate
80, receipt, next:/STOP lines, missing-claim error names the
fix) and edge cases into recipes (workflow.md "Edge cases").

Quality gate = checklist diff: every hard rule from the old
core is listed below with phrases that must still exist in the
core, a recipe, or the prove code/help. Dropping a rule fails
here even if the byte budget passes.
"""
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SKILL = ROOT / "skills" / "showproof"
CORE = (SKILL / "SKILL.md").read_text(encoding="utf-8")
RECIPES = {p.name: p.read_text(encoding="utf-8")
           for p in sorted((SKILL / "recipes").glob("*.md"))}
CLI = (ROOT / "src" / "showproof" / "cli.py").read_text(
    encoding="utf-8")
ALL = CORE + "\n" + "\n".join(RECIPES.values()) + "\n" + CLI
FLAT = " ".join(ALL.split())
CORE_FLAT = " ".join(CORE.split())

# rule -> phrases (all must survive somewhere: core/recipe/prove)
RULES = {
    "no done without PASS receipt": [
        "No receipt = not done", "manual check is not evidence",
        "Planned is not run", "never invent a path"],
    "exit codes": ["Exit 1 = FAIL", "Exit 2 = fix",
                   "never a PASS"],
    "cost caps": ["under 3x", "never re-run an unchanged",
                  "3 prove runs total", "Same failure twice",
                  "max 2 each"],
    "one invocation": ["one exact invocation", "never mix",
                       "install before any claim",
                       "installs nothing"],
    "inspect and lock inputs": [
        "First turn", "read-only", "Missing input = stop",
        "lock-inputs", "SHOWPROOF_INPUT_LOCK", "sha256",
        "never re-lock"],
    "light route": ["tiny tested one-file", "Unsure = full",
                    "--light", "gate 50", "red/green",
                    "max_tests_skipped"],
    "map requirements": ["One check per requirement",
                         "not_proven", "PARTIAL is not done",
                         "exact named path"],
    "anchor": ["anchor", "independent evidence",
               "consistent_values", "README-only"],
    "one recipe": ["Exactly one task recipe", "never re-read",
                   "cap-exempt"],
    "build first prove last": ["Build the work", "prove last",
                               "reverse-engineered"],
    "claim skeleton": ["edit it in place", "REPLACE_ME",
                       "OPT-IN", "unknown field",
                       "forward slashes", "never guess"],
    "template routing": ["--suggest", "doctor",
                         "Template route stronger"],
    "prove sequencing": ["lint, then interrogate, then check",
                         "gate 80", "typed PASS is not a verdict",
                         "next:", "Never batch"],
    "interrogate blocks": ["Interrogate FAIL", "warn-cap",
                           "PASS never overrides",
                           "baseline FAIL"],
    "strength honesty": ["50-79", "moderate",
                         "never lower the gate",
                         "under 50 = weak"],
    "fix work not claim": ["fix the work, not the claim",
                           "Never weaken a check",
                           "delete the evidence bundle",
                           "print secrets"],
    "fresh evidence": ["Stale evidence", "never widen"],
    "secrets": ["secret-scan", "split-assembled",
                "never quote"],
    "git claim": ["contains_commit", "branch+clean",
                  ".gitignore"],
    "fence safe": ["fence-safe"],
    "stateful fresh dest": ["fresh dest"],
    "report receipt": ["Report the receipt",
                       "Receipt: PASS", "Receipt: FAIL",
                       "non-claims"],
    "auto-fix taste": ["measurable faults only", "never taste",
                       "never overwrite the original"],
    "relay and ram": ["env_fp", "Low RAM", "sharded"],
    "prove defaults in code": ["PROVE_MIN_STRENGTH = 80",
                               'default="claim.json"',
                               "no receipt, not done"],
}


def test_no_hard_rule_lost():
    missing = {rule: [p for p in phrases if p not in FLAT]
               for rule, phrases in RULES.items()}
    missing = {r: m for r, m in missing.items() if m}
    assert not missing, f"hard rules lost in cut: {missing}"


def test_core_is_handful_of_plain_steps():
    steps = re.findall(r"(?m)^(\d+)\. \*\*", CORE)
    assert steps == [str(i) for i in range(1, 8)], steps
    # Token budget: half the old core, ratcheted in token_budget.
    assert len(CORE.encode()) <= 4639
    # Weak-model readability: short lines, short sentences.
    body = CORE.split("---", 2)[-1]
    assert max(len(line) for line in body.splitlines()) <= 76
    sentences = [s for s in re.split(r"[.!?]\s", CORE_FLAT)
                 if len(s) > 30]
    assert sentences
    assert max(len(s.split()) for s in sentences) <= 32


def test_prove_defaults_claim_and_error_names_fix(tmp_path):
    env = dict(os.environ, PYTHONPATH=str(ROOT / "src"))
    proc = subprocess.run(
        [sys.executable, "-m", "showproof", "prove"],
        cwd=tmp_path, capture_output=True, text=True, env=env,
        timeout=60)
    assert proc.returncode == 2
    assert "claim.json: claim file not found" in proc.stderr
    assert "next: write the claim" in proc.stderr
    assert "no receipt, not done" in proc.stderr
    assert not (tmp_path / ".showproof" / "receipt.json").exists()
