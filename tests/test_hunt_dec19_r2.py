"""Bug-hunt round 2 (Dec 19): metadata, template shapes, draft-claim.

Exposed by filling every template honestly and running
lint/interrogate on real sample files:

- Interrogate's crude fake-runner regex flagged every inline
  -c recount (web/api/document/data templates) and every direct
  pytest command without expect_runner (code/api), so 5 of 6
  honestly filled templates could never interrogate clean --
  while lint/strength/check (command_assessment) rated the
  same shapes strong. Interrogate now reuses that model.
- The code template's git check (path ".") crashed interrogate
  (renaming the sandbox root: EBUSY, no report). Root evidence
  now attacks .git instead.
- A screenshot capture check surviving removal of its output
  PNG was flagged high: it recaptures from the live page, the
  evidence is the page. Capture path exempt, baseline attacked.
- Mutate-number flipped the file's first number, flagging
  checks whose pinned needle sat elsewhere, and treated a data
  check's min_rows bound as an exact pin. It now flips the
  pinned number; bounds are not pins.
- An absolute interpreter path (venv python) was a
  sandbox-escape warn forever; only data paths escape now.
- draft-claim's own claim text named the placeholder token, so
  lint/strength capped an honestly filled draft weak forever.
- skill.yaml described a visual-only skill with no triggers,
  unlike SKILL.md; plugin/marketplace said the same. Aligned.
- init/draft next-step hints skipped interrogate (or lint).

Run: pytest tests/test_hunt_dec19_r2.py
"""
import hashlib
import json
import os
import re
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.draftclaim import draft_claim
from showproof.interrogate import (_command_escapes_sandbox,
                                   _fake_runner_risks,
                                   _flip_pinned_number,
                                   _number_relevant,
                                   interrogate_claim)
from showproof.templates import (TEMPLATE_NAMES, get_template,
                                 suggest_claim)

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _replace(obj, mapping):
    if isinstance(obj, str):
        for old, new in mapping.items():
            obj = obj.replace(old, new)
        return obj
    if isinstance(obj, list):
        return [_replace(v, mapping) for v in obj]
    if isinstance(obj, dict):
        return {_replace(k, mapping): _replace(v, mapping)
                for k, v in obj.items()}
    return obj


