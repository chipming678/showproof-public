"""Loop cycle 4 (evidence bundle HTML): adversarial bundle tests.

Covers XSS via task/check names/evidence, huge images, broken paths
(weird names, collisions, symlinks, absolute-path leaks), dark/print
CSS, and accessibility basics. The bundle writer lives in report.py
(write_bundle); there is no bundle.py.
"""
import json
import os
import sys
from urllib.parse import unquote

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.report import (  # noqa: E402
    MAX_EMBED_BYTES, _safe_dest_name, markdown_receipt, write_bundle)

SCRIPT = "<scr" + "ipt>alert(1)</scr" + "ipt>"


def _result(evidence, name="check", detail="ok", status="pass",
            type_="image"):
    return {"type": type_, "name": name, "status": status,
            "detail": detail, "evidence": evidence}


def _bundle(tmp_path, results, task="ship it"):
    bundle = tmp_path / "bundle"
    summary = write_bundle({"task": task}, results, str(bundle))
    page = (bundle / "index.html").read_text(encoding="utf-8")
    return bundle, summary, page


def test_xss_in_task_name_detail_and_raw_evidence(tmp_path):
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"png")
    bundle, _, page = _bundle(
        tmp_path,
        [_result({"path": str(shot), "note": f"</pre>{SCRIPT}"},
                 name='"><svg onload=alert(1)>',
                 detail="<img src=x onerror=alert(1)>")],
        task=SCRIPT)
    assert SCRIPT not in page
    assert "<svg onload" not in page
    assert "onerror=alert(1)>" not in page.replace("&gt;", ">") \
        or "&lt;img" in page
    assert "&lt;scr" in page  # escaped, still readable as text
    # Defence in depth: even a missed escape cannot run script.
    assert "Content-Security-Policy" in page
    assert "default-src 'none'" in page
    assert 'name="referrer" content="no-referrer"' in page


def test_weird_filename_links_are_quoted_and_resolve(tmp_path):
    shot = tmp_path / "a b#c?d%e(f).png"
    shot.write_bytes(b"png")
    bundle, summary, page = _bundle(
        tmp_path, [_result({"path": str(shot)})])
    rel = summary["evidence_map"][str(shot)]
    assert (bundle / rel).is_file()
    # "?" is Windows-illegal, so the dest name carries "_" for it
    # (loop143); the rest of the name is percent-quoted in links.
    assert 'src="evidence/a%20b%23c_d%25e%28f%29.png"' in page
    md = (bundle / "receipt.md").read_text(encoding="utf-8")
    assert "(evidence/a%20b%23c_d%25e%28f%29.png)" in md
    # The quoted href decodes back to the real bundle file.
    assert unquote("a%20b%23c_d%25e%28f%29.png") == "a b#c_d%e(f).png"


def test_active_content_evidence_is_download_not_navigation(tmp_path):
    evil = tmp_path / "evil.html"
    evil.write_text(SCRIPT, encoding="utf-8")
    _, _, page = _bundle(tmp_path, [_result({"path": str(evil)},
                                            type_="file")])
    assert '<a href="evidence/evil.html" download>' in page


def test_huge_image_linked_not_embedded(tmp_path):
    big = tmp_path / "big.png"
    with open(big, "wb") as fh:  # sparse-ish, just over the embed cap
        fh.seek(MAX_EMBED_BYTES)
        fh.write(b"x")
    small = tmp_path / "small.png"
    small.write_bytes(b"png")
    bundle, _, page = _bundle(tmp_path, [
        _result({"path": str(big)}, name="big"),
        _result({"path": str(small)}, name="small")])
    assert page.count("<img ") == 1  # only the small one embeds
    assert '<a href="evidence/big.png" download>' in page
    assert "too large to embed" in page
    assert (bundle / "evidence" / "big.png").is_file()  # still copied
    md = (bundle / "receipt.md").read_text(encoding="utf-8")
    assert "![big.png]" not in md and "[big.png](evidence/big.png)" in md


def test_huge_text_fields_truncated_in_html(tmp_path):
    _, _, page = _bundle(
        tmp_path,
        [_result({"blob": "e" * 500_000}, detail="d" * 500_000)],
        task="t" * 100_000)
    assert len(page) < 100_000
    assert "truncated" in page


def test_symlinked_outputs_and_evidence_dir_not_followed(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me", encoding="utf-8")
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    os.symlink(victim, bundle / "index.html")
    outside = tmp_path / "outside"
    outside.mkdir()
    os.symlink(outside, bundle / "evidence")
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"png")
    write_bundle({"task": "t"}, [_result({"path": str(shot)})],
                 str(bundle))
    assert victim.read_text(encoding="utf-8") == "keep me"
    assert list(outside.iterdir()) == []  # nothing copied through link
    assert (bundle / "evidence" / "shot.png").is_file()
    assert not (bundle / "index.html").is_symlink()


