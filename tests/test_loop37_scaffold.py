"""Loop cycle-37 adversarial tests: init/scaffold round 2.

Junk artifacts must not scaffold into a PASS, and init must not
overwrite through aliases:

- a frozen textured frame looped as "video" passed 99/100;
  scaffold now sets the absolute not_static gate;
- a click padded with silence passed not_silent (a peak test);
  longer scaffolded audio carries max_silence_ratio;
- an all-null dataset (500 padded ",,," rows) passed lint-clean
  at 78/100, and placeholder cells passed with no REPLACE_ME
  anywhere in the claim to warn on; all-null is refused and
  text/data/json/document scaffolds carry a not_contains
  REPLACE_ME gate (lint/strength exempt the gate itself);
- HTML-comment / display:none markdown pinned the hidden line as
  its needle; invisible PDF text and white/vanish DOCX text are
  refused; all-empty JSON objects scaffolded exists-pins;
- init wrote through symlinks (claim symlink -> artifact
  overwrote the artifact, dangling links created files
  elsewhere), hardlink/symlink-dir aliases bypassed the
  artifact==claim guard, and --force onto a FIFO hung.

Run: pytest tests/test_loop37_scaffold.py
"""
import json
import os
import shutil
import struct
import subprocess
import sys
import zipfile
import zlib

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_checks
from showproof.claim import ClaimError, parse_claim
from showproof.cli import main as cli_main
from showproof.explain import lint_claim
from showproof.scaffold import ScaffoldError, scaffold_from_artifact
from showproof.strength import proof_strength

FFMPEG = shutil.which("ffmpeg") and shutil.which("ffprobe")
needs_ffmpeg = pytest.mark.skipif(not FFMPEG, reason="ffmpeg/ffprobe required")


def _ffmpeg(*args):
    subprocess.run(["ffmpeg", "-v", "error", "-y", *args],
                   check=True, capture_output=True, text=True)


def _run(claim_dict, base_dir):
    claim = parse_claim(claim_dict)
    claim.base_dir = str(base_dir)
    return run_checks(claim)


def _passed(claim_dict, base_dir):
    return all(r.passed for r in _run(claim_dict, base_dir))


def _scaffold(tmp_path, name, task="Did the claimed work"):
    return scaffold_from_artifact(
        str(tmp_path / name), claim_path=str(tmp_path / "c.json"),
        task=task)


def _make_moving_video(path, seconds=3):
    _ffmpeg("-f", "lavfi", "-i",
            f"testsrc2=size=360x640:rate=30:duration={seconds}",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
            "-shortest", str(path))


def _make_static_video(path, seconds=3):
    frame = str(path) + ".png"
    _ffmpeg("-f", "lavfi", "-i",
            "testsrc2=size=360x640:rate=30:duration=0.1",
            "-frames:v", "1", frame)
    _ffmpeg("-loop", "1", "-i", frame,
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={seconds}",
            "-c:v", "libx264", "-pix_fmt", "yuv420p", "-r", "30",
            "-t", str(seconds), "-c:a", "aac", "-shortest", str(path))


# ------------------------------------------------------------- video --

@needs_ffmpeg
def test_static_video_scaffolds_a_failing_claim(tmp_path):
    _make_static_video(tmp_path / "static.mp4")
    claim = _scaffold(tmp_path, "static.mp4")
    (video,) = [c for c in claim["checks"] if c["type"] == "video"]
    assert video["not_static"] is True
    results = _run(claim, tmp_path)
    assert not all(r.passed for r in results)
    failed = [r for r in results if not r.passed]
    assert any("static" in f for r in failed for f in r.failures)


@needs_ffmpeg
def test_moving_video_passes_and_static_swap_fails(tmp_path):
    _make_moving_video(tmp_path / "final.mp4")
    claim = _scaffold(tmp_path, "final.mp4")
    assert _passed(claim, tmp_path)
    assert proof_strength(claim)["score"] >= 75
    # Artifact changes between scaffold and check: same spec,
    # frozen picture. The bounds alone would pass it.
    _make_static_video(tmp_path / "final.mp4")
    assert not _passed(claim, tmp_path)


def test_not_static_must_be_bool(tmp_path):
    with pytest.raises(ClaimError):
        parse_claim({"task": "t", "claim": "c", "checks": [
            {"type": "video", "path": "v.mp4", "not_static": 1}]})


