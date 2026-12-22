"""Loop 299 (bundle/report round 9): adversarial QA of the HTML
bundle + receipt rendering.

Defects fixed: markdown/GitHub tables rendered an unknown or
respelled status verbatim -- a "PASS" row (or plain "skipped"
for a check that never ran) under a FAIL banner, while the HTML
pill, JUnit and compare all read it as ERROR; the terminal
showed "[?]" for the same. Evidence a check had already placed
inside the bundle registered case/NFD twins verbatim
(check-0/Frame.png beside Check-0/frame.png, Evidence/frame.png
beside a copied evidence/Frame.png): one file on APFS/NTFS, so
the shared bundle unzipped to a single evidence file. HTML
truncation markers reported the echo-bounded length ("4155
chars total") instead of the true length of a huge task/name/
detail. Markdown linked browser-active/server-template
evidence (.mhtml/.hta/.xht/.svgz/.php/...) navigably where the
HTML bundle downloads it. Invisible format controls beyond the
bidi set (soft hyphen, grapheme joiner, deprecated
U+206A-U+206F, annotation anchors, tag characters) and raw
C0/C1 controls survived in bundle display text and destination
filenames. index.html rendered every card whole (a 10k-check
claim made a >200MB page); cards now cap FAIL/ERROR-first with
an honest omission note. Same-content evidence sources listed
their shared copy twice in evidence_files, inflating the meta
count past evidence_sha256's keys. Pins: XSS contexts
(attribute/script/
style/URL, filename payloads), dest-name collisions, huge
evidence embed honesty, bundle determinism, receipt.json vs
index.html vs receipt.md verdict parity, compare bundle-dir /
receipt.json / saved --json parity, file:// relative links
resolving with no external refs, print/a11y basics, error
evidence rendering, secret masking parity, and anchors.
"""
import hashlib
import json
import os
import re
import sys
import unicodedata
from html.parser import HTMLParser
from urllib.parse import unquote

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import report as report_mod  # noqa: E402
from showproof.claim import load_claim  # noqa: E402
from showproof.compare import (  # noqa: E402
    CompareError, compare_gate, compare_receipts, load_receipt)
from showproof.report import (  # noqa: E402
    github_summary_md, json_report, junit_xml, markdown_receipt,
    sarif_json, terminal_verdict, write_bundle)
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


def _folded(rel):
    return unicodedata.normalize("NFC", rel).casefold()


# ------------------------------------------- unknown-status rendering --

@pytest.mark.parametrize("status", ["PASS", "Pass", "skipped", "",
                                    " pass "])
def test_unknown_status_reads_error_every_surface(
        tmp_path, monkeypatch, status):
    monkeypatch.chdir(tmp_path)
    result = _result(status=status, detail="did not run")
    bundle = tmp_path / "bundle"
    summary = write_bundle(CLAIM, [result], str(bundle))
    assert summary["verdict"] == "FAIL"
    page = (bundle / "index.html").read_text()
    assert "pill-error" in page and "0/1 checks passed" in page
    for text in ((bundle / "receipt.md").read_text(),
                 markdown_receipt(CLAIM, [result]),
                 github_summary_md(CLAIM, [result])):
        row = [line for line in text.splitlines()
               if line.startswith("| check")][0]
        assert "⚠️ ERROR" in row, row
        # The respelled word may stay in parentheses; it must
        # not be the result cell itself.
        assert "| PASS |" not in row and "| skipped |" not in row
    assert "[ERROR] check" in terminal_verdict(CLAIM, [result])
    assert "<error" in junit_xml(CLAIM, [result])
    assert '"status": "error"' in sarif_json(CLAIM, [result])


def test_skipped_word_kept_for_debugging():
    md = markdown_receipt(CLAIM, [_result(status="skipped",
                                          detail="not run")])
    assert "⚠️ ERROR (skipped)" in md


# ------------------------------------------------ in-bundle case twins --

def test_in_bundle_case_twins_keep_both_files(tmp_path,
                                              monkeypatch):
    monkeypatch.chdir(tmp_path)
    bundle = tmp_path / "bundle"
    (bundle / "check-0").mkdir(parents=True)
    (bundle / "Check-0").mkdir()
    (bundle / "check-0" / "Frame.png").write_bytes(b"AAAA")
    (bundle / "Check-0" / "frame.png").write_bytes(b"BBBB")
    summary = write_bundle(CLAIM, [
        _result({"path": str(bundle / "check-0" / "Frame.png")},
                name="a"),
        _result({"path": str(bundle / "Check-0" / "frame.png")},
                name="b"),
    ], str(bundle))
    rels = summary["evidence_files"]
    assert len(rels) == 2
    assert len({_folded(rel) for rel in rels}) == 2
    assert {(bundle / rel).read_bytes() for rel in rels} == \
        {b"AAAA", b"BBBB"}
    assert summary["evidence_missing"] == []


