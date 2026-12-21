"""Loop 63 (evidence bundle adversarial round 3).

Attacked: labelled secrets riding into the shared bundle (MCP and
explain scrubbed them, bundle emitters did not), case/NFD filename
collisions that merge on macOS/Windows, evidence already sitting at
bundle/index.html being overwritten by the receipt, a blocked
receipt.md leaving a half-updated bundle, torn receipt writes,
receipt hashes not describing the copied bytes, and non-finite
durations making receipt.json invalid JSON.
"""
import hashlib
import json
import os
import stat
import sys
import unicodedata

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.report import (  # noqa: E402
    _write_text_no_follow, json_report, markdown_receipt,
    terminal_verdict, write_bundle)

SECRETS = ["BEARERSECRET456", "hunter2pw", "AKIASECRET123",
           "ENVSECRET789", "HDRSECRET321", "pw12345"]


def _result(evidence, name="check", detail="ok", status="pass",
            type_="file", **extra):
    result = {"type": type_, "name": name, "status": status,
              "detail": detail, "evidence": evidence}
    result.update(extra)
    return result


def _write(path, data):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes)
                     else data.encode())
    return path


def test_labelled_secrets_scrubbed_from_every_bundle_file(tmp_path):
    evidence = {
        "url": "https://user:hunter2pw@example.com/x"
               "?api_key=AKIASECRET123&ok=1",
        "headers": {"Authorization": "Bearer HDRSECRET321"},
        "env": {"MY_KEY": "ENVSECRET789"},
        "key": "status",       # field name, not a credential
        "author": "ann",       # not "auth"
    }
    claim = {"task": "deploy Bearer BEARERSECRET456"}
    results = [_result(evidence,
                       detail="see https://u:pw12345@h.example/")]
    bundle = tmp_path / "bundle"
    write_bundle(claim, results, str(bundle))
    for name in ("index.html", "receipt.json", "receipt.md"):
        text = (bundle / name).read_text(encoding="utf-8")
        for secret in SECRETS:
            assert secret not in text, (name, secret)
    receipt = json.loads((bundle / "receipt.json").read_text())
    shown = receipt["checks"][0]["evidence"]
    assert shown["env"] == {"MY_KEY": "***"}
    assert shown["headers"] == {"Authorization": "***"}
    assert shown["key"] == "status"
    assert shown["author"] == "ann"
    assert "ok=1" in shown["url"]  # non-secret params survive
    # Parity: terminal / --json / markdown emitters scrub too.
    for text in (terminal_verdict(claim, results),
                 json_report(claim, results),
                 markdown_receipt(claim, results)):
        for secret in SECRETS:
            assert secret not in text


def test_case_and_unicode_collisions_keep_both_copies(tmp_path):
    upper = _write(tmp_path / "a" / "Frame.png", b"AAAA")
    lower = _write(tmp_path / "b" / "frame.png", b"BBBB")
    nfc = _write(tmp_path / "c" / unicodedata.normalize(
        "NFC", "café.png"), b"1111")
    nfd = _write(tmp_path / "d" / unicodedata.normalize(
        "NFD", "café.png"), b"2222")
    bundle = tmp_path / "bundle"
    summary = write_bundle({"task": "t"}, [
        _result({"path": str(p)}) for p in (upper, lower, nfc, nfd)],
        str(bundle))
    rels = list(summary["evidence_map"].values())
    folded = [unicodedata.normalize("NFC", r).casefold() for r in rels]
    assert len(set(folded)) == 4  # distinct on APFS/NTFS too
    contents = {(bundle / r).read_bytes() for r in rels}
    assert contents == {b"AAAA", b"BBBB", b"1111", b"2222"}


def test_stale_case_twin_in_evidence_dir_is_not_merged(tmp_path):
    bundle = tmp_path / "bundle"
    _write(bundle / "evidence" / "Frame.png", b"stale")
    shot = _write(tmp_path / "frame.png", b"fresh")
    summary = write_bundle({"task": "t"}, [_result({"path": str(shot)})],
                           str(bundle))
    rel = summary["evidence_map"][str(shot)]
    assert rel != "evidence/frame.png"
    assert (bundle / rel).read_bytes() == b"fresh"
    assert (bundle / "evidence" / "Frame.png").read_bytes() == b"stale"


@pytest.mark.parametrize("name", ["index.html", "receipt.json",
                                  "receipt.md"])
def test_evidence_at_receipt_filename_is_preserved(tmp_path, name):
    bundle = tmp_path / "bundle"
    evidence = _write(bundle / name, "ORIGINAL EVIDENCE")
    summary = write_bundle(
        {"task": "t"}, [_result({"bundle_copy": str(evidence)})],
        str(bundle))
    rel = summary["evidence_map"][str(evidence)]
    assert rel == f"evidence/{name}"
    assert (bundle / rel).read_text() == "ORIGINAL EVIDENCE"
    # The receipt files themselves are the receipt, not the evidence.
    assert "showproof" in (bundle / "index.html").read_text()
    assert json.loads((bundle / "receipt.json").read_text())[
        "verdict"] == "PASS"


