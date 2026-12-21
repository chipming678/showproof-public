"""Loop 185 (bundle round 6).

Defects fixed: a labelled secret in an evidence filename leaked
verbatim into index.html (figcaption/alt/link text used the
source basename) even though the copy and receipt strings were
scrubbed; a known secret in an evidence path was scrubbed by
summarize() into "***.png", so the card and receipt.md showed
no evidence and receipt.json named a file that does not exist
while the copy sat unlinked in evidence/; the secret-rename
pass judged cleanliness by redact_text ("***" vs the copy's
"___"), stripped the extension, and drifted the copy to -2,
-3, -4 on every re-run into the same bundle; the secret scrub
ate a recognised extension with the credential value, leaving
an extensionless copy; _stream_copy read a still-growing
source to EOF (unbounded disk fill, torn publish) where
checks' copy is already bounded; and the receipt carried no
schema/tool version at all. Pins: HTML refs are relative,
resolve inside the bundle, CSP/lang present, the bundle zips
with portable names, gate verdict rides in every bundle file,
and compare accepts the versioned receipt.
"""
import json
import os
import re
import sys
import zipfile
from urllib.parse import unquote

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import __version__  # noqa: E402
from showproof import report  # noqa: E402
from showproof.compare import compare_receipts, load_receipt  # noqa: E402
from showproof.report import (  # noqa: E402
    _evidence_html, _safe_dest_name, _stream_copy, json_report,
    markdown_receipt, write_bundle)

CLAIM = {"task": "ship it", "checks": [{"type": "file"}]}
SECRET = "knownsecretvalue456"


def _result(path, name="check"):
    return {"type": "file", "name": name, "status": "pass",
            "detail": "ok", "evidence": {"path": str(path)},
            "duration_seconds": 0.1}


def _bundle_texts(bundle):
    texts = {}
    for root, _dirs, files in os.walk(bundle):
        for name in files:
            path = os.path.join(root, name)
            texts[os.path.relpath(path, bundle)] = \
                open(path, "rb").read().decode("utf-8", "replace")
    return texts


def test_labelled_secret_filename_leaks_nowhere(tmp_path,
                                                monkeypatch):
    monkeypatch.chdir(tmp_path)
    src = tmp_path / "api_key=supersecretvalue123.png"
    src.write_bytes(b"\x89PNG")
    bundle = tmp_path / "bundle"
    summary = write_bundle(CLAIM, [_result(src)], str(bundle))
    for rel, text in _bundle_texts(bundle).items():
        assert "supersecretvalue123" not in text, rel
        assert "supersecretvalue123" not in rel, rel
    # The copy keeps its type and the card embeds it.
    assert summary["evidence_files"] == ["evidence/api_key=___.png"]
    page = (bundle / "index.html").read_text()
    assert '<img src="evidence/api_key%3D___.png"' in page
    receipt = json.loads((bundle / "receipt.json").read_text())
    assert receipt["checks"][0]["evidence"]["path"] == \
        "evidence/api_key=___.png"
    # Every receipt reference names the copy that exists, not a
    # re-scrubbed "api_key=***" spelling.
    assert receipt["evidence_files"] == ["evidence/api_key=___.png"]
    assert list(receipt["evidence_sha256"]) == \
        ["evidence/api_key=___.png"]
    assert "evidence/api_key%3D___.png" in \
        (bundle / "receipt.md").read_text()


def test_known_secret_path_still_links_its_copy(tmp_path,
                                                monkeypatch):
    monkeypatch.chdir(tmp_path)
    claim = {"task": "t", "checks": [
        {"type": "command", "command": "x",
         "env": {"API_KEY": SECRET}}]}
    src = tmp_path / f"{SECRET}.png"
    src.write_bytes(b"\x89PNG")
    bundle = tmp_path / "bundle"
    summary = write_bundle(claim, [_result(src)], str(bundle))
    for rel, text in _bundle_texts(bundle).items():
        assert SECRET not in text, rel
        assert SECRET not in rel, rel
    assert summary["evidence_missing"] == []
    page = (bundle / "index.html").read_text()
    assert '<img src="evidence/___.png"' in page
    assert "evidence/___.png" in (bundle / "receipt.md").read_text()
    receipt = json.loads((bundle / "receipt.json").read_text())
    assert receipt["checks"][0]["evidence"]["path"] == \
        "evidence/___.png"
    # Standalone markdown with an evidence map links it too.
    md = markdown_receipt(claim, [_result(src)],
                          evidence_map=summary["evidence_map"])
    assert "evidence/___.png" in md and SECRET not in md


