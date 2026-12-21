"""Public-readiness worker 3 (Dec 21): PyPI packaging dry-run.

Proven by building the real artifacts (setuptools 84.2.1 via
pip build isolation): wheel showproof-0.3.0-py3-none-any.whl
and sdist showproof-0.3.0.tar.gz both pass
``twine check --strict`` (readme-renderer[md] installed, so
the markdown long description really renders); the wheel is
39 modules + py.typed + dist-info (licenses/LICENSE,
METADATA Metadata-Version 2.4, License-Expression: MIT,
Requires-Python >=3.10, Description-Content-Type
text/markdown, Provides-Extra yaml) with the four console
scripts and no tests/personal/self-proof files. Clean venv
offline installs: wheel ``--no-index`` and sdist
``--no-index --no-build-isolation`` (setuptools>=77
preinstalled from a local wheel) both run ``showproof
--version`` / ``doctor`` / ``check`` PASS, and every entry
point answers ``--version``.

Defects found and fixed: the sdist shipped README.md but not
assets/banner.png / assets/icon.png, which its first lines
embed, so an extracted sdist opened with broken images; and
the known-stale self-proof receipt.json/index.html (the only
shipped files carrying the author's /home/ paths) rode the
examples recursive-include into the sdist, i.e. onto PyPI.
MANIFEST.in now includes assets/*.png and excludes those two
files until the bundle is regenerated; CI's sdist step greps
for both. The wheel was already clean.

Known, not fixed here: the rendered long description carries
relative href/src targets (docs/*.md, assets/*.png,
examples/demo/demo.gif, ...) which PyPI does not rewrite, so
they will not resolve on the PyPI page until the public repo
URL exists and README links go absolute (launch-day OWNER
replacement). Markup itself renders clean.

Static assertions only: no network, no build, no imports of
the package (CI's package job builds/installs real artifacts).

Plain-assert test_* functions; run with pytest or directly:
    python3 tests/test_pub_dec21_3_packaging.py
"""
import os
import re

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _read(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return fh.read()


def test_sdist_ships_readme_assets():
    man = _read("MANIFEST.in")
    assert "recursive-include assets *.png" in man
    # The files README embeds at the top are the ones shipped.
    readme = _read("README.md")
    for rel in ("assets/banner.png", "assets/icon.png"):
        assert rel in readme, rel
        assert os.path.isfile(os.path.join(ROOT, rel)), rel
    ci = _read(".github/workflows/ci.yml")
    assert "grep -q 'assets/banner.png' sdist-list.txt" in ci
    assert "grep -q 'assets/icon.png' sdist-list.txt" in ci


def test_fresh_self_proof_bundle_ships_in_sdist():
    man = _read("MANIFEST.in")
    assert "exclude examples/self-proof/receipt.json" not in man
    # Fresh receipt/index ship; claim, note and evidence ride
    # the examples pattern.
    assert "recursive-include examples" in man
    for rel in ("examples/self-proof/claim.json",
                "examples/self-proof/README.md",
                "examples/self-proof/frame-final.jpg"):
        assert os.path.isfile(os.path.join(ROOT, rel)), rel
    note = _read("examples/self-proof/README.md")
    assert "Known stale" not in note
    assert "Fresh receipt: regenerated 2026-12-21" in note
    assert "/home/user" not in _read("examples/self-proof/receipt.json")
    assert "/home/user" not in _read("examples/self-proof/index.html")


def test_no_home_paths_in_sdist_text_surfaces():
    # Outside tests/, nothing the sdist carries may name the
    # author's home directory (fresh bundle included).
    excluded = set()
    # Model the sdist, not the dev checkout: dirs MANIFEST.in
    # prunes (examples/lemo-test, junks, bundle-demo, ...) never
    # ship, and some exist only locally (gitignored) carrying
    # local paths. Parse the prune list so a new prune is
    # honoured here automatically; shipped trees still scan.
    pruned = set(re.findall(r"(?m)^prune (\S+)$",
                            _read("MANIFEST.in")))
    assert "examples/lemo-test" in pruned  # the local-only case
    for top in ("docs", "skills", "examples", "evals",
                "scripts", "src"):
        for base, dirs, names in os.walk(os.path.join(ROOT, top)):
            dirs[:] = [d for d in dirs if d != "__pycache__"
                       and os.path.relpath(
                           os.path.join(base, d), ROOT)
                       .replace(os.sep, "/") not in pruned]
            for name in names:
                if os.path.splitext(name)[1] in (
                        ".png", ".jpg", ".mp4", ".gif"):
                    continue
                rel = os.path.relpath(
                    os.path.join(base, name), ROOT)
                rel = rel.replace(os.sep, "/")
                if rel in excluded:
                    continue
                with open(os.path.join(base, name),
                          encoding="utf-8", errors="ignore") as fh:
                    assert "/home/user" not in fh.read(), rel


def test_install_docs_exact_wheel_no_glob():
    doc = _read("docs/install.md")
    # Exact filename form everywhere, placeholder explained;
    # the only glob spellings are the do-not-use warnings.
    assert "showproof-<version>-py3-none-any.whl" in doc
    for line in doc.splitlines():
        if "pip install" in line and ".whl" in line:
            assert "*" not in line, line
            assert "showproof-<version>-py3-none-any.whl" in line, line
    assert "Do not use a `showproof-*.whl` glob" in doc


def test_pyproject_pypi_metadata_floor_and_license():
    py = _read("pyproject.toml")
    # PEP 639: SPDX expression + license-files, no License
    # classifier (setuptools>=77 is the floor that accepts it).
    assert 'license = "MIT"' in py
    assert 'license-files = ["LICENSE"]' in py
    assert "License ::" not in py
    assert 'requires = ["setuptools>=77"]' in py
    assert 'requires-python = ">=3.10"' in py
    assert 'readme = "README.md"' in py
    scripts = dict(re.findall(
        r'^([\w-]+) = "([\w.]+:[\w]+)"',
        py.split("[project.scripts]")[1].split("\n[")[0], re.M))
    assert scripts == {
        "showproof": "showproof.cli:main",
        "showproof-precommit": "showproof.precommit:main",
        "showproof-precommit-lint":
            "showproof.precommit:main_lint",
        "showproof-mcp": "showproof.mcp:main"}


if __name__ == "__main__":
    for _name, _fn in sorted(globals().items()):
        if _name.startswith("test_"):
            _fn()
            print("ok", _name)
