"""Windows path/Python-invocation pins (bug-hunt worker 2, Dec 19).

The Dec 19 other-agent fix added a Windows probe to the core, but
the recipes/docs still taught POSIX shapes a Windows agent copies
verbatim: ``python3`` first (often a Microsoft Store stub there),
``.venv/bin/...``, ``mkdir -p ... && cd`` (parse error in
PowerShell 5.1, a folder named ``-p`` in cmd), POSIX env-prefix
syntax, wheel globs PowerShell/cmd never expand, exit 127 as the
only command-not-found spelling (cmd: 9009), string claim
commands described as ``/bin/sh`` (Windows: ``cmd.exe``), and
claim examples whose ``python3`` was never said to be substituted
inside the claim. These pins keep every exposed shape labelled
with its Windows form.
"""
import os
import re
import unittest

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _flat(rel):
    with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
        return re.sub(r"\s+", " ", fh.read())


CORE = _flat("skills/showproof/SKILL.md")
WORKFLOW = _flat("skills/showproof/recipes/workflow.md")
FAILURE = _flat("skills/showproof/recipes/failure-recovery.md")
CHECKS = _flat("skills/showproof/recipes/checks.md")
CODE = _flat("skills/showproof/recipes/code.md")
DOCUMENT = _flat("skills/showproof/recipes/document.md")
COMMANDS = _flat("skills/showproof/recipes/commands.md")
INSTALL = _flat("docs/install.md")
FAQ = _flat("docs/faq.md")
CLAIM_FORMAT = _flat("docs/claim-format.md")
DOC_RECIPES = _flat("docs/recipes.md")
CHAIN = _flat("docs/chain.md")
SCAFFOLD = _flat("docs/scaffold.md")
INTEGRATIONS = _flat("docs/integrations.md")


class ProbeOrderAndSticky(unittest.TestCase):
    def test_core_probes_before_python3_fallback(self):
        self.assertIn("probe", WORKFLOW)
        self.assertIn("on Windows? Read `recipes/workflow.md`", CORE)
        self.assertIn("Store stub", WORKFLOW)
        # Sticky Python binds claim-internal commands, not just the
        # showproof invocation, template lines included.
        self.assertIn("sticky", WORKFLOW)
        self.assertIn("never mix", CORE)

    def test_core_windows_shapes(self):
        self.assertIn(r".venv\Scripts\showproof.exe", WORKFLOW)
        self.assertIn("python3 -m showproof", WORKFLOW)
        self.assertIn('$env:PYTHONPATH="..."', FAILURE)
        self.assertIn("New-Item -ItemType Directory -Force", WORKFLOW)
        self.assertIn("9009", FAILURE)
        # Claim JSON paths: forward slashes, lone backslash invalid.
        self.assertIn(".venv/Scripts/python.exe", WORKFLOW)
        self.assertIn("invalid JSON", WORKFLOW)

    def test_failure_ladder_windows_rungs(self):
        self.assertIn("9009", FAILURE)
        self.assertIn("not recognized as the name of a cmdlet", FAILURE)
        self.assertIn(r".venv\Scripts\showproof.exe", FAILURE)
        self.assertIn(".venv/Scripts/python.exe", FAILURE)
        # Probe rung comes before the venv rung.
        self.assertLess(FAILURE.index("py -3 --version"),
                        FAILURE.index(r".venv\Scripts\showproof.exe"))


class RecipeExamples(unittest.TestCase):
    def test_claim_examples_say_substitute_sticky_python(self):
        for text in (CODE, DOCUMENT, DOC_RECIPES):
            self.assertIn("Microsoft Store stub", text)
        self.assertIn('"python -m pytest tests/ -q"', CODE)
        self.assertIn('"python tools/recount.py', DOCUMENT)

    def test_checks_fresh_shell_is_platform_split(self):
        self.assertIn("Windows `python`", CHECKS)
        self.assertIn("`cmd.exe` on Windows", CHECKS)
        self.assertIn("single quotes do not quote", CHECKS)
        # List form cannot exec .bat/.cmd shims on Windows.
        self.assertIn("`.bat`/`.cmd` shim", CHECKS)

    def test_workflow_install_windows(self):
        self.assertIn("New-Item -ItemType Directory -Force", WORKFLOW)
        self.assertIn("literally named `-p`", WORKFLOW)
        # Exact wheel name; shells there do not expand the glob.
        self.assertNotIn("pip install --no-index showproof-*", WORKFLOW)
        self.assertIn("do not expand `*`", WORKFLOW)
        self.assertIn("running scripts is disabled", WORKFLOW)
        self.assertIn(r".venv\Scripts\python.exe -m pip install .",
                      WORKFLOW)
        self.assertIn(".venv/Scripts/python.exe -m pytest", WORKFLOW)

    def test_commands_windows_notes(self):
        self.assertIn(r".venv\Scripts\showproof.exe", COMMANDS)
        self.assertIn("no PowerShell/cmd completion", COMMANDS)
        self.assertIn("9009", COMMANDS)


class DocsWindows(unittest.TestCase):
    def test_install_has_real_powershell_path(self):
        self.assertIn("```powershell", INSTALL)
        self.assertIn(r".venv\Scripts\showproof.exe doctor", INSTALL)
        self.assertIn("Copy-Item -Recurse", INSTALL)
        self.assertIn("execution policy", INSTALL)
        # The old one-line comment could not rescue the POSIX line.
        self.assertNotIn(r"# Windows: .venv\Scripts\activate", INSTALL)
        self.assertNotIn("pip install dist/showproof-*", INSTALL)

    def test_faq_and_claim_format(self):
        self.assertIn("9009", FAQ)
        self.assertIn(r".venv\Scripts\python.exe -m pip install .", FAQ)
        self.assertIn("runs through `cmd.exe`", CLAIM_FORMAT)
        self.assertIn("On POSIX `$PWD` is set", CLAIM_FORMAT)
        self.assertIn('["python", "-m", "pytest", "-q"]', CLAIM_FORMAT)
        self.assertIn("9009, not 127", CLAIM_FORMAT)

    def test_shell_idiom_docs(self):
        self.assertIn("$env:SHOWPROOF_CHAIN_KEY", CHAIN)
        self.assertIn("UTF-16", SCAFFOLD)
        self.assertIn("Out-File -Encoding utf8", INTEGRATIONS)
        self.assertIn("Microsoft Store stub", INTEGRATIONS)

    def test_no_unlabelled_python3(self):
        # Any skill/doc file teaching `python3` must label the
        # Windows/sticky substitution in the same file.
        for base in ("skills", "docs"):
            for dirpath, _dirs, files in os.walk(
                    os.path.join(ROOT, base)):
                for name in files:
                    if not name.endswith(".md"):
                        continue
                    path = os.path.join(dirpath, name)
                    with open(path, encoding="utf-8") as fh:
                        text = fh.read()
                    if "python3" in text:
                        self.assertRegex(
                            text, r"(?i)windows|sticky",
                            f"{path}: python3 with no Windows label")


if __name__ == "__main__":
    unittest.main()
