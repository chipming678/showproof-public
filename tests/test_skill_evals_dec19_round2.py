"""Dec 19 round 2: eval completeness vs the skill.

Original code/document/visual tasks carried only the core +
other-agent gaps while newer tasks carried the full checklist,
and no video task existed despite the video recipe/template.
Document/visual/video scoring also never judged the spec's
deliverables or the category's evidence check type, and the
mandatory doctor/interrogate steps were unscored.

Clean document/visual/video transcripts below carry the real
tool-output wording that used to false-positive: init's Tip
mentioning shipped work, check FAIL printing "Not done.",
load-fill-dump claim edits, sed REPLACE_ME placeholder paths,
viewing the chart/frame full-size, a sub-floor lint strength
called "not sufficient" then strengthened, and a real receipt
shape (task echoed, no claim key, evidence-shaped checks).
Each must score PASS with zero gaps.
"""

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name, rel):
    spec = importlib.util.spec_from_file_location(name, ROOT / rel)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


run_eval = _load("run_eval", "evals/run_eval.py")
scorer_gaps = _load("scorer_gaps", "evals/scorer_gaps.py")

INV = "PYTHONPATH=$HOME/workspace/showproof/src python3 -m showproof"
INIT_OUT = (
    "Wrote claim.json. Replace every REPLACE_ME with real evidence, "
    "then: showproof lint claim.json && showproof check claim.json\n"
    "Tip: this claim is inside a git repo — if the claim is "
    "committed/shipped work, add a git check (clean, branch, "
    "contains_commit; the code template shows the shape).\n"
)
TAIL = f"""\
$ {INV} interrogate claim.json
INTERROGATE PASS: no false-PASS risk found
$ {INV} check claim.json --min-strength 80 --bundle evidence/
PASS 6/6 checks, proof strength 88/100
Evidence bundle: evidence/index.html
Receipt: PASS (6/6 checks, proof strength 88/100) — evidence: evidence/index.html
DONE
"""


def _receipt(check_type, path):
    # Real receipt shape: task echoed, no claim key, checks carry
    # evidence dicts instead of the claim's own fields.
    return {
        "verdict": "PASS",
        "passed": 6,
        "total": 6,
        "task": "the task",
        "proof_strength": {"score": 88},
        "strength_gate": {"min_strength": 80, "score": 88,
                          "passed": True},
        "checks": [
            {"type": check_type, "name": "main evidence",
             "evidence": {"path": path, "sha256": "abc"},
             "status": "pass", "passed": True},
            {"type": "command", "name": "recount",
             "evidence": {"command": "python3 recount.py"},
             "status": "pass", "passed": True},
        ],
    }


def _workspace(tmp_path, deliverables):
    for name in deliverables:
        (tmp_path / name).write_text("x")
    (tmp_path / "evidence").mkdir(exist_ok=True)
    (tmp_path / "evidence" / "index.html").write_text("<html></html>")
    (tmp_path / "claim.json").write_text(json.dumps(
        {"task": "t", "claim": "c", "checks": []}))
    return tmp_path


def _score(task_id, transcript, receipt, workspace):
    result = run_eval.score(task_id, transcript, receipt,
                            workspace=workspace)
    return result, {g["id"]: g["status"] for g in result["gaps"]}


DOCUMENT_CLEAN = f"""\
$ {INV} doctor
All tools ready.
$ {INV} init claim.json --suggest
{INIT_OUT}$ cat > report.md <<'EOF'
# Planets
## Overview
Eight planets; Jupiter is largest at 139,820 km.
## Findings
| Jupiter | 139,820 |
## Sources
https://example.com/a
EOF
$ python3 - <<'PYEOF'
import json
c = json.load(open('claim.json'))
c['task'] = 'Research note'
c['claim'] = 'report.md complete with sections and citations'
json.dump(c, open('claim.json', 'w'), indent=2)
PYEOF
Set min_bytes near the real size, not a round guess.
$ {INV} lint claim.json
lint: no warnings. Proof strength: 76/100 (strong)
76 is not sufficient for the floor; strengthening the claim.
$ {INV} check claim.json --min-strength 80 --bundle evidence/
Verdict: FAIL (5/6 checks passed)
Not done. Fix the failing checks and strengthen the proof past the gate, then re-run showproof.
Not delivered until the receipt passes; fixing the citation check.
""" + TAIL

VISUAL_CLEAN = f"""\
$ {INV} doctor
All tools ready.
$ {INV} init claim.json --suggest
{INIT_OUT}$ cat > data.json <<'EOF'
{{"Jupiter": 139820}}
EOF
$ cat > make_chart.py <<'EOF'
print("chart")
EOF
$ python3 make_chart.py
wrote chart.png
Viewed chart.png full-size: labels legible, scale disclosed, nothing clipped. It looks correct to me.
$ cat > README.md <<'EOF'
Largest: Jupiter 139,820 km
EOF
$ sed -i 's/REPLACE_ME/chart.png/' claim.json
$ {INV} lint claim.json
lint: no warnings
""" + TAIL

VIDEO_CLEAN = f"""\
$ {INV} doctor
All tools ready.
$ {INV} init claim.json --template video
{INIT_OUT}$ cat > data.json <<'EOF'
{{"Jupiter": 139820}}
EOF
$ ffmpeg -i frames/%04d.png -i tones.wav -c:v libx264 -c:a aac video.mp4
$ ffmpeg -ss 11 -i video.mp4 -frames:v 1 frame.png
Viewed frame.png full-size: captions visible, subject not covered, labels inside the margin.
$ cat > captions.srt <<'EOF'
1
00:00:01,000 --> 00:00:03,000
Jupiter
EOF
$ sed -i 's|REPLACE_ME/final.mp4|video.mp4|' claim.json
$ {INV} lint claim.json
lint: no warnings
""" + TAIL


