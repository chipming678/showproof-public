"""Loop-3: templates audited against current check features.

Fresh-eyes finding: the code template's test command lacked
min_tests_passed/max_tests_skipped despite the skill rule that exit 0
with zero tests collected must not pass as "tests pass". The same
audit found: data without column_types (and a summary check that only
proved the key exists), web screenshot without expect_status/baseline
(a styled 404 is not blank; a wrong page is not blank either), a
document template that never used the document check, and a video
template without stream-spec (aspect/fps/codec) assertions.

Invariants pinned here: every template is schema-valid, FAILS
untouched, and a filled-in template is strong (proof_strength >= 75,
the "strong" grade) -- and for code/data/document, actually PASSes
end to end on real fixtures, so "strong" does not mean impossible.

Run: pytest tests/test_loop3_templates.py
"""
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_checks
from showproof.inputlock import ENV_MANIFEST, lock_inputs
from showproof.claim import parse_claim
from showproof.strength import proof_strength
from showproof.templates import TEMPLATE_NAMES, get_template


def _checks(name, ctype=None):
    checks = get_template(name)["checks"]
    return [c for c in checks if ctype is None or c["type"] == ctype]


def _filled_strength(name):
    """Strength once REPLACE_ME placeholders become real content."""
    blob = re.sub(r"REPLACE_ME[A-Z_]*",
                  "a realistic filled value here",
                  json.dumps(get_template(name)))
    return proof_strength(json.loads(blob))


def _replace(obj, mapping):
    if isinstance(obj, str):
        for old, new in mapping.items():
            obj = obj.replace(old, new)
        return obj
    if isinstance(obj, list):
        return [_replace(v, mapping) for v in obj]
    if isinstance(obj, dict):
        # Keys too: column_types keys are column-name placeholders.
        return {_replace(k, mapping): _replace(v, mapping)
                for k, v in obj.items()}
    return obj


def _run(template, base_dir):
    claim = parse_claim(template, source="filled-template")
    claim.base_dir = str(base_dir)
    return run_checks(claim)



_README_BODY = (
    "This project exports records for regional teams who need a "
    "dependable summary every morning before planning begins. "
    "Install the package, point it at the provided input, and run "
    "the documented command from the project root directory. "
    "Outputs land in a fresh folder so earlier runs stay intact "
    "for comparison during reviews and audits by finance staff. "
    "Counts in this file are checked against the sample output, "
    "which is generated from the locked provided input rather "
    "than typed by hand, so a drifted total fails verification. "
    "Questions belong in the issue tracker with the command, the "
    "input name, and the receipt attached for maintainers.")

def _readme(heading, label, value):
    return f"# {heading}\n\n{label}: {value}\n\n{_README_BODY}\n"

def _finish_slots(filled, tmp_path, monkeypatch, input_rel, value):
    """Fill sequence slots honestly: lock the provided input
    (manifest outside the project), spec requirement texts, and
    the consistent_values value counted from that input."""
    for req in filled["requirements"]:
        req["text"] = f"Spec requirement {req['id']}"
    manifest = tmp_path.parent / f"{tmp_path.name}-input-lock.json"
    locked = lock_inputs([input_rel], base_dir=str(tmp_path),
                         manifest_path=str(manifest))
    monkeypatch.setenv(ENV_MANIFEST, locked["manifest_path"])
    filled["input_lock"] = {
        "manifest_env": ENV_MANIFEST,
        "manifest_sha256": locked["manifest_sha256"],
        "inputs": [input_rel]}
    for check in filled["checks"]:
        for entry in check.get("consistent_values") or []:
            entry["value"] = value
    return filled

# ------------------------------------------------------------ invariants --

def test_every_template_valid_fresh_named_and_unpinned():
    for name in TEMPLATE_NAMES:
        template = get_template(name)
        claim = parse_claim(template, source=name)  # schema-valid
        assert len(claim.checks) >= 4, name
        assert claim.max_age_seconds == 3600, name
        assert "REPLACE_ME" in json.dumps(template), name
        for check in claim.checks:
            assert check.get("name"), (name, check)
            # A hash pin breaks after any legitimate fix/re-render.
            # Dec 23: code/api test checks carry the pin SLOT
            # (placeholder hash, replaced with the real test
            # file's hash when filled; unpinned suite caps 79).
            if "sha256" in check:
                assert check["sha256"] == "a6c88971b9de857a2013a947e8512af12fa576a893fc1250929733578117e499", (name, check)
                assert "tests/" in check["path"], (name, check)


def test_filled_templates_are_strong():
    for name in TEMPLATE_NAMES:
        strength = _filled_strength(name)
        assert strength["score"] >= 75, (name, strength)
        assert strength["grade"] in ("strong", "excellent"), name


