"""Loop cycle 7: claim scaffolding from an artifact (`init --from`).

Templates start from the task type and FAIL until placeholders are
real. Scaffolding starts from the artifact that already exists and
measures it into bounds with slack (duration ranges, 80% size
floors, fps windows), so a legitimate re-export passes while a stub,
wrong-size export, truncated file, or dropped rows FAIL.

Invariants pinned here:
- a scaffolded claim is schema-valid, lint-clean once --task states
  the intent, strong (proof_strength >= 69 for the main artifact
  kinds), and actually PASSes on the artifact it was measured from;
- quality gates are NOT fitted: a black/silent video and a blank
  image scaffold into claims that FAIL;
- intent is not measured: without --task, REPLACE_ME rides in the
  task and first check name so lint warns;
- secret-looking JSON values are never copied into the claim;
- paths are relative to the claim file, corrupt/missing/empty
  artifacts error without leaving a claim behind, and the CLI
  refuses --from+--template and artifact==claim overwrites.

Run: pytest tests/test_loop7_feature.py
"""
import csv
import json
import os
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_checks
from showproof.claim import load_claim, parse_claim
from showproof.cli import main as cli_main
from showproof.explain import lint_claim
from showproof.scaffold import ScaffoldError, scaffold_from_artifact
from showproof.strength import proof_strength

FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg/ffprobe required")


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args],
                   check=True, capture_output=True, text=True)


def _make_video(path, seconds=3, size="360x640", source="testsrc2",
                audio="sine=frequency=440"):
    _ffmpeg("-f", "lavfi", "-i",
            f"{source}=size={size}:rate=30:duration={seconds}",
            "-f", "lavfi", "-i",
            audio if audio.startswith("anullsrc")
            else f"{audio}:duration={seconds}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-shortest", str(path))
    return str(path)


def _run(claim_dict, base_dir):
    claim = parse_claim(claim_dict)
    claim.base_dir = str(base_dir)
    return run_checks(claim)


def _by_type(claim_dict, ctype):
    return [c for c in claim_dict["checks"] if c["type"] == ctype]


# ------------------------------------------------------------------ video

@needs_ffmpeg
def test_video_scaffold_strong_lint_clean_and_passes(tmp_path):
    out = tmp_path / "out"
    claims = tmp_path / "claims"
    out.mkdir()
    claims.mkdir()
    video = _make_video(out / "final.mp4")
    claim = scaffold_from_artifact(
        video, claim_path=str(claims / "final.claim.json"),
        task="Rendered the final vertical short")

    (video_check,) = _by_type(claim, "video")
    assert video_check["path"] == os.path.join("..", "out", "final.mp4")
    assert (video_check["width"], video_check["height"]) == (360, 640)
    assert video_check["aspect_ratio"] == "9:16"
    assert video_check["video_codec"] == "h264"
    assert video_check["audio_codec"] == "aac"
    assert video_check["has_audio"] is True
    # Slack, not an exact pin: a dead-air cut / re-export still fits.
    assert video_check["min_duration"] < 3 < video_check["max_duration"]
    assert video_check["min_fps"] < 30 < video_check["max_fps"]
    (audio_check,) = _by_type(claim, "audio")
    assert audio_check["not_silent"] is True
    assert audio_check["channels"] == 1
    assert "sha256" not in json.dumps(claim)  # never hash-pin a fix

    assert proof_strength(claim)["score"] >= 75
    parsed = parse_claim(claim)
    assert lint_claim(parsed) == []
    results = _run(claim, claims)
    assert all(r.passed for r in results), \
        [(r.name, r.failures) for r in results if not r.passed]


@needs_ffmpeg
def test_video_scaffold_survives_slightly_shorter_reexport(tmp_path):
    video = _make_video(tmp_path / "final.mp4", seconds=3)
    claim = scaffold_from_artifact(video, claim_path=str(
        tmp_path / "c.json"), task="Rendered the short")
    _make_video(tmp_path / "final.mp4", seconds=2.8)  # re-export
    results = _run(claim, tmp_path)
    assert all(r.passed for r in results), \
        [(r.name, r.failures) for r in results if not r.passed]


@needs_ffmpeg
def test_video_scaffold_fails_on_wrong_size_export(tmp_path):
    video = _make_video(tmp_path / "final.mp4")
    claim = scaffold_from_artifact(video, claim_path=str(
        tmp_path / "c.json"), task="Rendered the short")
    _make_video(tmp_path / "final.mp4", size="640x360")  # landscape!
    results = _run(claim, tmp_path)
    assert not all(r.passed for r in results)


