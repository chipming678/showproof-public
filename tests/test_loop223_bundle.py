"""Loop 223 (bundle round 7).

Defects fixed: assignment/colon-glued local paths
("path=/home/alice/secret/x.txt", "PATH=/usr/bin:/home/alice/bin",
"--out=~/secret/x", "p=../sibling/x.txt", a Windows path after
"=") rode verbatim into every bundle file because the embedded-
path lookbehind excludes "=" and ":" to protect URLs/fractions;
bare string and list-of-string evidence that was missing showed
a PASS card with no evidence and an empty evidence_missing (only
dict-shaped evidence was judged); a bundle copy hardlinked to a
name outside the bundle (pre-planted identical copy, or in-bundle
evidence hardlinked out) let that outside name rewrite the
bundle's evidence after the receipt hashed it; a bundle-relative
evidence reference ("evidence/shot.png", as a restored receipt
records it) was flagged missing and left unlinked even though
the copy sat in the bundle; concurrent write_bundle calls on one
directory could interleave the receipt trio (one run's PASS
index.html beside the other's receipt.json); and a bundle with
many distinct evidence files was quadratic (per-card known-map
rebuild, every copied source substring-searched in every receipt
string). Pins: HTML XSS via task/name/detail/needle, symlink
evidence swaps, bundle-dir "." , summary/junit inside the bundle
refused (canonical junit slot allowed), forged receipts fed to
compare/badge, receipt_version shapes, hash-chain seal
verification in compare, case/unicode filename collisions,
extension restoration, and receipt references through
truncation.
"""
import json
import os
import subprocess
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.badge import render_badge  # noqa: E402
from showproof.chain import seal_entry  # noqa: E402
from showproof.compare import (  # noqa: E402
    compare_gate, compare_receipts)
from showproof.report import (  # noqa: E402
    _safe_dest_name, redact_text, write_bundle)

CLAIM = {"task": "ship it", "checks": [{"type": "file"}]}


def _result(evidence, name="check", status="pass", detail="ok"):
    return {"type": "file", "name": name, "status": status,
            "detail": detail, "evidence": evidence,
            "duration_seconds": 0.1}


def _bundle_texts(bundle):
    texts = {}
    for root, _dirs, files in os.walk(bundle):
        for name in files:
            path = os.path.join(root, name)
            texts[os.path.relpath(path, bundle)] = \
                open(path, "rb").read().decode("utf-8", "replace")
    return texts


# ---------------------------------------------------------- path leaks --

@pytest.mark.parametrize("text", [
    "path=/home/alice/secret-proj/x.txt",
    "--out=/home/alice/secret/x.txt end",
    "PATH=/usr/bin:/home/alice/bin",
    "cwd=/home/alice/proj",
    "key=../sibling-secret/x.txt",
    "key=~/secret-proj/x.txt",
    r"key=C:\Users\alice\secret\x.txt",
    "next=/home/alice/x",
])
def test_assignment_glued_paths_redacted(text):
    out = redact_text(text)
    assert "alice" not in out, out
    assert "sibling-secret" not in out, out
    assert "secret-proj" not in out, out


def test_assignment_redaction_keeps_prose_and_urls():
    assert redact_text("ratio=/1/2") == "ratio=/1/2"
    assert redact_text("docs https://example.com/a/b here") == \
        "docs https://example.com/a/b here"
    assert redact_text("see </b> and <b>it</b>") == \
        "see </b> and <b>it</b>"
    assert redact_text("x=/alice") == "x=/alice"  # one segment


def test_assignment_path_leaks_nowhere_in_bundle(tmp_path,
                                                 monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x.txt").write_text("x")
    leak = "path=/home/alice/secret-proj/x.txt"
    result = _result({"path": "x.txt", "note": leak},
                     name=leak, detail=f"saw {leak}")
    write_bundle({"task": f"prove {leak}", "checks": []},
                 [result], str(tmp_path / "bundle"))
    for rel, text in _bundle_texts(tmp_path / "bundle").items():
        assert "alice" not in text, rel
        assert "secret-proj" not in text, rel


# ------------------------------------------------- evidence_missing --

@pytest.mark.parametrize("evidence", [
    "missing.png",
    ["missing.png"],
    ["real.txt", "missing.png"],
    ("missing.png",),
    {"path": ["missing.png"]},
    [[["missing.png"]]],
])
def test_string_and_list_evidence_missing_flagged(
        tmp_path, monkeypatch, evidence):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "real.txt").write_text("x")
    summary = write_bundle(CLAIM, [_result(evidence)],
                           str(tmp_path / "bundle"))
    assert summary["evidence_missing"] == ["missing.png"]
    page = (tmp_path / "bundle" / "index.html").read_text()
    assert "evidence not in bundle: missing.png" in page