def test_in_bundle_secret_names_renamed(tmp_path, monkeypatch):
    # Evidence a check already copied into the bundle, under a
    # secret-named directory / labelled name: renamed, and the
    # emptied secret directory does not stay in the listing.
    # The labelled name is renamed even with no known secret
    # in play (second bundle below).
    monkeypatch.chdir(tmp_path)
    claim = {"task": "t", "checks": [
        {"type": "command", "command": "x",
         "env": {"API_KEY": SECRET}}]}
    bundle = tmp_path / "bundle"
    inner = bundle / SECRET / "shot.png"
    inner.parent.mkdir(parents=True)
    inner.write_bytes(b"\x89PNG")
    labelled = bundle / "api_key=supersecretvalue123.png"
    labelled.write_bytes(b"\x89PNG")
    summary = write_bundle(
        claim, [_result(inner, "one"), _result(labelled, "two")],
        str(bundle))
    for rel, text in _bundle_texts(bundle).items():
        assert SECRET not in rel and SECRET not in text, rel
        assert "supersecretvalue123" not in rel, rel
        assert "supersecretvalue123" not in text, rel
    assert not (bundle / SECRET).exists()
    assert sorted(summary["evidence_files"]) == [
        "___/shot.png", "api_key=___.png"]
    for rel in summary["evidence_files"]:
        assert (bundle / rel).is_file()
    monkeypatch.setattr(report, "_known_secret_values",
                        lambda claim: [])
    bundle2 = tmp_path / "bundle2"
    labelled2 = bundle2 / "api_key=supersecretvalue123.png"
    labelled2.parent.mkdir(parents=True)
    labelled2.write_bytes(b"\x89PNG")
    summary2 = write_bundle(CLAIM, [_result(labelled2)],
                            str(bundle2))
    assert summary2["evidence_files"] == ["api_key=___.png"]
    for rel, text in _bundle_texts(bundle2).items():
        assert "supersecretvalue123" not in rel, rel
        assert "supersecretvalue123" not in text, rel


def test_missing_secret_named_evidence_scrubbed(tmp_path,
                                               monkeypatch):
    monkeypatch.chdir(tmp_path)
    claim = {"task": "t", "checks": [
        {"type": "command", "command": "x",
         "env": {"API_KEY": SECRET}}]}
    bundle = tmp_path / "bundle"
    summary = write_bundle(
        claim,
        [_result(tmp_path / f"{SECRET}.png", "one"),
         _result(tmp_path / "api_key=supersecretvalue123.png",
                 "two")],
        str(bundle))
    assert len(summary["evidence_missing"]) == 2
    for rel, text in _bundle_texts(bundle).items():
        assert SECRET not in text, rel
        assert "supersecretvalue123" not in text, rel