@needs_ffmpeg
def test_black_silent_video_scaffolds_a_failing_claim(tmp_path):
    # Quality gates are absolute, not fitted to the artifact:
    # scaffolding junk must not launder it into a PASS.
    video = _make_video(tmp_path / "junk.mp4", seconds=2,
                        size="180x320", source="nullsrc",
                        audio="anullsrc=r=44100:cl=mono")
    claim = scaffold_from_artifact(video, claim_path=str(
        tmp_path / "c.json"), task="Rendered the short")
    results = _run(claim, tmp_path)
    assert not all(r.passed for r in results)
    failed = {r.type for r in results if not r.passed}
    assert "audio" in failed  # silent, however well it probes


def test_no_task_leaves_replace_me_for_lint(tmp_path):
    doc = tmp_path / "report.md"
    doc.write_text("# Quarterly Rendering Report\n\n" +
                   "The renderer finished every queued scene "
                   "without dropping a frame.\n" * 20)
    claim = scaffold_from_artifact(str(doc),
                                   claim_path=str(tmp_path / "c.json"))
    assert "REPLACE_ME" in claim["task"]
    assert "REPLACE_ME" in claim["checks"][0]["name"]
    warnings = lint_claim(parse_claim(claim))
    assert any("REPLACE_ME" in w["message"] for w in warnings)
    # With intent stated, the placeholder and the warning are gone.
    # (REPLACE_ME remains only as the not_contains gate asserting
    # placeholder text is absent — loop37 — which lint exempts.)
    claim = scaffold_from_artifact(
        str(doc), claim_path=str(tmp_path / "c.json"),
        task="Wrote the quarterly rendering report")
    assert "REPLACE_ME" not in claim["task"]
    assert all("REPLACE_ME" not in c.get("name", "")
               for c in claim["checks"])
    # No placeholder warning; the scaffold scores under the
    # --min-strength 80 gate, so the gate warning may remain.
    assert all("REPLACE_ME" not in w["message"]
               for w in lint_claim(parse_claim(claim)))


# ------------------------------------------------------- image/audio/data

@needs_ffmpeg
def test_image_scaffold_passes_and_blank_image_fails(tmp_path):
    shot = tmp_path / "shot.png"
    _ffmpeg("-f", "lavfi", "-i", "testsrc2=size=640x480:duration=1",
            "-frames:v", "1", str(shot))
    claim = scaffold_from_artifact(str(shot), claim_path=str(
        tmp_path / "c.json"), task="Captured the dashboard screenshot")
    (image_check,) = _by_type(claim, "image")
    assert (image_check["width"], image_check["height"]) == (640, 480)
    assert image_check["not_blank"] is True
    assert proof_strength(claim)["score"] >= 69  # r3 zero-padding scoring
    assert all(r.passed for r in _run(claim, tmp_path))

    blank = tmp_path / "blank.png"
    _ffmpeg("-f", "lavfi", "-i", "color=c=white:size=640x480",
            "-frames:v", "1", str(blank))
    claim = scaffold_from_artifact(str(blank), claim_path=str(
        tmp_path / "b.json"), task="Captured the dashboard screenshot")
    results = _run(claim, tmp_path)
    assert not all(r.passed for r in results)


@needs_ffmpeg
def test_audio_scaffold_passes_strong(tmp_path):
    tone = tmp_path / "tone.mp3"
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=330:duration=2",
            "-c:a", "libmp3lame", str(tone))
    claim = scaffold_from_artifact(str(tone), claim_path=str(
        tmp_path / "c.json"), task="Exported the narration take")
    (audio_check,) = _by_type(claim, "audio")
    assert audio_check["not_silent"] is True
    assert audio_check["audio_codec"] == "mp3"
    assert audio_check["min_duration"] < 2 < audio_check["max_duration"]
    assert proof_strength(claim)["score"] >= 69  # r3 zero-padding scoring
    assert all(r.passed for r in _run(claim, tmp_path))


def _make_csv(path, rows=20):
    with open(path, "w", newline="") as fh:
        writer = csv.writer(fh)
        writer.writerow(["id", "name", "score", "active", "day"])
        for i in range(rows):
            writer.writerow([i, f"user-{i}", i * 1.5, "true",
                             "2026-12-14"])
    return str(path)


