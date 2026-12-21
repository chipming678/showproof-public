"""Loop cycle 22 (evidence bundle HTML fresh-eyes): accessibility +
readability of index.html as a human reviewer sees it.

The verdict must be obvious in seconds, PASS/FAIL must never be
color-alone, evidence images need alt text and a full-size view, the
page must work offline from file:// (no external refs, no script),
and claim text must stay escaped everywhere it lands.
"""
import os
import re
import sys
from html.parser import HTMLParser

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.report import write_bundle  # noqa: E402

SCRIPT = "<scr" + "ipt>alert(1)</scr" + "ipt>"


def _result(name, status, type_="file", detail="evidence verified",
            evidence=None):
    return {"type": type_, "name": name, "status": status,
            "detail": detail, "evidence": evidence or {}}


def _bundle(tmp_path, results, task="ship it"):
    bundle = tmp_path / "bundle"
    write_bundle({"task": task}, results, str(bundle))
    return (bundle / "index.html").read_text(encoding="utf-8")


def _mixed(tmp_path):
    shot = tmp_path / "screenshot-home.png"
    shot.write_bytes(b"\x89PNG fake")
    return _bundle(tmp_path, [
        _result("notes exist", "pass"),
        _result("landing screenshot", "fail", type_="image",
                detail="image looks blank",
                evidence={"path": str(shot), "sha256": "a" * 64}),
        _result("boom", "error", type_="command", detail=""),
    ], task=f"Ship {SCRIPT} page")


def test_document_basics_and_escaping(tmp_path):
    page = _mixed(tmp_path)
    assert page.startswith("<!doctype html>")
    assert '<html lang="en">' in page
    assert '<meta charset="utf-8">' in page
    assert 'name="viewport"' in page
    title = re.search(r"<title>(.*?)</title>", page).group(1)
    assert "FAIL" in title and "&lt;script&gt;" in title
    # Closing tags survive redaction too: </script> is not a path.
    assert "&lt;/script&gt;" in page
    assert SCRIPT not in page
    assert page.count("<h1>") == 1
    assert page.count("<h2>") == 3
    assert "<main>" in page and "</main>" in page
    assert '<section class="banner banner-fail" aria-label="Verdict">' \
        in page
    assert '<ul class="meta">' in page
    assert re.search(r'<time datetime="\d{4}-\d{2}-\d{2}T', page)


def test_verdict_and_status_are_text_not_color_alone(tmp_path):
    page = _mixed(tmp_path)
    # Banner: verdict word + full counts, failed/errored spelled out.
    assert '> FAIL</p>' in page
    assert "1/3 checks passed · 1 failed · 1 errored" in page
    # Per-check pills carry the word; the emoji is decorative only.
    for word in ("PASS", "FAIL", "ERROR"):
        assert '<span aria-hidden="true">' in page
        assert f"</span> {word}</span>" in page


def test_evidence_image_alt_and_full_size_link(tmp_path):
    page = _mixed(tmp_path)
    img = re.search(r"<img [^>]*>", page).group(0)
    assert 'alt="Screenshot for landing screenshot"' in img
    assert 'aria-label="View full-size evidence: ' \
        'Screenshot for landing screenshot"' in page
    # Raw evidence is keyboard-scrollable.
    assert '<pre tabindex="0" aria-label="Raw evidence">' in page
    # Empty detail renders no empty paragraph.
    assert '<p class="detail"></p>' not in page


def test_svg_evidence_downloads_instead_of_navigating(tmp_path):
    svg = tmp_path / "diagram.svg"
    svg.write_text("<svg onload='alert(1)'/>", encoding="utf-8")
    page = _bundle(tmp_path, [_result(
        "diagram", "pass", type_="image",
        evidence={"path": str(svg)})])
    assert 'aria-label="Download evidence:' in page
    assert re.search(r'<a href="evidence/diagram\.svg" download', page)


class _Refs(HTMLParser):
    def __init__(self):
        super().__init__()
        self.refs = []
        self.tags = []

    def handle_starttag(self, tag, attrs):
        self.tags.append(tag)
        for key, value in attrs:
            if key in ("src", "href") and value:
                self.refs.append(value)


def test_no_external_resources_works_offline(tmp_path):
    page = _mixed(tmp_path)
    parser = _Refs()
    parser.feed(page)
    assert "script" not in parser.tags
    assert "link" not in parser.tags
    assert parser.refs, "expected evidence/receipt links"
    for ref in parser.refs:
        assert not re.match(r"(?i)(https?:)?//", ref), ref
        assert not ref.lower().startswith(("data:", "javascript:")), ref
    assert "http://" not in page and "https://" not in page
    assert "@import" not in page and "url(" not in page


def _vars(block):
    return dict(re.findall(r"(--[\w-]+):(#[0-9a-fA-F]{3,6})", block))


def _luminance(hex_color):
    h = hex_color[1:]
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    rgb = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
    rgb = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
           for c in rgb]
    return 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]


def _contrast(a, b):
    hi, lo = sorted((_luminance(a), _luminance(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_color_contrast_aa_light_and_dark(tmp_path):
    page = _mixed(tmp_path)
    light = _vars(page.split("@media (prefers-color-scheme:dark)")[0])
    dark = dict(light)
    dark.update(_vars(page.split("@media (prefers-color-scheme:dark)")[1]
                      .split("}}")[0]))
    pairs = [("--text", "--card"), ("--text", "--bg"),
             ("--muted", "--card"), ("--muted", "--bg"),
             ("--link", "--card"),
             ("--pass", "--pass-bg"), ("--fail", "--fail-bg"),
             ("--error", "--error-bg"),
             ("--muted", "--pass-bg"), ("--muted", "--fail-bg")]
    for scheme, palette in (("light", light), ("dark", dark)):
        for fg, bg in pairs:
            ratio = _contrast(palette[fg], palette[bg])
            assert ratio >= 4.5, (scheme, fg, bg, round(ratio, 2))


def test_dark_print_forced_colors_and_wrapping_css(tmp_path):
    page = _mixed(tmp_path)
    assert "@media (prefers-color-scheme:dark)" in page
    assert "color-scheme:light dark" in page
    assert ":focus-visible" in page
    assert "overflow-wrap:anywhere" in page
    assert ".card header{display:flex;flex-wrap:wrap" in page
    assert "line-height:1.5" in page
    print_css = page.split("@media print", 1)[1]
    # Long hashes/JSON wrap on paper instead of clipping off-page,
    # and collapsed raw evidence expands for print where supported.
    assert "pre{white-space:pre-wrap;overflow-wrap:anywhere" in print_css
    assert "details::details-content{content-visibility:visible}" \
        in print_css
    assert "@media (forced-colors:active)" in page


def test_long_task_title_is_bounded_but_h1_keeps_it(tmp_path):
    page = _bundle(tmp_path, [_result("ok", "pass")],
                   task="word " * 200)
    title = re.search(r"<title>(.*?)</title>", page).group(1)
    assert len(title) < 160
    assert "PASS" in title


def test_empty_claim_still_reads_fail(tmp_path):
    page = _bundle(tmp_path, [])
    assert "0/0 checks passed" in page
    assert "</span> FAIL</span>" in page
    assert "<h2>No checks</h2>" in page