FILLS = {
    "code": {"REPLACE_ME/src/module.py": "src/module.py",
             "REPLACE_ME/tests/test_module.py": "tests/test_module.py",
             "REPLACE_ME/tests": "tests",
             "REPLACE_ME_FUNCTION_OR_CLASS_NAME": "compute_total",
             "REPLACE_ME_TEST_ASSERTION_OR_NAME": "test_compute_total",
             "REPLACE_ME_COMMAND_A_USER_WOULD_RUN":
                 "python3 src/module.py",
             "REPLACE_ME_EXPECTED_OUTPUT": "total= 42",
             "REPLACE_ME_REPO_DIR": ".",
             "REPLACE_ME_BRANCH": "main",
             "REPLACE_ME_COMMIT_SHA": "abc1234def5678",
             "REPLACE_ME/README.md": "README.md",
             "REPLACE_ME_README_HEADING": "# Totals helper",
             "REPLACE_ME_LABEL": "sample total",
             "REPLACE_ME_SAMPLE_OR_OUTPUT": "sample.txt",
             "REPLACE_ME": "compute_total feature"},
    "video": {"REPLACE_ME/final.mp4": "final.mp4",
              "REPLACE_ME/frame.png": "frame.png",
              "REPLACE_ME/captions.srt": "captions.srt",
              "REPLACE_ME_FIRST_CAPTION_LINE": "The river bends here",
              "REPLACE_ME": "river short"},
    "web": {"REPLACE_ME_PATH": "index.html",
            "REPLACE_ME_HEADLINE_TEXT": "Fresh Bread Daily",
            "REPLACE_ME_CTA_OR_SECOND_LINE": "Order ahead",
            "REPLACE_ME/screenshot.png": "screenshot.png",
            "REPLACE_ME/baseline.png": "baseline.png",
            "REPLACE_ME/index.html": "index.html",
            "REPLACE_ME/status.json": "status.json",
            "REPLACE_ME": "bakery page"},
    "api": {"REPLACE_ME_ENDPOINT": "items",
            "REPLACE_ME_MISSING_ID": "999999",
            "REPLACE_ME_FIELD_TYPE": "str",
            "REPLACE_ME_FIELD": "name",
            "REPLACE_ME_EXPECTED_VALUE": "widget",
            "REPLACE_ME_ERROR_FIELD": "error",
            "REPLACE_ME_ITEMS_FIELD": "items",
            "REPLACE_ME_EXPECTED_ITEM": "gadget",
            "REPLACE_ME_ROUTE_OR_HANDLER": "get_item",
            "REPLACE_ME/src/api.py": "src/api.py",
            "REPLACE_ME/response.json": "response.json",
            "REPLACE_ME/tests": "tests",
            "REPLACE_ME": "items endpoint"},
    "document": {"REPLACE_ME/report.md": "report.md",
                 "REPLACE_ME_TITLE": "Quarterly Findings Report",
                 "REPLACE_ME_SECTION_HEADING":
                     "## Ledger reconciliation method",
                 "REPLACE_ME_FINAL_SECTION_HEADING":
                     "## Expand the pilot next quarter",
                 "REPLACE_ME_LABEL": "findings",
                 "REPLACE_ME_LOCKED_SOURCE": "source.txt",
                 "REPLACE_ME_TOTAL_FROM_LOCKED_INPUT": "42",
                 "REPLACE_ME_RECOUNT_COMMAND_READING_LOCKED_INPUT":
                     "python3 -c \"print(open('source.txt')"
                     ".read().strip())\"",
                 "REPLACE_ME": "quarterly report"},
    "data": {"REPLACE_ME/data.csv": "data.csv",
             "REPLACE_ME/summary.json": "summary.json",
             "REPLACE_ME_COLUMN_A": "customer_id",
             "REPLACE_ME_COLUMN_B": "region_name",
             "REPLACE_ME_ROW_COUNT": "100",
             "REPLACE_ME/README.md": "README.md",
             "REPLACE_ME_README_HEADING": "# customer export",
             "REPLACE_ME_LABEL": "rows",
             "REPLACE_ME_SUMMARY_OR_LOCKED_SOURCE": "summary.json",
             "REPLACE_ME": "customer export"},
}


def _filled(name):
    filled = _replace(get_template(name), FILLS[name])
    # These fixtures lock no provided inputs: delete the slot
    # (skill Step 1: no input, no lock slot), never leave a
    # zero-digest manifest_env pointing at nothing.
    filled.pop("input_lock", None)
    if name == "data":
        for check in filled["checks"]:
            if check["type"] == "json":
                check["equals"] = 100
    if name == "data":
        for check in filled["checks"]:
            if check["type"] == "document":
                check["contains"] = ["rows: 100",
                                     "# customer export"]
    # Consistent-value slots carry the fixture's real total.
    for check in filled["checks"]:
        for entry in check.get("consistent_values") or []:
            entry["value"] = {"code": 42, "data": 100,
                              "document": 42}.get(name, entry["value"])
    assert "REPLACE_ME" not in json.dumps(filled), name
    return filled


# ------------------------------------------------------- metadata --

def test_skill_yaml_description_matches_skill_md():
    skill_md = open(os.path.join(
        ROOT, "skills/showproof/SKILL.md"), encoding="utf-8").read()
    frontmatter = skill_md.split("---")[1]
    description = re.search(r"^description: (.+)$", frontmatter,
                            re.M).group(1)
    skill_yaml = open(os.path.join(
        ROOT, "skills/showproof/skill.yaml"), encoding="utf-8").read()
    yaml_description = re.search(r"^description: (.+)$", skill_yaml,
                                 re.M).group(1)
    assert yaml_description == description
    assert "Triggers" in yaml_description


def test_plugin_marketplace_descriptions_not_visual_only():
    plugin = json.load(open(os.path.join(
        ROOT, ".claude-plugin/plugin.json"), encoding="utf-8"))
    marketplace = json.load(open(os.path.join(
        ROOT, ".claude-plugin/marketplace.json"), encoding="utf-8"))
    for description in (plugin["description"],
                        marketplace["plugins"][0]["description"]):
        assert description.startswith("Proof-of-done")
        assert "Visual proof-of-done" not in description
        assert "receipt" in description