def test_prose_string_evidence_not_flagged_missing(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    summary = write_bundle(CLAIM, [_result("all good")],
                           str(tmp_path / "bundle"))
    assert summary["evidence_missing"] == []


def test_bundle_relative_evidence_relinks(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bundle = tmp_path / "bundle"
    (bundle / "evidence").mkdir(parents=True)
    (bundle / "evidence" / "shot.png").write_bytes(b"\x89PNG")
    for evidence in ({"bundle_copy": "evidence/shot.png"},
                     {"path": "evidence/shot.png"},
                     "evidence/shot.png"):
        summary = write_bundle(CLAIM, [_result(evidence)],
                               str(bundle))
        assert summary["evidence_files"] == ["evidence/shot.png"]
        assert summary["evidence_missing"] == []
        page = (bundle / "index.html").read_text()
        assert '<img src="evidence/shot.png"' in page


# ------------------------------------------------------- hardlinks --

def test_hardlinked_copy_is_snapshotted(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "src.txt").write_text("DATA")
    (tmp_path / "outside.txt").write_text("DATA")
    evidence_dir = tmp_path / "bundle" / "evidence"
    evidence_dir.mkdir(parents=True)
    os.link(tmp_path / "outside.txt", evidence_dir / "src.txt")
    summary = write_bundle(CLAIM, [_result({"path": "src.txt"})],
                           str(tmp_path / "bundle"))
    assert summary["evidence_files"] == ["evidence/src.txt"]
    assert os.stat(evidence_dir / "src.txt").st_ino != \
        os.stat(tmp_path / "outside.txt").st_ino
    (tmp_path / "outside.txt").write_text("CHANGED")
    assert (evidence_dir / "src.txt").read_text() == "DATA"


def test_in_bundle_hardlinked_evidence_is_snapshotted(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (tmp_path / "outside.txt").write_text("DATA")
    os.link(tmp_path / "outside.txt", bundle / "shot.txt")
    summary = write_bundle(
        CLAIM, [_result({"path": "bundle/shot.txt"})], str(bundle))
    assert summary["evidence_files"] == ["shot.txt"]
    assert os.stat(bundle / "shot.txt").st_ino != \
        os.stat(tmp_path / "outside.txt").st_ino
    (tmp_path / "outside.txt").write_text("CHANGED")
    assert (bundle / "shot.txt").read_text() == "DATA"


def test_symlink_evidence_copied_not_linked(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "outside.txt").write_text("OUT")
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    os.symlink("../outside.txt", bundle / "link.txt")
    summary = write_bundle(
        CLAIM, [_result({"path": "bundle/link.txt"})], str(bundle))
    assert summary["evidence_files"] == ["evidence/link.txt"]
    assert not os.path.islink(bundle / "evidence" / "link.txt")
    assert (bundle / "evidence" / "link.txt").read_text() == "OUT"


# ------------------------------------------------------ concurrency --

def test_concurrent_bundle_writes_keep_trio_consistent(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.txt").write_text("a")
    (tmp_path / "b.txt").write_text("b")
    errors = []

    def writer(task, path, status):
        try:
            for _ in range(15):
                write_bundle(
                    {"task": task, "checks": [{"type": "file"}]},
                    [_result({"path": path}, status=status)],
                    str(tmp_path / "bundle"))
        except Exception as exc:  # noqa: BLE001
            errors.append(repr(exc))

    threads = [
        threading.Thread(target=writer,
                         args=("PASS-TASK", "a.txt", "pass")),
        threading.Thread(target=writer,
                         args=("FAIL-TASK", "b.txt", "fail")),
    ]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    bundle = tmp_path / "bundle"
    receipt = json.loads((bundle / "receipt.json").read_text())
    page = (bundle / "index.html").read_text()
    md = (bundle / "receipt.md").read_text()
    # One writer's whole trio, never a mix.
    assert (receipt["task"] in page) == (receipt["task"] in md)
    other = "FAIL-TASK" if receipt["task"] == "PASS-TASK" \
        else "PASS-TASK"
    assert other not in page and other not in md
    assert receipt["verdict"] == (
        "PASS" if receipt["task"] == "PASS-TASK" else "FAIL")


# ------------------------------------------------------------- XSS --

def test_html_xss_via_task_name_detail_needle(tmp_path,
                                              monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x.png").write_bytes(b"\x89PNG")
    evil = '"><script>alert(1)</script>'
    result = _result({"path": "x.png", "needle": evil, "note": evil},
                     name=evil, detail=f"detail {evil}")
    write_bundle({"task": evil, "checks": []}, [result],
                 str(tmp_path / "bundle"))
    page = (tmp_path / "bundle" / "index.html").read_text()
    assert "<script>alert" not in page
    assert "&lt;script&gt;" in page
    md = (tmp_path / "bundle" / "receipt.md").read_text()
    assert "<script>" not in md


# ------------------------------------------- bundle dir / outputs --

def test_bundle_dir_dot_contract(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "index.html").write_text("ORIGINAL INDEX")
    (tmp_path / "out.txt").write_text("hi")
    summary = write_bundle(
        CLAIM,
        [_result({"path": "index.html"}, "a"),
         _result({"path": "out.txt"}, "b")],
        ".")
    # The judged index.html is preserved as evidence; the
    # receipt page takes the root slot.
    assert (tmp_path / "evidence" / "index.html").read_text() == \
        "ORIGINAL INDEX"
    assert "ORIGINAL INDEX" not in \
        (tmp_path / "index.html").read_text()
    assert "evidence/index.html" in summary["evidence_files"]


def _cli(tmp_path, args, env_extra=None):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(
        os.path.dirname(__file__), "..", "src")
    env.update(env_extra or {})
    return subprocess.run(
        [sys.executable, "-m", "showproof"] + args,
        cwd=tmp_path, env=env, capture_output=True, text=True)


def test_summary_and_custom_junit_inside_bundle_refused(
        tmp_path):
    (tmp_path / "out.txt").write_text("hello\n")
    (tmp_path / "claim.json").write_text(json.dumps(
        {"task": "t", "checks": [
            {"type": "file", "path": "out.txt",
             "contains": "hello"}]}))
    (tmp_path / "bundle").mkdir()
    summary_env = {"GITHUB_STEP_SUMMARY":
                   str(tmp_path / "bundle" / "summary.md")}
    proc = _cli(tmp_path, ["check", "claim.json", "--bundle",
                           "bundle", "--github-summary",
                           "--no-history"], summary_env)
    assert proc.returncode == 2
    assert "must not overwrite the evidence bundle" in \
        proc.stdout + proc.stderr
    proc = _cli(tmp_path, ["check", "claim.json", "--bundle", ".",
                           "--github-summary", "--no-history"],
                summary_env)
    assert proc.returncode == 2
    proc = _cli(tmp_path, ["check", "claim.json", "--bundle",
                           "bundle", "--junit",
                           "bundle/custom.xml", "--no-history"])
    assert proc.returncode == 2
    # The canonical CI slot at the bundle root stays allowed.
    proc = _cli(tmp_path, ["check", "claim.json", "--bundle",
                           "bundle", "--junit",
                           "bundle/junit.xml", "--no-history"])
    assert proc.returncode == 0, proc.stdout + proc.stderr


# --------------------------------------- forged receipts / chain --

def _receipt(**overrides):
    receipt = {
        "receipt_version": 1, "task": "t", "verdict": "PASS",
        "passed": 1, "total": 1,
        "checked_at": "2026-01-01T00:00:00Z",
        "claim_hash": "a" * 64, "proof_strength": {"score": 90},
        "checks": [{"type": "file", "name": "c",
                    "status": "pass"}],
    }
    receipt.update(overrides)
    return receipt


@pytest.mark.parametrize("version", [2, 0, -1, "1", 1.0, True,
                                     None])
def test_forged_receipt_version_inconsistent(version):
    report = compare_receipts(
        _receipt(), _receipt(receipt_version=version))
    assert report["inconsistent"] is True
    assert compare_gate(report)[0] == 2


def test_forged_verdict_and_evidence_fields_do_not_gate_green():
    forged = _receipt(
        verdict="PASS",
        checks=[{"type": "file", "name": "c", "status": "fail"}],
        passed=1, evidence_missing=[],
        evidence_files=["evidence/fake.png"],
        evidence_sha256={"evidence/fake.png": "0" * 64})
    report = compare_receipts(_receipt(), forged)
    assert report["new"]["verdict"] == "FAIL"
    assert report["inconsistent"] is True
    assert compare_gate(report)[0] == 2


def test_chain_seal_verified_in_compare():
    sealed = seal_entry(_receipt())
    report = compare_receipts(_receipt(), sealed)
    assert report["new"]["chain"] == "valid"
    tampered = dict(sealed, task="evil")
    report = compare_receipts(_receipt(), tampered)
    assert report["new"]["chain"] == "broken"
    assert report["inconsistent"] is True
    assert compare_gate(report)[0] == 2
    # Partial chain fields are a broken seal, never ignored.
    partial = _receipt(chain_v=1)
    report = compare_receipts(_receipt(), partial)
    assert report["new"]["chain"] == "broken"


def test_badge_refuses_forged_counts_and_gate():
    with pytest.raises(ValueError):
        render_badge("PASS", 0, 5)
    with pytest.raises(ValueError):
        render_badge("PASS", 5, 5, strength_gate={
            "min_strength": 90, "score": 50, "passed": False})
    svg = render_badge(
        "PASS", 1, 1, label='"><script>alert(1)</script>')
    assert "<script>alert" not in svg


# ------------------------------------------- names / references --

def test_case_and_unicode_collisions_get_distinct_copies(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    names = ["Frame.png", "frame.PNG",
             "caf\u00e9.png", "cafe\u0301.png"]
    for index, name in enumerate(names):
        (tmp_path / name).write_text(str(index))
    summary = write_bundle(
        CLAIM, [_result({"path": name}, name) for name in names],
        str(tmp_path / "bundle"))
    files = summary["evidence_files"]
    assert len(files) == 4
    folded = [name.casefold() for name in files]
    assert len(set(folded)) == 4
    for rel in files:
        assert (tmp_path / "bundle" / rel).is_file()


def test_extension_restoration_and_reserved_names():
    secret = "supersecretvalue123"
    assert _safe_dest_name(f"api_key={secret}.PNG") == \
        "api_key=___.png"
    assert _safe_dest_name(f"token={secret}.tar.gz") == \
        "token=___.gz"
    assert secret not in _safe_dest_name(f"api_key={secret}.html")
    assert _safe_dest_name("CON.txt") == "_CON.txt"
    assert _safe_dest_name("con.tar.gz") == "_con.tar.gz"
    assert _safe_dest_name("name...") == "name"
    assert "\u202e" not in _safe_dest_name("x\u202egnp.png")


def test_receipt_reference_survives_truncation(tmp_path,
                                               monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "shot.png").write_bytes(b"\x89PNG")
    result = _result({"path": "shot.png", "needle": "N" * 6000},
                     name="n" * 6000,
                     detail="saw shot.png " + "D" * 6000)
    write_bundle({"task": "T" * 6000, "checks": []}, [result],
                 str(tmp_path / "bundle"))
    bundle = tmp_path / "bundle"
    receipt = json.loads((bundle / "receipt.json").read_text())
    assert receipt["evidence_files"] == ["evidence/shot.png"]
    assert "evidence/shot.png" in (bundle / "receipt.md").read_text()
    assert '<img src="evidence/shot.png"' in \
        (bundle / "index.html").read_text()


def test_many_distinct_evidence_still_links_each(tmp_path,
                                                 monkeypatch):
    # Structural pin for the quadratic fixes: every one of many
    # distinct copies is linked from its card and the receipt.
    monkeypatch.chdir(tmp_path)
    results = []
    for index in range(300):
        name = f"f{index}.txt"
        (tmp_path / name).write_text("x")
        results.append(_result({"path": name}, f"c{index}",
                               detail=f"saw {name} and path={name}"))
    summary = write_bundle(CLAIM, results,
                           str(tmp_path / "bundle"))
    assert len(summary["evidence_files"]) == 300
    assert summary["evidence_missing"] == []
    page = (tmp_path / "bundle" / "index.html").read_text()
    assert page.count('download>') == 300