def test_symlinked_evidence_dest_not_followed(tmp_path):
    victim = tmp_path / "victim.txt"
    victim.write_text("keep me", encoding="utf-8")
    bundle = tmp_path / "bundle"
    (bundle / "evidence").mkdir(parents=True)
    os.symlink(victim, bundle / "evidence" / "shot.png")
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"png")
    write_bundle({"task": "t"}, [_result({"path": str(shot)})],
                 str(bundle))
    assert victim.read_text(encoding="utf-8") == "keep me"
    assert (bundle / "evidence" / "shot.png").read_bytes() == b"png"


def test_cyclic_and_deep_evidence_do_not_crash(tmp_path):
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"png")
    cyclic = {"path": str(shot)}
    cyclic["self"] = cyclic
    deep = str(shot)
    for _ in range(2000):
        deep = [deep]
    bundle, _, _ = _bundle(tmp_path, [
        _result(cyclic, name="cyclic"), _result(deep, name="deep")])
    receipt = json.loads((bundle / "receipt.json").read_text())
    assert receipt["verdict"] == "PASS"


def test_collisions_dedupe_identical_and_keep_distinct(tmp_path):
    paths = []
    for sub, content in (("a", b"same"), ("b", b"same"), ("c", b"diff")):
        d = tmp_path / sub
        d.mkdir()
        p = d / "x.png"
        p.write_bytes(content)
        paths.append(str(p))
    bundle, summary, _ = _bundle(
        tmp_path, [_result({"path": p}, name=p) for p in paths])
    rels = [summary["evidence_map"][p] for p in paths]
    assert rels[0] == rels[1] == "evidence/x.png"  # identical: one copy
    assert rels[2] != rels[0]
    assert (bundle / rels[0]).read_bytes() == b"same"
    assert (bundle / rels[2]).read_bytes() == b"diff"
    assert len(list((bundle / "evidence").iterdir())) == 2


def test_safe_dest_names():
    assert _safe_dest_name("shot.png") == "shot.png"
    assert _safe_dest_name("CON.png") == "_CON.png"
    assert _safe_dest_name("name... ") == "name"
    assert _safe_dest_name("a\x01b.png") == "a_b.png"
    long_name = _safe_dest_name("a" * 300 + ".png")
    assert len(long_name.encode()) <= 200 and long_name.endswith(".png")


def test_receipt_files_do_not_leak_absolute_paths(tmp_path):
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"png")
    bundle, summary, page = _bundle(
        tmp_path, [_result({"path": str(shot),
                            "origin": str(tmp_path / "secret" / "x")})])
    for name in ("receipt.json", "receipt.md", "index.html"):
        text = (bundle / name).read_text(encoding="utf-8")
        assert str(tmp_path) not in text, name
    receipt = json.loads((bundle / "receipt.json").read_text())
    assert "evidence_map" not in receipt
    assert receipt["evidence_files"] == ["evidence/shot.png"]
    # Returned summary still carries the map for callers building links.
    assert summary["evidence_map"][str(shot)] == "evidence/shot.png"


def test_markdown_injection_escaped(tmp_path):
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"png")
    md = markdown_receipt(
        {"task": f"{SCRIPT} [x](javascript:alert(1))"},
        [_result({"path": str(shot)}, name="a|b",
                 detail="![y](https://evil.example/x.png)")],
        evidence_map={str(shot): "evidence/shot.png"})
    assert SCRIPT not in md and "&lt;scr" in md
    assert "[x](javascript:" not in md
    assert "![y](" not in md
    assert "![Screenshot](evidence/shot.png)" in md  # real embed intact


def test_accessibility_dark_and_print_css(tmp_path):
    shot = tmp_path / "shot.png"
    shot.write_bytes(b"png")
    _, _, page = _bundle(tmp_path, [_result({"path": str(shot)},
                                            name="landing page")])
    assert "<h2>landing page</h2>" in page and "<h3>" not in page
    assert 'alt="Screenshot for landing page"' in page
    assert 'aria-hidden="true"' in page  # verdict emoji is decorative
    assert ":focus-visible" in page
    assert "color-scheme:light dark" in page
    assert "prefers-color-scheme:dark" in page
    # Print forces the light palette: dark-scheme text would otherwise
    # print near-white on white when backgrounds are dropped.
    print_css = page.split("@media print", 1)[1]
    assert "color-scheme:light" in print_css and "--text:#000" in print_css
    assert "max-height:60vh" in print_css
