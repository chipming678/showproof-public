"""Dec 22 README trim pins.

README went 70,807 -> ~32k bytes: edge details moved to
docs/reference.md, A/B summary published as docs/ab-results.md,
clone lines carry the real public URL, light mode is mentioned
(strength-50 small fixes vs strength-80 full), and the
before/after example is the strong claim (94/100, run for real).
These pins keep the README from silently regrowing or losing the
pointers. Run: pytest tests/test_dec22_readme_trim.py
"""
import os

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
CLONE = "git clone https://github.com/chipming678/showproof-public.git"


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def test_readme_stays_trimmed_and_links_moved_docs():
    size = os.path.getsize(os.path.join(ROOT, "README.md"))
    assert size < 40000, f"README regrew to {size} bytes"
    readme = _read("README.md")
    for rel in ("docs/reference.md", "docs/ab-results.md"):
        assert f"]({rel})" in readme, rel
        assert os.path.isfile(os.path.join(ROOT, rel)), rel


def test_clone_lines_carry_real_public_url():
    for rel in ("README.md", "docs/install.md"):
        text = _read(rel)
        assert "<showproof-repo-url>" not in text, rel
        clones = [ln for ln in text.splitlines()
                  if ln.startswith("git clone")]
        assert clones, rel
        for line in clones:
            assert line.startswith(CLONE), (rel, line)


def test_light_mode_mentioned_with_both_bars():
    readme = _read("README.md")
    assert "check claim.json --light" in readme
    assert "strength-50" in readme
    assert "strength-80" in readme


def test_ab_results_honest_ties_and_losses():
    text = _read("docs/ab-results.md")
    for needle in ("tie", "25/26", "21/21", "strength 100",
                   "not measured", "slower"):
        assert needle in text, needle


def test_light_receipt_labelled_not_full_proof():
    # Both light designs agree: gate 50, labelled, not full proof.
    # README must not sell --light as merely a lower bar.
    readme = _read("README.md")
    assert "labelled light, not full proof" in readme
    assert "labels the receipt light" in readme


def _slug(heading):
    import re
    text = re.sub(r"<[^>]+>", "", heading).replace("`", "")
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    kept = [c for c in text.strip().lower()
            if c.isalnum() or c in " -_"]
    return "".join(kept).replace(" ", "-")


def _anchors(rel):
    seen, out, fenced = {}, set(), False
    for line in _read(rel).splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fenced = not fenced
            continue
        if fenced or not line.startswith("#"):
            continue
        slug = _slug(line.lstrip("#").strip())
        n = seen.get(slug, 0)
        seen[slug] = n + 1
        out.add(slug if n == 0 else f"{slug}-{n}")
    return out


def test_readme_and_docs_links_anchors_and_nav():
    import re
    docs = sorted(f for f in os.listdir(os.path.join(ROOT, "docs"))
                  if f.endswith(".md"))
    sources = ["README.md"] + [f"docs/{d}" for d in docs]
    cache = {}
    for rel in sources:
        fenced = False
        for line in _read(rel).splitlines():
            if line.lstrip().startswith(("```", "~~~")):
                fenced = not fenced
                continue
            if fenced:
                continue
            bare = re.sub(r"`[^`]*`", "", line)
            urls = re.findall(r"\]\(([^)\s]+)\)", bare)
            urls += re.findall(r'(?:href|src)="([^"]+)"', bare)
            for url in urls:
                if url.startswith(("http://", "https://", "mailto:")):
                    continue
                path, _, frag = url.partition("#")
                target = rel if not path else os.path.normpath(
                    os.path.join(os.path.dirname(rel), path))
                assert os.path.isfile(os.path.join(ROOT, target)), \
                    (rel, url)
                if frag and target.endswith(".md"):
                    if target not in cache:
                        cache[target] = _anchors(target)
                    assert frag in cache[target], (rel, url)
    for doc in docs:
        nav = [ln for ln in _read(f"docs/{doc}").splitlines()[:6]
               if ln.startswith("[← README]")]
        assert len(nav) == 1, doc
        assert "](../README.md)" in nav[0], doc
        for other in docs:
            if other == doc:
                assert f"]({other})" not in nav[0], (doc, other)
            else:
                assert f"]({other})" in nav[0], (doc, other)
