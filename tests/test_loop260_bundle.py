"""Loop 260 (bundle/report round 8).

Defects fixed: prose path leaks in spellings the embedded
patterns missed -- angle-bracketed paths
("</home/alice/secret/x.txt>"), Windows escaping relatives
("..\\sibling\\x.txt", also as a SARIF claim path), prefixed
escaping relatives ("./../sibling/x", "a/../../sibling/x"),
UNC forward-slash spelling ("//server/share/secret/x"),
respelled separators (fullwidth/division slashes, JSON-escaped
"\\/", percent-encoded "%2F"), short-flag-glued paths
("-o/home/..."), and trailing-slash directories degrading to
their private basename ("/home/alice/secret/" -> "secret")
instead of the directory placeholder. Markdown receipt linked
active-content evidence (html/js/xml/...) navigably -- the
HTML bundle downloads it, markdown has no download attribute.
A forged evidence_map value (absolute / escaping / URL /
protocol-relative) rode verbatim into markdown hrefs and the
JSON receipt. A forged _proof_strength override (999/inf/nan,
grade/weak contradicting the score) rendered "999/100
(strong)" and passed the gate. Bundle-relative evidence that
was itself a symlink at its destination was unlinked before
the copy, destroying the evidence and flagging it missing.
Compare diffed and gated a respelled status/verdict ("PASS",
" pass ") as a clean PASS while every emitter reads them
exact. Pins: HTML/markdown injection via task/name/filename,
SVG download + image-context embed, polyglot-png embed,
concurrent bundle trio consistency, receipt_version and
timestamp forgery shapes, secret/PII masking parity across
surfaces after settle246/248, gate rendering, huge echoes,
bundle-relative traversal references, and anchors.
"""
import copy
import json
import os
import re
import sys
import threading

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import load_claim  # noqa: E402
from showproof.compare import (  # noqa: E402
    CompareError, compare_gate, compare_receipts, load_receipt)
from showproof.report import (  # noqa: E402
    display_path, github_summary_md, json_report, junit_xml,
    markdown_receipt, redact_text, sarif_json, summarize,
    terminal_verdict, write_bundle)
from showproof.strength import proof_strength  # noqa: E402
from showproof.templates import TEMPLATE_NAMES, get_template  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
CLAIM = {"task": "ship it",
         "checks": [{"type": "file", "path": "x.txt"}]}


def _result(evidence=None, name="check", status="pass",
            detail="ok", type_="file"):
    return {"type": type_, "name": name, "status": status,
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
    "</home/alice/secret-proj/x.txt>",
    "<C:\\Users\\alice\\secret-proj\\x.txt>",
    "<~/secret-proj/x.txt>",
    "<../sibling-secret/x.txt>",
    "..\\sibling-secret\\x.txt",
    "..\\..\\sibling-secret\\x.txt",
    "key=..\\sibling-secret\\x.txt",
    "./../sibling-secret/x.txt",
    "a/../../sibling-secret/x.txt",
    "evidence/../../secret-proj/x.txt",
    ".\\..\\sibling-secret\\x.txt",
    "//server/share/secret-proj/x.txt",
    "／home／alice／secret-proj／x.txt",
    "/home∕alice∕secret-proj∕x.txt",
    "\\/home\\/alice\\/secret-proj\\/x.txt",
    "%2Fhome%2Falice%2Fsecret-proj%2Fx.txt",
    "-o/home/alice/secret-proj/x.txt",
])
def test_respelled_paths_redacted(text):
    out = redact_text(f"saw {text} end")
    assert "alice" not in out, out
    assert "sibling-secret" not in out, out
    assert "secret-proj" not in out, out


