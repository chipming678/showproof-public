"""Loop-13 docs-consistency tests: README/docs/skill vs the real CLI.

Fresh-eyes pass found docs that had drifted from the engine (a command
example asserting on the wrong stream, `sha256` advice for check types
that reject the field, a stale git-clean trap, screenshot status
defaults). These tests pin the mechanical parts so drift fails loudly:
check-type count and coverage, subcommand coverage, relative links,
JSON claim examples that must validate, and claim-format field tables
covering every field the engine accepts.

Run: pytest tests/test_loop13_docs.py OR python3 tests/test_loop13_docs.py
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import CHECK_TYPES, _FIELDS, parse_claim  # noqa: E402
from showproof.cli import build_parser  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
DOCS = ["README.md", "docs/claim-format.md", "docs/faq.md",
        "docs/integrations.md", "docs/completions.md", "docs/chain.md",
        "docs/scaffold.md", "skills/showproof/SKILL.md"]


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        text = fh.read()
    if rel == "skills/showproof/SKILL.md":
        # Skill split: core + per-task recipes; pins read the bundle.
        import glob as _glob
        for _f in sorted(_glob.glob(os.path.join(
                ROOT, "skills/showproof/recipes/*.md"))):
            with open(_f, encoding="utf-8") as fh:
                text += "\n" + fh.read()
    return text


def test_check_type_count_and_coverage():
    readme = _read("README.md")
    claim_format = _read("docs/claim-format.md")
    for text in (readme, claim_format):
        assert f"{len(CHECK_TYPES)} check types" in text
    for ctype in CHECK_TYPES:
        assert f"| `{ctype}` |" in readme, f"README table missing {ctype}"
        assert f"\n## `{ctype}`\n" in claim_format, \
            f"claim-format missing section {ctype}"


def test_every_subcommand_documented_in_readme():
    readme = _read("README.md")
    subparsers = [a for a in build_parser()._actions
                  if a.__class__.__name__ == "_SubParsersAction"][0]
    for name in subparsers.choices:
        assert f"showproof {name}" in readme, f"README missing {name}"


def test_relative_links_resolve():
    for rel in DOCS:
        text = re.sub(r"```.*?```", "", _read(rel), flags=re.S)
        for url in re.findall(r"!?\[[^\]]*\]\(([^)]+)\)", text):
            url = url.split()[0].strip("<>")
            if re.match(r"^(https?://|mailto:)", url):
                continue
            path = url.partition("#")[0]
            if not path:
                continue
            target = os.path.normpath(
                os.path.join(ROOT, os.path.dirname(rel), path))
            assert os.path.exists(target), f"{rel}: broken link {url}"


def test_json_claim_examples_validate():
    for rel in DOCS:
        for block in re.findall(r"```json\n(.*?)```", _read(rel), re.S):
            obj = json.loads(block)  # every json fence must parse
            if isinstance(obj, dict) and "checks" in obj:
                claim = obj
            elif isinstance(obj, dict) and "type" in obj:
                claim = {"checks": [obj]}
            else:
                continue
            if "include" in claim:
                continue  # include needs a claim file to resolve against
            parse_claim(claim)  # raises on unknown fields / bad values


def test_claim_format_documents_every_field():
    text = _read("docs/claim-format.md")
    sections = re.split(r"\n## `([a-z\-]+)`\n", text)
    by_type = {sections[i]: sections[i + 1]
               for i in range(1, len(sections), 2)}
    common = text.split("## Common check fields")[1].split("\n## ")[0]
    for ctype, fields in _FIELDS.items():
        body = by_type[ctype]
        for field in fields:
            assert f"`{field}`" in body or f"`{field}`" in common, \
                f"{ctype}.{field} undocumented in claim-format.md"


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except Exception as exc:
            failed += 1
            print(f"FAIL {name}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
