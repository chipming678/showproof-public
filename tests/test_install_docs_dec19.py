"""Install-docs audit pins (Dec 19): setuptools floor, Windows wheel
glob, non-nesting skill copy, --from-pypi refusal, PEP 668 venv-only
clarity, offline wheel vs build-isolation network, Windows
activation names, skill folder including recipes/.
"""
import re
import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


README = _read("README.md")
INSTALL = _read("docs/install.md")
FAQ = _read("docs/faq.md")
WORKFLOW = _read("skills/showproof/recipes/workflow.md")
SKILL = _read("skills/showproof/SKILL.md")
INSTALL_SH = _read("install.sh")


def test_setuptools_floor_matches_pyproject_everywhere():
    floor = re.search(r"setuptools>=(\d+)",
                      _read("pyproject.toml")).group(1)
    assert floor == "77"
    for name, text in (("README", README), ("install", INSTALL),
                       ("workflow", WORKFLOW)):
        assert f"setuptools>={floor}" in text, name
        assert "setuptools ≥ 68" not in text, name
        assert "setuptools>=68" not in text, name


def test_workflow_wheel_uses_explicit_filename_not_glob():
    assert "showproof-*.whl" not in WORKFLOW
    assert "showproof-<version>-py3-none-any.whl" in WORKFLOW
    assert "do not expand" in WORKFLOW  # Windows cmd/PowerShell
    assert "--no-index" in WORKFLOW
    assert "showproof-*.whl" not in SKILL
    assert "exact filename" in WORKFLOW
    assert "install before any claim" in SKILL


def test_install_doc_dist_glob_is_posix_only_with_windows_name():
    # Exact filename on every OS (Dec 20): a POSIX glob also
    # matches a stale wheel left in dist/, and Windows shells do
    # not expand *.whl at all. The glob form survives only as the
    # thing the doc warns against, never as an install command.
    assert "pip install --no-index dist/showproof-<version>-py3-none-any.whl" in INSTALL
    assert "pip install --no-index ./showproof-<version>-py3-none-any.whl" in INSTALL
    for line in INSTALL.splitlines():
        if "pip install" in line:
            assert "*.whl" not in line, line
    assert "do not expand" in INSTALL
    assert "stale" in INSTALL
    assert r".\dist\showproof-<version>-py3-none-any.whl" in INSTALL
    assert r".\showproof-<version>-py3-none-any.whl" in INSTALL


def test_skill_copy_creates_dest_and_copies_contents():
    # mkdir -p the destination showproof/ folder, copy contents
    # (skills/showproof/.) so re-runs refresh instead of nesting.
    assert "cp -r skills/showproof " not in INSTALL
    assert INSTALL.count("cp -r skills/showproof/. ") == 6
    for dest in ("~/.claude/skills/showproof",
                 ".claude/skills/showproof",
                 '"${CODEX_HOME:-$HOME/.codex}/skills/showproof"',
                 ".agents/skills/showproof",
                 "~/.gemini/skills/showproof",
                 ".gemini/skills/showproof"):
        assert f"mkdir -p {dest}" in INSTALL, dest
    assert "showproof/showproof/" in INSTALL  # nesting warned about


def test_skill_folder_includes_recipes():
    assert "`SKILL.md` + `skill.yaml`\n+ `recipes/`" in INSTALL
    assert "including `recipes/`" in INSTALL
    assert (ROOT / "skills/showproof/recipes/workflow.md").is_file()


def test_from_pypi_refuses_without_attempting_install():
    sh = shutil.which("sh")
    if not sh:
        return
    proc = subprocess.run(
        [sh, str(ROOT / "install.sh"), "--from-pypi"],
        capture_output=True, text=True, timeout=30)
    assert proc.returncode == 1
    assert "not yet on PyPI" in proc.stderr
    assert "no PyPI install was" in proc.stderr
    assert "Installing" not in proc.stdout
    help_proc = subprocess.run(
        [sh, str(ROOT / "install.sh"), "--help"],
        capture_output=True, text=True, timeout=30)
    assert help_proc.returncode == 0
    assert "--from-pypi currently refuses" in help_proc.stdout
    assert "--from-pypi` refuses" in INSTALL
    assert "--from-pypi refuses" in README


def test_pep668_venv_only_clarity():
    for name, text in (("README", README), ("install", INSTALL),
                       ("faq", FAQ), ("install.sh", INSTALL_SH),
                       ("workflow", WORKFLOW)):
        assert "PEP 668" in text, name
        assert "does not bypass" in text or \
            "do not bypass" in text or \
            "neither" in text, name
    assert "venv-only" in INSTALL
    assert "venv-only" in INSTALL_SH
    assert "--user does not bypass PEP 668" in INSTALL_SH


def test_wheel_offline_and_build_isolation_network_note():
    for name, text in (("README", README), ("install", INSTALL),
                       ("workflow", WORKFLOW)):
        assert "--no-index" in text, name
        assert "build isolation" in " ".join(text.split()), name
        assert "network" in text, name
        assert "--no-build-isolation" in text, name
        assert "setuptools>=77 is already" in text, name
    assert "fully offline" in INSTALL


def test_windows_activation_names_both_shells():
    for name, text in (("README", README), ("install", INSTALL),
                       ("faq", FAQ), ("workflow", WORKFLOW)):
        assert r".venv\Scripts\Activate.ps1" in text, name
        assert r".venv\Scripts\activate.bat" in text, name
    # The ambiguous extension-less form must not be the instruction.
    assert r".venv\Scripts\activate " not in README
    assert r".venv\Scripts\activate " not in INSTALL