# ------------------------------------------- template fake-runner --

def test_filled_templates_have_no_fake_runner_risks():
    for name in TEMPLATE_NAMES:
        for index, check in enumerate(_filled(name)["checks"]):
            if check["type"] == "command":
                assert _fake_runner_risks(check, index) == [], \
                    (name, check["command"])


def test_fake_runner_still_catches_fakes():
    echo = {"type": "command", "name": "tests",
            "command": "echo '42 passed'",
            "stdout_contains": "42 passed"}
    assert _fake_runner_risks(echo, 0)
    inline_print = {"type": "command", "name": "tests",
                    "command": "python3 -c \"print('42 passed')\"",
                    "stdout_contains": "42 passed",
                    "min_tests_passed": 42}
    assert _fake_runner_risks(inline_print, 0)
    wrapper = {"type": "command", "name": "tests",
               "command": "./run-tests.sh",
               "min_tests_passed": 10}
    risks = _fake_runner_risks(wrapper, 0)
    assert risks and risks[0][2] == "warn"
    direct = {"type": "command", "name": "tests",
              "command": "python3 -m pytest tests -q",
              "stdout_contains": "passed", "min_tests_passed": 10}
    assert _fake_runner_risks(direct, 0) == []


def test_absolute_program_path_is_not_sandbox_escape():
    assert not _command_escapes_sandbox(
        "/home/u/.venv/bin/python -m pytest tests -q")
    assert not _command_escapes_sandbox(
        "PYTHONPATH=src python3 -m pytest tests -q")
    assert _command_escapes_sandbox("cat /etc/passwd")
    assert _command_escapes_sandbox("python3 ../outside.py")


def test_number_flip_targets_the_pinned_number():
    text = "Drafted in 2025.\nTotal widgets shipped: 42\n"
    check = {"type": "file", "contains": "Total widgets shipped: 42"}
    flipped = _flip_pinned_number(text, [check])
    assert "Total widgets shipped: 43" in flipped
    assert "2025" in flipped
    # Bounds are not pins.
    assert not _number_relevant(
        {"type": "data", "min_rows": 100, "columns": ["a"]})
    assert _number_relevant({"type": "json", "equals": 100})


# -------------------------------------- filled templates interrogate --

def _write_claim(base, filled):
    for check in filled["checks"]:
        if check["type"] == "command":
            check["command"] = check["command"].replace(
                "python3", sys.executable, 1)
    path = os.path.join(str(base), "claim.json")
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(filled, handle, indent=2)
    return path


def test_filled_code_template_interrogates_clean(tmp_path):
    # Includes the git check at path "." (sandbox root) and an
    # absolute interpreter path in both command checks.
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "module.py").write_text(
        '"""Totals helper."""\n\n\n'
        "def compute_total(values):\n"
        '    """Sum values, ignoring nothing, in order.\n\n'
        + "    The claimed behaviour, spelled out at length so\n"
        * 12
        + '    the implementation is plainly not a stub.\n    """\n'
        "    return sum(values)\n\n\n"
        "if __name__ == '__main__':\n"
        "    print('total=', compute_total([20, 22]))\n")
    (tmp_path / "tests" / "test_module.py").write_text(
        "import os, sys\n"
        "sys.path.insert(0, os.path.join(os.path.dirname(__file__),"
        " '..', 'src'))\n"
        "import pytest\n"
        "from module import compute_total\n\n\n"
        "@pytest.mark.parametrize('n', range(10))\n"
        "def test_compute_total(n):\n"
        "    assert compute_total([n, 1]) == n + 1\n")
    (tmp_path / ".gitignore").write_text(
        "__pycache__/\n.pytest_cache/\n")
    git = ["git", "-C", str(tmp_path)]
    subprocess.run(git + ["init", "-q", "-b", "main"], check=True)
    subprocess.run(git + ["config", "user.email", "t@example.com"],
                   check=True)
    subprocess.run(git + ["config", "user.name", "Template Test"],
                   check=True)
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-qm", "compute_total"],
                   check=True)
    # Pin the parent/pre-claim commit, never HEAD: a HEAD pin
    # with the claim inside the repo is a self-pin (interrogate
    # git-self-pin), since committing claim.json moves HEAD.
    sha = subprocess.run(git + ["rev-parse", "HEAD"], check=True,
                         capture_output=True, text=True).stdout.strip()
    (tmp_path / "sample.txt").write_text("sample total: 42\n")
    (tmp_path / "README.md").write_text(
        "# Totals helper\n\nsample total: 42\n\n" + " ".join(
            ["The helper sums every value in order and prints "
             "the claimed result for the sample input."] * 12)
        + "\n")
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-qm", "readme"], check=True)
    filled = _filled("code")
    for check in filled["checks"]:
        if check["type"] == "git":
            check["contains_commit"] = sha
        if check.get("sha256"):
            check["sha256"] = hashlib.sha256(
                (tmp_path / "tests" / "test_module.py")
                .read_bytes()).hexdigest()
    report = interrogate_claim(_write_claim(tmp_path, filled))
    assert report["baseline"]["verdict"] == "PASS", report
    # R3 slots warn honestly (inline requirements cap 89,
    # unmapped OPT-IN, stale consistent source): warn-only,
    # never a high risk, baseline PASS.
    assert report["risks"], report
    assert all(r["severity"] == "warn"
               for r in report["risks"]), report["risks"]


