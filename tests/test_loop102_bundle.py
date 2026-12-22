"""Loop 102 (bundle/report round 4).

Attacked: a hostile check ``type`` leaking its path/secret into
the three emitters that did not redact it (bundle HTML ctype,
JUnit classname, SARIF ruleId/checkType/rule name), unknown or
upper-case statuses reading as PASS in JUnit/HTML under a FAIL
verdict, huge integers crashing every emitter (and huge
durations summing to inf, breaking receipt.json's schema),
Windows-reserved evidence names with extension chains
(con.tar.gz), a 240-byte extension defeating the destination
name cap, bidi controls in names/details/logs/markdown,
missing/broken-symlink evidence vanishing silently from the
bundle, sha-mismatch flagging only path/bundle_copy keys,
setuid/world-writable modes copied into the shared bundle,
uncapped JUnit/SARIF text, duplicate SARIF rule names, and
SARIF fingerprints shifting when an unrelated check is
inserted. Pins: terminal verdict never emits ANSI colour
(TTY/NO_COLOR/FORCE_COLOR alike), --json stdout stays pure
JSON with bundle/junit/sarif/github-summary warnings, and
bundle receipts are deterministic apart from checked_at.
"""
import hashlib
import json
import os
import stat
import sys
import unicodedata
import xml.etree.ElementTree as ET

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.report import (  # noqa: E402
    _safe_dest_name, claim_hash, github_summary_md, json_report,
    redact_text,
    junit_xml, log_safe, markdown_receipt, sarif_json,
    sarif_report, terminal_verdict, write_bundle)

CLAIM = {"task": "ship it", "checks": [{"type": "file"}]}
SECRET = "supersecretvalue123"
EVIL_TYPE = f"/home/alice/private/token={SECRET}"


def _result(**kw):
    result = {"type": "file", "name": "check", "status": "pass",
              "detail": "ok", "evidence": None}
    result.update(kw)
    return result


def _write(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data if isinstance(data, bytes)
                     else data.encode())
    return path


# ------------------------------------------------ hostile type --