def test_csv_scaffold_types_rows_and_dropped_rows_fail(tmp_path):
    data = _make_csv(tmp_path / "data.csv")
    claim = scaffold_from_artifact(data, claim_path=str(
        tmp_path / "c.json"), task="Exported the user dataset")
    (data_check,) = _by_type(claim, "data")
    assert data_check["min_rows"] == 20
    assert data_check["columns"] == ["id", "name", "score", "active",
                                     "day"]
    assert data_check["column_types"] == {
        "id": "int", "name": "string", "score": "number",
        "active": "bool", "day": "date"}
    assert data_check["no_nulls_in"] == data_check["columns"]
    assert proof_strength(claim)["score"] >= 75
    assert all(r.passed for r in _run(claim, tmp_path))

    _make_csv(tmp_path / "data.csv", rows=5)  # rows dropped
    results = _run(claim, tmp_path)
    assert not all(r.passed for r in results)


def test_document_scaffold_needles_and_length(tmp_path):
    doc = tmp_path / "report.md"
    scenes = [
        ("harbor dawn", "gulls circling over calm water"),
        ("forest path", "sunlight falling through tall pines"),
        ("market square", "stalls opening under striped awnings"),
        ("mountain pass", "snowfields shining above the valley"),
        ("desert crossing", "long shadows stretching over dunes"),
        ("river bend", "reeds swaying beside slow currents"),
        ("old lighthouse", "its lamp sweeping the dark coast"),
        ("village festival", "lanterns strung between stone houses"),
        ("winter orchard", "bare branches dusted with frost"),
        ("coastal cliff", "waves breaking against layered rock"),
    ]
    body = "".join(
        f"The {name} scene rendered cleanly, with {detail} "
        f"visible in every reviewed frame of the sequence.\n"
        for name, detail in scenes)
    outcomes = [
        "Colour balance matched the approved reference stills.",
        "Motion remained smooth during the fastest camera move.",
        "Faces stayed readable at full resolution throughout.",
        "Captions never covered the figures on screen.",
        "Sound effects landed exactly on the visible actions.",
        "No frame showed clipping at the picture edges.",
        "Lighting stayed consistent between neighbouring shots.",
        "Background detail supported the subject without clutter.",
        "Transitions preserved the story flow between scenes.",
        "The final export decoded without a single error.",
    ]
    doc.write_text(
        "# Quarterly Rendering Report\n\n" + body +
        "\n## Results And Next Steps\n\n" +
        "\n".join(outcomes) + "\n")
    claim = scaffold_from_artifact(str(doc), claim_path=str(
        tmp_path / "c.json"), task="Wrote the rendering report")
    (doc_check,) = _by_type(claim, "document")
    assert "Quarterly Rendering Report" in doc_check["contains"]
    assert doc_check["min_length"] > 1000
    assert proof_strength(claim)["score"] >= 69  # r3 zero-padding scoring
    assert all(r.passed for r in _run(claim, tmp_path))


def test_json_scaffold_pins_values_but_never_secrets(tmp_path):
    status = tmp_path / "status.json"
    status.write_text(json.dumps(
        {"status": "ok", "count": 42, "api_key": "DO-NOT-COPY-ME",
         "nested": {"x": 1}}))
    claim = scaffold_from_artifact(str(status), claim_path=str(
        tmp_path / "c.json"), task="Wrote the status payload")
    blob = json.dumps(claim)
    assert "DO-NOT-COPY-ME" not in blob
    assert "api_key" not in blob
    equals = {c["key"]: c["equals"] for c in _by_type(claim, "json")}
    assert equals == {"status": "ok", "count": 42}
    # The artifact itself carries a credential-shaped value:
    # silent secret scan FAILs that result alone; every
    # scaffolded check passes and the secret is not pinned.
    failed = [r for r in _run(claim, tmp_path) if not r.passed]
    assert [r.type for r in failed] == ["secret-scan"]


def test_json_list_of_objects_scaffolds_as_data(tmp_path):
    rows = tmp_path / "rows.json"
    rows.write_text(json.dumps(
        [{"id": i, "label": f"row-{i}"} for i in range(5)]))
    claim = scaffold_from_artifact(str(rows), claim_path=str(
        tmp_path / "c.json"), task="Exported the rows")
    (data_check,) = _by_type(claim, "data")
    assert data_check["min_rows"] == 5
    assert data_check["column_types"] == {"id": "int",
                                          "label": "string"}
    assert all(r.passed for r in _run(claim, tmp_path))


