"""Dec 22 auditability / cost-transparency docs pins.

docs/architecture.md is the code map an auditor starts from, so it
must not rot silently: every shipped module and check type stays
listed, the trust-boundary and safe-mode scope stays stated
(including "not a sandbox"), and the time/token section stays
honest about what is measured (check time) and what is not
(agent-side token cost; A/B token use unmeasured). These pins check
wording that carries a safety or honesty claim, not prose style.
Run: pytest tests/test_dec22_audit_docs.py
"""
import ast
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def test_every_module_and_check_type_is_in_the_map():
    arch = _read("docs/architecture.md")
    pkg = os.path.join(ROOT, "src", "showproof")
    for name in sorted(os.listdir(pkg)):
        if name.endswith(".py"):
            assert f"`{name}`" in arch, f"{name} missing from module map"
    tree = ast.parse(_read("src/showproof/checks.py"))
    types = None
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "CHECK_TYPES"
                for t in node.targets):
            types = ast.literal_eval(node.value)
    assert types, "CHECK_TYPES not found in checks.py"
    for ctype in types:
        assert f"`{ctype}`" in arch, f"check type {ctype} not in map"


def test_trust_boundaries_and_safe_mode_scope_stated():
    arch = _read("docs/architecture.md")
    for needle in (
        "A claim file is code",
        "a string runs through the shell, a list runs as argv",
        "never skipped, so they can never PASS",
        "public addresses only",
        "Not a sandbox",
        "single choke point",
        "toolpath.safe_which",
        "[SECURITY.md](../SECURITY.md)",
    ):
        assert needle in arch, needle


def test_time_and_token_cost_honesty_stated():
    arch = _read("docs/architecture.md")
    for needle in (
        "Check time is measured; task time is not",
        "sum of per-check times",
        "can\n  exceed wall-clock time",
        "Token cost is not measured by showproof",
        "makes no model call of its own",
        "always run",
        "token use was not measured",
        "support no\n  speedup or token-saving claim",
        "provider-reported",
    ):
        assert needle in arch, needle
    # The A/B doc itself keeps the same admission (owned elsewhere;
    # this only guards against the two docs drifting apart).
    assert "Token use was not measured" in _read("docs/ab-results.md")


def test_readme_points_at_architecture_cost_notes():
    readme = _read("README.md")
    assert "[docs/architecture.md](docs/architecture.md)" in readme
    assert "trust boundaries, safe mode, and time/token cost" in readme