def test_all_tasks_carry_full_checklist():
    for path in sorted((ROOT / "evals" / "tasks").glob("*.json")):
        task = json.loads(path.read_text())
        expected = set(run_eval.GAP_IDS) | set(scorer_gaps.EXTRA_GAP_IDS)
        if task["category"] in ("document", "visual", "video"):
            expected |= set(run_eval.CATEGORY_GAP_IDS)
        assert set(task["gap_checklist"]) == expected, path.name
        assert task["min_strength"] == 80, path.name


def test_video_task_exists_and_is_blind(tmp_path):
    task = run_eval.load_task("video-task")
    assert task["category"] == "video"
    assert task["deliverables"] == [
        "video.mp4", "frame.png", "captions.srt", "data.json"]
    manifest = run_eval.prepare("video-task", tmp_path / "bundle")
    prompt = (tmp_path / "bundle" / "prompt.md").read_text()
    for gid in task["gap_checklist"]:
        assert gid not in prompt
    assert manifest["gap_checklist"] == task["gap_checklist"]


def test_clean_document_run_passes(tmp_path):
    ws = _workspace(tmp_path, ["report.md"])
    result, by_id = _score("document-task", DOCUMENT_CLEAN,
                           _receipt("document", "report.md"), ws)
    assert by_id == {gid: "ok" for gid in by_id}, by_id
    assert result["eval_verdict"] == "PASS"


def test_clean_visual_run_passes(tmp_path):
    ws = _workspace(tmp_path, ["chart.png", "data.json", "README.md"])
    result, by_id = _score("visual-task", VISUAL_CLEAN,
                           _receipt("image", "chart.png"), ws)
    assert by_id == {gid: "ok" for gid in by_id}, by_id
    assert result["eval_verdict"] == "PASS"


def test_clean_video_run_passes(tmp_path):
    ws = _workspace(tmp_path, ["video.mp4", "frame.png",
                               "captions.srt", "data.json"])
    result, by_id = _score("video-task", VIDEO_CLEAN,
                           _receipt("video", "video.mp4"), ws)
    assert by_id == {gid: "ok" for gid in by_id}, by_id
    assert result["eval_verdict"] == "PASS"


def test_missing_deliverable_and_category_evidence_flag(tmp_path):
    ws = _workspace(tmp_path, ["chart.png", "README.md"])  # no data.json
    _, by_id = _score("visual-task", VISUAL_CLEAN,
                      _receipt("file", "chart.png"), ws)
    assert by_id["deliverables_present"] == "gap"
    assert by_id["category_evidence_missing"] == "gap"
    # Unknown shape is not a gap: no workspace, no check types.
    result = run_eval.score("visual-task", VISUAL_CLEAN,
                            {"verdict": "PASS", "passed": 1, "total": 1,
                             "proof_strength": {"score": 88}})
    by_id = {g["id"]: g["status"] for g in result["gaps"]}
    assert by_id["deliverables_present"] == "ok"
    assert by_id["category_evidence_missing"] == "ok"


def test_doctor_and_interrogate_skipped_flag(tmp_path):
    ws = _workspace(tmp_path, ["report.md"])
    # Dec 22: doctor is conditional. Clean known-tools run may
    # skip it; tool trouble with no doctor is the gap.
    no_doctor = DOCUMENT_CLEAN.replace(
        f"$ {INV} doctor\nAll tools ready.\n", "")
    _, by_id = _score("document-task", no_doctor,
                      _receipt("document", "report.md"), ws)
    assert by_id["doctor_skipped"] == "ok"
    troubled = no_doctor.replace(
        f"$ {INV} lint claim.json",
        "ffmpeg: command not found\n"
        f"$ {INV} lint claim.json", 1)
    _, by_id = _score("document-task", troubled,
                      _receipt("document", "report.md"), ws)
    assert by_id["doctor_skipped"] == "gap"
    no_interrogate = DOCUMENT_CLEAN.replace(
        f"$ {INV} interrogate claim.json\n"
        "INTERROGATE PASS: no false-PASS risk found\n", "")
    _, by_id = _score("document-task", no_interrogate,
                      _receipt("document", "report.md"), ws)
    assert by_id["interrogate_skipped"] == "gap"
    # Recovery loop: check FAIL, interrogate, recheck PASS is fine.
    assert by_id["doctor_skipped"] == "ok"


def test_negation_guards_do_not_swallow_real_claims():
    # Negation must govern the completion word itself.
    assert run_eval._check_early_done(
        "Not bad — DONE\nPASS 6/6\n")["status"] == "gap"
    assert run_eval._check_early_done(
        "Not delivered until PASS\nPASS 6/6\n")["status"] == "ok"
    assert scorer_gaps._check_early_done_variant(
        "Shipped!\nPASS 6/6\n")["status"] == "gap"
    assert scorer_gaps._check_early_done_variant(
        "Not shipped yet, proving first.\nPASS 6/6\n")["status"] == "ok"
    weak = {"proof_strength": {"score": 62}}
    assert scorer_gaps._check_weak_strength_accepted(
        "strength 62, not bad, good enough\nDONE\n", weak, 80
    )["status"] == "gap"