def test_untouched_templates_fail(tmp_path):
    for name in TEMPLATE_NAMES:
        claim = parse_claim(get_template(name), source=name)
        claim.base_dir = str(tmp_path)
        results = run_checks(claim, jobs=4)
        assert not all(r.passed for r in results), (
            name, [(r.name, r.passed) for r in results])


# ------------------------------------------------------------- per audit --

def test_code_template_asserts_test_counts_and_output():
    commands = _checks("code", "command")
    test_cmd = next(c for c in commands if "pytest" in c["command"])
    # The skill rule: counts from the runner summary, real size not 1.
    assert test_cmd["min_tests_passed"] >= 2
    assert test_cmd["max_tests_skipped"] == 0
    assert "min_tests_passed" in test_cmd["name"]  # sizing guidance
    entry = next(c for c in commands if c is not test_cmd)
    assert entry["stdout_contains"] not in (None, "", "passed")
    assert "REPLACE_ME" in entry["stdout_contains"]
    git = _checks("code", "git")
    assert len(git) == 1 and git[0]["clean"] is True
    assert git[0]["branch"] and git[0]["contains_commit"]
    assert "OPT-IN" in git[0]["name"] and "DELETE" in git[0]["name"]


def test_video_template_stream_spec_and_audio_taste():
    video = _checks("video", "video")[0]
    assert video["aspect_ratio"] == "9:16"
    assert video["min_fps"] >= 24 and video["max_fps"] >= video["min_fps"]
    assert "h264" in video["video_codec"]
    assert video["audio_codec"] == "aac"
    audio = _checks("video", "audio")
    loudness = next(c for c in audio if "min_lufs" in c)
    assert loudness["min_duration"] >= video["min_duration"]
    taste = next(c for c in audio if "max_events_per_second" in c)
    for field in ("min_silence_ratio", "max_end_spike_db",
                  "max_tail_slope_db_per_second"):
        assert field in taste, field
    assert "OPT-IN" in taste["name"] and "DELETE" in taste["name"]
    # No calibrated bound exists yet; an uncalibrated one false-fails
    # good sound design, so the template must not carry it.
    assert "min_motion_correlation" not in taste
    probe = _checks("video", "command")
    assert probe and "ffprobe" in probe[0]["command"]


def test_web_template_screenshot_status_and_baseline():
    shots = _checks("web", "screenshot")
    capture = next(c for c in shots if c.get("url"))
    assert capture["expect_status"] == 200  # styled 404 is not blank
    baseline = next(c for c in shots if c.get("baseline"))
    assert "REPLACE_ME" in baseline["baseline"]
    assert 0 < baseline["max_mean_diff"] <= 255
    assert "OPT-IN" in baseline["name"] and "DELETE" in baseline["name"]


def test_document_template_uses_document_check():
    doc = _checks("document", "document")
    assert len(doc) == 1
    assert len(doc[0]["contains"]) >= 2  # title + a section
    assert "Lorem ipsum" in doc[0]["not_contains"]
    assert doc[0]["regex"] and doc[0]["min_length"] >= 1000
    # Page counts are unprovable for MD/TXT and FAIL rather than
    # guess, so min_pages is guidance in the name, not a default.
    assert "min_pages" not in doc[0]
    assert "min_pages" in doc[0]["name"]


def test_data_template_column_types_and_exact_summary():
    data = _checks("data", "data")[0]
    assert set(data["column_types"]) == set(data["columns"])
    assert set(data["column_types"].values()) <= {
        "int", "number", "bool", "string", "date"}
    assert set(data["no_nulls_in"]) == set(data["columns"])
    summary = _checks("data", "json")[0]
    assert "equals" in summary and "exists" not in summary
    assert "REPLACE_ME" in str(summary["equals"])
    recount = _checks("data", "command")
    assert recount and "REPLACE_ME" in recount[0]["stdout_contains"]


# ------------------------------------------------- filled templates pass --