# ------------------------------------------------------------- audio --

@needs_ffmpeg
def test_silent_and_click_padded_audio_fail(tmp_path):
    _ffmpeg("-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
            "-t", "2", str(tmp_path / "silent.wav"))
    assert not _passed(_scaffold(tmp_path, "silent.wav"), tmp_path)

    # 50ms of tone padded with ~10s of silence: peak is loud,
    # the track is still junk.
    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=0.05",
            "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
            "-filter_complex", "[0][1]concat=n=2:v=0:a=1",
            "-t", "10", str(tmp_path / "click.wav"))
    claim = _scaffold(tmp_path, "click.wav")
    (audio,) = [c for c in claim["checks"] if c["type"] == "audio"]
    assert audio["max_silence_ratio"] == 0.95
    assert not _passed(claim, tmp_path)

    _ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=2",
            str(tmp_path / "tone.wav"))
    assert _passed(_scaffold(tmp_path, "tone.wav"), tmp_path)


@needs_ffmpeg
def test_blank_transparent_and_svg_images_fail(tmp_path):
    _ffmpeg("-f", "lavfi", "-i",
            "color=c=black@0.0:size=640x480,format=rgba",
            "-frames:v", "1", str(tmp_path / "transparent.png"))
    assert not _passed(_scaffold(tmp_path, "transparent.png"),
                       tmp_path)
    (tmp_path / "blank.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" width="640" '
        'height="480"><rect width="640" height="480" '
        'fill="white"/></svg>')
    assert not _passed(_scaffold(tmp_path, "blank.svg"), tmp_path)


# -------------------------------------------------------- data / json --

def test_all_null_dataset_refused(tmp_path):
    (tmp_path / "nulls.csv").write_text(
        "id,name,score,note\n" + ",,,\n" * 500)
    with pytest.raises(ScaffoldError, match="every value is null"):
        _scaffold(tmp_path, "nulls.csv")
    (tmp_path / "nulls.jsonl").write_text(
        '{"id": null, "name": null}\n' * 50)
    with pytest.raises(ScaffoldError, match="every value is null"):
        _scaffold(tmp_path, "nulls.jsonl")
    (tmp_path / "empty.csv").write_text("id,name\n")
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, "empty.csv")


def test_placeholder_cells_fail_then_fix_passes(tmp_path):
    (tmp_path / "data.csv").write_text(
        "id,name\n1,REPLACE_ME\n2,REPLACE_ME\n")
    claim = _scaffold(tmp_path, "data.csv")
    (data,) = [c for c in claim["checks"] if c["type"] == "data"]
    assert "REPLACE_ME" in data["not_contains"]  # gate widened loop-103
    assert not _passed(claim, tmp_path)
    # The gate itself is not an unfilled placeholder: lint and
    # strength must not cap the claim for carrying it.
    warnings = lint_claim(parse_claim(claim))
    assert not any("REPLACE_ME" in w["message"] for w in warnings)
    assert proof_strength(claim)["score"] > 49
    (tmp_path / "data.csv").write_text(
        "id,name\n1,alphaaaa\n2,betaaaaa\n")
    assert _passed(claim, tmp_path)


def test_clean_dataset_swapped_for_placeholder_fails(tmp_path):
    (tmp_path / "data.csv").write_text(
        "id,name,score\n1,alpha,9\n2,beta,7\n3,gamma,5\n")
    claim = _scaffold(tmp_path, "data.csv")
    assert _passed(claim, tmp_path)
    assert not any("REPLACE_ME" in w["message"]
                   for w in lint_claim(parse_claim(claim)))
    (tmp_path / "data.csv").write_text(
        "id,name,score\n1,REPLACE_ME,9\n2,beta,7\n3,gamma,5\n")
    assert not _passed(claim, tmp_path)


def test_json_placeholder_gate_and_unicode_escape(tmp_path):
    (tmp_path / "status.json").write_text(json.dumps(
        {"status": "REPLACE_ME", "count": 42}))
    claim = _scaffold(tmp_path, "status.json")
    # The placeholder value is never pinned as expected content.
    equals = {c.get("key"): c.get("equals")
              for c in claim["checks"] if c["type"] == "json"}
    assert equals == {"count": 42}
    assert not _passed(claim, tmp_path)
    # Unicode-escaping the marker past a raw-text search fails too.
    (tmp_path / "status.json").write_text(
        '{"status": "REPLACE\\u005fME", "count": 42}')
    assert not _passed(claim, tmp_path)
    (tmp_path / "status.json").write_text(json.dumps(
        {"status": "ok", "count": 42}))
    assert _passed(claim, tmp_path)