def test_rerun_into_same_bundle_is_stable(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    src = tmp_path / "api_key=supersecretvalue123.png"
    src.write_bytes(b"\x89PNG")
    bundle = tmp_path / "bundle"
    seen = []
    for _ in range(3):
        summary = write_bundle(CLAIM, [_result(src)], str(bundle))
        seen.append(summary["evidence_files"])
    assert seen == [["evidence/api_key=___.png"]] * 3
    assert os.listdir(bundle / "evidence") == ["api_key=___.png"]


def test_safe_dest_name_extension_restore():
    assert _safe_dest_name("api_key=supersecretvalue123.png") == \
        "api_key=___.png"
    assert _safe_dest_name("token=supersecretvalue123.tar.gz") == \
        "token=___.gz"
    # An unrecognised suffix could BE the secret: not restored.
    assert "hunter2x" not in _safe_dest_name("api_key=.hunter2x")
    assert _safe_dest_name("plain.png") == "plain.png"


def test_receipt_version_everywhere_and_compare(tmp_path,
                                                monkeypatch):
    monkeypatch.chdir(tmp_path)
    src = tmp_path / "out.txt"
    src.write_text("hello\n")
    bundle = tmp_path / "bundle"
    write_bundle(CLAIM, [_result(src)], str(bundle),
                 min_strength=99)
    receipt = json.loads((bundle / "receipt.json").read_text())
    assert receipt["receipt_version"] == 1
    assert receipt["showproof_version"] == __version__
    assert list(receipt)[:2] == ["receipt_version",
                                 "showproof_version"]
    payload = json.loads(json_report(CLAIM, [_result(src)]))
    assert payload["receipt_version"] == 1
    assert payload["showproof_version"] == __version__
    # The strength gate rides in every bundle file, and compare
    # reads the versioned receipt (gate FAIL stays FAIL).
    assert receipt["verdict"] == "FAIL"
    assert receipt["strength_gate"]["passed"] is False
    assert "strength" in (bundle / "index.html").read_text().lower()
    assert "strength" in (bundle / "receipt.md").read_text().lower()
    diff = compare_receipts(load_receipt(str(bundle)),
                            load_receipt(str(bundle)))
    assert diff["new"]["verdict"] == "FAIL"


def test_stream_copy_bounded_against_growing_source(
        tmp_path, monkeypatch):
    src = tmp_path / "grow.bin"
    src.write_bytes(b"x" * 1000)
    read_total = [0]

    class Endless:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self, size):
            read_total[0] += size
            if read_total[0] > 5_000_000:
                raise AssertionError("copy read unboundedly")
            return b"x" * size

    real_open = open
    monkeypatch.setattr(
        "builtins.open",
        lambda path, mode="r", **kw: Endless()
        if str(path) == str(src) and "b" in mode
        else real_open(path, mode, **kw))
    dest = tmp_path / "copy.bin"
    with pytest.raises(OSError) as excinfo:
        _stream_copy(str(src), str(dest))
    # Source-side failure (caller flags evidence_missing), no
    # torn copy published, reads bounded by the statted size.
    assert excinfo.value.filename == str(src)
    assert not dest.exists()
    assert read_total[0] <= 2 * 1001 + 2


def test_evidence_html_size_and_ext_from_copy(tmp_path):
    src = tmp_path / "shot.png"
    src.write_bytes(b"\x89PNG")
    copied = {str(src): "evidence/shot.png"}
    big = _evidence_html({"path": str(src)}, copied,
                         _sizes={"evidence/shot.png":
                                 report.MAX_EMBED_BYTES + 1})
    assert "<img" not in big and "too large to embed" in big
    small = _evidence_html({"path": str(src)}, copied,
                           _sizes={"evidence/shot.png": 4})
    assert "<img" in small


def test_bundle_self_contained_and_zips_portably(tmp_path,
                                                 monkeypatch):
    monkeypatch.chdir(tmp_path)
    src = tmp_path / "my shot #1.png"
    src.write_bytes(b"\x89PNG")
    bundle = tmp_path / "bundle"
    write_bundle(CLAIM, [_result(src)], str(bundle))
    page = (bundle / "index.html").read_text()
    assert '<html lang="en">' in page
    assert "Content-Security-Policy" in page
    assert "http://" not in page and "https://" not in page
    refs = re.findall(r'(?:src|href)="([^"]+)"', page)
    assert refs
    for ref in refs:
        assert not ref.startswith(("/", "//")), ref
        assert (bundle / unquote(ref)).is_file(), ref
    archive = tmp_path / "bundle.zip"
    with zipfile.ZipFile(archive, "w") as zf:
        for root, _dirs, files in os.walk(bundle):
            for name in files:
                path = os.path.join(root, name)
                zf.write(path, os.path.relpath(path, bundle))
    with zipfile.ZipFile(archive) as zf:
        for name in zf.namelist():
            assert "\\" not in name and not name.startswith("/")
            assert not set(name) & set('<>:"|?*'), name