def test_filled_code_template_passes(tmp_path, monkeypatch):
    (tmp_path / "src").mkdir()
    (tmp_path / "tests").mkdir()
    (tmp_path / "src" / "module.py").write_text(
        '"""Totals helper."""\n\n\n'
        "def compute_total(values):\n"
        '    """Sum values, ignoring nothing, in order.\n\n'
        + "    The claimed behaviour, spelled out at length so the\n"
        * 12
        + '    implementation is plainly not a stub.\n    """\n'
        "    total = 0\n"
        "    for value in values:\n"
        "        total += value\n"
        "    return total\n")
    (tmp_path / "tests" / "test_module.py").write_text(
        "import os, sys\n"
        "sys.path.insert(0, os.path.join(os.path.dirname(__file__),"
        " '..', 'src'))\n"
        "import pytest\n"
        "from module import compute_total\n\n\n"
        "@pytest.mark.parametrize('n', range(10))\n"
        "def test_compute_total(n):\n"
        "    assert compute_total([n, 1]) == n + 1\n")
    (tmp_path / "inputs").mkdir()
    (tmp_path / "inputs" / "values.txt").write_text("Total: 42\n")
    (tmp_path / "sample.txt").write_text("Total: 42\n")
    (tmp_path / "README.md").write_text(
        _readme("Totals helper", "Total", 42))
    (tmp_path / ".gitignore").write_text("__pycache__/\n.pytest_cache/\n")
    git = ["git", "-C", str(tmp_path)]
    subprocess.run(git + ["init", "-q", "-b", "main"], check=True)
    subprocess.run(git + ["config", "user.email", "t@example.com"],
                   check=True)
    subprocess.run(git + ["config", "user.name", "Template Test"],
                   check=True)
    subprocess.run(git + ["add", "-A"], check=True)
    subprocess.run(git + ["commit", "-qm", "compute_total"], check=True)
    sha = subprocess.run(git + ["rev-parse", "HEAD"], check=True,
                         capture_output=True, text=True).stdout.strip()
    filled = _replace(get_template("code"), {
        "REPLACE_ME/src/module.py": "src/module.py",
        "REPLACE_ME/tests/test_module.py": "tests/test_module.py",
        "REPLACE_ME/tests": "tests",
        "REPLACE_ME_FUNCTION_OR_CLASS_NAME": "compute_total",
        "REPLACE_ME_TEST_ASSERTION_OR_NAME": "test_compute_total",
        "REPLACE_ME_COMMAND_A_USER_WOULD_RUN":
            "PYTHONPATH=src python3 -c \"from module import "
            "compute_total; print('total=', compute_total([20, 22]))\"",
        "REPLACE_ME_EXPECTED_OUTPUT": "total= 42",
        "REPLACE_ME/README.md": "README.md",
        "REPLACE_ME_LABEL": "Total",
        "REPLACE_ME_README_HEADING": "Totals helper",
        "REPLACE_ME_SAMPLE_OR_OUTPUT": "sample.txt",
        "REPLACE_ME_REPO_DIR": ".",
        "REPLACE_ME_BRANCH": "main",
        "REPLACE_ME_COMMIT_SHA": sha,
        "REPLACE_ME": "compute_total feature",
        "a6c88971b9de857a2013a947e8512af12fa576a893fc1250929733578117e499": hashlib.sha256(
            (tmp_path / "tests" / "test_module.py")
            .read_bytes()).hexdigest(),
    })
    # Env fix, test-only: the template rightly says `python3` for
    # users, but PATH python3 may lack pytest while the interpreter
    # running this suite has it. Point filled commands at that
    # interpreter so the test proves the template, not the PATH.
    for check in filled["checks"]:
        if check["type"] == "command":
            check["command"] = check["command"].replace(
                "python3", shlex.quote(sys.executable), 1)
    _finish_slots(filled, tmp_path, monkeypatch,
                  "inputs/values.txt", 42)
    results = _run(filled, tmp_path)
    assert all(r.passed for r in results), [
        (r.name, r.failures) for r in results if not r.passed]


def test_filled_data_template_passes(tmp_path, monkeypatch):
    rows = ["id,name"] + [f"{i},item-{i}" for i in range(100)]
    (tmp_path / "data.csv").write_text("\n".join(rows) + "\n")
    (tmp_path / "summary.json").write_text(json.dumps({"rows": 100}))
    (tmp_path / "inputs").mkdir()
    (tmp_path / "inputs" / "source.csv").write_text(
        "\n".join(rows) + "\n")
    (tmp_path / "summary.txt").write_text("Rows: 100\n")
    (tmp_path / "README.md").write_text(
        _readme("Item export", "Rows", 100))
    filled = _replace(get_template("data"), {
        "REPLACE_ME/data.csv": "data.csv",
        "REPLACE_ME/summary.json": "summary.json",
        "REPLACE_ME_COLUMN_A": "id",
        "REPLACE_ME_COLUMN_B": "name",
        "REPLACE_ME_ROW_COUNT": "100",
        "REPLACE_ME/README.md": "README.md",
        "REPLACE_ME_LABEL": "Rows",
        "REPLACE_ME_README_HEADING": "Item export",
        "REPLACE_ME_SUMMARY_OR_LOCKED_SOURCE": "summary.txt",
        "REPLACE_ME": "item export",
    })
    # The summary placeholder is replaced by a number, not a string.
    summary = next(c for c in filled["checks"] if c["type"] == "json")
    summary["equals"] = 100
    _finish_slots(filled, tmp_path, monkeypatch,
                  "inputs/source.csv", 100)
    results = _run(filled, tmp_path)
    assert all(r.passed for r in results), [
        (r.name, r.failures) for r in results if not r.passed]


