"""Adversarial document-proof audit (Dec 17): fake-done tricks
against the existing text/document/data checks.

Holes found and fixed here:
- One real paragraph copied many times satisfied a document
  min_length (duplicate padding). Repeated long sentences/lines
  now count once toward document min_length.
- Separator lookalikes (low-line/macron/overline for "_",
  middle-dot spellings for ".") and en/em-dash spellings slipped
  the placeholder not_contains gate.

Tricks already caught, pinned so they stay caught: number only
in front matter / HTML comment / DOCX core properties, custom
XML or comments / PDF metadata or link URI; heading-only stub
against a realistic min_length.
"""
import os
import zipfile
import zlib

import pytest

from showproof.checks import run_check
from showproof.scaffold import _PLACEHOLDER_GATE

PARA = ("Revenue rose because enterprise renewals expanded "
        "across every region this quarter.")


def _doc(tmp_path, name, content, check):
    path = tmp_path / name
    mode = "wb" if isinstance(content, bytes) else "w"
    with open(path, mode, encoding=None if mode == "wb"
              else "utf-8") as fh:
        fh.write(content)
    return run_check({"type": "document", "path": name, **check},
                     base_dir=str(tmp_path))


# ------------------------------------------------ duplicate padding --

def test_copied_paragraph_does_not_pad_min_length(tmp_path):
    result = _doc(tmp_path, "r.md",
                  "# Findings\n\n" + (PARA + "\n\n") * 30,
                  {"contains": "# Findings", "min_length": 2000})
    assert not result.passed
    assert result.evidence["content_length"] > 2000
    assert result.evidence["unique_content_length"] < 200
    assert result.evidence["duplicate_content_excluded"] > 2000
    assert "repeated copied" in result.failures[-1]


def test_numbered_copies_do_not_pad_min_length(tmp_path):
    body = "\n\n".join(
        f"Revenue rose in region {i} because enterprise "
        f"renewals expanded across every segment."
        for i in range(30))
    result = _doc(tmp_path, "r.md", "# Findings\n\n" + body,
                  {"contains": "# Findings", "min_length": 2000})
    assert not result.passed


def test_copied_section_does_not_pad_min_length(tmp_path):
    section = "## Findings\n\n" + PARA + "\n\n"
    result = _doc(tmp_path, "r.md", "# Report\n\n" + section * 20,
                  {"contains": "# Report", "min_length": 1500})
    assert not result.passed


def test_varied_document_still_passes_min_length(tmp_path):
    body = "\n\n".join(
        f"Finding {i}: " + " ".join(
            f"word{i}_{j}" for j in range(30)) + "."
        for i in range(10))
    result = _doc(tmp_path, "r.md", "# Findings\n\n" + body,
                  {"contains": "# Findings", "min_length": 2000})
    assert result.passed, result.failures


def test_short_repeated_labels_still_count(tmp_path):
    # Headings/labels/refrains under the long-unit floor repeat
    # legitimately; only copied prose units deduplicate.
    result = _doc(tmp_path, "r.md", "# Report\n\n" + "- item\n" * 100,
                  {"contains": "# Report", "min_length": 500})
    assert result.passed, result.failures


def test_docx_copied_paragraphs_do_not_pad(tmp_path):
    para = ("<w:p><w:r><w:t>" + PARA + "</w:t></w:r></w:p>")
    path = tmp_path / "r.docx"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/'
            'wordprocessingml/2006/main"><w:body>'
            + para * 30 + "</w:body></w:document>")
    result = run_check(
        {"type": "document", "path": "r.docx",
         "contains": "Revenue rose", "min_length": 2000},
        base_dir=str(tmp_path))
    assert not result.passed