def test_json_all_empty_refused_nested_exists_ok(tmp_path):
    (tmp_path / "empty.json").write_text(json.dumps(
        {"a": None, "b": "", "c": [], "d": {}}))
    with pytest.raises(ScaffoldError, match="no pinnable"):
        _scaffold(tmp_path, "empty.json")
    (tmp_path / "nested.json").write_text(json.dumps(
        {"config": {"x": 1, "y": 2}}))
    claim = _scaffold(tmp_path, "nested.json")
    assert _passed(claim, tmp_path)
    warnings = lint_claim(parse_claim(claim))
    assert not any("absence-only" in w["message"] for w in warnings)
    assert not any("REPLACE_ME" in w["message"] for w in warnings)


# ----------------------------------------------------------- documents --

def test_placeholder_document_gate(tmp_path):
    body = "".join(
        f"Scene {name} finished rendering with {detail} intact "
        f"and no dropped frames in the exported sequence.\n"
        for name, detail in [
            ("harbor", "morning light"), ("forest", "deep shadow"),
            ("market", "bright awnings"), ("mountain", "snow glare"),
            ("desert", "heat shimmer"), ("river", "water sparkle"),
            ("lighthouse", "lamp glow"), ("festival", "lantern colour"),
            ("orchard", "frost detail"), ("cliff", "sea spray"),
            ("meadow", "wildflower colour"), ("canyon", "rock texture"),
        ])
    (tmp_path / "report.md").write_text(
        "# Quarterly Rendering Report\n\n" + body
        + "\nREPLACE_ME: results section still to write here.\n")
    claim = _scaffold(tmp_path, "report.md")
    (doc,) = [c for c in claim["checks"] if c["type"] == "document"]
    assert "REPLACE_ME" in doc["not_contains"]  # gate widened loop-103
    assert all("REPLACE_ME" not in n for n in doc["contains"])
    assert not _passed(claim, tmp_path)
    (tmp_path / "report.md").write_text(
        "# Quarterly Rendering Report\n\n" + body)
    assert _passed(claim, tmp_path)


def test_placeholder_only_document_and_generic_refused(tmp_path):
    (tmp_path / "tmpl.md").write_text(
        "# REPLACE_ME Report Title Here\n\n"
        + "REPLACE_ME body text that is long enough to pin.\n" * 5)
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, "tmpl.md")
    (tmp_path / "notes.xyz").write_text(
        "REPLACE_ME distinctive placeholder line here.\n" * 10)
    with pytest.raises(ScaffoldError, match="placeholder"):
        _scaffold(tmp_path, "notes.xyz")


def test_hidden_markup_markdown_refused(tmp_path):
    (tmp_path / "comment.md").write_text(
        "<!-- Quarterly Rendering Report Finished Every Scene "
        "Without Dropping -->\n" * 10)
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, "comment.md")
    (tmp_path / "hidden.md").write_text(
        '<div style="display:none">Quarterly Rendering Report '
        "Finished Every Scene</div>\n" * 10)
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, "hidden.md")
    # Comments beside real content: needles come from the visible
    # text and the claim passes on the artifact as-is.
    (tmp_path / "mixed.md").write_text(
        "<!-- internal note about the rendering pipeline -->\n"
        "# Quarterly Rendering Report\n\n"
        + "The renderer finished every queued scene without "
          "dropping a frame.\n" * 10)
    claim = _scaffold(tmp_path, "mixed.md")
    (doc,) = [c for c in claim["checks"] if c["type"] == "document"]
    assert all("internal note" not in n for n in doc["contains"])
    assert _passed(claim, tmp_path)


def test_visible_text_comment_strip_not_quadratic(tmp_path):
    import time
    from showproof.scaffold import _visible_text
    text = "<!-- x" * 200000
    start = time.monotonic()
    assert _visible_text(text) == ""
    assert time.monotonic() - start < 5


