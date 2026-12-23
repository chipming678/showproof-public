"""Bundle/offline-install doc accuracy (dec19 hunt, worker 3).

Exposed live, not hypothetical:
- README + workflow recipe said setuptools >= 68 suffices for
  ``--no-build-isolation``; pyproject requires >=77 and 68.1.2
  rejects the PEP 639 license metadata (wheel build fails).
- Bundled-wheel install lines lacked ``--force-reinstall``: pip
  skips a wheel whose version is already installed, so a re-test
  bundle silently runs the older code.
- Linux/macOS wheel line had no PEP 668 fallback: system Python
  (Debian/Ubuntu/Homebrew) refuses with
  externally-managed-environment, reading as "tool unavailable".
"""
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def test_no_build_isolation_setuptools_floor_matches_pyproject():
    floor = re.search(r'setuptools>=(\d+)', _read("pyproject.toml"))
    assert floor, "pyproject build-system floor missing"
    for rel in ("README.md", "skills/showproof/recipes/workflow.md"):
        doc = _read(rel)
        assert "--no-build-isolation" in doc, rel
        assert f"setuptools ≥ {floor.group(1)}" in doc, rel
        # A lower floor anywhere is the exposed bug (68 < 77 fails).
        for m in re.finditer(r"setuptools ≥ (\d+)", doc):
            assert int(m.group(1)) >= int(floor.group(1)), (rel, m.group(0))


def test_bundled_wheel_install_lines_force_reinstall():
    for rel in ("skills/showproof/recipes/workflow.md",
                "skills/showproof/recipes/workflow.md",
                "docs/install.md"):
        doc = _read(rel)
        # Every pip-install line naming a wheel / <wheel> placeholder
        # must force, or a same-version re-test keeps old code.
        for line in doc.splitlines():
            if "pip install" in line and ("whl" in line or "<wheel>" in line):
                assert "--force-reinstall" in line or \
                    "--force-reinstall" in doc.split(line, 1)[1][:120], \
                    (rel, line)
        assert "--force-reinstall" in doc, rel


def test_wheel_install_has_pep668_venv_fallback():
    for rel in ("skills/showproof/recipes/workflow.md",
                "docs/install.md"):
        doc = _read(rel)
        assert "externally-managed" in doc or "PEP 668" in doc, rel
        assert "venv" in doc, rel
