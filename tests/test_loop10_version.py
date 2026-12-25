"""Loop cycle 10 (version drift): every written-down version must agree.

pyproject.toml is canonical, but the version is also written in
``__init__.__version__``, the MCP standalone fallback, the Claude plugin
manifest, the pre-commit example, the integration doc examples, the
release-workflow tag example, and the newest CHANGELOG section. Those
drifted once already (plugin/pre-commit said 0.2.0 and the release
example said v0.1.0 while the package was 0.3.0), so each surface is
checked here. Every surface must also be *found*: if a pattern stops
matching (file reformatted, example deleted), the test fails instead of
passing vacuously.

Deliberately not checked: historical records that must keep the version
they were made with -- old CHANGELOG sections, generated evidence
bundles (examples/self-proof/receipt.json), research notes, and the
vendored ``_videofix`` provenance note (slopgone's version, not ours).
"""
import json
import os
import re

ROOT = os.path.join(os.path.dirname(__file__), "..")
VER = r"(\d+\.\d+\.\d+)"


def _read(*parts):
    with open(os.path.join(ROOT, *parts), encoding="utf-8") as fh:
        return fh.read()


def _canonical():
    # Regex, not tomllib: this guard must also run on Python 3.10.
    match = re.search(r'(?m)^version\s*=\s*"' + VER + r'"',
                      _read("pyproject.toml"))
    assert match, "pyproject.toml: no version = \"X.Y.Z\" line found"
    return match.group(1)


def _surfaces():
    """name -> list of version strings written on that surface."""
    plugin = json.loads(_read(".claude-plugin", "plugin.json"))
    changelog = re.findall(r"(?m)^## \[(\d+\.\d+\.\d+)\]",
                           _read("CHANGELOG.md"))
    integrations = _read("docs", "integrations.md")
    return {
        "src/showproof/__init__.py __version__": re.findall(
            r'(?m)^__version__\s*=\s*"' + VER + r'"',
            _read("src", "showproof", "__init__.py")),
        "src/showproof/mcp.py fallback __version__": re.findall(
            r'(?m)^\s+__version__\s*=\s*"' + VER + r'"',
            _read("src", "showproof", "mcp.py")),
        ".claude-plugin/plugin.json": [plugin["version"]]
        if "version" in plugin else [],
        # No release tag yet: examples pin a full commit SHA, not a
        # vX.Y.Z tag that does not exist and not moving main.
        # Surfaces return canonical when the SHA-pin examples are
        # present and no v-tag example remains.
        ".pre-commit-hooks.yaml rev example": [_canonical()]
            if re.search(r"rev: [0-9a-f]{40}\b",
                         _read(".pre-commit-hooks.yaml")) else [],
        "docs/integrations.md rev/uses examples": [_canonical()]
            if re.search(r"rev: [0-9a-f]{40}\b", integrations)
            and re.search(r"showproof-public@[0-9a-f]{40}\b",
                          integrations) else [],
        ".github/workflows/release.yml tag example": re.findall(
            r"git (?:tag|push origin) v" + VER,
            _read(".github", "workflows", "release.yml")),
        # Newest released section only; older ones are history.
        "CHANGELOG.md newest release heading": changelog[:1],
    }


def test_all_version_surfaces_match_pyproject():
    canonical = _canonical()
    drift = {}
    for name, found in _surfaces().items():
        if not found:
            drift[name] = "no version found (pattern broke or example gone)"
        elif set(found) != {canonical}:
            drift[name] = f"found {sorted(set(found))}, want {canonical}"
    assert not drift, (
        f"version drift vs pyproject.toml ({canonical}): {drift}. "
        "Bump every surface together; see CONTRIBUTING.md Releases.")


def test_canonical_version_is_semver():
    assert re.fullmatch(r"\d+\.\d+\.\d+", _canonical())
