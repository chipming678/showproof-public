"""Loop-139 docs sweep round 5 pins.

Behaviour moved a lot since round 4 (archive structure, header
assertions, PWD scrub, init YAML, image polyglot/profile/trailing,
video subtitle/HDR/edit-list, audio 32kHz taste windows, data
credential labels, document altChunk/ToUnicode, web charset and
malformed headers, screenshot .png destination, CLI bundle-interior
refusals, strength gaming discounts, CI output guards, TAP
summaries). This pins the doc statements that sweep added or
corrected, plus the anchors it re-verified: 15 check types, six
templates (filled 91/100/95/91/80/87, untouched cap 49), demo
98, every copyable JSON claim example in scope parsing and
validating, anchors in the examples READMEs, and the fix-demo
captured output matching the current captions leg / strength.

Run: pytest tests/test_loop139_docs.py
"""
import glob
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import load_claim, parse_claim, proof_strength  # noqa: E402
from showproof.claim import CHECK_TYPES  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
SCOPE = (["README.md", "docs/claim-format.md",
          "docs/integrations.md", "CHANGELOG.md",
          "skills/showproof/SKILL.md", "examples/README.md"]
         + sorted(os.path.relpath(p, ROOT) for p in glob.glob(
             os.path.join(ROOT, "examples/*/README.md"))))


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


def test_counts_and_strength_anchors():
    assert len(CHECK_TYPES) == 15
    for rel in ("README.md", "docs/claim-format.md"):
        assert "15 check types" in _read(rel), rel
    assert list(TEMPLATE_NAMES) == ["code", "video", "web", "api",
                                    "document", "data"]
    assert "six templates" in _read("skills/showproof/SKILL.md")
    anchors = {"code": 91, "video": 100, "web": 98, "api": 91,
               "document": 80, "data": 87}
    for name, anchor in anchors.items():
        filled = json.loads(re.sub(
            r"REPLACE_ME[A-Z_]*", "a realistic filled value here",
            json.dumps(get_template(name))))
        assert proof_strength(filled)["score"] == anchor, name
        raw = proof_strength(get_template(name))
        assert raw["score"] == 49, name  # placeholder cap
    for rel in ("examples/demo/fake.claim.json",
                "examples/demo/real.claim.json"):
        claim = load_claim(os.path.join(ROOT, rel))
        assert proof_strength(claim)["score"] == 98, rel


def test_copyable_json_examples_parse_and_validate():
    for rel in SCOPE:
        if rel == "CHANGELOG.md":
            continue  # historical snippets, not copyable claims
        for block in re.findall(r"```json\n(.*?)```",
                                _read(rel), re.S):
            obj = json.loads(block)  # one object per fence
            if isinstance(obj, dict) and "checks" in obj:
                claim = obj
            elif isinstance(obj, dict) and "type" in obj:
                claim = {"checks": [obj]}
            else:
                continue
            if "include" in claim:
                continue
            parse_claim(claim)


def test_new_behaviour_named_where_users_look():
    readme = _read("README.md")
    for token in ("trailing/polyglot", "colour-profile",
                  "edit list", "32kHz", "malformed response header",
                  "altChunk", "ToUnicode", "credential-named",
                  "`.png`-named", "inside the `--bundle`",
                  "put reports beside the bundle"):
        assert token in readme, f"README missing {token}"
    claim_format = _read("docs/claim-format.md")
    for token in ("`PWD`/`OLDPWD` are not credentials",
                  "and TAP (prove -v, bats, pgTAP"):
        assert token in claim_format, f"claim-format missing {token}"
    integrations = _read("docs/integrations.md")
    for token in ("$GITHUB_OUTPUT", "fails closed", "autolink"):
        assert token in integrations, f"integrations missing {token}"
    skill = _read("skills/showproof/SKILL.md")
    # altChunk/ToUnicode: recipe trim (ceabb16) kept the generic
    # as-displayed rule in recipes/document.md; the named forms
    # stay pinned in README above and docs/claim-format.md.
    for token in (".yaml`/`.yml`", "trailing/polyglot", "32kHz",
                  "iso-8859-1` means windows-1252",
                  "edit-list presentation"):
        assert token in skill, f"SKILL.md missing {token}"
    # The speech-leg calibration denominator is the current total.
    assert "52/126" in _read("CHANGELOG.md")
    assert "52/114" not in _read("CHANGELOG.md")


def test_fix_demo_and_bundle_demo_current():
    for rel in ("examples/fix-demo/README.md",
                "examples/fix-demo/before.txt"):
        assert "longest-gap, loudness, captions" in _read(rel), rel
    for rel in ("examples/fix-demo/before.txt",
                "examples/fix-demo/after.txt"):
        assert "Proof strength: 60/100" in _read(rel), rel
    assert "source already 720x1280" in _read(
        "examples/fix-demo/README.md")
    assert "check-<index>/" in _read("examples/README.md")


def _slug(heading):
    heading = heading.strip().lower().replace("`", "")
    heading = re.sub(r"[^\w\- ]", "", heading)
    return heading.replace(" ", "-")


def test_scope_links_and_anchors_resolve():
    for rel in SCOPE:
        text = re.sub(r"```.*?```", "", _read(rel), flags=re.S)
        urls = re.findall(r"!?\[[^\]]*\]\(([^)]+)\)", text)
        urls += re.findall(r'<img src="([^"]+)"', text)
        for url in urls:
            url = url.split()[0].strip("<>")
            if re.match(r"^(https?://|mailto:)", url):
                continue
            path, _, frag = url.partition("#")
            target = os.path.normpath(os.path.join(
                ROOT, os.path.dirname(rel), path)) if path \
                else os.path.join(ROOT, rel)
            if path:
                assert os.path.exists(target), \
                    f"{rel}: broken link {url}"
            if frag and target.endswith(".md"):
                with open(target, encoding="utf-8") as fh:
                    headings = [_slug(m.group(1)) for m in
                                re.finditer(r"(?m)^#{1,6}\s+(.*)$",
                                            fh.read())]
                seen, slugs = {}, []
                for head in headings:
                    count = seen.get(head, 0)
                    slugs.append(head if count == 0
                                 else f"{head}-{count}")
                    seen[head] = count + 1
                assert frag in slugs, f"{rel}: broken anchor {url}"
