"""Dec 20 refine-1: document/research majority deeper proof.

Gaps fixed: invisible/unused citations satisfied a citations
min and one source spelled several ways counted as several;
heading-only/TOC sections passed completeness; repeated-token
padding passed min_words; common placeholders (TBC, {{name}},
fill-in blanks) passed no_placeholders; prose numbers
("Revenue was $128,400", "Diameter (km): ...", 128.4k, 1.284e5)
extracted nothing or truncated silently; table_data bound only
markdown pipe tables, not the tab-separated shape extracted
DOCX/PDF tables carry, and approx/footnote cells failed as
non-numeric.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import (  # noqa: E402
    _citation_key, _extract_citations, run_check)


def _run(tmp_path, body, check, name="report.md", extra=None):
    (tmp_path / name).write_text(body, encoding="utf-8")
    for fname, content in (extra or {}).items():
        (tmp_path / fname).write_text(content, encoding="utf-8")
    return run_check({"type": "document", "path": name, **check},
                     base_dir=str(tmp_path))


# ---------------------------------------------------------- citations

def test_unused_reference_definitions_are_not_citations():
    text = ("Unsourced body.\n\n[a]: https://example.com/a\n"
            "[b]: https://example.com/b\n")
    assert _extract_citations(text) == []
    used = ("See [the paper][a] and [b].\n\n"
            "[a]: https://example.com/a\n"
            "[b]: https://example.com/b\n")
    assert _extract_citations(used) == [
        "https://example.com/a", "https://example.com/b"]


def test_unused_footnote_with_prose_is_not_a_citation():
    text = ("Claim.[^1]\n\n[^1]: Author. https://example.com/a\n"
            "[^2]: Other. https://example.com/b\n")
    assert _extract_citations(text) == ["https://example.com/a"]


def test_hidden_and_comment_citations_do_not_count():
    for text in (
            "Body.\n<!-- https://example.com/h -->\n",
            "Body.\n[//]: # (https://example.com/h)\n",
            'Body <div style="display:none">'
            "https://example.com/h</div>",
            "Body <p hidden>https://example.com/h</p>"):
        assert _extract_citations(text) == [], text
    visible = ('Body <p class="not-hidden">'
               "https://example.com/v</p>")
    assert _extract_citations(visible) == [
        "https://example.com/v"]


def test_one_source_spelled_many_ways_counts_once():
    text = ("https://example.com/p?utm_source=a "
            "https://example.com/p?utm_source=b "
            "http://www.example.com/p/ "
            "https://example.com/p#section")
    assert _extract_citations(text) == [
        "https://example.com/p?utm_source=a"]
    # Real query parameters still name different documents.
    assert len(_extract_citations(
        "https://example.com/p?id=1 "
        "https://example.com/p?id=2")) == 2
    assert _citation_key("http://www.example.com/a/") == \
        _citation_key("https://example.com/a?utm_medium=x")


def test_citations_min_not_met_by_unused_refs(tmp_path):
    result = _run(tmp_path,
                  "# R\n\nUnsourced claims.\n\n"
                  "[a]: https://example.com/a\n"
                  "[b]: https://example.com/b\n",
                  {"citations": {"min": 2}})
    assert not result.passed
    assert result.evidence["citations"]["found"] == 0


# ------------------------------------------------------- completeness

def test_empty_and_toc_sections_fail(tmp_path):
    empty = ("# T\n\n## Summary\n\n## Findings\n\n"
             "## Sources\n\nfiller words here\n")
    result = _run(tmp_path, empty,
                  {"sections": ["Summary", "Findings",
                                "Sources"]})
    assert not result.passed
    assert any("Summary" in f and "empty" in f
               for f in result.failures)
    toc = ("# T\n\nSummary\nFindings\nSources\n\n"
           + "real prose here. " * 20)
    result = _run(tmp_path, toc,
                  {"sections": ["Summary", "Findings",
                                "Sources"]})
    assert not result.passed


def test_toc_plus_real_sections_pass(tmp_path):
    body = ("# T\n\nSummary\nFindings\n\n"
            "## Summary\nReal summary body words.\n\n"
            "## Findings\nReal findings body words.\n")
    result = _run(tmp_path, body,
                  {"sections": ["Summary", "Findings"]})
    assert result.passed, result.failures
    assert result.evidence["section_body_words"] == [4, 4]


def test_sources_section_of_urls_has_a_body(tmp_path):
    body = ("# T\n\n## Findings\nBody words here.\n\n"
            "## Sources\nhttps://example.com/a\n")
    result = _run(tmp_path, body,
                  {"sections": ["Findings", "Sources"]})
    assert result.passed, result.failures


def test_repeated_token_padding_fails_min_words(tmp_path):
    result = _run(tmp_path, "# T\n\n" + "word " * 400,
                  {"min_words": 400})
    assert not result.passed
    assert any("padding" in f for f in result.failures)
    real = "# T\n\n" + " ".join(
        f"topic{i % 80} detail{i}" for i in range(200))
    result = _run(tmp_path, real, {"min_words": 400})
    assert result.passed, result.failures
    assert result.evidence["unique_word_count"] > 100


def test_more_placeholders_fail(tmp_path):
    for bad in ("TBC", "{{name}}", "Name: ____", "Coming soon",
                "Insert figure here", "Lorem", "to be written"):
        result = _run(tmp_path, f"# T\n\n{bad}\n",
                      {"no_placeholders": True})
        assert not result.passed, bad
    # A horizontal rule and prose "coming soon" are not
    # placeholders.
    ok = "# T\n\nThe sequel is coming soon.\n\n____\n\nMore.\n"
    result = _run(tmp_path, ok, {"no_placeholders": True})
    assert result.passed, result.failures


# ------------------------------------------------- consistent numbers

def _consistent(tmp_path, body, source, label="Revenue",
                value=128400):
    return _run(
        tmp_path, body,
        {"consistent_values": [
            {"label": label, "files": ["source.md"],
             "value": value}]},
        extra={"source.md": source})


def test_prose_number_forms_extract(tmp_path):
    for body in ("Revenue was $128,400 this year.\n",
                 "Revenue grew to 128,400.\n",
                 "Revenue: approximately 128,400\n",
                 "Revenue (USD): 128,400\n",
                 "Revenue — 128,400\n",
                 "Revenue: $128.4k\n",
                 "Revenue: 1.284e5\n"):
        result = _consistent(tmp_path, body,
                             "Revenue: 128400\n")
        assert result.passed, (body, result.failures)


def test_accounting_negative_and_unit_label(tmp_path):
    result = _consistent(tmp_path, "Loss: (1,234)\n",
                         "Loss: -1234\n", label="Loss",
                         value=-1234)
    assert result.passed, result.failures
    result = _consistent(tmp_path, "Diameter (km): 139,820\n",
                         "Diameter: 139820\n",
                         label="Diameter", value=139820)
    assert result.passed, result.failures


def test_bare_parenthetical_restatement_must_agree(tmp_path):
    result = _consistent(tmp_path,
                         "Revenue = 128400 (128,401)\n",
                         "Revenue: 128400\n")
    assert not result.passed
    # A year or percent parenthetical is not a restatement.
    for body in ("Revenue = 128400 (2024)\n",
                 "Revenue = 128400 (12%)\n"):
        result = _consistent(tmp_path, body,
                             "Revenue: 128400\n")
        assert result.passed, (body, result.failures)


def test_label_in_later_table_cell_extracts(tmp_path):
    body = "| Jupiter | Diameter | 139,821 |\n"
    result = _consistent(tmp_path, body,
                         "Diameter: 139820\n",
                         label="Diameter", value=139820)
    assert not result.passed  # drifted cell is judged


# --------------------------------------------------------- table_data

CSV = "planet,diameter_km\nJupiter,139820\nSaturn,116460\n"


def test_table_data_binds_tab_separated_table(tmp_path):
    body = ("# T\n\nPlanet\tDiameter (km)\n"
            "Jupiter\t139,820\nSaturn\t116,460\n")
    result = _run(tmp_path, body,
                  {"table_data": [{"data": "planets.csv"}]},
                  extra={"planets.csv": CSV})
    assert result.passed, result.failures
    drifted = body.replace("116,460", "116,461")
    result = _run(tmp_path, drifted,
                  {"table_data": [{"data": "planets.csv"}]},
                  extra={"planets.csv": CSV})
    assert not result.passed
    assert any("Saturn" in f for f in result.failures)


def test_table_data_approx_and_footnote_cells(tmp_path):
    body = ("| Planet | Diameter (km) |\n|---|---|\n"
            "| Jupiter | ~139,820 |\n"
            "| Saturn | 116,460 [1] |\n")
    result = _run(tmp_path, body,
                  {"table_data": [{"data": "planets.csv"}]},
                  extra={"planets.csv": CSV})
    assert result.passed, result.failures