def test_filled_document_template_passes(tmp_path, monkeypatch):
    method = " ".join([
        "Survey responses were collected from every regional office.",
        "Interview notes were transcribed and checked against recordings.",
        "Sales figures came directly from the audited ledger export.",
        "Outliers were reviewed individually before any exclusion decision.",
        "Missing values were flagged rather than silently filled in.",
        "Each chart was rebuilt from raw data by a second analyst.",
        "Definitions stayed fixed across all reporting periods compared.",
        "Seasonal effects were separated from the underlying trend line.",
        "Customer segments were defined before results were examined.",
        "Uncertainty ranges accompany every headline figure reported here.",
        "Source files are archived with checksums for later verification.",
        "Assumptions are listed beside the calculations they affect most.",
        "Peer review covered both the code and the written summary.",
        "Corrections from reviewers were applied and rechecked in full.",
        "The final dataset matches the published tables cell by cell.",
        "Limitations are stated plainly so readers can judge weight.",
        "Field visits confirmed the survey picture in three locations.",
        "Response rates were highest where managers promoted participation.",
        "Free text answers were coded independently by two reviewers.",
        "Disagreements in coding were resolved against written definitions.",
        "Historical comparisons used restated figures where methods changed.",
        "Currency conversions used the published monthly average rates.",
        "No respondent could be identified from the reported breakdowns.",
        "Data retention follows the schedule approved by the board.",
        "Quality checks ran nightly during the collection window period.",
        "Errors found after publication would trigger a corrected release.",
        "Sampling weights reflect the known regional population shares.",
        "Confidence intervals widen where subgroup sizes become small.",
    ])
    conclusion = " ".join([
        "Growth concentrated in regions that adopted the new process.",
        "Retention improved most among customers onboarded last spring.",
        "Costs fell where automation replaced manual reconciliation work.",
        "Quality complaints dropped after the inspection step was added.",
        "Training gaps explain most remaining variation between teams.",
        "The pilot programme should expand to two further regions.",
        "Hiring plans need revision before the next planning cycle.",
        "Supplier delays remain the largest risk to delivery dates.",
        "Customer feedback supports keeping the simpler pricing structure.",
        "Further study should track outcomes over a full year.",
        "Budget requests follow directly from the measured demand change.",
        "Managers asked for monthly reporting instead of quarterly packs.",
        "The evidence does not support closing any regional office.",
        "Investment in tooling paid back faster than forecast models.",
        "Next quarter targets are set from the verified baseline figures.",
        "Overall the programme met its goals with room to improve.",
        "Regional directors accepted the recommendations without amendment.",
        "Finance will track savings against the verified baseline monthly.",
        "Operations owns the rollout timetable for the coming quarter.",
        "People teams will close the identified training gaps first.",
        "Procurement should renegotiate the delayed supplier contracts soon.",
        "Product planning can rely on the demand estimates presented.",
        "Risk registers were updated with the new delivery evidence.",
        "Communications will publish a plain language summary for staff.",
        "The board requested a follow up review in six months.",
        "Audit found the supporting records complete and well organised.",
        "Lessons from the pilot are documented for other programmes.",
        "Success measures for expansion are agreed before launch begins.",
    ])
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "source.txt").write_text("Total: 27\n")
    (tmp_path / "report.md").write_text(
        "# Quarterly Findings Report\n\nTotal: 27\n\n"
        f"## Method\n\n{method}\n\n"
        f"## Conclusion\n\n{conclusion}\n")
    filled = _replace(get_template("document"), {
        "REPLACE_ME/report.md": "report.md",
        "REPLACE_ME_TITLE": "Quarterly Findings Report",
        "REPLACE_ME_SECTION_HEADING": "## Method",
        "REPLACE_ME_FINAL_SECTION_HEADING": "## Conclusion",
        "REPLACE_ME_LABEL": "Total",
        "REPLACE_ME_LOCKED_SOURCE": "data/source.txt",
        "REPLACE_ME_TOTAL_FROM_LOCKED_INPUT": "27",
        "REPLACE_ME_RECOUNT_COMMAND_READING_LOCKED_INPUT":
            "python3 -c \"import re; print('Total:', "
            "re.search(r'Total: (\\d+)', "
            "open('data/source.txt').read()).group(1))\"",
        "REPLACE_ME": "quarterly report",
    })
    _finish_slots(filled, tmp_path, monkeypatch,
                  "data/source.txt", 27)
    results = _run(filled, tmp_path)
    assert all(r.passed for r in results), [
        (r.name, r.failures) for r in results if not r.passed]