def _pdf(pages_text):
    objects = []
    page_ids, content_ids, next_id = [], [], 4
    for _ in pages_text:
        page_ids.append(next_id)
        content_ids.append(next_id + 1)
        next_id += 2
    kids = " ".join(f"{i} 0 R" for i in page_ids)
    objects.append((1, b"<< /Type /Catalog /Pages 2 0 R >>"))
    objects.append((2, f"<< /Type /Pages /Kids [{kids}] "
                       f"/Count {len(pages_text)} >>".encode()))
    objects.append((3, b"<< /Type /Font /Subtype /Type1 "
                       b"/BaseFont /Helvetica >>"))
    for page_id, content_id, text in zip(page_ids, content_ids,
                                         pages_text):
        objects.append((page_id,
                        f"<< /Type /Page /Parent 2 0 R "
                        f"/MediaBox [0 0 612 792] /Contents "
                        f"{content_id} 0 R /Resources << /Font "
                        f"<< /F1 3 0 R >> >> >>".encode()))
        stream = zlib.compress(
            f"BT /F1 24 Tf 72 720 Td ({text}) Tj ET".encode())
        objects.append((content_id,
                        b"<< /Length " + str(len(stream)).encode()
                        + b" /Filter /FlateDecode >>\nstream\n"
                        + stream + b"\nendstream"))
    out = bytearray(b"%PDF-1.4\n")
    offsets = {}
    for obj_id, body in sorted(objects):
        offsets[obj_id] = len(out)
        out += f"{obj_id} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    size = max(offsets) + 1
    out += f"xref\n0 {size}\n0000000000 65535 f \n".encode()
    for obj_id in range(1, size):
        out += f"{offsets.get(obj_id, 0):010d} 00000 n \n".encode()
    out += (f"trailer\n<< /Size {size} /Root 1 0 R >>\n"
            f"startxref\n{xref}\n%%EOF\n").encode()
    return bytes(out)


def test_pdf_copied_pages_do_not_pad_min_length(tmp_path):
    result = _doc(tmp_path, "r.pdf",
                  _pdf(["Revenue rose because enterprise "
                        "renewals expanded"] * 10),
                  {"contains": "Revenue rose", "min_length": 400})
    assert not result.passed
    assert result.evidence["pages"] == 10


def test_heading_only_stub_fails_realistic_min_length(tmp_path):
    result = _doc(tmp_path, "r.md", "# Findings\n",
                  {"contains": "# Findings", "min_length": 2000})
    assert not result.passed


# ------------------------------------------- placeholder separators --

@pytest.mark.parametrize("variant", [
    "REPLACE\u02cdME", "REPLACE\u02f3ME", "REPLACE\u02fdME",
    "REPLACE\u2017ME", "REPLACE\u203eME", "REPLACE\u02c9ME",
    "REPLACE\u00b7ME", "REPLACE\u2219ME", "REPLACE\u30fbME",
    "REPLACE\u2013ME", "REPLACE\u2014ME", "replace\u2013me",
    "replace\u2014me",
])
def test_separator_lookalike_placeholder_caught(tmp_path, variant):
    result = _doc(tmp_path, "r.md",
                  "# Report\n\nReal intro. " + variant + "\n",
                  {"contains": "Real intro",
                   "not_contains": _PLACEHOLDER_GATE})
    assert not result.passed, variant


def test_separator_lookalike_caught_in_data(tmp_path):
    (tmp_path / "d.csv").write_text(
        "id,value\n1,REPLACE\u02cdME\n", encoding="utf-8")
    result = run_check(
        {"type": "data", "path": "d.csv",
         "not_contains": "REPLACE_ME"},
        base_dir=str(tmp_path))
    assert not result.passed


# -------------------------------------- number in metadata/comment --

@pytest.mark.parametrize("content", [
    "---\nrevenue: 128400\n---\n# Report\n\nRevenue discussed.\n",
    "# Report\n\nRevenue discussed. <!-- 128400 -->\n",
    "# Report\n\n<span hidden>Revenue 128400</span>\n",
])
def test_number_only_in_markdown_metadata_fails(tmp_path, content):
    result = _doc(tmp_path, "r.md", content,
                  {"contains": "128400"})
    assert not result.passed


def test_number_only_in_docx_metadata_parts_fails(tmp_path):
    path = tmp_path / "r.docx"
    with zipfile.ZipFile(path, "w") as zf:
        zf.writestr(
            "word/document.xml",
            '<?xml version="1.0"?><w:document '
            'xmlns:w="http://schemas.openxmlformats.org/'
            'wordprocessingml/2006/main"><w:body><w:p><w:r>'
            "<w:t>Visible report</w:t></w:r></w:p>"
            "</w:body></w:document>")
        zf.writestr("docProps/core.xml",
                    "<cp:coreProperties "
                    'xmlns:cp="urn:x" xmlns:dc="urn:y">'
                    "<dc:title>Revenue 128400</dc:title>"
                    "</cp:coreProperties>")
        zf.writestr("customXml/item1.xml",
                    "<root><value>128400</value></root>")
        zf.writestr(
            "word/comments.xml",
            '<w:comments xmlns:w="http://schemas.openxmlformats'
            '.org/wordprocessingml/2006/main"><w:comment><w:p>'
            "<w:r><w:t>128400</w:t></w:r></w:p></w:comment>"
            "</w:comments>")
    result = run_check(
        {"type": "document", "path": "r.docx",
         "contains": "128400"},
        base_dir=str(tmp_path))
    assert not result.passed
    assert os.path.isfile(path)