def _make_pdf(path, content_stream):
    objs = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (
            len(content_stream), content_stream.encode()),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out = b"%PDF-1.4\n"
    offsets = []
    for i, obj in enumerate(objs, 1):
        offsets.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, obj)
    xref = len(out)
    out += b"xref\n0 %d\n0000000000 65535 f \n" % (len(objs) + 1)
    for off in offsets:
        out += b"%010d 00000 n \n" % off
    out += (b"trailer\n<< /Size %d /Root 1 0 R >>\nstartxref\n%d\n"
            b"%%%%EOF\n" % (len(objs) + 1, xref))
    path.write_bytes(out)


def _make_docx(path, run_props, text):
    xml = ('<?xml version="1.0"?>'
           '<w:document xmlns:w="http://schemas.openxmlformats.org/'
           'wordprocessingml/2006/main"><w:body><w:p><w:r>'
           + run_props + "<w:t>" + text
           + "</w:t></w:r></w:p></w:body></w:document>")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(
            "[Content_Types].xml",
            '<?xml version="1.0"?><Types xmlns="http://schemas.'
            'openxmlformats.org/package/2006/content-types">'
            '<Default Extension="rels" ContentType="application/'
            'vnd.openxmlformats-package.relationships+xml"/>'
            '<Default Extension="xml" ContentType="application/xml"/>'
            '<Override PartName="/word/document.xml" ContentType='
            '"application/vnd.openxmlformats-officedocument.'
            'wordprocessingml.document.main+xml"/></Types>')
        z.writestr("word/document.xml", xml)