def test_blocked_output_leaves_previous_bundle_untouched(tmp_path):
    bundle = tmp_path / "bundle"
    (bundle / "receipt.md").mkdir(parents=True)
    _write(bundle / "index.html", "OLD FAIL PAGE")
    _write(bundle / "receipt.json", '{"verdict": "FAIL"}')
    shot = _write(tmp_path / "shot.png", b"png")
    with pytest.raises(ValueError, match="not a regular file"):
        write_bundle({"task": "new"},
                     [_result({"path": str(shot)})], str(bundle))
    assert (bundle / "index.html").read_text() == "OLD FAIL PAGE"
    assert (bundle / "receipt.json").read_text() == '{"verdict": "FAIL"}'
    assert not (bundle / "evidence").exists()  # no copy side effect


def test_evidence_dir_as_file_is_a_clear_refusal(tmp_path):
    bundle = tmp_path / "bundle"
    _write(bundle / "evidence", "a file, not a directory")
    shot = _write(tmp_path / "shot.png", b"png")
    with pytest.raises(ValueError, match="not a directory"):
        write_bundle({"task": "t"}, [_result({"path": str(shot)})],
                     str(bundle))
    assert (bundle / "evidence").read_text() == "a file, not a directory"
    assert not (bundle / "index.html").exists()


def test_receipt_records_copy_hashes_and_flags_mismatch(tmp_path):
    shot = _write(tmp_path / "shot.png", b"judged bytes")
    judged = hashlib.sha256(b"judged bytes").hexdigest()
    bundle = tmp_path / "bundle"
    summary = write_bundle({"task": "t"}, [
        _result({"path": str(shot), "sha256": judged})], str(bundle))
    rel = summary["evidence_map"][str(shot)]
    assert summary["evidence_sha256"][rel] == judged
    receipt = json.loads((bundle / "receipt.json").read_text())
    assert receipt["evidence_sha256"][rel] == hashlib.sha256(
        (bundle / rel).read_bytes()).hexdigest()
    assert "differs" not in receipt["checks"][0]["detail"]

    # Evidence changed after the check: copy hash != checked hash,
    # and the receipt must say so instead of implying identity.
    changed = _result({"path": str(shot), "sha256": "0" * 64})
    summary = write_bundle({"task": "t"}, [changed], str(bundle))
    assert "bundle copy sha256 differs" in \
        summary["checks"][0]["detail"]
    assert "differs" not in changed["detail"]  # caller not mutated
    assert "bundle copy sha256 differs" in \
        (bundle / "index.html").read_text()
    assert "bundle copy sha256 differs" in \
        (bundle / "receipt.md").read_text()


def test_non_finite_values_still_write_strict_json(tmp_path):
    bundle = tmp_path / "bundle"
    write_bundle({"task": "t"}, [
        _result({"ratio": float("inf")},
                duration_seconds=float("inf")),
        _result(None, name="nan", duration_seconds=float("nan")),
    ], str(bundle))
    text = (bundle / "receipt.json").read_text()

    def _reject(constant):
        raise AssertionError(f"non-JSON constant {constant}")

    receipt = json.loads(text, parse_constant=_reject)
    assert receipt["duration_seconds"] == 0.0
    assert "infs" not in (bundle / "index.html").read_text()


def test_markdown_status_fallback_is_escaped(tmp_path):
    md = markdown_receipt({"task": "t"}, [
        _result(None, status="[x](https://evil.example) | y")])
    assert "[x](https://evil.example)" not in md
    assert "\\[x\\]" in md


def test_atomic_writer_replaces_symlink_and_keeps_mode(tmp_path):
    target = _write(tmp_path / "target.txt", "keep me")
    link = tmp_path / "index.html"
    link.symlink_to(target)
    _write_text_no_follow(str(link), "receipt")
    assert target.read_text() == "keep me"
    assert not link.is_symlink()
    assert link.read_text() == "receipt"
    assert not list(tmp_path.glob(".showproof-*.tmp"))

    private = _write(tmp_path / "receipt.json", "old")
    private.chmod(0o600)
    _write_text_no_follow(str(private), "new")
    assert stat.S_IMODE(private.stat().st_mode) == 0o600
    assert private.read_text() == "new"


def test_fail_bundle_still_carries_failed_evidence(tmp_path):
    shot = _write(tmp_path / "blank.png", b"blank")
    bundle = tmp_path / "bundle"
    summary = write_bundle({"task": "t"}, [
        _result({"path": str(shot)}, status="fail",
                detail="image is blank")], str(bundle))
    assert summary["verdict"] == "FAIL"
    rel = summary["evidence_map"][str(shot)]
    assert (bundle / rel).read_bytes() == b"blank"
    assert rel in summary["evidence_sha256"]