def test_in_bundle_dir_twin_vs_copied_evidence(tmp_path,
                                               monkeypatch):
    monkeypatch.chdir(tmp_path)
    bundle = tmp_path / "bundle"
    (bundle / "Evidence").mkdir(parents=True)
    (bundle / "Evidence" / "frame.png").write_bytes(b"INBUNDLE")
    (tmp_path / "Frame.png").write_bytes(b"COPIED!!")
    summary = write_bundle(CLAIM, [
        _result({"path": str(bundle / "Evidence" / "frame.png")},
                name="a"),
        _result({"path": "Frame.png"}, name="b"),
    ], str(bundle))
    rels = summary["evidence_files"]
    assert len({_folded(rel) for rel in rels}) == 2
    assert {(bundle / rel).read_bytes() for rel in rels} == \
        {b"INBUNDLE", b"COPIED!!"}


def test_in_bundle_nfd_twin_keeps_both(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    bundle = tmp_path / "bundle"
    (bundle / "sub").mkdir(parents=True)
    nfd = unicodedata.normalize("NFD", "café.txt")
    nfc = unicodedata.normalize("NFC", "café.txt")
    (bundle / "sub" / nfd).write_bytes(b"NFD!")
    (bundle / "sub" / nfc).write_bytes(b"NFC!")
    summary = write_bundle(CLAIM, [
        _result({"path": str(bundle / "sub" / nfd)}, name="a"),
        _result({"path": str(bundle / "sub" / nfc)}, name="b"),
    ], str(bundle))
    rels = summary["evidence_files"]
    assert len({_folded(rel) for rel in rels}) == 2
    assert {(bundle / rel).read_bytes() for rel in rels} == \
        {b"NFD!", b"NFC!"}


# ------------------------------------------------ truncation honesty --

def test_html_truncation_marker_reports_true_total(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    huge = "x" * 100_000
    bundle = tmp_path / "bundle"
    write_bundle({"task": huge, "checks": []},
                 [_result(name=huge, detail=huge, status="fail")],
                 str(bundle))
    page = (bundle / "index.html").read_text()
    markers = re.findall(r"\[truncated, (\d+) chars total\]",
                         page)
    assert markers and all(m == "100000" for m in markers), markers
    md = (bundle / "receipt.md").read_text()
    assert "4155 chars total" not in md


# ------------------------------------------ markdown active evidence --

def test_markdown_active_extensions_not_linked(tmp_path,
                                               monkeypatch):
    monkeypatch.chdir(tmp_path)
    names = ["a.mhtml", "a.mht", "a.hta", "a.xht", "a.svgz",
             "a.php", "a.jsp", "a.asp", "a.aspx", "a.swf",
             "a.jar"]
    results = []
    for name in names:
        (tmp_path / name).write_bytes(b"<script>alert(1)</script>")
        results.append(_result({"path": name}, name=name))
    (tmp_path / "notes.txt").write_text("hi")
    (tmp_path / "doc.pdf").write_bytes(b"%PDF")
    results.append(_result({"path": "notes.txt"}, name="notes"))
    results.append(_result({"path": "doc.pdf"}, name="doc"))
    bundle = tmp_path / "bundle"
    write_bundle(CLAIM, results, str(bundle))
    md = (bundle / "receipt.md").read_text()
    for name in names:
        assert f"](evidence/{name})" not in md, name
        assert name in md
    assert "[notes.txt](evidence/notes.txt)" in md
    assert "[doc.pdf](evidence/doc.pdf)" in md
    page = (bundle / "index.html").read_text()
    for name in names:
        assert f'<a href="evidence/{name}" download>' in page


# ------------------------------------------------ format controls --

HIDDEN = "\u00ad\u034f\u180e\u206a\u206f\ufff9\ufffb\U000e0041"


def test_hidden_format_controls_stripped_from_display(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x.txt").write_text("x")
    evil = f"pass{HIDDEN}FAIL\x00\x1b[31m"
    bundle = tmp_path / "bundle"
    write_bundle({"task": evil, "checks": []},
                 [_result({"path": "x.txt", "note": evil},
                          name=evil, detail=evil, status="fail")],
                 str(bundle))
    for name in ("index.html", "receipt.md"):
        text = (bundle / name).read_text()
        for ch in HIDDEN + "\x00\x1b":
            assert ch not in text, (name, hex(ord(ch)))
    # ZWNJ/ZWJ are load-bearing and stay.
    keep = "a\u200cb\u200dc"
    bundle2 = tmp_path / "bundle2"
    write_bundle({"task": keep, "checks": []},
                 [_result(name=keep)], str(bundle2))
    assert keep in (bundle2 / "index.html").read_text()


def test_hidden_format_controls_not_in_dest_name(tmp_path,
                                                 monkeypatch):
    monkeypatch.chdir(tmp_path)
    name = "shot\u206a\u00ad.png"
    (tmp_path / name).write_bytes(b"PNG")
    bundle = tmp_path / "bundle"
    summary = write_bundle(CLAIM, [_result({"path": name})],
                           str(bundle))
    (rel,) = summary["evidence_files"]
    assert "\u206a" not in rel and "\u00ad" not in rel
    assert (bundle / rel).is_file()


# --------------------------------------------------- huge card cap --

def test_huge_bundle_html_caps_cards_bad_first(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(report_mod,
                        "BUNDLE_HTML_CARDS_MAX_CHARS", 20_000)
    results = [_result(name=f"pass-{i}", detail="d" * 500)
               for i in range(30)]
    results.append(_result(name="the-failure", status="fail",
                           detail="d" * 500))
    bundle = tmp_path / "bundle"
    summary = write_bundle(CLAIM, results, str(bundle))
    page = (bundle / "index.html").read_text()
    assert len(page) < 60_000
    assert "the-failure" in page  # FAIL card kept first
    assert "Some check cards omitted" in page
    assert "31 checks" in page
    assert summary["total"] == 31
    receipt = json.loads((bundle / "receipt.json").read_text())
    assert len(receipt["checks"]) == 31  # json stays complete
    assert receipt["verdict"] == "FAIL" and "FAIL" in page


# ------------------------------------------------------------ XSS pins --

PAYLOADS = [
    '"><script>alert(1)</script>',
    "' onmouseover='alert(1)",
    "x`onerror=alert(1)",
    "</title><script>alert(1)</script>",
    "</style><img src=x onerror=alert(1)>",
    "javascript:alert(1)",
    "data:text/html,<script>alert(1)</script>",
    "--><svg onload=alert(1)>",
    "pass\u202eFAIL\u2066x\u2069",
]


@pytest.mark.parametrize("payload", PAYLOADS)
def test_xss_contexts_neutralised(tmp_path, monkeypatch, payload):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x.txt").write_text("x")
    bundle = tmp_path / "bundle"
    write_bundle(
        {"task": payload, "checks": []},
        [_result({"path": "x.txt", "needle": payload,
                  payload: payload},
                 name=payload, detail=payload, status="fail",
                 type_=payload)],
        str(bundle))
    page = (bundle / "index.html").read_text()
    tags = []

    class Parser(HTMLParser):
        def handle_starttag(self, tag, attrs):
            tags.append((tag, dict(attrs)))

    Parser().feed(page)
    for tag, attrs in tags:
        assert tag not in ("script", "svg", "iframe", "object",
                           "embed", "form", "base", "link")
        assert not any(k.startswith("on") for k in attrs)
        for key in ("href", "src"):
            value = str(attrs.get(key, "")).strip().lower()
            assert not value.startswith(("javascript:",
                                         "data:text"))
    assert "<script" not in page.lower()
    json.loads((bundle / "receipt.json").read_text())


@pytest.mark.parametrize("filename", [
    '"><svg onload=alert(1)>.png', 'a"b.png', "a'b.png",
    "a`b.png", "a=b.png", "a#b.png", "a?b.png", "a%b.png",
    "a b.png", "\u202egnp.txt", "CON.png", "con.tar.gz",
    ".hidden.png", "a:b.png", "a|b.png",
])
def test_filename_payloads_link_and_resolve(
        tmp_path, monkeypatch, filename):
    monkeypatch.chdir(tmp_path)
    (tmp_path / filename).write_bytes(b"PNG")
    bundle = tmp_path / "bundle"
    summary = write_bundle(CLAIM, [_result({"path": filename})],
                           str(bundle))
    (rel,) = summary["evidence_files"]
    assert (bundle / rel).is_file()
    page = (bundle / "index.html").read_text()
    hrefs = re.findall(r'<a href="([^"]+)"', page)
    assert hrefs
    for href in hrefs:
        assert not re.match(r"(?i)(https?:)?//", href)
        assert (bundle / unquote(href)).is_file(), href


# ---------------------------------------------- collisions + huge pin --

def test_dest_collisions_keep_distinct_contents(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for sub, body in (("a", "one"), ("b", "two"), ("c", "one")):
        (tmp_path / sub).mkdir()
        (tmp_path / sub / "x.txt").write_text(body)
    squatter = "x-" + hashlib.sha256(b"two").hexdigest()[:8] \
        + ".txt"
    (tmp_path / "a" / squatter).write_text("squatter")
    bundle = tmp_path / "bundle"
    summary = write_bundle(CLAIM, [
        _result({"path": "a/x.txt"}, name="1"),
        _result({"path": "b/x.txt"}, name="2"),
        _result({"path": "c/x.txt"}, name="3"),
        _result({"path": f"a/{squatter}"}, name="4"),
    ], str(bundle))
    contents = {(bundle / rel).read_text()
                for rel in summary["evidence_files"]}
    assert contents == {"one", "two", "squatter"}
    # Same-content sources share one copy; distinct content
    # never overwrites.
    assert len(summary["evidence_files"]) == 3


def test_huge_image_linked_not_embedded(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    with open(tmp_path / "big.png", "wb") as fh:
        fh.write(b"\x89PNG")
        fh.truncate(11 * 1024 * 1024)
    (tmp_path / "small.png").write_bytes(b"\x89PNG")
    bundle = tmp_path / "bundle"
    write_bundle(CLAIM, [
        _result({"path": "big.png"}, name="big"),
        _result({"path": "small.png"}, name="small"),
    ], str(bundle))
    page = (bundle / "index.html").read_text()
    assert '<img src="evidence/big.png"' not in page
    assert re.search(r'href="evidence/big\.png" download', page)
    assert "too large to embed" in page
    assert '<img src="evidence/small.png"' in page
    md = (bundle / "receipt.md").read_text()
    assert "too large to embed" in md
    assert "![small.png](evidence/small.png)" in md


# ------------------------------------------- determinism + parity pins --

def _normalised(data: bytes) -> bytes:
    return re.sub(rb"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z",
                  b"TIMESTAMP", data)


def test_bundle_deterministic_but_for_timestamp(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x.txt").write_text("x")
    (tmp_path / "y.txt").write_text("y")
    results = [_result({"path": "x.txt", "note": "n"}, name="a"),
               _result({"path": "y.txt"}, name="b", status="fail")]
    bundles = []
    for label in ("one", "two"):
        bundle = tmp_path / label
        write_bundle(CLAIM, results, str(bundle))
        bundles.append(bundle)
    for name in ("index.html", "receipt.json", "receipt.md",
                 "evidence/x.txt", "evidence/y.txt"):
        assert _normalised((bundles[0] / name).read_bytes()) == \
            _normalised((bundles[1] / name).read_bytes()), name


@pytest.mark.parametrize("results,gate", [
    ([_result()], None),
    ([_result()], 99),
    ([_result(status="fail")], None),
    ([_result(status="error", detail="runner died")], None),
    ([_result({"path": "missing.png"})], None),
    ([], None),
])
def test_receipt_forms_agree_on_verdict(tmp_path, monkeypatch,
                                        results, gate):
    monkeypatch.chdir(tmp_path)
    bundle = tmp_path / "bundle"
    summary = write_bundle(CLAIM, results, str(bundle),
                           min_strength=gate)
    receipt = json.loads((bundle / "receipt.json").read_text())
    page = (bundle / "index.html").read_text()
    md = (bundle / "receipt.md").read_text()
    assert receipt["verdict"] == summary["verdict"]
    assert f"showproof receipt: {summary['verdict']}" in md
    banner = re.search(r'class="verdict">.*?</p>', page).group(0)
    assert summary["verdict"] in banner
    assert f"{summary['passed']}/{summary['total']} checks " \
        "passed" in page
    assert receipt["passed"] == summary["passed"]
    assert receipt["total"] == summary["total"]
    assert receipt["claim_hash"] in page


def test_compare_bundle_receipt_and_saved_json_parity(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x.txt").write_text("x")
    bundle = tmp_path / "bundle"
    summary = write_bundle(CLAIM, [_result({"path": "x.txt"})],
                           str(bundle))
    saved = tmp_path / "saved.json"
    saved.write_text(json_report(
        CLAIM, [_result({"path": "x.txt"})],
        evidence_map=summary["evidence_map"]))
    forms = [load_receipt(str(bundle)),
             load_receipt(str(bundle / "receipt.json")),
             load_receipt(str(saved))]
    assert {form["verdict"] for form in forms} == {"PASS"}
    report = compare_receipts(forms[0], forms[2])
    assert compare_gate(report)[0] == 0
    assert report["inconsistent"] is False
    for name in ("receipt.md", "index.html"):
        with pytest.raises(CompareError):
            load_receipt(str(bundle / name))


def test_file_url_bundle_no_external_refs(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "shot.png").write_bytes(b"\x89PNG")
    bundle = tmp_path / "bundle"
    write_bundle(
        {"task": "see https://evil.example/x.png", "checks": []},
        [_result({"path": "shot.png"},
                 detail="fetch https://evil.example/a.js")],
        str(bundle))
    page = (bundle / "index.html").read_text()
    refs = re.findall(r'(?:src|href)="([^"]+)"', page)
    assert refs
    for ref in refs:
        assert not re.match(r"(?i)(https?:)?//", ref), ref
        assert not ref.startswith(("data:", "javascript:"))
        assert (bundle / unquote(ref)).is_file(), ref
    assert "Content-Security-Policy" in page
    assert "default-src 'none'" in page


def test_print_and_accessibility_basics(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "shot.png").write_bytes(b"\x89PNG")
    bundle = tmp_path / "bundle"
    write_bundle(CLAIM, [
        _result({"path": "shot.png"}, name="shot"),
        _result(name="bad", status="fail"),
        _result(name="boom", status="error"),
    ], str(bundle))
    page = (bundle / "index.html").read_text()
    assert '<html lang="en">' in page
    assert re.search(r'<img [^>]*alt="[^"]+"', page)
    for word in ("PASS", "FAIL", "ERROR"):
        assert f"</span> {word}</span>" in page
    assert ":focus-visible" in page
    assert "@media (forced-colors:active)" in page
    print_css = page.split("@media print", 1)[1]
    assert "break-inside:avoid" in print_css
    assert "details::details-content" in print_css


def test_error_check_evidence_still_shown(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "x.txt").write_text("x")
    bundle = tmp_path / "bundle"
    summary = write_bundle(CLAIM, [
        _result({"path": "x.txt"}, status="error",
                detail="runner died")], str(bundle))
    assert summary["verdict"] == "FAIL"
    page = (bundle / "index.html").read_text()
    assert "pill-error" in page and "evidence/x.txt" in page
    assert "runner died" in page


def test_secret_masking_parity_bundle_surfaces(
        tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    canary = "api_key=" + "LAB299CANARY" + "abcdefghij"
    filename = canary + ".png"
    (tmp_path / filename).write_bytes(b"PNG")
    claim = {"task": canary, "checks": [
        {"type": "file", "path": filename, "contains": canary}]}
    result = _result({"path": filename, "needle": canary,
                      canary: canary},
                     name=canary, detail=canary, status="fail",
                     type_=canary)
    bundle = tmp_path / "bundle"
    write_bundle(claim, [result], str(bundle))
    surfaces = {
        "terminal": terminal_verdict(claim, [result]),
        "json": json_report(claim, [result]),
        "md": markdown_receipt(claim, [result]),
        "gh": github_summary_md(claim, [result]),
        "junit": junit_xml(claim, [result]),
        "sarif": sarif_json(claim, [result],
                            claim_path=canary + ".json"),
    }
    for root, _dirs, files in os.walk(bundle):
        for name in files:
            assert "LAB299CANARY" not in name
            surfaces[os.path.relpath(os.path.join(root, name),
                                     bundle)] = open(
                os.path.join(root, name), "rb").read().decode(
                    "utf-8", "replace")
    for label, text in surfaces.items():
        assert "LAB299CANARY" not in text, label


# ---------------------------------------------------------------- anchors --

def test_anchors():
    demo = proof_strength(load_claim(os.path.join(
        ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    # examples/junks is a local-only fixture (git-ignored, absent
    # from the public export): pin its score where it exists,
    # never fail a clean checkout for lacking it.
    junk01_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk01_path):
        junk01 = proof_strength(load_claim(junk01_path))
        assert junk01["score"] == 100, junk01
    # junk-30's 94 is the videofix sfx score (loop217/257 pin
    # it), not proof strength, which is 100; no video code
    # changed in this round.
    # examples/junks is a local-only fixture (git-ignored, absent
    # from the public export): pin its score where it exists,
    # never fail a clean checkout for lacking it.
    junk30_path = os.path.join(
        ROOT, "examples", "junks", "junk-30-one-tailor",
        "claim.json")
    if os.path.exists(junk30_path):
        junk30 = proof_strength(load_claim(junk30_path))
        assert junk30["score"] == 100, junk30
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