def test_filled_data_template_interrogates_clean(tmp_path):
    rows = ["customer_id,region_name"] + [
        f"{i},region-{i}" for i in range(100)]
    (tmp_path / "data.csv").write_text("\n".join(rows) + "\n")
    (tmp_path / "summary.json").write_text(json.dumps({"rows": 100}))
    (tmp_path / "README.md").write_text(
        "# customer export\n\nrows: 100\n\n" + " ".join(
            ["The export carries one row per customer with the "
             "region name recorded beside each identifier."] * 12)
        + "\n")
    report = interrogate_claim(
        _write_claim(tmp_path, _filled("data")))
    assert report["baseline"]["verdict"] == "PASS", report
    # R3 slots warn honestly (inline requirements cap 89,
    # unmapped OPT-IN, stale consistent source): warn-only,
    # never a high risk, baseline PASS.
    assert report["risks"], report
    assert all(r["severity"] == "warn"
               for r in report["risks"]), report["risks"]


def test_filled_document_template_interrogates_clean(tmp_path):
    sentences = [
        "Survey responses arrived from every regional office team.",
        "Interview notes were transcribed against the recordings.",
        "Sales figures came directly from the audited ledger.",
        "Outliers were reviewed individually before any exclusion.",
        "Missing values were flagged rather than silently filled.",
        "Each chart was rebuilt from raw data by a second analyst.",
        "Definitions stayed fixed across all reporting periods.",
        "Seasonal effects were separated from the underlying trend.",
        "Customer segments were defined before results were seen.",
        "Uncertainty ranges accompany every headline figure here.",
        "Source files are archived with checksums for verification.",
        "Assumptions sit beside the calculations they affect most.",
        "Peer review covered both the code and the written summary.",
        "Reviewer corrections were applied and rechecked in full.",
        "The final dataset matches the published tables exactly.",
        "Limitations are stated plainly so readers can judge weight.",
        "Field visits confirmed the survey picture in three places.",
        "Response rates peaked where managers promoted the survey.",
        "Free text answers were coded independently by two people.",
        "Coding disagreements were resolved against the definitions.",
        "Historical comparisons used restated figures throughout.",
        "Currency conversions used published monthly average rates.",
        "No respondent could be identified from the breakdowns.",
        "Data retention follows the schedule approved by the board.",
        "Quality checks ran nightly during the collection window.",
        "Sampling weights reflect known regional population shares.",
        "Confidence intervals widen where subgroup sizes shrink.",
        "Growth concentrated where teams adopted the new process.",
        "Retention improved most among customers onboarded recently.",
        "Costs fell where automation replaced manual reconciliation.",
        "Quality complaints dropped after the inspection step landed.",
        "Training gaps explain most remaining variation between teams.",
        "Hiring plans need revision before the next planning cycle.",
        "Supplier delays remain the largest risk to delivery dates.",
        "Customer feedback supports keeping the simpler pricing.",
        "Further study should track outcomes over a full year.",
        "Budget requests follow from the measured demand change.",
        "Managers asked for monthly reporting instead of quarterly.",
        "The evidence does not support closing any regional office.",
        "Investment in tooling paid back faster than forecast.",
        "Regional directors accepted the recommendations without edits.",
        "Finance will track savings against the verified baseline.",
        "Operations owns the rollout timetable for the coming quarter.",
        "People teams will close the identified training gaps first.",
        "Procurement should renegotiate the delayed supplier contracts.",
        "Product planning can rely on the demand estimates presented.",
        "Risk registers were updated with the new delivery evidence.",
        "Communications will publish a plain language summary for staff.",
        "The board requested a follow up review in six months.",
        "Audit found the supporting records complete and well organised.",
        "Lessons from the pilot are documented for other programmes.",
        "Success measures for expansion are agreed before launch begins.",
        "Warehouse throughput rose after the picking routes were redrawn.",
        "Returns handling now takes half the time it did last spring.",
        "Call centre waiting times fell once the rota was rebalanced.",
        "Energy use per order dropped after the lighting upgrade finished.",
        "Driver schedules were rebuilt around the new depot opening hours.",
        "Stock accuracy improved when cycle counting replaced the annual count.",
        "Onboarding checklists were shortened without losing any safety step.",
        "The maintenance backlog cleared once spare parts arrived on time.",
    ]
    half = len(sentences) // 2
    (tmp_path / "report.md").write_text(
        "# Quarterly Findings Report\n\n"
        "## Ledger reconciliation method\n\n"
        + " ".join(sentences[:half])
        + "\n\n## Expand the pilot next quarter\n\n"
        + " ".join(sentences[half:]) + "\n\nfindings: 42\n")
    (tmp_path / "source.txt").write_text("findings: 42\n")
    report = interrogate_claim(
        _write_claim(tmp_path, _filled("document")))
    assert report["baseline"]["verdict"] == "PASS", report
    # R3 slots warn honestly (inline requirements cap 89,
    # unmapped OPT-IN, stale consistent source): warn-only,
    # never a high risk, baseline PASS.
    assert report["risks"], report
    assert all(r["severity"] == "warn"
               for r in report["risks"]), report["risks"]