def test_respelled_paths_leak_nowhere_in_bundle(tmp_path,
                                                monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x.txt").write_text("x")
    leak = "</home/alice/secret-proj/x.txt>"
    result = _result({"path": "x.txt", "note": leak},
                     name=leak, detail=f"saw {leak}")
    write_bundle({"task": f"prove {leak}", "checks": []},
                 [result], str(tmp_path / "bundle"))
    for rel, text in _bundle_texts(tmp_path / "bundle").items():
        assert "alice" not in text, rel
        assert "secret-proj" not in text, rel


def test_path_redaction_keeps_honest_prose():
    for text in ("see </b> and <b>it</b>", "ratio=/1/2",
                 "docs https://example.com/a/b/c here",
                 "and/or either", "see docs/../README.md here",
                 "//cdn.example.com/lib.js", "a/b/c", "1/2/3",
                 "see <https://example.com/a/b> here",
                 "open evidence/shot.png now",
                 "in sub/dir/ here"):
        assert redact_text(text) == text, text


@pytest.mark.parametrize("path", [
    "/home/alice/secret-proj/", "~/secret-proj/",
    "../sibling-secret/", "C:\\Users\\alice\\secret-proj\\",
    "..\\sibling-secret\\",
])
def test_trailing_slash_directory_not_basename(path):
    assert display_path(path) == "<outside working directory>"
    assert "secret" not in redact_text(f"saw {path} end")
    assert "sibling" not in redact_text(f"saw {path} end")


def test_in_cwd_directory_still_relative(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    assert display_path("sub/dir/") == "sub/dir"
    assert display_path(str(tmp_path / "sub") + "/") == "sub"


def test_sarif_windows_escaping_claim_path():
    out = sarif_json(
        {"task": "t", "checks": [{"type": "command"}]},
        [_result(status="fail", type_="command")],
        claim_path="..\\sibling-secret\\claim.json")
    assert "sibling-secret" not in out
    assert '"uri": "claim.json"' in out


# ------------------------------------------- markdown active evidence --

def test_markdown_active_evidence_not_linked(tmp_path,
                                             monkeypatch):
    monkeypatch.chdir(tmp_path)
    names = ["evil.html", "evil.htm", "evil.xhtml", "evil.js",
             "evil.mjs", "evil.xml", "evil.xsl"]
    results = []
    for name in names:
        (tmp_path / name).write_text("<script>alert(1)</script>")
        results.append(_result({"path": name}, name=name))
    (tmp_path / "notes.txt").write_text("hi")
    results.append(_result({"path": "notes.txt"}, name="notes"))
    write_bundle(CLAIM, results, str(tmp_path / "bundle"))
    md = (tmp_path / "bundle" / "receipt.md").read_text()
    for name in names:
        assert f"](evidence/{name})" not in md, name
        assert name in md  # named, honestly not linked
    assert "[notes.txt](evidence/notes.txt)" in md
    page = (tmp_path / "bundle" / "index.html").read_text()
    for name in names:
        assert f'<a href="evidence/{name}" download>' in page


def test_svg_embeds_as_image_and_downloads(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "diagram.svg").write_text(
        "<svg onload='alert(1)'/>")
    write_bundle(CLAIM, [_result({"path": "diagram.svg"})],
                 str(tmp_path / "bundle"))
    page = (tmp_path / "bundle" / "index.html").read_text()
    assert re.search(r'<a href="evidence/diagram\.svg" download',
                     page)
    assert '<img src="evidence/diagram.svg"' in page
    md = (tmp_path / "bundle" / "receipt.md").read_text()
    assert "![diagram.svg](evidence/diagram.svg)" in md


# ------------------------------------------------- hostile evidence_map --

@pytest.mark.parametrize("rel", [
    "/home/alice/secret-proj/x.png", "../../sibling/x.png",
    "https://evil.example/x.png", "//evil.example/x.png",
    "javascript:alert(1)", "data:image/png;base64,AAAA",
    "evidence/../../x.png", "..\\sibling\\x.png",
])
def test_hostile_evidence_map_not_linked(tmp_path, monkeypatch,
                                         rel):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x.png").write_bytes(b"\x89PNG")
    md = markdown_receipt(
        CLAIM, [_result({"path": "x.png"})],
        bundle_dir="/home/alice/bundle",
        evidence_map={"x.png": rel})
    assert "alice" not in md and "evil.example" not in md
    assert "javascript:" not in md and "data:image" not in md
    assert "sibling" not in md
    out = json_report(
        CLAIM, [_result({"path": "/home/alice/secret/x.png"})],
        evidence_map={"/home/alice/secret/x.png": rel})
    assert "alice" not in out and "evil.example" not in out
    assert "javascript:" not in out


def test_legit_evidence_map_still_links(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x.png").write_bytes(b"\x89PNG")
    md = markdown_receipt(
        CLAIM, [_result({"path": "x.png"})], bundle_dir="bundle",
        evidence_map={"x.png": "evidence/x.png"})
    assert "![x.png](bundle/evidence/x.png)" in md


# ---------------------------------------------------- strength honesty --

@pytest.mark.parametrize("override", [
    {"score": 999, "grade": "strong", "weak": False},
    {"score": -5, "grade": "weak", "weak": True},
    {"score": float("nan"), "grade": "strong", "weak": False},
    {"score": float("inf"), "grade": "strong", "weak": False},
    {"score": 99.5, "grade": "weak", "weak": True},
    {"score": 10, "grade": "strong", "weak": False},
    {"score": 90, "grade": "strong", "weak": True},
])
def test_forged_strength_override_rescored(override):
    claim = {"task": "t", "checks": [],
             "_proof_strength": override}
    summary = summarize(claim, [_result()], min_strength=50)
    assert summary["proof_strength"]["score"] == 0
    assert summary["verdict"] == "FAIL"
    assert summary["strength_gate"]["passed"] is False


def test_real_strength_override_honoured():
    claim = {"task": "t", "checks": [], "_proof_strength": {
        "score": 80, "grade": "strong", "weak": False,
        "components": {}, "suggestions": [], "cap": None}}
    summary = summarize(claim, [_result()], min_strength=50)
    assert summary["proof_strength"]["score"] == 80
    assert summary["verdict"] == "PASS"


def test_gate_rendering_every_surface():
    claim = {"task": "t", "checks": [
        {"type": "file", "path": "x.txt",
         "contains": "a specific needle here"}]}
    results = [_result()]
    for text in (terminal_verdict(claim, results, min_strength=99),
                 markdown_receipt(claim, results, min_strength=99),
                 github_summary_md(claim, results,
                                   min_strength=99),
                 junit_xml(claim, results, min_strength=99),
                 sarif_json(claim, results, min_strength=99),
                 json_report(claim, results, min_strength=99)):
        assert "FAIL" in text
        assert "99" in text


# --------------------------------------------- bundle symlink evidence --

def test_bundle_relative_symlink_evidence_snapshotted(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "secret.txt").write_text("SECRET")
    bundle = tmp_path / "bundle"
    (bundle / "evidence").mkdir(parents=True)
    os.symlink(str(tmp_path / "secret.txt"),
               bundle / "evidence" / "link.txt")
    summary = write_bundle(
        CLAIM, [_result({"path": "evidence/link.txt"})],
        str(bundle))
    assert summary["evidence_files"] == ["evidence/link.txt"]
    assert summary["evidence_missing"] == []
    copied = bundle / "evidence" / "link.txt"
    assert not copied.is_symlink()
    assert copied.read_text() == "SECRET"
    (tmp_path / "secret.txt").write_text("CHANGED")
    assert copied.read_text() == "SECRET"


@pytest.mark.parametrize("ref", [
    "evidence/../secret.txt", "evidence/../../secret.txt",
    "evidence/%2e%2e/secret.txt", "receipt.json", "index.html",
])
def test_bundle_relative_traversal_missing(tmp_path, monkeypatch,
                                           ref):
    monkeypatch.chdir(tmp_path)
    bundle = tmp_path / "bundle"
    (bundle / "evidence").mkdir(parents=True)
    (bundle / "evidence" / "shot.png").write_bytes(b"PNG")
    (tmp_path / "secret.txt").write_text("SECRET")
    summary = write_bundle(
        CLAIM, [_result({"path": ref})], str(bundle))
    assert summary["evidence_files"] == []
    assert summary["evidence_missing"]


# ------------------------------------------------- receipt forgery shapes --

def _receipt(**over):
    base = {"receipt_version": 1, "task": "t", "verdict": "PASS",
            "passed": 1, "total": 1,
            "checked_at": "2026-12-01T00:00:00Z",
            "claim_hash": "a" * 64,
            "proof_strength": {"score": 90, "grade": "excellent",
                               "weak": False},
            "checks": [{"type": "file", "name": "c",
                        "status": "pass"}]}
    base.update(over)
    return base


def _gate(new):
    old = _receipt()
    new = copy.deepcopy(new)
    if new.get("checked_at") == old["checked_at"]:
        new["checked_at"] = "2026-12-02T00:00:00Z"
    report = compare_receipts(old, new)
    return report, compare_gate(report)[0]


@pytest.mark.parametrize("status", ["PASS", "Pass", " pass ",
                                    "FAIL", " error "])
def test_respelled_status_inconsistent(status):
    new = _receipt()
    new["checks"][0]["status"] = status
    if status.strip().lower() != "pass":
        new.update(verdict="FAIL", passed=0)
    report, code = _gate(new)
    assert report["inconsistent"] is True
    assert code == 2


@pytest.mark.parametrize("verdict", ["pass", " Pass ", "fail"])
def test_respelled_verdict_inconsistent(verdict):
    new = _receipt(verdict=verdict)
    if verdict.strip().lower() == "fail":
        new["checks"][0]["status"] = "fail"
        new["passed"] = 0
    report, code = _gate(new)
    assert report["inconsistent"] is True
    assert code == 2


@pytest.mark.parametrize("version", [2, 0, "1", 1.0, True, None])
def test_receipt_version_shapes_refused(version):
    report, code = _gate(_receipt(receipt_version=version))
    assert report["inconsistent"] is True
    assert code == 2


def test_receipt_version_absent_is_legacy():
    new = _receipt()
    del new["receipt_version"]
    _report, code = _gate(new)
    assert code == 0


@pytest.mark.parametrize("stamp,code", [
    ("2026-12-02T00:00:00Z", 0),
    ("2026-02-30T00:00:00Z", 2),   # not a real date
    ("2026-12-02T23:59:60Z", 2),   # leap second: unparseable
    ("2999-01-01T00:00:00Z", 2),   # future
    ("not-a-date", 2),
])
def test_timestamp_shapes(stamp, code):
    _report, got = _gate(_receipt(checked_at=stamp))
    assert got == code


def test_duplicate_key_receipt_refused(tmp_path):
    path = tmp_path / "receipt.json"
    path.write_text(
        '{"verdict": "FAIL", "verdict": "PASS", "checks": []}')
    with pytest.raises(CompareError):
        load_receipt(str(path))


# ------------------------------------------- injection + masking parity --

def test_html_markdown_injection_names(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    evil = '"><svg onload=alert(1)> [x](https://evil.example)'
    (tmp_path / "x.txt").write_text("x")
    write_bundle({"task": evil, "checks": []},
                 [_result({"path": "x.txt"}, name=evil,
                          detail=evil, status="fail")],
                 str(tmp_path / "bundle"))
    page = (tmp_path / "bundle" / "index.html").read_text()
    assert "<svg onload" not in page
    md = (tmp_path / "bundle" / "receipt.md").read_text()
    assert "[x](https://evil.example)" not in md
    assert "https://evil.example" not in md
    gh = github_summary_md({"task": evil, "checks": []},
                           [_result(name=evil, detail=evil,
                                    status="fail")])
    assert "[x](https://evil.example)" not in gh


CANARIES = [
    # settle246 glued adjacent tokens: the JWT remainder must
    # not survive on any surface.
    ("sk-" + "live260canaryabcdefghij "
     "eyJ" + "hbGciOiJIUzI1NiJ9.eyJjYW5hcnkyNjAiOiJ4In0."
     "signature260canaryXYZ",
     ("live260canary", "eyJjYW5hcnkyNjAiOiJ4In0",
      "signature260canary")),
    ("api_key=LAB260CANARYabcdefghij", ("LAB260CANARY",)),
    ("ghp_" + "260CANARYabcdefghijklmnopqrstuv 123-45-6789",
     ("260CANARY", "123-45-6789")),
]


@pytest.mark.parametrize("canary,fragments", CANARIES)
def test_secret_masking_parity_surfaces(canary, fragments):
    claim = {"task": canary, "checks": CLAIM["checks"]}
    result = _result({"path": "x.txt", "note": canary,
                      canary: canary},
                     name=canary, detail=canary, status="fail",
                     type_=canary)
    surfaces = {
        "json": json_report(claim, [result]),
        "md": markdown_receipt(claim, [result]),
        "gh": github_summary_md(claim, [result]),
        "junit": junit_xml(claim, [result]),
        "sarif": sarif_json(claim, [result],
                            claim_path=canary + ".json"),
        "term": terminal_verdict(claim, [result]),
    }
    for label, text in surfaces.items():
        for fragment in fragments:
            assert fragment not in text, (label, fragment)


def test_split_email_local_part_masked():
    # settle248: split/respelled email local part masks on
    # every surface (domain may remain, by design).
    canary = "jane \uff20 realmail.io"
    claim = {"task": canary, "checks": CLAIM["checks"]}
    result = _result(name=canary, detail=canary, status="fail")
    for text in (json_report(claim, [result]),
                 markdown_receipt(claim, [result]),
                 github_summary_md(claim, [result]),
                 junit_xml(claim, [result]),
                 sarif_json(claim, [result]),
                 terminal_verdict(claim, [result])):
        assert "jane" not in text


# ------------------------------------------------ concurrency + huge --

def test_concurrent_bundle_trio_consistent(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    errors = []

    def write(i):
        try:
            for _ in range(10):
                status = "pass" if i % 2 == 0 else "fail"
                write_bundle(
                    {"task": f"run{i}", "checks": []},
                    [_result(name=f"check{i}", status=status)],
                    str(tmp_path / "bundle"))
        except Exception as exc:  # noqa: BLE001
            errors.append(exc)

    threads = [threading.Thread(target=write, args=(i,))
               for i in range(6)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert errors == []
    bundle = tmp_path / "bundle"
    receipt = json.loads((bundle / "receipt.json").read_text())
    page = (bundle / "index.html").read_text()
    md = (bundle / "receipt.md").read_text()
    assert receipt["task"] in page and receipt["task"] in md
    assert receipt["verdict"] in page and receipt["verdict"] in md


def test_huge_echo_bounded_every_surface():
    huge = "x" * 100_000
    claim = {"task": huge, "checks": CLAIM["checks"]}
    result = _result({"note": huge}, name=huge, detail=huge,
                     status="fail")
    for text in (json_report(claim, [result]),
                 markdown_receipt(claim, [result]),
                 github_summary_md(claim, [result]),
                 junit_xml(claim, [result]),
                 sarif_json(claim, [result]),
                 terminal_verdict(claim, [result])):
        assert huge not in text
        assert len(text) < 60_000


# ---------------------------------------------------------------- anchors --

def test_anchors():
    demo = proof_strength(load_claim(os.path.join(
        ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    # examples/junks is a local-only fixture (git-ignored, absent
    # from the public export): pin its score where it exists,
    # never fail a clean checkout for lacking it.
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_path):
        junk = proof_strength(load_claim(junk_path))
        assert junk["score"] == 100, junk
    exact = {"code": 91, "video": 100, "web": 98, "api": 91,
             "document": 80, "data": 87}
    for name in TEMPLATE_NAMES:
        raw = proof_strength(get_template(name))
        assert raw["score"] == 49, (name, raw)
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        filled = proof_strength(json.loads(blob))
        assert filled["score"] == exact[name], (name, filled)