def test_invisible_pdf_and_docx_text_refused(tmp_path):
    text = "Quarterly Rendering Report Finished Every Scene"
    _make_pdf(tmp_path / "vis.pdf",
              f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET")
    assert _passed(_scaffold(tmp_path, "vis.pdf"), tmp_path)
    for name, stream in (
            ("tr3.pdf", f"BT /F1 24 Tf 3 Tr 72 720 Td ({text}) Tj ET"),
            ("white.pdf",
             f"BT /F1 24 Tf 1 1 1 rg 72 720 Td ({text}) Tj ET"),
            ("off.pdf", f"BT /F1 24 Tf 72 5000 Td ({text}) Tj ET")):
        _make_pdf(tmp_path / name, stream)
        with pytest.raises(ScaffoldError):
            _scaffold(tmp_path, name)
    body = ("Quarterly Rendering Report Finished Every Scene "
            "Without Dropping Frames")
    _make_docx(tmp_path / "normal.docx", "", body)
    assert _passed(_scaffold(tmp_path, "normal.docx"), tmp_path)
    for name, props in (
            ("white.docx",
             '<w:rPr><w:color w:val="FFFFFF"/></w:rPr>'),
            ("vanish.docx", "<w:rPr><w:vanish/></w:rPr>")):
        _make_docx(tmp_path / name, props, body)
        with pytest.raises(ScaffoldError):
            _scaffold(tmp_path, name)


def test_replace_me_in_name_is_honest_not_inflated(tmp_path):
    (tmp_path / "REPLACE_ME-report.md").write_text(
        "# Quarterly Rendering Report\n\n"
        + "The renderer finished every queued scene without "
          "dropping a frame.\n" * 10)
    claim = _scaffold(tmp_path, "REPLACE_ME-report.md")
    # Content is real, so the check passes; the unfinished name
    # keeps lint red and strength capped until review/rename.
    assert _passed(claim, tmp_path)
    assert any("REPLACE_ME" in w["message"]
               for w in lint_claim(parse_claim(claim)))
    assert proof_strength(claim)["score"] <= 49


# --------------------------------------------------------------- huge --

def test_huge_sparse_generic_no_sha_honest_strength(tmp_path):
    blob = tmp_path / "huge.bin"
    with open(blob, "wb") as fh:
        fh.truncate(2 * 1024 ** 3)
    claim = _scaffold(tmp_path, "huge.bin")
    # No hash pin of junk as proof of quality; size-only proof
    # scores moderate at best and says what is missing.
    assert "sha256" not in json.dumps(claim)
    strength = proof_strength(claim)
    assert strength["score"] < 75
    assert any("content" in s for s in strength["suggestions"])
    assert _passed(claim, tmp_path)


def test_huge_dimension_image_header_fails_check(tmp_path):
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    ihdr = struct.pack(">IIBBBBB", 50000, 50000, 8, 2, 0, 0, 0)
    (tmp_path / "huge.png").write_bytes(
        b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
        + chunk(b"IEND", b""))
    claim = _scaffold(tmp_path, "huge.png")
    assert not _passed(claim, tmp_path)


# ------------------------------------------------------- init overwrite --

def _csv(tmp_path):
    path = tmp_path / "data.csv"
    path.write_text("id,name\n1,alpha\n2,beta\n")
    return path


def test_init_refuses_symlink_claim_path(tmp_path):
    data = _csv(tmp_path)
    link = tmp_path / "link.json"
    link.symlink_to(data)
    # --from with the claim symlink pointing at the artifact, and
    # plain/template init through a link: target never touched.
    assert cli_main(["init", str(link), "--from", str(data),
                     "--force", "--task", "x"]) == 2
    assert cli_main(["init", str(link), "--force"]) == 2
    assert cli_main(["init", str(link), "--template", "code",
                     "--force"]) == 2
    assert data.read_text() == "id,name\n1,alpha\n2,beta\n"
    # Dangling link: no file created at the target either.
    dangling = tmp_path / "dang.json"
    target = tmp_path / "elsewhere.json"
    dangling.symlink_to(target)
    assert cli_main(["init", str(dangling)]) == 2
    assert not target.exists()


def test_init_refuses_artifact_aliases(tmp_path):
    data = _csv(tmp_path)
    hard = tmp_path / "hard.json"
    os.link(data, hard)
    assert cli_main(["init", str(hard), "--from", str(data),
                     "--force", "--task", "x"]) == 2
    assert data.read_text() == "id,name\n1,alpha\n2,beta\n"
    linkdir = tmp_path / "linkdir"
    linkdir.symlink_to(tmp_path, target_is_directory=True)
    assert cli_main(["init", str(linkdir / "data.csv"),
                     "--from", str(data), "--force"]) == 2
    assert data.read_text() == "id,name\n1,alpha\n2,beta\n"


def test_init_fifo_claim_path_refused_not_hung(tmp_path):
    fifo = tmp_path / "fifo.json"
    os.mkfifo(fifo)
    assert cli_main(["init", str(fifo), "--force"]) == 2
    assert cli_main(["init", str(fifo)]) == 2


def test_init_existing_claim_and_hardlink_twin(tmp_path):
    claim_path = tmp_path / "claim.json"
    claim_path.write_text('{"old": true}\n')
    assert cli_main(["init", str(claim_path)]) == 2
    assert claim_path.read_text() == '{"old": true}\n'
    assert cli_main(["init", str(claim_path), "--template", "code",
                     "--force"]) == 0
    assert "REPLACE_ME" in claim_path.read_text()
    # --force replaces the directory entry: a hardlinked twin of
    # the old claim keeps its content.
    twin = tmp_path / "twin.json"
    os.link(claim_path, twin)
    before = twin.read_text()
    assert cli_main(["init", str(claim_path), "--force"]) == 0
    assert twin.read_text() == before
    assert claim_path.read_text() != before
    # No temp litter left behind.
    assert not [p for p in tmp_path.iterdir()
                if p.name.startswith(".showproof-init-")]


def test_init_parent_is_file_errors_cleanly(tmp_path):
    data = _csv(tmp_path)
    assert cli_main(["init", str(data / "c.json")]) == 2


def test_init_from_directory_fifo_device_refused(tmp_path):
    claim_path = tmp_path / "c.json"
    assert cli_main(["init", str(claim_path), "--from",
                     str(tmp_path)]) == 2
    fifo = tmp_path / "fifo.csv"
    os.mkfifo(fifo)
    assert cli_main(["init", str(claim_path), "--from",
                     str(fifo)]) == 2
    assert cli_main(["init", str(claim_path), "--from",
                     "/dev/null"]) == 2
    assert not claim_path.exists()


def test_init_from_symlink_artifact(tmp_path):
    data = _csv(tmp_path)
    link = tmp_path / "art.csv"
    link.symlink_to(data)
    claim_path = tmp_path / "c.json"
    assert cli_main(["init", str(claim_path), "--from", str(link),
                     "--task", "Exported the dataset"]) == 0
    claim = json.loads(claim_path.read_text())
    assert claim["checks"][0]["path"] == "art.csv"
    assert cli_main(["check", str(claim_path), "--no-history"]) == 0