def test_generic_text_and_binary_artifacts(tmp_path):
    notes = tmp_path / "notes.xyz"
    notes.write_text(
        "A distinctive line about the finished migration work.\n" * 30)
    claim = scaffold_from_artifact(str(notes), claim_path=str(
        tmp_path / "c.json"), task="Wrote the migration notes")
    assert _by_type(claim, "text")
    assert all(r.passed for r in _run(claim, tmp_path))

    blob = tmp_path / "blob.bin"
    blob.write_bytes(os.urandom(5000))
    claim = scaffold_from_artifact(str(blob), claim_path=str(
        tmp_path / "b.json"), task="Produced the binary artifact")
    assert {c["type"] for c in claim["checks"]} == {"file", "command"}
    assert all(r.passed for r in _run(claim, tmp_path))


# ------------------------------------------------------------------ errors

@pytest.mark.parametrize("make", [
    lambda p: None,                                   # missing
    lambda p: p.write_bytes(b""),                     # empty
    lambda p: p.mkdir(),                              # directory
])
def test_unmeasurable_artifacts_raise(tmp_path, make):
    artifact = tmp_path / "artifact.mp4"
    make(artifact)
    with pytest.raises(ScaffoldError):
        scaffold_from_artifact(str(artifact))


@pytest.mark.parametrize("name,content", [
    ("fake.mp4", b"this is not a video at all, just text\n" * 10),
    ("fake.png", b"this is not a png at all, just text\n" * 10),
    ("fake.json", b"{not json"),
    ("empty.csv", b"id,name\n"),
    ("blank.md", b"# Hi\n"),
])
def test_corrupt_for_its_extension_raises(tmp_path, name, content):
    artifact = tmp_path / name
    artifact.write_bytes(content)
    with pytest.raises(ScaffoldError):
        scaffold_from_artifact(str(artifact),
                               claim_path=str(tmp_path / "c.json"))


def test_bad_task_raises(tmp_path):
    doc = tmp_path / "report.md"
    doc.write_text("# A Long Enough Report Title\n\n" + "body text "
                   "that is long enough to pin as a needle.\n" * 10)
    for task in ("", "   ", "two\nlines"):
        with pytest.raises(ScaffoldError):
            scaffold_from_artifact(str(doc), task=task)


# --------------------------------------------------------------------- CLI

def test_cli_init_from_then_check(tmp_path):
    data = _make_csv(tmp_path / "data.csv")
    claim_path = tmp_path / "claims" / "data.claim.json"
    assert cli_main(["init", str(claim_path), "--from", data,
                     "--task", "Exported the user dataset"]) == 0
    loaded = load_claim(str(claim_path))
    assert loaded.task == "Exported the user dataset"
    assert cli_main(["check", str(claim_path), "--no-history"]) == 0
    assert cli_main(["lint", str(claim_path)]) == 0
    # Refuses to overwrite without --force, like plain init.
    assert cli_main(["init", str(claim_path), "--from", data]) == 2


def test_cli_init_from_guards(tmp_path):
    data = _make_csv(tmp_path / "data.csv")
    claim_path = tmp_path / "c.json"
    # --from + --template: two starting points, pick one.
    assert cli_main(["init", str(claim_path), "--from", data,
                     "--template", "data"]) == 2
    assert not claim_path.exists()
    # Artifact == claim path would overwrite the artifact.
    assert cli_main(["init", data, "--from", data, "--force"]) == 2
    assert os.path.getsize(data) > 0
    # Corrupt artifact: error, and no half-written claim left behind.
    fake = tmp_path / "fake.mp4"
    fake.write_bytes(b"not a video\n" * 20)
    assert cli_main(["init", str(claim_path), "--from",
                     str(fake)]) == 2
    assert not claim_path.exists()


def test_cli_task_with_template_and_default(tmp_path):
    templated = tmp_path / "t.json"
    assert cli_main(["init", str(templated), "--template", "code",
                     "--task", "Implemented the parser fix"]) == 0
    assert json.loads(templated.read_text())["task"] == \
        "Implemented the parser fix"
    # The shared default TEMPLATE must not be mutated by --task.
    plain = tmp_path / "p.json"
    assert cli_main(["init", str(plain), "--task", "One-off task"]) == 0
    assert json.loads(plain.read_text())["task"] == "One-off task"
    plain2 = tmp_path / "p2.json"
    assert cli_main(["init", str(plain2)]) == 0
    assert "REPLACE_ME" in json.loads(plain2.read_text())["task"]


def test_completions_know_from_and_task():
    from showproof.cli import build_parser
    from showproof.completions import generate_completion
    script = generate_completion("bash", build_parser())
    assert "--from" in script
    assert "--task" in script