def test_hostile_type_leaks_nowhere(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    result = _result(type=EVIL_TYPE, status="fail")
    bundle = tmp_path / "bundle"
    write_bundle(CLAIM, [dict(result)], str(bundle))
    outputs = {
        "html": (bundle / "index.html").read_text(),
        "receipt": (bundle / "receipt.json").read_text(),
        "md": (bundle / "receipt.md").read_text(),
        "junit": junit_xml(CLAIM, [dict(result)]),
        "sarif": sarif_json(CLAIM, [dict(result)]),
        "json": json_report(CLAIM, [dict(result)]),
        "github": github_summary_md(CLAIM, [dict(result)]),
        "markdown": markdown_receipt(CLAIM, [dict(result)]),
    }
    for label, text in outputs.items():
        assert SECRET not in text, label
        assert "/home/alice" not in text, label
    sarif = json.loads(outputs["sarif"])
    rule = sarif["runs"][0]["tool"]["driver"]["rules"][0]
    # Redaction hardened since this pin was written: a home-dir
    # descendant with no file extension now degrades whole to
    # "<outside working directory>", so even the "token" label is
    # gone from the slug; the hash suffix keeps rules distinct.
    assert rule["id"].startswith("outside-working-directory-")
    assert rule["id"].rsplit("-", 1)[1].isalnum()
    assert SECRET.lower() not in rule["name"].lower()


def test_real_types_unchanged_and_hostile_types_stay_distinct():
    results = [_result(type="video-score", status="fail"),
               _result(type=EVIL_TYPE, status="fail", name="a"),
               _result(type="/home/bob/token=othersecret456",
                       status="fail", name="b")]
    sarif = sarif_report(CLAIM, results)
    ids = [r["id"] for r in
           sarif["runs"][0]["tool"]["driver"]["rules"]]
    assert ids[0] == "video-score"
    assert len(set(ids)) == 3
    assert 'classname="showproof.video-score"' in junit_xml(
        CLAIM, [results[0]])


def test_hostile_status_leaks_nowhere():
    result = _result(status=EVIL_TYPE)
    for text in (junit_xml(CLAIM, [dict(result)]),
                 sarif_json(CLAIM, [dict(result)]),
                 markdown_receipt(CLAIM, [dict(result)])):
        assert SECRET not in text
        assert "/home/alice" not in text


# ------------------------------------------------ unknown status --

def test_unknown_status_is_error_in_junit_sarif_html(tmp_path):
    for status in ("weird", "PASS", "Pass", "", None):
        result = _result(status=status)
        root = ET.fromstring(junit_xml(CLAIM, [dict(result)]))
        assert root.get("failures") == "0", status
        assert root.get("errors") == "1", status
        assert root.find("testcase/error") is not None, status
        sarif = sarif_report(CLAIM, [dict(result)])
        entry = sarif["runs"][0]["results"][0]
        assert entry["properties"]["status"] == "error", status
        bundle = tmp_path / f"b-{status or 'none'}"
        write_bundle(CLAIM, [dict(result)], str(bundle))
        html = (bundle / "index.html").read_text()
        assert "pill-error" in html, status
        assert 'class="pill pill-pass"' not in html, status
        assert "> FAIL" in html or "❌ FAIL" in html, status


# ------------------------------------------------ huge values --

def test_huge_int_evidence_and_key_do_not_crash():
    text = json_report(CLAIM, [_result(evidence={"n": 10 ** 5000})])
    assert "integer too large for JSON" in text
    json.loads(text)
    text = json_report(CLAIM, [_result(evidence={10 ** 5000: 1})])
    json.loads(text)
    # Distinct huge ints stay distinct in the placeholder.
    a = json_report(CLAIM, [_result(evidence={"n": 10 ** 5000})])
    b = json_report(CLAIM, [_result(evidence={"n": 10 ** 5000 + 1})])
    assert a != b
    assert len(claim_hash({"task": "t", "x": 10 ** 5000})) == 64


def test_huge_durations_capped_not_crashing_or_inf():
    result = _result(duration_seconds=10 ** 400)
    assert "1000000000.00s" in terminal_verdict(CLAIM, [result])
    pair = [_result(duration_seconds=1e308),
            _result(duration_seconds=1e308)]
    receipt = json.loads(json_report(CLAIM, pair))
    assert receipt["duration_seconds"] == 1_000_000_000.0
    assert isinstance(receipt["duration_seconds"], float)
    root = ET.fromstring(junit_xml(CLAIM, pair))
    assert root.get("time") == "1000000000.000"


# ------------------------------------------------ dest names --

def test_safe_dest_name_reserved_chains_bidi_and_long_ext():
    assert _safe_dest_name("con.tar.gz") == "_con.tar.gz"
    assert _safe_dest_name("aux.foo.bar") == "_aux.foo.bar"
    assert _safe_dest_name("lpt1.x.y") == "_lpt1.x.y"
    assert _safe_dest_name("con .txt") == "_con.txt"
    assert _safe_dest_name("nul..txt") == "_nul.txt"
    assert _safe_dest_name("evil\u202egnp.exe") == "evil_gnp.exe"
    assert _safe_dest_name("a\u200bb.txt") == "a_b.txt"
    assert _safe_dest_name("shot.png") == "shot.png"
    long_ext = _safe_dest_name("a." + "x" * 240)
    assert len(long_ext.encode("utf-8")) <= 200
    nfd = unicodedata.normalize("NFD", "café.png")
    assert _safe_dest_name(nfd) == unicodedata.normalize(
        "NFC", "café.png")


# ------------------------------------------------ missing evidence --

def test_missing_and_broken_evidence_flagged(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / "ev" / "real.txt")
    os.symlink("nope.png", tmp_path / "ev" / "broken.png")
    os.mkfifo(tmp_path / "ev" / "pipe")
    results = [
        _result(name="broken",
                evidence={"path": "ev/broken.png"}),
        _result(name="gone", evidence={"path": "ev/gone.txt"}),
        _result(name="fifo", evidence={"path": "ev/pipe"}),
        _result(name="repo", evidence={"path": "ev"}),
        _result(name="derived",
                evidence={"path": "ev/real.txt",
                          "bundle_copy": "ev/no-copy.txt"}),
    ]
    bundle = tmp_path / "bundle"
    summary = write_bundle(CLAIM, results, str(bundle))
    assert summary["evidence_missing"] == [
        "ev/broken.png", "ev/gone.txt", "ev/pipe"]
    receipt = json.loads((bundle / "receipt.json").read_text())
    assert receipt["evidence_missing"] == summary["evidence_missing"]
    html = (bundle / "index.html").read_text()
    assert "evidence not in bundle: ev/broken.png" in html
    assert "3 evidence file(s) missing from bundle" in html
    md = (bundle / "receipt.md").read_text()
    assert "evidence not in bundle" in md
    assert "ev/broken.png" in md
    # Standalone markdown flags it too, directory evidence does not.
    md2 = markdown_receipt(CLAIM, results)
    assert "ev/gone.txt" in md2
    assert "not in bundle: `ev`" not in md2


def test_sha_mismatch_flagged_for_image_and_nested(tmp_path,
                                                    monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / "img.png", b"real")
    wrong = hashlib.sha256(b"other").hexdigest()
    for label, evidence in (
            ("image", {"image": "img.png", "sha256": wrong}),
            ("nested", {"frame": {"path": "img.png",
                                  "sha256": wrong}})):
        bundle = tmp_path / label
        write_bundle(CLAIM, [_result(evidence=evidence)],
                     str(bundle))
        assert "sha256 differs" in (
            bundle / "index.html").read_text(), label


# ------------------------------------------------ permissions --

def test_bundle_copy_modes_strip_setuid_and_world_write(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    tool = _write(tmp_path / "tool.sh", "#!/bin/sh\n")
    tool.chmod(0o4755)
    world = _write(tmp_path / "world.txt")
    world.chmod(0o666)
    private = _write(tmp_path / "private.txt")
    private.chmod(0o600)
    bundle = tmp_path / "bundle"
    summary = write_bundle(CLAIM, [
        _result(evidence={"path": "tool.sh"}),
        _result(evidence={"path": "world.txt"}),
        _result(evidence={"path": "private.txt"}),
    ], str(bundle))
    modes = {rel: stat.S_IMODE((bundle / rel).stat().st_mode)
             for rel in summary["evidence_files"]}
    assert modes["evidence/tool.sh"] == 0o755
    assert modes["evidence/world.txt"] == 0o644
    assert modes["evidence/private.txt"] == 0o600


def test_receipt_mode_capped_but_private_preserved(tmp_path):
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    receipt = _write(bundle / "receipt.json", "old")
    receipt.chmod(0o777)
    index = _write(bundle / "index.html", "old")
    index.chmod(0o600)
    write_bundle(CLAIM, [_result()], str(bundle))
    assert stat.S_IMODE(receipt.stat().st_mode) == 0o755
    assert stat.S_IMODE(index.stat().st_mode) == 0o600


# ------------------------------------------------ caps / SARIF --

def test_junit_and_sarif_text_capped():
    big = _result(status="fail", name="n" * 50_000,
                  type="t" * 50_000, detail="x" * 100_000,
                  evidence={"blob": "y" * 100_000})
    junit = junit_xml({"task": "t" * 50_000}, [dict(big)])
    assert len(junit) < 40_000
    ET.fromstring(junit)
    sarif = sarif_json(CLAIM, [dict(big)])
    assert len(sarif) < 10_000
    json.loads(sarif)


def test_sarif_rule_names_unique_and_fingerprints_stable():
    results = [_result(type="file-exists", status="fail"),
               _result(type="file_exists", status="fail")]
    rules = sarif_report(CLAIM, results)["runs"][0][
        "tool"]["driver"]["rules"]
    assert [r["name"] for r in rules] == ["FileExists",
                                          "FileExists2"]
    failing = _result(name="same", status="fail")
    alone = sarif_report(CLAIM, [dict(failing)])["runs"][0][
        "results"][0]["partialFingerprints"]
    shifted = sarif_report(
        CLAIM, [_result(name="other"), dict(failing)])["runs"][0][
        "results"][0]["partialFingerprints"]
    assert alone == shifted
    dup = sarif_report(CLAIM, [dict(failing), dict(failing)])[
        "runs"][0]["results"]
    assert (dup[0]["partialFingerprints"]
            != dup[1]["partialFingerprints"])


# ------------------------------------------------ bidi / markdown --

def test_bidi_stripped_from_display_surfaces(tmp_path):
    evil = "safe\u202egnp.exe"
    assert "\u202e" not in log_safe(evil)
    assert "\\u202e" in log_safe(evil)
    # ZWJ stays legal.
    assert "\u200d" in log_safe("a\u200db")
    md = markdown_receipt({"task": evil},
                          [_result(name=evil, detail=evil)])
    assert "\u202e" not in md
    bundle = tmp_path / "bundle"
    write_bundle({"task": evil},
                 [_result(name=evil, detail=evil)], str(bundle))
    html = (bundle / "index.html").read_text()
    assert "\u202e" not in html
    assert "unicode-bidi:isolate" in html
    assert "\u202e" not in junit_xml(CLAIM, [_result(name=evil)])
    assert "\u202e" not in sarif_json(
        CLAIM, [_result(name=evil, status="fail")])


def test_markdown_emphasis_cannot_spoof_verdict():
    md = markdown_receipt(
        CLAIM, [_result(name="**PASS** _x_ ~~gone~~",
                        detail="*em* ~strike~")])
    assert "**PASS**" not in md
    assert "\\*\\*PASS\\*\\*" in md
    assert "~~gone~~" not in md


# ------------------------------------------------ pins --

def test_terminal_verdict_never_emits_ansi(monkeypatch):
    for env in ("NO_COLOR", "FORCE_COLOR", "CLICOLOR_FORCE"):
        monkeypatch.setenv(env, "1")
        text = terminal_verdict(CLAIM, [_result(status="fail")])
        assert "\x1b" not in text
        assert "[FAIL]" in text


def test_bundle_receipt_deterministic_apart_from_timestamp(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / "b.txt", b"b")
    _write(tmp_path / "a.txt", b"a")
    results = [_result(name="two", evidence={"path": "b.txt"}),
               _result(name="one", evidence={"path": "a.txt"})]
    receipts = []
    for label in ("one", "two"):
        bundle = tmp_path / label
        write_bundle(CLAIM, [dict(r) for r in results],
                     str(bundle))
        receipt = json.loads((bundle / "receipt.json").read_text())
        receipt.pop("checked_at")
        receipts.append(receipt)
    assert receipts[0] == receipts[1]
    assert receipts[0]["evidence_files"] == [
        "evidence/a.txt", "evidence/b.txt"]
    # checked_at popped above; the rest of the schema is pinned.
    assert list(receipts[0]) == [
        "receipt_version", "showproof_version",
        "task", "verdict", "non_claims", "passed", "total",
        "duration_seconds",
        "claim_hash", "requirements", "proof_strength",
        "checks", "environment",
        "evidence_files", "evidence_sha256", "evidence_missing"]


def test_json_stdout_pure_with_all_report_outputs(
        tmp_path, monkeypatch, capsys):
    from showproof.cli import main as cli_main
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / "out.txt", "hello world, real output\n")
    claim = {"task": "t", "checks": [
        {"type": "file", "path": "out.txt", "min_bytes": 5}]}
    _write(tmp_path / "claim.json", json.dumps(claim))
    summary_file = _write(tmp_path / "summary.md", "x" * 960_000)
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary_file))
    code = cli_main(["check", "claim.json", "--no-history",
                     "--json", "--bundle", "bundle",
                     "--junit", "junit.xml", "--sarif", "out.sarif",
                     "--github-summary"])
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)  # stdout is pure JSON
    assert payload["verdict"] == "PASS"
    assert "warning" in captured.err  # full summary warns on stderr


def test_bare_filename_evidence_receipt_path_not_doubled(
        tmp_path, monkeypatch):
    # Claim beside its evidence: source is the bare name, and
    # substring replacement used to record
    # "evidence/evidence/a.txt" in receipt.json.
    monkeypatch.chdir(tmp_path)
    _write(tmp_path / "a.txt", b"a")
    bundle = tmp_path / "bundle"
    write_bundle(CLAIM, [_result(
        detail="see a.txt and evidence/a.txt and xa.txt "
               "and a.txt.bak, done a.txt.",
        evidence={"path": "a.txt"})], str(bundle))
    receipt = json.loads((bundle / "receipt.json").read_text())
    assert receipt["evidence_files"] == ["evidence/a.txt"]
    assert list(receipt["evidence_sha256"]) == ["evidence/a.txt"]
    detail = receipt["checks"][0]["detail"]
    assert "see evidence/a.txt and evidence/a.txt" in detail
    assert "xa.txt" in detail and "a.txt.bak" in detail
    assert "evidence/evidence" not in detail
    copied = {"a.txt": "evidence/a.txt"}
    assert redact_text("a.txt", copied) == "evidence/a.txt"
    assert redact_text("(a.txt)", copied) == "(evidence/a.txt)"