# -------------------------------------------------------- suggest --

def test_suggest_picks_each_template_from_sample_files(tmp_path):
    samples = {
        "code": ["src/app.py", "tests/test_app.py"],
        "video": ["final.mp4", "frame.png"],
        "web": ["index.html", "style.css"],
        "api": ["src/api/routes.py", "openapi.yaml"],
        "document": ["report.md", "docs/research-notes.md"],
        "data": ["data.csv", "export.tsv"],
    }
    for name, files in samples.items():
        base = tmp_path / name
        for rel in files:
            path = base / rel
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("x\n")
        label, claim, _reasons = suggest_claim(str(base))
        assert label == name, (name, label)
        assert claim["task"] and claim["claim"] and claim["checks"]


# ----------------------------------------------------- draft-claim --

def test_draft_claim_text_carries_no_placeholder_token(tmp_path):
    git = ["git", "-C", str(tmp_path)]
    subprocess.run(git + ["init", "-q", "-b", "main"], check=True)
    subprocess.run(git + ["config", "user.email", "t@example.com"],
                   check=True)
    subprocess.run(git + ["config", "user.name", "T"], check=True)
    (tmp_path / "app.py").write_text("x = 1\n")
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-qm", "init"], check=True)
    (tmp_path / "app.py").write_text("x = 2\n")
    claim = draft_claim(repo=str(tmp_path))
    # The claim text and check names are not placeholder
    # positions: naming the token there caps a filled draft.
    assert "REPLACE_ME" not in claim["claim"]
    for check in claim["checks"]:
        assert "REPLACE_ME" not in check["name"], check
    # Filling every actual placeholder leaves none behind.
    blob = json.dumps(claim)
    filled = re.sub(r"REPLACE_ME[A-Z_]*", "real value", blob)
    assert "REPLACE_ME" not in filled


def test_init_and_draft_hints_include_interrogate(tmp_path, capsys):
    from showproof.cli import main
    assert main(["init", str(tmp_path / "claim.json"),
                 "--template", "code"]) == 0
    out = capsys.readouterr().out
    assert "showproof lint" in out
    assert "showproof interrogate" in out
    assert out.index("lint") < out.index("interrogate") \
        < out.index("showproof check")
