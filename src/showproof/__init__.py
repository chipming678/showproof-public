"""showproof — visual proof-of-done for AI agents.

"Done isn't done until there's a receipt."

Core API:
    from showproof.claim import load_claim, Claim, ClaimError
    from showproof.checks import run_check, run_checks, CheckResult

    claim = load_claim("claim.json")          # or claim.yaml
    results = run_checks(claim, bundle_dir="evidence/")
    verdict = "PASS" if all(r.passed for r in results) else "FAIL"

Claim format (JSON or YAML):
    {
      "task": "Build the landing page",
      "claim": "Page renders with hero + CTA",
      "checks": [
        {"type": "file", "path": "dist/index.html", "contains": "Get started"},
        {"type": "command", "command": "npm test", "expect_exit": 0},
        {"type": "screenshot", "path": "shot.png", "min_width": 800,
         "not_blank": true},
        {"type": "video", "path": "demo.mp4", "min_duration": 5},
        {"type": "url", "url": "http://localhost:3000", "contains": "Hero"},
        {"type": "json", "path": "out.json", "key": "status", "equals": "ok"},
        {"type": "text", "path": "README.md", "regex": "^# "}
      ]
    }

Check types: file, command, git, image, screenshot, video,
video-score, diff, audio, url, json, text, document, data,
archive.
Every check returns a CheckResult(passed, type, name, evidence, failures)
where evidence is a JSON-serializable dict of what was actually observed.
"""
import importlib as _importlib

__version__ = "0.3.0"

# Public names are loaded lazily (PEP 562): `import showproof` and
# `from showproof import __version__` must stay cheap, because every CLI
# invocation (--help, --version, completions, doctor) goes through this
# package. Eagerly importing checks/explain/fix here pulled in
# urllib.request, dataclasses, etc. before argparse even ran.
_LAZY = {
    "render_badge": "badge",
    "display_path": "report",
    "redact_paths": "report",
    "redact_text": "report",
    "Claim": "claim",
    "ClaimError": "claim",
    "load_claim": "claim",
    "parse_claim": "claim",
    "CheckResult": "checks",
    "run_check": "checks",
    "run_checks": "checks",
    "CHECK_TYPES": "checks",
    "explain_claim": "explain",
    "explain_text": "explain",
    "lint_claim": "explain",
    "lint_text": "explain",
    "lint_next_action": "explain",
    "interrogate_claim": "interrogate",
    "format_interrogate": "interrogate",
    "interrogate_next_action": "interrogate",
    "fix_claim": "fix",
    "format_fix_report": "fix",
    "read_history": "history",
    "analyze_trend": "history",
    "format_trend": "history",
    "CompareError": "compare",
    "load_receipt": "compare",
    "compare_receipts": "compare",
    "compare_gate": "compare",
    "format_compare": "compare",
    "proof_strength": "strength",
    "requirements_coverage": "requirements",
    "next_best_check": "strength",
    "environment_fingerprint": "fingerprint",
    "strength_gate": "strength",
    "scaffold_from_artifact": "scaffold",
    "ScaffoldError": "scaffold",
    "seal_entry": "chain",
    "verify_entries": "chain",
    "verify_history_file": "chain",
    "format_chain_report": "chain",
}


def __getattr__(name):
    module_name = _LAZY.get(name)
    if module_name is None:
        raise AttributeError(
            f"module {__name__!r} has no attribute {name!r}")
    value = getattr(_importlib.import_module(f".{module_name}", __name__),
                    name)
    globals()[name] = value  # cache: later lookups skip __getattr__
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))

__all__ = [
    "Claim",
    "ClaimError",
    "load_claim",
    "parse_claim",
    "CheckResult",
    "run_check",
    "run_checks",
    "CHECK_TYPES",
    "render_badge",
    "display_path",
    "redact_paths",
    "redact_text",
    "read_history",
    "analyze_trend",
    "format_trend",
    "CompareError",
    "load_receipt",
    "compare_receipts",
    "compare_gate",
    "format_compare",
    "explain_claim",
    "explain_text",
    "lint_claim",
    "lint_text",
    "lint_next_action",
    "interrogate_claim",
    "format_interrogate",
    "interrogate_next_action",
    "proof_strength",
    "requirements_coverage",
    "next_best_check",
    "environment_fingerprint",
    "strength_gate",
    "scaffold_from_artifact",
    "ScaffoldError",
    "seal_entry",
    "verify_entries",
    "verify_history_file",
    "format_chain_report",
    "fix_claim",
    "format_fix_report",
    "__version__",
]
