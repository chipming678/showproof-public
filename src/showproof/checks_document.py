"""The text and document check runners.

Extracted mechanically from checks.py: _check_text and
_check_document, text-file format judging, citation extraction
and verification (through checks_url._check_url), document
completeness (sections/title/tables), consistent-values across
files, and table-data consistency against a dataset.

checks.py re-exports every name defined here, so existing imports
(`from .checks import _check_text`, `checks._citation_failures`,
...) keep working and keep naming the same objects. This module
imports only the standard library plus .checks_core,
.checks_data, .checks_network, .checks_text, .checks_url and
.toolpath at top level, so there is no import cycle. New code
should import from here directly. Monkeypatch where a name is
looked up: _extract_consistent resolves _REGEX_TIMEOUT in this
module (imported from checks_text), so a patch that must shrink
every regex child patches checks_text, this module, and checks
(the re-export) -- see docs/architecture.md.
"""

from __future__ import annotations

import codecs
import json
import math
import os
import re
import subprocess
import sys
import urllib.parse
from operator import sub

from .checks_core import (
    _TRUNC,
    _copy_evidence,
    _file_key,
    _mask_secret_shaped_text,
    _resolve,
    _sha256,
    _stable_file_key,
)
from .checks_data import (
    _data_format,
    _parse_data_rows,
)
from .checks_network import (
    _labelled_values_in_text,
    _normalize_web_url,
    _redact_url,
    _scrub_obj_secret_values,
    _scrub_secret_values,
    _web_target_error,
)
from .checks_text import (
    _AnsiStripper,
    _CACHE_LOCK,
    _READ_CAP,
    _REGEX_MAX_PATTERN,
    _REGEX_TIMEOUT,
    _RI_RUN_RE,
    _bom_encoding,
    _char_weight,
    _contains_failures,
    _content_length,
    _file_contains_failures,
    _forbidden_norms,
    _has_visible_content,
    _lf,
    _nfc,
    _read_text,
    _regex_search,
    _search_norm,
    _short_repr,
    _unique_content_length,
)
from .checks_url import (
    _check_url,
    _valid_expect_status,
)
from .toolpath import (
    safe_env,
    safe_which,
)


# ---------------------------------------------------------------- text ---

def _count_text_chars(path: str) -> int:
    """Content length (see _content_length) of a file past the
    read cap, streamed with the BOM-declared encoding. Counting
    raw codepoints let invisible/combining padding inflate a
    huge file the same way it inflated a small one; counting
    only the 16MB prefix failed a 20MB file claiming 17M
    characters it actually had."""
    from collections import Counter
    counter = Counter()
    zwj_joins = 0
    ri_pairs = 0
    carry = ""  # trailing CR / ZWJ / regional-indicator run
    # ANSI sequences do not count (see _content_length); the
    # stripper is stateful so a sequence split across chunks
    # cannot leak its parameter bytes into the count.
    stripper = _AnsiStripper()
    with open(path, "rb") as fh:
        first = fh.read(1 << 20)
        decoder = codecs.getincrementaldecoder(
            _bom_encoding(first))(errors="replace")
        chunk = first
        while chunk:
            text = carry + stripper.feed(decoder.decode(chunk))
            chunk = fh.read(1 << 20)
            if chunk:
                # Hold back a trailing CR (CRLF may split), ZWJ
                # (its joined character is in the next chunk),
                # and regional-indicator run (flag pairing).
                hold = 0
                if text.endswith("\r"):
                    hold = 1
                tail = text[len(text) - hold:] if hold else ""
                body = text[:len(text) - hold] if hold else text
                if body.endswith("\u200d"):
                    tail = "\u200d" + tail
                    body = body[:-1]
                run = re.search(
                    "[\U0001f1e6-\U0001f1ff]+\\Z", body)
                if run and run.end() == len(body):
                    tail = run.group() + tail
                    body = body[:run.start()]
                carry = tail
            else:
                body = text
                carry = ""
            body = _lf(_nfc(body))
            counter.update(body)
            zwj_joins += body.count("\u200d")
            ri_pairs += sum(len(run) // 2
                            for run in _RI_RUN_RE.findall(body))
        tail_text = _lf(_nfc(stripper.feed(
            decoder.decode(b"", final=True))))
        counter.update(tail_text)
        zwj_joins += tail_text.count("\u200d")
        ri_pairs += sum(len(run) // 2
                        for run in _RI_RUN_RE.findall(tail_text))
    total = sum(count * _char_weight(ch)
                for ch, count in counter.items())
    return max(0, total - zwj_joins - ri_pairs)


_BINARY_MAGICS = ((b"%PDF-", "PDF"), (b"PK\x03\x04", "zip"),
                  (b"\x89PNG\r\n\x1a\n", "PNG"),
                  (b"\xff\xd8\xff", "JPEG"),
                  (b"GIF87a", "GIF"), (b"GIF89a", "GIF"))


# Format verdicts per file identity: the scan streams the whole
# file, and every text check on one artifact (contains, regex,
# min_length as separate checks) re-streamed it. Zero-size stat
# (procfs-style, where the key does not move with content) is
# never cached, matching _sha256_counted.
_TEXT_FORMAT_CACHE: dict = {}


def _text_file_format_failure(path: str):
    key = _file_key(path)
    if key is not None and key[2] > 0:
        with _CACHE_LOCK:
            hit = _TEXT_FORMAT_CACHE.get(key, _CACHE_MISS)
        if hit is not _CACHE_MISS:
            return hit
    else:
        key = None
    result = _text_file_format_failure_uncached(path)
    if key is not None:
        with _CACHE_LOCK:
            if len(_TEXT_FORMAT_CACHE) > 512:
                _TEXT_FORMAT_CACHE.clear()
            _TEXT_FORMAT_CACHE[key] = result
    return result


_CACHE_MISS = object()


def _text_file_format_failure_uncached(path: str):
    """Failure text when a claimed text file is not text, else None.

    The document check already refuses binary magic in a .md/.txt;
    the text check happily searched the bytes: a PNG with "hello"
    appended satisfied contains, a BOM-less UTF-16 file (NUL
    between every letter) satisfied not_contains + min_length
    while carrying the forbidden word, and a latin-1 file hid a
    non-ASCII forbidden needle behind decode-replacement
    mojibake. Stream the whole file: known binary magic, NUL
    bytes outside a UTF-16/32 BOM encoding, and bytes that do
    not strictly decode in the BOM-declared encoding (UTF-8 by
    default) are not a text deliverable."""
    with open(path, "rb") as fh:
        first = fh.read(1 << 20)
        for magic, kind in _BINARY_MAGICS:
            if first.startswith(magic):
                return (f"text file {path} has binary content "
                        f"({kind} magic); it is not a text "
                        f"deliverable -- rename/convert it, or "
                        f"prove it with a file/image/document "
                        f"check")
        encoding = _bom_encoding(first)
        decoder = codecs.getincrementaldecoder(encoding)(
            errors="strict")
        chunk = first
        while chunk:
            if encoding in ("utf-8", "utf-8-sig") \
                    and b"\x00" in chunk:
                return (f"text file {path} contains NUL bytes "
                        f"(binary content, or UTF-16/32 without "
                        f"a BOM); it is not plain text -- "
                        f"convert it to UTF-8 (or UTF-16/32 "
                        f"with BOM)")
            try:
                decoder.decode(chunk)
            except UnicodeDecodeError as exc:
                return (f"text file {path} is not valid "
                        f"{encoding} text: {exc}; convert it "
                        f"to UTF-8 (a BOM-declared UTF-16/32 "
                        f"file is honoured) -- mojibake cannot "
                        f"prove text content")
            chunk = fh.read(1 << 20)
        try:
            decoder.decode(b"", final=True)
        except UnicodeDecodeError as exc:
            return (f"text file {path} is not valid "
                    f"{encoding} text: {exc}; convert it "
                    f"to UTF-8 (a BOM-declared UTF-16/32 "
                    f"file is honoured)")
    return None


# ------------------------------------------------------------ citations ---
# Citation proof extends text/document instead of adding a 16th
# check type: the artifact under proof is still the document, and
# each cited URL is verified by the url runner itself, inheriting
# SSRF safe-mode pinning, body caps, total timeouts, redirect and
# decode handling. `citations: true` requires at least one cited
# URL and every cited URL reachable (2xx after redirects); the
# object form adds min/timeout/expect_status and quotes --
# [{url, quote}] asserting the quoted text actually appears on
# the cited page, which is what catches a fabricated citation
# whose link merely resolves.

_CITATION_MAX_URLS = 50
_CITATION_FENCE_RE = re.compile(
    r"(?ms)^[ \t]*(```+|~~~+)[^\n]*\n.*?^[ \t]*\1[ \t]*$")
_CITATION_INLINE_CODE_RE = re.compile(r"(`+)(?:(?!\1).)*?\1", re.S)
_CITATION_MD_LINK_RE = re.compile(
    r"(?<!!)\[[^\]]*\]\(\s*<?(https?://[^)\s>]+)>?")
_CITATION_REF_DEF_RE = re.compile(
    r"(?mi)^[ \t]{0,3}\[([^\]]+)\]:[ \t]*<?(https?://[^\s>]+)>?")
_CITATION_HTML_COMMENT_RE = re.compile(r"<!--.*?(?:-->|$)", re.S)
_CITATION_HREF_RE = re.compile(
    r"""(?i)\bhref\s*=\s*["'](https?://[^"'\s>]+)["']""")
_CITATION_BARE_RE = re.compile(
    r"https?://[^\s<>\[\]{}|\\^`\"']+", re.IGNORECASE)


def _citations_config(check):
    """(config, error): normalized citations field or why not.

    config = {min, timeout, expect_status, quotes:[{url,quote}]}
    Shared by claim validation and the runner so both judge the
    same shapes; a malformed field is an error, never silently
    dropped (dropped citations would PASS an uncited document).
    """
    raw = check.get("citations")
    if raw is None:
        return None, None
    if raw is True:
        raw = {}
    elif raw is False:
        return None, ("citations: false asserts nothing; omit the "
                      "field, or set citations: true to require "
                      "cited URLs to resolve")
    elif not isinstance(raw, dict):
        return None, ("citations must be true or an object like "
                      "{\"min\": 2, \"quotes\": [{\"url\": "
                      "\"https://...\", \"quote\": \"...\"}]}, got "
                      f"{_short_repr(raw)}")
    unknown = set(raw) - {"min", "timeout", "expect_status",
                          "quotes"}
    if unknown:
        return None, (f"citations has unknown field(s) "
                      f"{sorted(map(str, unknown))}; valid: min, "
                      f"timeout, expect_status, quotes")
    minimum = raw.get("min", 1)
    if isinstance(minimum, bool) or not isinstance(minimum, int) \
            or not 1 <= minimum <= _CITATION_MAX_URLS:
        return None, (f"citations min must be an integer "
                      f"1-{_CITATION_MAX_URLS}, got "
                      f"{_short_repr(minimum)} (min: 0 would let an "
                      f"uncited document pass)")
    timeout = raw.get("timeout", 10)
    if isinstance(timeout, bool) \
            or not isinstance(timeout, (int, float)) \
            or not math.isfinite(timeout) \
            or not 0 < timeout <= 300:
        return None, (f"citations timeout must be a positive "
                      f"number of seconds (at most 300, per cited "
                      f"URL), got {_short_repr(timeout)}")
    expect = raw.get("expect_status", "2xx")
    if not _valid_expect_status(expect):
        return None, (f"citations expect_status must be an "
                      f"integer 100-599, a status class like "
                      f"'2xx', or a non-empty list of integers "
                      f"100-599, got {_short_repr(expect)}")
    quotes = raw.get("quotes", [])
    if not isinstance(quotes, list) \
            or len(quotes) > _CITATION_MAX_URLS:
        return None, (f"citations quotes must be a list of at "
                      f"most {_CITATION_MAX_URLS} "
                      f"{{\"url\", \"quote\"}} entries")
    for entry in quotes:
        if not isinstance(entry, dict) \
                or set(entry) != {"url", "quote"}:
            return None, ("citations quotes entries must be "
                          "{\"url\": \"https://...\", \"quote\": "
                          "\"text on that page\"} with no other "
                          "fields")
        url, quote = entry["url"], entry["quote"]
        if not isinstance(url, str) \
                or not re.match(r"https?://", url, re.IGNORECASE) \
                or "\\" in url \
                or any(ord(ch) <= 32 or ord(ch) == 127
                       for ch in url) \
                or _web_target_error(url):
            return None, (f"citations quote url must be a valid "
                          f"http(s) URL, got "
                          f"{_short_repr(_redact_url(url))}")
        if not isinstance(quote, str) or not quote.strip() \
                or len(quote) > 2000 \
                or not _has_visible_content(quote):
            return None, ("citations quote must be visible text "
                          "of at most 2000 characters copied "
                          "from the cited page")
    return {"min": minimum, "timeout": timeout,
            "expect_status": expect, "quotes": quotes}, None


_CITATION_TRACKING_PARAMS = {
    "fbclid", "gclid", "dclid", "msclkid", "mc_cid", "mc_eid",
    "igshid", "ref_src", "ref_url", "_hsenc", "_hsmi", "vero_id",
    "wickedid", "yclid", "twclid", "li_fat_id", "mkt_tok"}


def _citation_key(url: str) -> str:
    """Identity of a cited source: normalized, fragment dropped
    (two section links to one page are one fetch), and spelling
    variants of one source merged -- http/https, a leading
    ``www.``, a trailing slash, and tracking parameters
    (``utm_*``/click ids) do not make one page into two sources
    toward a citations ``min``. Real query parameters stay: they
    can name a different document."""
    normalized = _normalize_web_url(url).split("#", 1)[0]
    try:
        parts = urllib.parse.urlparse(normalized)
    except ValueError:
        return normalized
    host = parts.hostname or ""
    if host.startswith("www."):
        host = host[4:]
    port = parts.port
    if port in (80, 443):
        port = None
    netloc = host + (f":{port}" if port else "")
    path = parts.path.rstrip("/") or "/"
    kept = [(k, v) for k, v in urllib.parse.parse_qsl(
        parts.query, keep_blank_values=True)
        if not k.lower().startswith("utm_")
        and k.lower() not in _CITATION_TRACKING_PARAMS]
    return urllib.parse.urlunparse((
        "https", netloc, path, "",
        urllib.parse.urlencode(kept), ""))


def _extract_citations(text: str) -> list:
    """Unique cited http(s) URLs in document order.

    Markdown links, reference definitions, HTML hrefs, autolinks
    and bare URLs count; image embeds and URLs inside code
    fences/spans do not (an example URL in a code block is not a
    citation). Trailing sentence punctuation is stripped.
    """
    # HTML comments render as nothing: a URL parked in one is
    # not a citation a reader can follow (same for the
    # markdown comment spelling, an unused reference def).
    prose = _CITATION_HTML_COMMENT_RE.sub(" ", text)
    # Markdown comment definitions and raw-HTML elements the
    # reader never sees (display:none / visibility:hidden /
    # hidden attribute) are not citations either.
    prose = re.sub(r"(?mi)^[ \t]{0,3}\[//\]:.*$", " ", prose)
    prose = re.sub(
        r"(?is)<(\w+)\b[^>]*(?:style\s*=\s*[\"'][^\"']*"
        r"(?:display\s*:\s*none|visibility\s*:\s*hidden)"
        r"|(?<=\s)hidden(?=[\s=>]))[^>]*>.*?</\1\s*>",
        " ", prose)
    prose = _CITATION_FENCE_RE.sub(" ", prose)
    # An unclosed fence makes the rest of the file code.
    fence = re.search(r"(?m)^[ \t]*(```+|~~~+)", prose)
    if fence:
        prose = prose[:fence.start()]
    prose = _CITATION_INLINE_CODE_RE.sub(" ", prose)
    # Image embeds are not citations; strip them whole or the
    # bare-URL scan would resurrect the embed target.
    prose = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", prose)
    found = []
    for pattern, group in ((_CITATION_MD_LINK_RE, 1),
                           (_CITATION_HREF_RE, 1),
                           (_CITATION_BARE_RE, 0)):
        for match in pattern.finditer(prose):
            found.append((match.start(group), match.group(group)))
    # A reference/footnote definition renders only where the
    # body references its label ([label], [text][label],
    # [^label]); an unreferenced definition is invisible in
    # the rendered document, so a sources block nobody cites
    # cannot satisfy min. The bare-URL scan above would
    # resurrect every definition, so definitions are removed
    # from the prose first and re-added only when referenced.
    # (Bare URLs in a plain references list still count: they
    # are visible text, the extracted-PDF shape.)
    # Footnote definitions carry prose before the URL
    # ([^1]: Author. https://...); same rule: visible only
    # where the body references the footnote.
    footnotes = list(re.finditer(
        r"(?mi)^[ \t]{0,3}\[(\^[^\]]+)\]:[^\n]*$", prose))
    if footnotes:
        body = prose
        for match in reversed(footnotes):
            body = body[:match.start()] + " " + body[match.end():]
        found = [(pos, url) for pos, url in found
                 if not any(m.start() <= pos < m.end()
                            for m in footnotes)]
        for match in footnotes:
            label = re.escape(match.group(1).strip())
            if re.search(r"\[" + label + r"\]",
                         body, re.IGNORECASE):
                for url_match in _CITATION_BARE_RE.finditer(
                        match.group(0)):
                    found.append((match.start()
                                  + url_match.start(),
                                  url_match.group(0)))
    defs = list(_CITATION_REF_DEF_RE.finditer(prose))
    if defs:
        body = _CITATION_REF_DEF_RE.sub(" ", prose)
        found = [(pos, url) for pos, url in found
                 if not any(m.start(2) <= pos < m.end(2)
                            for m in defs)]
        for match in defs:
            label = re.escape(match.group(1).strip())
            if re.search(r"\[" + label + r"\]",
                         body, re.IGNORECASE):
                found.append((match.start(2), match.group(2)))
    urls, seen = [], set()
    for _pos, url in sorted(found):
        while url and url[-1] in ".,;:!?":
            url = url[:-1]
        while url and url[-1] in ")]}" \
                and url.count(url[-1]) > url.count(
                    {")": "(", "]": "[", "}": "{"}[url[-1]]):
            url = url[:-1]
        if not url or _web_target_error(url):
            continue
        key = _citation_key(url)
        if key not in seen:
            seen.add(key)
            urls.append(url)
    return urls


def _citation_failures(text, check, base_dir, bundle_dir,
                       no_commands=False):
    """(evidence, failures) for a text/document citations field.

    Every unique cited URL is fetched once through _check_url
    (quotes for that URL ride along as contains needles), so a
    dead link, a wrong status, a safe-mode-blocked target and a
    fabricated quote all FAIL with the url check's own evidence.
    """
    config, error = _citations_config(check)
    if error:
        return {}, [error]
    if config is None:
        return {}, []
    urls = _extract_citations(text)
    evidence = {"found": len(urls), "min": config["min"],
                "verified": 0, "urls": []}
    failures = []
    if len(urls) < config["min"]:
        failures.append(
            f"document cites {len(urls)} URL(s), want at least "
            f"{config['min']} (citations: no citations found "
            f"means the claims are unsourced; add markdown links "
            f"or bare URLs to the sources)")
    if len(urls) > _CITATION_MAX_URLS:
        failures.append(
            f"document cites {len(urls)} unique URLs, over the "
            f"{_CITATION_MAX_URLS}-citation verification cap; "
            f"split the document or cite fewer sources (a "
            f"partially verified reference list proves nothing "
            f"about the rest)")
        return evidence, failures
    quotes_by_key = {}
    for entry in config["quotes"]:
        quotes_by_key.setdefault(
            _citation_key(entry["url"]), []).append(entry)
    cited_keys = {_citation_key(url) for url in urls}
    for key, entries in quotes_by_key.items():
        if key not in cited_keys:
            failures.append(
                f"citations quote names {_redact_url(entries[0]['url'])} "
                f"which the document does not cite; quote proof "
                f"must anchor to a citation in the document")
    for url in urls:
        entries = quotes_by_key.get(_citation_key(url), [])
        sub = {"type": "url", "url": url,
               "expect_status": config["expect_status"],
               "timeout": config["timeout"]}
        if entries:
            sub["contains"] = [entry["quote"] for entry in entries]
        sub_evidence, sub_failures = _check_url(
            sub, base_dir, bundle_dir, no_commands=no_commands)
        record = {"url": _redact_url(url),
                  "ok": not sub_failures}
        if "status" in sub_evidence:
            record["status"] = sub_evidence["status"]
        if sub_evidence.get("final_url") \
                and _citation_key(sub_evidence["final_url"]) \
                != _citation_key(url):
            record["final_url"] = sub_evidence["final_url"]
        if entries:
            record["quotes"] = len(entries)
        if sub_evidence.get("env_proxy"):
            record["env_proxy"] = True
        evidence["urls"].append(record)
        if sub_failures:
            for failure in sub_failures:
                if entries and "does not contain" in failure:
                    failures.append(
                        f"citation {_redact_url(url)}: quoted "
                        f"text not found on the cited page "
                        f"({failure}); the quote is fabricated, "
                        f"paraphrased, or the page changed")
                else:
                    failures.append(
                        f"citation {_redact_url(url)}: {failure}")
        else:
            evidence["verified"] += 1
    if config["quotes"]:
        evidence["quotes_checked"] = len(config["quotes"])
    return evidence, failures


# ------------------------------------------------- document completeness --
#
# Shared by the text and document checks: the majority deliverable
# is a written document/report, and "contains Summary" alone
# passes a stub with TODOs, no title, sections out of order, and
# an empty table. These fields assert completeness directly:
#   sections: [..]        required headings, in order
#   title: "..."          exact title (first heading / first line)
#   require_title: true   some real title line is present
#   min_words: N          visible words outside fenced code
#   no_placeholders: true no TODO/TBD/FIXME/REPLACE_ME/lorem
#                         ipsum/XXX/[insert ...] left behind
#   allow_placeholders_in_code: true
#                         placeholders inside fenced code blocks
#                         or inline code spans are examples, not
#                         unfinished prose, and are exempt.
#                         Default false: code is judged too, so
#                         a quoted TODO in an example FAILs
#                         unless the claim opts in. Extracted
#                         PDF/DOCX text carries no fence markers,
#                         so the exemption can only apply where
#                         the source text itself marks code
#                         (markdown/text); it never guesses.
#   min_tables: N         at least N tables
#   tables_non_empty: true
#                         at least one table, and every table
#                         has a data row with a non-empty cell
# Tables are markdown pipe tables (header + --- separator) and
# tab-separated blocks (>=2 lines, >=2 columns), the shapes
# extracted document text actually carries. A space-aligned
# PDF table is not guessed at: min_tables on it FAILs honestly
# rather than passing on alignment noise.

_COMPLETENESS_FIELDS = ("sections", "title", "require_title",
                        "min_words", "no_placeholders",
                        "allow_placeholders_in_code",
                        "min_tables", "tables_non_empty")

_PLACEHOLDER_PATTERNS = (
    ("TODO", re.compile(r"\bTODO\b", re.IGNORECASE)),
    ("TBD", re.compile(r"\bTBD\b", re.IGNORECASE)),
    ("FIXME", re.compile(r"\bFIXME\b", re.IGNORECASE)),
    ("REPLACE_ME", re.compile(r"\bREPLACE[-_ ]?ME\b",
                               re.IGNORECASE)),
    ("lorem ipsum", re.compile(r"\blorem\s+ipsum\b",
                                re.IGNORECASE)),
    ("XXX", re.compile(r"\bXXX+\b", re.IGNORECASE)),
    ("[insert ...]", re.compile(
        r"\[\s*(?:insert|your|enter|add|fill(?:\s+in)?)\b[^\]]*\]",
        re.IGNORECASE)),
    ("<insert ...>", re.compile(
        r"<\s*(?:insert|your|enter)\b[^>]*>", re.IGNORECASE)),
    ("TBC", re.compile(r"\bTBC\b", re.IGNORECASE)),
    ("lorem", re.compile(r"\blorem\b", re.IGNORECASE)),
    ("{{...}}", re.compile(r"\{\{[^{}]+\}\}")),
    ("insert figure/table", re.compile(
        r"\b(?:insert|add)\s+(?:figure|table|chart|image|"
        r"photo|diagram)\b", re.IGNORECASE)),
    ("to be written", re.compile(
        r"\bto be (?:written|completed|added|filled in)\b",
        re.IGNORECASE)),
)


# Line-anchored placeholders, judged on the raw text: the
# folded views above collapse whitespace, which would turn a
# markdown horizontal rule (____ alone on a line) into a
# fill-in blank and lose "Coming soon" as a whole line.
_PLACEHOLDER_LINE_PATTERNS = (
    ("____", re.compile(
        r"(?<=[^\S\n])_{4,}(?=[^\S\n]|$)", re.MULTILINE)),
    ("coming soon", re.compile(
        r"(?mi)^[^\S\n]*coming soon[.!]?[^\S\n]*$")),
)


def _completeness_error(check: dict):
    """Shape error for the completeness fields, or None. Shared
    by the claim parser and the runners so a raw dict and a
    parsed claim judge the same shapes. Trivial spellings
    (min_words: 0, no_placeholders: false) assert nothing and
    are rejected, not silently dropped."""
    sections = check.get("sections")
    if sections is not None:
        if not isinstance(sections, list) or not sections \
                or len(sections) > 100 or any(
                    not isinstance(s, str) or not s.strip()
                    or len(s) > 500 for s in sections):
            return ("sections must be a non-empty list of up to "
                    "100 heading strings")
    title = check.get("title")
    if title is not None and (not isinstance(title, str)
                              or not title.strip()
                              or len(title) > 500):
        return "title must be a non-empty string"
    for field_name in ("require_title", "no_placeholders",
                       "tables_non_empty"):
        value = check.get(field_name)
        if value is not None and value is not True:
            return (f"{field_name} must be true when given "
                    f"(false asserts nothing; drop it)")
    allow = check.get("allow_placeholders_in_code")
    if allow is not None and not isinstance(allow, bool):
        return "allow_placeholders_in_code must be true/false"
    if allow is True and check.get("no_placeholders") is not True:
        return ("allow_placeholders_in_code needs "
                "no_placeholders: true (alone it asserts "
                "nothing)")
    for field_name in ("min_words", "min_tables"):
        value = check.get(field_name)
        if value is not None and (isinstance(value, bool)
                                  or not isinstance(value, int)
                                  or value < 1
                                  or value > 10_000_000):
            return (f"{field_name} must be an integer "
                    f"1-10000000, got {_short_repr(value)}")
    return None


def _strip_code(text: str) -> str:
    """Text with fenced code blocks and inline code spans
    removed (line structure kept for fences). An unterminated
    fence swallows the rest, as a markdown renderer shows it."""
    lines = _lf(text).split("\n")
    out, fence = [], None
    for line in lines:
        stripped = line.lstrip()
        marker = None
        for ch in ("`", "~"):
            if stripped.startswith(ch * 3):
                marker = ch
                break
        if fence is None and marker:
            fence = marker
            out.append("")
            continue
        if fence is not None:
            if marker == fence:
                fence = None
            out.append("")
            continue
        out.append(line)
    text = "\n".join(out)
    # Inline spans: `code` / ``code`` on one line.
    return re.sub(r"(`+)(?:(?!\1).)*?\1", " ", text)


def _heading_norm(value: str) -> str:
    """Heading comparison form: markdown decoration, leading
    numbering (1. / 1) / Chapter 2:), trailing colon and
    whitespace/case differences are presentation, not content."""
    value = _search_norm(value).strip()
    value = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", value)
    value = value.strip("*_`# ").rstrip(":").strip()
    value = re.sub(
        r"^(?:chapter|section|part)\s+\d+\s*[:.\-]?\s+",
        "", value, flags=re.IGNORECASE)
    value = re.sub(r"^\d+(?:\.\d+)*[.)]?\s+", "", value)
    return re.sub(r"\s+", " ", value).casefold()


def _heading_candidates(text: str) -> list:
    """(normalized, raw, is_title_level, line_index,
    is_marked_heading) per heading-like line,
    in document order: markdown ATX/setext headings and plain
    standalone lines (the shape extracted PDF/DOCX headings
    take). Fenced code never yields a heading."""
    lines = _strip_code(text).split("\n")
    candidates = []
    for i, line in enumerate(lines):
        stripped = line.strip()
        if not stripped:
            continue
        atx = re.match(r"^(#{1,6})\s+(.*?)\s*#*\s*$", stripped)
        if atx:
            candidates.append((_heading_norm(atx.group(2)),
                               atx.group(2).strip(),
                               len(atx.group(1)) == 1, i, True))
            continue
        if i + 1 < len(lines) and re.fullmatch(
                r"=+|-+", lines[i + 1].strip() or " "):
            candidates.append((_heading_norm(stripped),
                               stripped,
                               lines[i + 1].strip().startswith("="),
                               i, True))
            continue
        # Plain standalone line: short, no sentence-final
        # punctuation. It is only ever matched against a
        # claimed section/title, never asserted on its own.
        if len(stripped) <= 200 and "|" not in stripped \
                and "\t" not in stripped and not re.search(
                r"[.!?;,]$", stripped):
            candidates.append((_heading_norm(stripped),
                               stripped.rstrip(":").strip(),
                               False, i, False))
    return candidates


def _document_tables(text: str) -> list:
    """[(data_rows, non_empty_data_rows)] per detected table:
    markdown pipe tables and tab-separated blocks."""
    lines = _strip_code(text).split("\n")
    tables = []
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        # Markdown pipe table: header, --- separator, data rows.
        if "|" in line and i + 1 < len(lines):
            sep = lines[i + 1].strip()
            cells = [c.strip() for c in sep.strip("|").split("|")]
            if cells and all(re.fullmatch(r":?-{1,}:?", c or "-")
                             for c in cells) \
                    and "-" in sep:
                rows = []
                j = i + 2
                while j < len(lines) and "|" in lines[j] \
                        and lines[j].strip():
                    rows.append([c.strip() for c in
                                 lines[j].strip().strip("|")
                                 .split("|")])
                    j += 1
                tables.append((len(rows), sum(
                    1 for row in rows if any(row))))
                i = j
                continue
        # Tab-separated block: >=2 lines of >=2 columns. The
        # first line is the header; the rest are data rows.
        if line.count("\t") >= 1:
            rows = []
            j = i
            while j < len(lines) and "\t" in lines[j] \
                    and lines[j].strip():
                rows.append([c.strip() for c in
                             lines[j].split("\t")])
                j += 1
            if len(rows) >= 2 and all(len(r) >= 2 for r in rows):
                data = rows[1:]
                tables.append((len(data), sum(
                    1 for row in data if any(row))))
                i = j
                continue
        i += 1
    return tables


def _completeness_failures(text: str, check: dict, label: str):
    """(evidence, failures) for the completeness fields present
    in check. No fields, no work."""
    if not any(check.get(f) is not None
               for f in _COMPLETENESS_FIELDS):
        return {}, []
    error = _completeness_error(check)
    if error:
        return {}, [f"{label} {error}"]
    evidence, failures = {}, []
    candidates = _heading_candidates(text)
    if check.get("sections"):
        # A heading with no body is a stub section, and a table
        # of contents listing the section names is not the
        # sections. Match headings in order such that every
        # matched section carries at least one visible word
        # before the next matched heading (or end of text);
        # body words exclude heading lines themselves, table
        # separators, and fenced code. The search backtracks
        # past TOC entries to the real headings when both
        # exist, and only reports empty/missing when no
        # assignment gives every section a body.
        lines = _strip_code(text).split("\n")
        want_set = {_heading_norm(sec)
                    for sec in check["sections"]}
        # Marked headings (ATX/setext) and lines naming a
        # claimed section are not body; a plain short line
        # (a lone URL in Sources, a one-line answer) is.
        heading_lines = {c[3] for c in candidates
                         if c[4] or c[0] in want_set}

        # Prefix sums so each body-word query is O(1) however
        # many heading candidates the search tries.
        prefix = [0]
        for idx, raw_line in enumerate(lines):
            line = raw_line.strip()
            if idx in heading_lines or not line or \
                    re.fullmatch(r"[|:\-\s]+", line) or \
                    re.fullmatch(r"=+|-+", line):
                prefix.append(prefix[-1])
            else:
                prefix.append(prefix[-1] + len(
                    re.findall(r"[^\W_]+", line)))

        def _body_words(start_line, end_line):
            return prefix[end_line] - prefix[start_line + 1]

        wants = [_heading_norm(sec)
                 for sec in check["sections"]]
        hits = [[k for k, c in enumerate(candidates)
                 if c[0] == want] for want in wants]
        chosen = [None] * len(wants)
        dead = set()

        def _assign(i, after):
            if i == len(wants):
                return True
            if (i, after) in dead:
                return False
            for k in hits[i]:
                if k <= after:
                    continue
                if i + 1 < len(wants):
                    nxt = next((j for j in hits[i + 1]
                                if j > k), None)
                    end = (candidates[nxt][3]
                           if nxt is not None
                           else len(lines))
                else:
                    end = len(lines)
                if _body_words(candidates[k][3], end) < 1:
                    continue
                chosen[i] = k
                if _assign(i + 1, k):
                    return True
                chosen[i] = None
            dead.add((i, after))
            return False

        if _assign(0, -1):
            evidence["sections_found"] = list(
                check["sections"])
            evidence["section_body_words"] = [
                _body_words(
                    candidates[chosen[i]][3],
                    candidates[chosen[i + 1]][3]
                    if i + 1 < len(chosen) else len(lines))
                for i in range(len(chosen))]
        else:
            # Diagnose greedily for the failure message:
            # missing/out-of-order vs present-but-empty.
            found, pos = [], -1
            for i, section in enumerate(check["sections"]):
                hit = next((k for k in hits[i] if k > pos),
                           None)
                if hit is None:
                    failures.append(
                        f"{label} section "
                        f"{_short_repr(section)} not found "
                        f"as a heading"
                        + (" in order after the previous "
                           "section" if found else "")
                        + " (headings seen: "
                        + ", ".join(_short_repr(c[1])
                                    for c in candidates[:8])
                        + ")")
                    continue
                nxt = next(
                    (j for j in range(hit + 1,
                                      len(candidates))
                     if candidates[j][0] in wants[i + 1:]),
                    None)
                end = (candidates[nxt][3]
                       if nxt is not None else len(lines))
                if _body_words(candidates[hit][3], end) < 1:
                    failures.append(
                        f"{label} section "
                        f"{_short_repr(section)} is empty "
                        f"(heading with no body text before "
                        f"the next section; a table-of-"
                        f"contents entry is not a section)")
                else:
                    found.append(section)
                pos = hit
            evidence["sections_found"] = found
    if check.get("title") is not None \
            or check.get("require_title") is True:
        # Title is the first title-level heading, else the
        # first heading-like line that is not a table/code.
        title_raw = next((c[1] for c in candidates if c[2]),
                         candidates[0][1] if candidates else "")
        evidence["title_found"] = title_raw[:200]
        if not title_raw or len(
                re.sub(r"\W", "", title_raw)) < 2:
            failures.append(
                f"{label} has no title (no heading or opening "
                f"line before the body)")
        elif check.get("title") is not None and \
                _heading_norm(title_raw) != \
                _heading_norm(check["title"]):
            failures.append(
                f"{label} title is {_short_repr(title_raw)}, "
                f"want {_short_repr(check['title'])}")
    if check.get("min_words") is not None:
        tokens = [t.casefold() for t in re.findall(
            r"[^\W_]+(?:['\u2019-][^\W_]+)*",
            _strip_code(text))]
        words = len(tokens)
        evidence["word_count"] = words
        evidence["unique_word_count"] = len(set(tokens))
        if words < check["min_words"]:
            failures.append(
                f"{label} has {words} word(s) outside code "
                f"blocks, want at least {check['min_words']} "
                f"(stub or truncated document)")
        elif check["min_words"] >= 50 and \
                evidence["unique_word_count"] < max(
                    5, check["min_words"] // 20):
            # Repeated-token padding reaches a word floor
            # without writing anything ("word word word...").
            # Real prose at this length carries far more
            # distinct words than one per twenty claimed.
            failures.append(
                f"{label} reaches {words} word(s) with only "
                f"{evidence['unique_word_count']} distinct "
                f"word(s); repeated-token padding is not a "
                f"{check['min_words']}-word document")
    if check.get("no_placeholders") is True:
        haystack = text
        if check.get("allow_placeholders_in_code") is True:
            haystack = _strip_code(text)
        # Forbidden-fold views: a homoglyph/invisible-split
        # TODO is still a TODO to every reader.
        views = _forbidden_norms(haystack)
        found = [name for name, pattern in _PLACEHOLDER_PATTERNS
                 if any(pattern.search(view) for view in views)]
        found += [name for name, pattern
                  in _PLACEHOLDER_LINE_PATTERNS
                  if pattern.search(haystack)]
        evidence["placeholders_found"] = found
        if found:
            failures.append(
                f"{label} still contains placeholder(s): "
                + ", ".join(found)
                + (" (placeholders in fenced/inline code are "
                   "exempt only with "
                   "allow_placeholders_in_code: true)"
                   if check.get("allow_placeholders_in_code")
                   is not True else
                   " (outside code blocks)"))
    if check.get("min_tables") is not None \
            or check.get("tables_non_empty") is True:
        tables = _document_tables(text)
        evidence["tables_found"] = len(tables)
        evidence["table_data_rows"] = [t[0] for t in tables]
        want = check.get("min_tables") or 1
        if len(tables) < want:
            failures.append(
                f"{label} has {len(tables)} table(s) "
                f"(markdown pipe or tab-separated), want at "
                f"least {want}")
        if check.get("tables_non_empty") is True:
            empty = [k + 1 for k, t in enumerate(tables)
                     if t[1] == 0]
            if empty:
                failures.append(
                    f"{label} table(s) "
                    + ", ".join(str(k) for k in empty)
                    + " have no data row with a non-empty "
                      "cell (header-only/empty table)")
    return evidence, failures


def _check_text(check, base_dir, bundle_dir, no_commands=False):
    evidence = {}
    key_before = None
    # Runner type defenses (claim layer rejects these shapes):
    # min_length: "5" crashed the comparison, -1/1.5/true
    # asserted ~nothing, regex: 123 was coerced to the pattern
    # "123", and regex: "" was falsy and silently dropped, so
    # a check asserting only an empty regex PASSed any text.
    min_length = check.get("min_length")
    if min_length is not None and (
            isinstance(min_length, bool)
            or not isinstance(min_length, int) or min_length < 0):
        return evidence, [f"text min_length must be an integer "
                          f">= 0, got {_short_repr(min_length)}"]
    if check.get("regex") is not None and (
            not isinstance(check["regex"], str)
            or not check["regex"]):
        return evidence, [f"text regex must be a non-empty "
                          f"string, got "
                          f"{_short_repr(check['regex'])}"]
    if check.get("path"):
        path = _resolve(check["path"], base_dir)
        evidence["path"] = path
        if not os.path.isfile(path):
            return evidence, [f"text file does not exist: {path}"]
        key_before = _stable_file_key(path)
        text = _read_text(path)
    else:
        text = str(check["text"])
    evidence["length"] = len(text)
    if check.get("min_length") is not None or len(text) < 1_000_000:
        # Counting a 16MB prefix nobody asserted on is waste;
        # min_length below computes it when it matters.
        evidence["content_length"] = _content_length(text)
    text_secrets = _labelled_values_in_text(text)
    # Scrub a window past the cut, then truncate: cutting first
    # left a secret prefix the whole-value scrub cannot match.
    # Canonical shaped mask over the excerpt window: labelled
    # secrets scrubbed, but a bare SSN/card/email in the text
    # rode into the receipt excerpt unmasked (the data check
    # already masked PII in its cells).
    evidence["excerpt"] = _mask_secret_shaped_text(
        _scrub_secret_values(
            text[:_TRUNC + 4096], text_secrets))[:_TRUNC]
    truncated = bool(check.get("path")) and os.path.getsize(path) \
        > _READ_CAP
    if truncated:
        evidence["truncated"] = True
    if check.get("path"):
        failures = _file_contains_failures(path, check, "text")
        format_failure = _text_file_format_failure(path)
        if format_failure:
            failures.append(format_failure)
    else:
        failures = _contains_failures(text, check, "text")
    if not _has_visible_content(text) \
            and check.get("min_length") != 0:
        # Empty / whitespace-only / invisible-only text is a
        # blank deliverable: not_contains over it is vacuous and
        # min_length over it is padding. min_length: 0 is the
        # explicit emptiness claim (as min_bytes: 0 is for file).
        # A file past the read cap whose prefix is blank could
        # still carry content later; only fail when the whole
        # file was read.
        if not truncated:
            failures.append(
                "text file has no visible content (empty, "
                "whitespace-only, or invisible characters only); "
                "a blank deliverable proves nothing (set "
                "min_length: 0 to claim emptiness)")
    if check.get("regex"):
        try:
            # Search-normalized haystack, like contains: a
            # composed pattern must match a decomposed file, and
            # an invisible character must not split the text a
            # pattern is looking for ("TODO" vs "T\u200bODO"
            # false-failed while contains found it).
            matched, matched_visible = _regex_search(
                _nfc(str(check["regex"])), _search_norm(text))
        except TimeoutError as exc:
            return evidence, [_scrub_secret_values(
                f, text_secrets) for f in failures + [str(exc)]]
        except re.error as exc:
            return evidence, [_scrub_secret_values(
                f, text_secrets)
                for f in failures + [f"invalid regex: {exc}"]]
        evidence["regex_matched"] = matched
        if matched and not matched_visible:
            failures.append(
                f"regex {_short_repr(str(check['regex']))} "
                f"matched only whitespace/invisible characters; "
                f"it proves nothing about the content")
        elif not matched:
            note = (f" (searched first {_READ_CAP // (1024*1024)}MB; "
                    f"file is larger)" if truncated else "")
            failures.append(f"text does not match regex "
                            f"{_short_repr(str(check['regex']))}{note}")
    if check.get("min_length") is not None:
        length = evidence.get("content_length")
        if length is None:
            length = _content_length(text)
            evidence["content_length"] = length
        if truncated and length < check["min_length"]:
            # Prefix shorter than the claim is not proof the
            # FILE is: count the whole stream before failing.
            length = _count_text_chars(path)
            evidence["content_length"] = length
            evidence["length"] = length
        if length < check["min_length"]:
            failures.append(
                f"text content length {length} < min "
                f"{check['min_length']} (grapheme-ish characters; "
                f"invisible/combining padding does not count)")
    if check.get("citations") is not None:
        if not check.get("path"):
            failures.append(
                "citations requires a text file path: URLs in "
                "inline claim text are supplied by the claim "
                "itself and prove no document cites them")
        elif truncated:
            failures.append(
                f"text file is larger than the "
                f"{_READ_CAP // (1024 * 1024)}MB read cap, so "
                f"citations past the prefix cannot be verified; "
                f"split the document")
        else:
            citation_evidence, citation_failures = \
                _citation_failures(text, check, base_dir,
                                   bundle_dir,
                                   no_commands=no_commands)
            if citation_evidence:
                evidence["citations"] = citation_evidence
            failures += citation_failures
    comp_evidence, comp_failures = _completeness_failures(
        text, check, "text")
    if comp_evidence or comp_failures:
        if truncated:
            # Completeness judged on a prefix is not proven:
            # a placeholder/section past the read cap would be
            # invisible. Fail rather than guess.
            comp_failures.append(
                "text file is larger than the read cap, so "
                "document completeness (sections/title/words/"
                "placeholders/tables) cannot be proven over "
                "the whole file")
        if "title_found" in comp_evidence:
            comp_evidence["title_found"] = \
                _mask_secret_shaped_text(_scrub_secret_values(
                    comp_evidence["title_found"],
                    text_secrets))[:200]
        evidence.update(comp_evidence)
        failures += comp_failures
    if key_before is not None and _stable_file_key(path) != key_before:
        # Contains streams the file, regex/min_length read the
        # prefix: a swap mid-check could pass each assertion on
        # a different version.
        failures.append(
            f"text file changed during the check: {path} "
            f"(assertions may describe different versions; "
            f"re-run)")
    return evidence, [_mask_secret_shaped_text(
                          _scrub_secret_values(f, text_secrets))
                      for f in failures]


# ------------------------------------------- consistent values (docs) ---
# Numbers-consistency: the same named value (price, total, count,
# version, date) must agree across the document and other files
# (README, site copy, report). Extends `document` rather than a
# 16th type: the primary path is one source, `files` are the rest.

_CONSISTENT_MAX_ENTRIES = 50
_CONSISTENT_MAX_FILES = 20
_CONSISTENT_SOURCE_CAP = 4 * 1024 * 1024

_EXTRACT_CHILD = r"""
import json, re, sys
data = sys.stdin.buffer.read()
head, _, rest = data.partition(b"\n")
n = int(head)
pattern = rest[:n].decode("utf-8", "surrogatepass")
text = rest[n:].decode("utf-8", "surrogatepass")
out = []
for m in re.finditer(pattern, text, re.M):
    # Explicit claim patterns carry exactly one group; the
    # built-in duplicate-format pattern captures the unit first
    # (for its backreference) and the value last.
    groups = [g for g in m.groups() if g is not None]
    value = groups[-1] if groups else None
    if value is not None:
        out.append(value[:500])
    if len(out) >= 100:
        break
print(json.dumps(out))
"""


def _consistent_values_error(check):
    """Shape error for document consistent_values, or None.
    Shared by claim validation and the runner (direct calls)."""
    entries = check.get("consistent_values")
    if entries is None:
        return None
    if not isinstance(entries, list) or not entries \
            or len(entries) > _CONSISTENT_MAX_ENTRIES:
        return (f"document consistent_values must be a non-empty "
                f"list of at most {_CONSISTENT_MAX_ENTRIES} entries")
    labels = set()
    for entry in entries:
        if not isinstance(entry, dict) or not entry:
            return ("document consistent_values entries must be "
                    "objects {label, files, pattern?, value?}")
        unknown = set(entry) - {"label", "files", "pattern", "value"}
        if unknown:
            return ("document consistent_values entry has unknown "
                    f"field(s): {', '.join(sorted(map(str, unknown)))}")
        label = entry.get("label")
        if not isinstance(label, str) or not label.strip() \
                or len(label) > 200:
            return ("document consistent_values label must be a "
                    "non-empty string (max 200 characters)")
        if label.strip().lower() in labels:
            return (f"document consistent_values repeats label "
                    f"{label.strip()!r}; one entry per value")
        labels.add(label.strip().lower())
        files = entry.get("files")
        if not isinstance(files, list) or not files \
                or len(files) > _CONSISTENT_MAX_FILES or any(
                    not isinstance(f, str) or not f.strip()
                    for f in files):
            return (f"document consistent_values {label.strip()!r} "
                    f"files must be a non-empty list of at most "
                    f"{_CONSISTENT_MAX_FILES} file paths (the "
                    f"document path itself is the first source)")
        if len(set(files)) != len(files):
            return (f"document consistent_values {label.strip()!r} "
                    f"files repeat a path")
        if isinstance(check.get("path"), str) \
                and check["path"] in files:
            return (f"document consistent_values {label.strip()!r} "
                    f"files repeat the document path; it is "
                    f"already the first source")
        pattern = entry.get("pattern")
        if pattern is not None:
            if not isinstance(pattern, str) or not pattern \
                    or len(pattern) > 1000:
                return (f"document consistent_values "
                        f"{label.strip()!r} pattern must be a "
                        f"non-empty regex string (max 1000 "
                        f"characters)")
            try:
                groups = re.compile(pattern).groups
            except re.error as exc:
                return (f"document consistent_values "
                        f"{label.strip()!r} pattern is invalid: "
                        f"{exc}")
            if groups != 1:
                return (f"document consistent_values "
                        f"{label.strip()!r} pattern must have "
                        f"exactly one capture group for the value, "
                        f"got {groups}")
        if "value" in entry:
            value = entry["value"]
            if isinstance(value, bool) or not isinstance(
                    value, (str, int, float)) or (
                    isinstance(value, str) and not value.strip()):
                return (f"document consistent_values "
                        f"{label.strip()!r} value must be a "
                        f"non-empty string or a number")
            if pattern is None and not _is_numeric_consistent(
                    value):
                return (f"document consistent_values "
                        f"{label.strip()!r} value "
                        f"{_short_repr(value)} is not numeric; "
                        f"supply a pattern to extract a "
                        f"date/version/text value")
    return None


def _is_numeric_consistent(raw) -> bool:
    text = str(raw).strip().strip("\"'`").strip()
    cleaned = re.sub(r"[$\u20ac\u00a3\u00a5]", "", text)
    cleaned = cleaned.replace(",", "").replace("_", "")
    cleaned = re.sub(r"(?<=\d)[ \u00a0\u2009](?=\d)", "", cleaned)
    cleaned = cleaned.strip().rstrip("%").strip()
    if cleaned.startswith("(") and cleaned.endswith(")"):
        cleaned = cleaned[1:-1].strip()
    return bool(re.fullmatch(
        r"[+-]?(\d+(\.\d*)?|\.\d+)"
        r"([eE][+-]?\d+|[kKmMbB])?", cleaned))


def _normalize_consistent_value(raw):
    """Canonical form for comparison, or None when a claimed
    expected value is not numeric. Formatting variants agree:
    $1,000 / 1000 / 1 000 / 1000.00 / 50% / 50. Non-numeric
    captures (dates, versions) compare as cleaned text."""
    from decimal import Decimal, InvalidOperation
    text = str(raw).strip().strip("\"'`").strip()
    cleaned = re.sub(r"[$\u20ac\u00a3\u00a5]", "", text)
    cleaned = cleaned.replace(",", "").replace("_", "")
    cleaned = re.sub(r"(?<=\d)[ \u00a0\u2009](?=\d)", "", cleaned)
    cleaned = cleaned.strip().rstrip("%").strip()
    negative = False
    if cleaned.startswith("(") and cleaned.endswith(")"):
        negative = True  # accounting negative: (1,234)
        cleaned = cleaned[1:-1].strip()
    scale = 1
    suffix = re.fullmatch(
        r"([+-]?(?:\d+(?:\.\d*)?|\.\d+))([kKmMbB])",
        cleaned)
    if suffix:
        # Attached shorthand scales: 128.4k = 128400. A spaced
        # unit (128400 m) never reaches here as a suffix.
        scale = {"k": 10**3, "m": 10**6,
                 "b": 10**9}[suffix.group(2).lower()]
        cleaned = suffix.group(1)
    if re.fullmatch(
            r"[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?",
            cleaned):
        try:
            number = Decimal(cleaned) * scale
        except InvalidOperation:
            return None
        if negative:
            number = -number
        return format(number.normalize(), "f")
    if isinstance(raw, (int, float)) and not isinstance(raw, bool):
        return None
    # Text capture (only reachable via an explicit pattern):
    # collapse whitespace, drop a version 'v' prefix and
    # trailing sentence punctuation, fold case.
    text = re.sub(r"\s+", " ", text).strip().rstrip(".,;")
    if re.fullmatch(r"[vV]\d+(\.\d+)+", text):
        text = text[1:]
    return text.lower() or None


def _unformatted_large_number(raw):
    """Formatted suggestion for a large display number written
    without grouping (139820 -> '139,820'), or None. Comma,
    space and underscore grouping all count as formatted, so
    consistent_values agreement stays formatting-insensitive;
    this only feeds a readability warning in evidence."""
    text = str(raw).strip().strip("\"'`").strip()
    text = re.sub(r"[$\u20ac\u00a3\u00a5]", "", text)
    text = text.strip().rstrip("%").strip()
    if any(sep in text for sep in (",", "_", " ", "\u00a0",
                                   "\u2009")):
        return None
    match = re.fullmatch(r"([+-]?)(\d+)(\.\d+)?", text)
    if not match or len(match.group(2)) < 4:
        return None
    digits = match.group(2)
    if int(digits) < 1000:
        return None
    grouped = f"{int(digits):,}"
    return match.group(1) + grouped + (match.group(3) or "")


_CONSISTENT_NUMBER = (
    r"[+-]?[0-9](?:[0-9,_ ]*[0-9])?(?:\.[0-9]+)?"
    r"(?:[eE][+-]?[0-9]+|[kKmMbB](?![A-Za-z]))?%?")


def _consistent_label_prefix(label: str) -> str:
    """Label + separator/connector + approx/currency prefix
    shared by the labelled and duplicate-repeat patterns.
    Prose forms count, not only ``Label: N``: ``Revenue was
    $128,400``, ``Diameter (km): 139,820``, ``Revenue --
    128,400`` (em dash), ``Revenue: approximately 128,400``.
    A label whose number hides behind other words still
    extracts nothing and FAILs as missing, never guesses."""
    return (
        r"(?i)[\"']?(?<![A-Za-z0-9])" + label +
        r"(?![A-Za-z0-9])[\"']?[\s*_]*"
        r"(?:\([^)]{1,30}\))?[\s*_]*"
        r"(?:[:=]\s*"
        r"|\s+(?:was|is|are|were|reached|totalled|totaled|"
        r"equals?|stood at|came to|grew to|rose to|fell to|"
        r"dropped to|climbed to|amounted to)\s+"
        r"|\s*[\u2014\u2013]\s*|\s+-\s+|\s+)"
        r"[\s*_]*"
        r"(?:(?:approximately|about|around|roughly|nearly|"
        r"approx\.?|~|\u2248)\s*)?"
        r"[$\u20ac\u00a3\u00a5]?\s*"
        r"(?:(?:~|\u2248)\s*)?")


def _consistent_pattern(entry):
    if entry.get("pattern"):
        return entry["pattern"]
    label = re.escape(entry["label"].strip())
    return (
        _consistent_label_prefix(label) +
        r"(\(" + _CONSISTENT_NUMBER + r"\)|"
        + _CONSISTENT_NUMBER + r")"
        r"(?![0-9])")


def _consistent_patterns(entry):
    """Default extraction patterns for one entry.

    The labelled form alone missed hand-typed tables: a report
    could pin ``Diameter: 139820`` in prose while its table row
    ``| Jupiter diameter | 139821 |`` drifted unjudged, and a
    duplicate-format parenthetical ``139820 km (139,821 km)``
    hid the second, different figure behind the first. Default
    extraction therefore also reads (a) a markdown/TSV table row
    whose first cell is the label and whose next cell starts
    with the number, (b) a table row where the label is a later
    cell (``| Jupiter | Diameter | 139821 |``), and (c) a
    parenthetical repeat after a labelled value, same-unit or
    a bare grouped/large figure (``128400 (128,401)``; a year
    or percent parenthetical is not a restatement). Explicit
    claim patterns are used exactly as written, alone.
    """
    if entry.get("pattern"):
        return [entry["pattern"]]
    label = re.escape(entry["label"].strip())
    number = _CONSISTENT_NUMBER
    table = (
        r"(?im)^[ \t]*\|?[ \t]*[*_]*" + label +
        r"[*_]*[ \t]*(?:\||\t)[ \t]*[*_]*"
        r"[$\u20ac\u00a3\u00a5]?[ \t]*"
        r"(\(" + number + r"\)|" + number + r")"
        r"(?![0-9])")
    table_cell = (
        r"(?im)^[^\n]*\|[ \t]*[*_]*" + label +
        r"[*_]*[ \t]*\|[ \t]*[*_]*"
        r"[$\u20ac\u00a3\u00a5]?[ \t]*"
        r"(\(" + number + r"\)|" + number + r")"
        r"(?![0-9])")
    prefix = _consistent_label_prefix(label)
    duplicate = (
        prefix + number + r"[ \t]*([A-Za-z%]{1,12})[ \t]*"
        r"\([ \t]*[$\u20ac\u00a3\u00a5]?[ \t]*"
        r"(" + number + r")[ \t]*\1(?![A-Za-z0-9])")
    duplicate_bare = (
        prefix + number + r"[ \t]*"
        r"\([ \t]*[$\u20ac\u00a3\u00a5]?[ \t]*"
        r"([0-9]{1,3}(?:,[0-9]{3})+(?:\.[0-9]+)?"
        r"|[0-9]{5,}(?:\.[0-9]+)?)"
        r"[ \t]*\)(?![0-9%])")
    return [_consistent_pattern(entry), table, table_cell,
            duplicate, duplicate_bare]


def _extract_consistent(pattern, text):
    """All capture-group values, in a timeout child (a claim
    pattern must not hang the verifier). Raises TimeoutError
    or re.error."""
    if len(pattern) > _REGEX_MAX_PATTERN:
        raise re.error("pattern over the length limit")
    re.compile(pattern)
    pattern_bytes = pattern.encode("utf-8", "surrogatepass")
    payload = (str(len(pattern_bytes)).encode("ascii") + b"\n"
               + pattern_bytes
               + text.encode("utf-8", "surrogatepass"))
    try:
        proc = subprocess.run(
            [sys.executable, "-c", _EXTRACT_CHILD],
            input=payload, capture_output=True,
            timeout=_REGEX_TIMEOUT, env=safe_env())
    except subprocess.TimeoutExpired:
        raise TimeoutError(
            f"consistent_values pattern {_short_repr(pattern)} "
            f"did not finish within {_REGEX_TIMEOUT}s "
            f"(catastrophic backtracking?)")
    if proc.returncode != 0:
        raise re.error(proc.stderr.decode("utf-8", "replace")
                       .strip()[-200:] or "extract child failed")
    return json.loads(proc.stdout.decode("utf-8", "replace"))


def _consistent_source_text(path):
    """Text of one consistency source: document extraction for
    PDF/DOCX/XLSX/MD/TXT, capped plain-text read otherwise
    (README/site/report sources are often .html/.json/.csv).
    Returns (text, error)."""
    from .document import SUPPORTED, DocumentError, extract_document
    if not os.path.isfile(path):
        return None, "does not exist"
    if os.path.splitext(path)[1].lower() in SUPPORTED:
        try:
            return extract_document(path)["text"], None
        except DocumentError as exc:
            return None, str(exc)
    try:
        if os.path.getsize(path) > _CONSISTENT_SOURCE_CAP:
            return None, (f"is over the "
                          f"{_CONSISTENT_SOURCE_CAP // (1024 * 1024)}"
                          f"MiB consistency-source cap")
        with open(path, "rb") as handle:
            raw = handle.read(_CONSISTENT_SOURCE_CAP + 1)
    except OSError as exc:
        return None, f"cannot be read: {exc}"
    if b"\x00" in raw:
        return None, "is binary, not a text source"
    return raw.decode("utf-8", "replace"), None


def _consistent_values_failures(check, base_dir, primary_text):
    """(evidence list, failures) for consistent_values."""
    error = _consistent_values_error(check)
    if error:
        return [], [error]
    evidence = []
    failures = []
    text_cache = {}
    for entry in check.get("consistent_values") or []:
        label = entry["label"].strip()
        patterns = _consistent_patterns(entry)
        sources = [(str(check["path"]), primary_text)]
        for claimed in entry["files"]:
            resolved = _resolve(claimed, base_dir)
            if resolved == _resolve(str(check["path"]), base_dir):
                continue  # same file spelled differently
            if resolved not in text_cache:
                text_cache[resolved] = _consistent_source_text(
                    resolved)
            text, problem = text_cache[resolved]
            if problem:
                failures.append(
                    f"consistent value {label!r}: source "
                    f"{claimed} {problem}")
                sources.append((claimed, None))
            else:
                sources.append((claimed, text))
        values = {}
        normalized = {}
        formatting_warnings = []
        for claimed, text in sources:
            if text is None:
                continue
            try:
                found = []
                for pattern in patterns:
                    found.extend(_extract_consistent(
                        pattern, _nfc(text)))
            except (TimeoutError, re.error) as exc:
                failures.append(
                    f"consistent value {label!r}: {exc}")
                continue
            if not found:
                failures.append(
                    f"consistent value {label!r} not found in "
                    f"{claimed} (no "
                    + ("pattern match" if entry.get("pattern")
                       else "labelled number")
                    + "); a missing value cannot agree")
                continue
            for shown in found:
                suggestion = _unformatted_large_number(shown)
                if suggestion:
                    warning = (
                        f"{claimed} shows {label!r} as "
                        f"{shown.strip()!r} without thousands "
                        f"grouping; display it as "
                        f"{suggestion!r} in UI/report text "
                        "(the value still agrees)")
                    if warning not in formatting_warnings:
                        formatting_warnings.append(warning)
            norms = {_normalize_consistent_value(v) for v in found}
            values[claimed] = _mask_secret_shaped_text(
                found[0].strip())[:200]
            if len(norms) > 1:
                failures.append(
                    f"consistent value {label!r} is ambiguous in "
                    f"{claimed}: it states "
                    + ", ".join(sorted(
                        _mask_secret_shaped_text(v.strip())[:80]
                        for v in found[:5]))
                    + "; one file, one value")
                continue
            normalized[claimed] = norms.pop()
        record = {"label": label, "values": values,
                  "sources": len(sources)}
        if formatting_warnings:
            record["formatting_warnings"] = formatting_warnings
        distinct = set(normalized.values())
        if len(distinct) == 1:
            record["normalized"] = next(iter(distinct))
        elif distinct:
            record["normalized"] = normalized
        if "value" in entry:
            record["expected"] = _normalize_consistent_value(
                entry["value"])
        evidence.append(record)
        if len(distinct) > 1:
            failures.append(
                f"consistent value {label!r} differs across "
                f"files: " + ", ".join(
                    f"{claimed}={values[claimed]}"
                    for claimed in values
                    if claimed in normalized))
        elif distinct and "value" in entry:
            expected = record["expected"]
            if distinct != {expected}:
                failures.append(
                    f"consistent value {label!r} is "
                    + ", ".join(
                        f"{claimed}={values[claimed]}"
                        for claimed in values
                        if claimed in normalized)
                    + f", want {entry['value']!r} everywhere")
    return evidence, failures


# ---------------------------------------------- table-data consistency --
# A report table can drift from its dataset cell by cell while the
# headline numbers still agree (Venus period 224.7 in the table vs
# 225 in the data). table_data binds every numeric cell of the
# matching markdown table(s) to the data file row/column it claims
# to show, within an explicit rounding tolerance stated in the
# claim. Exact (tolerance 0) unless the claim says otherwise.

_TABLE_DATA_MAX_ENTRIES = 20
_TABLE_DATA_MAX_COLUMNS = 100
_TABLE_DATA_SHOWN = 20
_TABLE_UNIT_TOKENS = {"km", "m", "cm", "mm", "kg", "g", "day",
                      "days", "second", "seconds", "s", "percent",
                      "usd", "eur", "gbp", "count", "units", "unit"}


def _table_data_error(check):
    """Shape error for document table_data, or None. Shared by
    claim validation and the runner (direct calls)."""
    entries = check.get("table_data")
    if entries is None:
        return None
    if not isinstance(entries, list) or not entries \
            or len(entries) > _TABLE_DATA_MAX_ENTRIES:
        return (f"document table_data must be a non-empty list "
                f"of at most {_TABLE_DATA_MAX_ENTRIES} entries")
    for entry in entries:
        if not isinstance(entry, dict) or not entry:
            return ("document table_data entries must be objects "
                    "{data, key_column?, table_key?, columns?, "
                    "ignore_columns?, tolerance?, "
                    "relative_tolerance?, decimals?, "
                    "allow_subset?, format?}")
        unknown = set(entry) - {
            "data", "key_column", "table_key", "columns",
            "ignore_columns", "tolerance", "relative_tolerance",
            "decimals", "allow_subset", "format"}
        if unknown:
            return ("document table_data entry has unknown "
                    f"field(s): {', '.join(sorted(map(str, unknown)))}")
        data = entry.get("data")
        if not isinstance(data, str) or not data.strip() \
                or len(data) > 1000:
            return ("document table_data data must be a non-empty "
                    "data file path (csv/json/jsonl)")
        for field_name in ("key_column", "table_key"):
            value = entry.get(field_name)
            if value is not None and (
                    not isinstance(value, str)
                    or not value.strip() or len(value) > 200):
                return (f"document table_data {field_name} must "
                        f"be a non-empty column name")
        columns = entry.get("columns")
        if columns is not None:
            if not isinstance(columns, dict) or not columns \
                    or len(columns) > _TABLE_DATA_MAX_COLUMNS \
                    or any(not isinstance(k, str) or not k.strip()
                           or len(k) > 200
                           or not isinstance(v, str)
                           or not v.strip() or len(v) > 200
                           for k, v in columns.items()):
                return ("document table_data columns must be a "
                        "non-empty object mapping table headers "
                        "to data column names (max "
                        f"{_TABLE_DATA_MAX_COLUMNS})")
            if len(set(columns.values())) != len(columns):
                return ("document table_data columns map two "
                        "table headers to one data column; one "
                        "column, one showing")
        ignore = entry.get("ignore_columns")
        if ignore is not None:
            if not isinstance(ignore, list) or not ignore \
                    or len(ignore) > _TABLE_DATA_MAX_COLUMNS \
                    or any(not isinstance(v, str)
                           or not v.strip() or len(v) > 200
                           for v in ignore):
                return ("document table_data ignore_columns "
                        "must be a non-empty list of table "
                        "headers")
            if columns and set(ignore) & set(columns):
                return ("document table_data ignore_columns "
                        "also maps a column in columns; pick one")
        tolerance = entry.get("tolerance")
        if tolerance is not None and (
                isinstance(tolerance, bool)
                or not isinstance(tolerance, (int, float))
                or not math.isfinite(tolerance)
                or tolerance < 0 or tolerance > 1e12):
            return ("document table_data tolerance must be a "
                    "finite number 0-1e12 (absolute rounding "
                    "allowance per cell)")
        relative = entry.get("relative_tolerance")
        if relative is not None and (
                isinstance(relative, bool)
                or not isinstance(relative, (int, float))
                or not math.isfinite(relative)
                or relative < 0 or relative > 1):
            return ("document table_data relative_tolerance "
                    "must be a finite number 0-1")
        decimals = entry.get("decimals")
        if decimals is not None and (
                isinstance(decimals, bool)
                or not isinstance(decimals, int)
                or decimals < 0 or decimals > 12):
            return ("document table_data decimals must be an "
                    "integer 0-12 (table values rounded to "
                    "this many decimal places)")
        if decimals is not None and tolerance is not None:
            return ("document table_data states both decimals "
                    "and tolerance; state the rounding once")
        if entry.get("allow_subset") is not None \
                and entry["allow_subset"] is not True:
            return ("document table_data allow_subset must be "
                    "true when given (false asserts nothing; "
                    "drop it)")
        fmt = entry.get("format")
        if fmt is not None and not (
                isinstance(fmt, str) and fmt.strip().lower()
                in ("csv", "json", "jsonl", "ndjson")):
            return ("document table_data format must be csv, "
                    "json, or jsonl")
    return None


def _table_header_norm(value) -> str:
    """Header comparison form: markdown decoration, parenthetical
    units, case and punctuation are presentation. A trailing unit
    token (days/km/...) is dropped so 'Orbital period (days)'
    matches orbital_period_days."""
    text = str(value)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    text = re.sub(r"\([^)]*\)", " ", text)
    text = text.strip(" *_`#")
    text = re.sub(r"[^0-9A-Za-z]+", " ", text).casefold()
    tokens = text.split()
    while tokens and tokens[-1] in _TABLE_UNIT_TOKENS \
            and len(tokens) > 1:
        tokens.pop()
    return " ".join(tokens)


def _table_cell_text(value) -> str:
    text = str(value).strip()
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    return text.strip(" *_`").strip()


def _table_cell_number(value):
    """Decimal for a numeric table/data cell, or None. Currency,
    thousands separators, percent and a trailing unit word are
    presentation; anything else must be the whole cell, so a
    prose cell containing a number is not a numeric cell."""
    from decimal import Decimal, InvalidOperation
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return None
        return Decimal(str(value))
    text = _table_cell_text(value)
    # Approximation and footnote markers are presentation:
    # "~139,820", "139,820 [1]", "139,820\u00b9" still state
    # the figure (the claim's tolerance judges closeness).
    text = re.sub(r"^(?:~|\u2248|approx\.?|about)\s*", "",
                  text, flags=re.IGNORECASE)
    text = re.sub(
        r"\s*(?:\[[0-9]+\]|[\u00b9\u00b2\u00b3"
        r"\u2070-\u2079]+|[*\u2020\u2021])\s*$", "", text)
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()
    text = re.sub(r"^[$\u20ac\u00a3\u00a5]\s*", "", text)
    text = text.rstrip("%").strip()
    text = re.sub(r"\s*[A-Za-z][A-Za-z/ ]*$", "", text).strip() \
        if re.search(r"\d\s*[A-Za-z]", text) else text
    cleaned = text.replace(",", "").replace("_", "")
    cleaned = re.sub(r"(?<=\d)[ \u00a0\u2009](?=\d)", "", cleaned)
    if not re.fullmatch(r"[+-]?(\d+(\.\d*)?|\.\d+)"
                        r"([eE][+-]?\d+)?", cleaned):
        return None
    try:
        number = Decimal(cleaned)
    except InvalidOperation:
        return None
    return -number if negative else number


def _markdown_tables(text: str) -> list:
    """[{headers, rows}] for tables outside code: markdown pipe
    tables and tab-separated blocks. The TSV shape is what
    extracted DOCX/PDF tables carry, so table_data can bind a
    report table in those formats, not only markdown."""
    lines = _strip_code(text).split("\n")
    tables = []
    i = 0
    while i + 1 < len(lines):
        # Tab-separated block: header + >=1 data row, >=2
        # columns, no pipe-table syntax on the header line.
        if "\t" in lines[i] and "|" not in lines[i]:
            block = []
            j = i
            while j < len(lines) and "\t" in lines[j] \
                    and lines[j].strip():
                block.append([c.strip() for c in
                              lines[j].split("\t")])
                j += 1
            if len(block) >= 2 and all(
                    len(r) >= 2 for r in block):
                headers = block[0]
                rows = []
                for row in block[1:]:
                    row = row + [""] * (len(headers)
                                        - len(row))
                    rows.append(row[:len(headers)])
                tables.append({"headers": headers,
                               "rows": rows})
                i = j
                continue
        line = lines[i].strip()
        sep = lines[i + 1].strip()
        if "|" in line and "|" in sep:
            sep_cells = [c.strip() for c in
                         sep.strip("|").split("|")]
            if sep_cells and "-" in sep and all(
                    re.fullmatch(r":?-{1,}:?", c or "-")
                    for c in sep_cells):
                def cells(raw):
                    raw = raw.strip().replace("\\|", "\x00")
                    if raw.startswith("|"):
                        raw = raw[1:]
                    if raw.endswith("|"):
                        raw = raw[:-1]
                    return [c.strip().replace("\x00", "|")
                            for c in raw.split("|")]
                headers = cells(line)
                rows = []
                j = i + 2
                while j < len(lines) and "|" in lines[j] \
                        and lines[j].strip():
                    row = cells(lines[j])
                    row += [""] * (len(headers) - len(row))
                    rows.append(row[:len(headers)])
                    j += 1
                tables.append({"headers": headers, "rows": rows})
                i = j
                continue
        i += 1
    return tables


def _table_data_failures(check, base_dir, primary_text):
    """(evidence list, failures) for table_data."""
    from decimal import Decimal
    error = _table_data_error(check)
    if error:
        return [], [error]
    evidence, failures = [], []
    tables = _markdown_tables(_nfc(primary_text))
    for entry in check.get("table_data") or []:
        claimed = entry["data"]
        resolved = _resolve(claimed, base_dir)
        record = {"data": claimed}
        evidence.append(record)
        if not os.path.isfile(resolved):
            failures.append(
                f"table_data data file does not exist: {claimed}")
            continue
        if os.path.getsize(resolved) > _READ_CAP:
            failures.append(
                f"table_data data file {claimed} is over the "
                f"{_READ_CAP // (1024 * 1024)}MiB read cap")
            continue
        fmt = _data_format(
            {"format": entry.get("format")}, resolved)
        if fmt not in ("csv", "json", "jsonl"):
            failures.append(
                f"table_data data file {claimed} must be csv, "
                f"json, or jsonl (set format if the extension "
                f"does not say so)")
            continue
        try:
            text = _read_text(resolved, strict=True)
        except (OSError, UnicodeDecodeError) as exc:
            failures.append(
                f"table_data data file {claimed} cannot be "
                f"read: {exc}")
            continue
        rows, data_columns, parse_failures = _parse_data_rows(
            fmt, text)
        if parse_failures:
            failures += [f"table_data {claimed}: {f}"
                         for f in parse_failures[:5]]
            continue
        if not rows or not data_columns:
            failures.append(
                f"table_data data file {claimed} has no data "
                f"rows; an empty dataset proves no table")
            continue
        # Key column: claimed name (exact, else unique normalized
        # match), else the first data column.
        key_column = entry.get("key_column")
        if key_column is not None and key_column not in data_columns:
            matches = [c for c in data_columns
                       if _table_header_norm(c)
                       == _table_header_norm(key_column)]
            if len(matches) == 1:
                key_column = matches[0]
            else:
                failures.append(
                    f"table_data key_column {key_column!r} is "
                    f"not a column of {claimed} (columns: "
                    + ", ".join(data_columns[:12]) + ")")
                continue
        if key_column is None:
            key_column = data_columns[0]
        record["key_column"] = key_column
        data_by_key = {}
        bad_data = False
        for row in rows:
            key = _table_cell_text(row.get(key_column, ""))
            norm = key.casefold()
            if not key:
                failures.append(
                    f"table_data {claimed} has a row with an "
                    f"empty {key_column!r} key")
                bad_data = True
            elif norm in data_by_key:
                failures.append(
                    f"table_data {claimed} repeats key "
                    f"{_short_repr(key)}; one row per key")
                bad_data = True
            else:
                data_by_key[norm] = row
        if bad_data:
            continue
        # Explicit column mapping, normalized-header keyed.
        explicit = {}
        for header, column in (entry.get("columns")
                               or {}).items():
            if column not in data_columns:
                matches = [c for c in data_columns
                           if _table_header_norm(c)
                           == _table_header_norm(column)]
                if len(matches) == 1:
                    column = matches[0]
                else:
                    failures.append(
                        f"table_data columns maps {header!r} to "
                        f"{column!r}, not a column of {claimed} "
                        f"(columns: "
                        + ", ".join(data_columns[:12]) + ")")
                    bad_data = True
                    continue
            explicit[_table_header_norm(header)] = (
                header, column)
        if bad_data:
            continue
        ignore = {_table_header_norm(h) for h in
                  entry.get("ignore_columns") or []}
        tolerance = Decimal(str(entry.get("tolerance", 0)))
        if entry.get("decimals") is not None:
            tolerance = Decimal(1).scaleb(
                -entry["decimals"]) / 2
            record["decimals"] = entry["decimals"]
        relative = Decimal(str(entry.get("relative_tolerance", 0)))
        record["tolerance"] = float(tolerance)
        if relative:
            record["relative_tolerance"] = float(relative)
        # Auto-match data columns by normalized header; ambiguous
        # normalized names need an explicit columns mapping.
        auto = {}
        ambiguous = set()
        for column in data_columns:
            if column == key_column:
                continue
            norm = _table_header_norm(column)
            if norm in auto:
                ambiguous.add(norm)
            auto[norm] = column
        for norm in ambiguous:
            auto.pop(norm, None)
        table_key_norm = _table_header_norm(
            entry.get("table_key") or key_column)
        candidates = []
        for table in tables:
            headers = table["headers"]
            key_idx = next(
                (i for i, h in enumerate(headers)
                 if _table_header_norm(h) == table_key_norm),
                None)
            if entry.get("table_key") is None and key_idx is None \
                    and headers:
                # Report tables often head the key column
                # differently ("Planet" vs data "name"): the
                # first column is the key when its values are
                # data keys.
                hits = sum(
                    1 for row in table["rows"]
                    if _table_cell_text(row[0]).casefold()
                    in data_by_key)
                if table["rows"] and hits \
                        and hits * 2 >= len(table["rows"]):
                    key_idx = 0
            if key_idx is None:
                continue
            mapping = {}
            for i, header in enumerate(headers):
                if i == key_idx:
                    continue
                norm = _table_header_norm(header)
                if norm in explicit:
                    mapping[i] = explicit[norm][1]
                elif norm in auto:
                    mapping[i] = auto[norm]
            if mapping:
                candidates.append((table, key_idx, mapping))
        if not candidates:
            seen = [" | ".join(t["headers"]) for t in tables[:4]]
            failures.append(
                f"table_data found no table matching "
                f"{claimed} (key {key_column!r}"
                + (f", table_key {entry['table_key']!r}"
                   if entry.get("table_key") else "")
                + "); tables seen: "
                + ("; ".join(seen) if seen else "none"))
            continue
        if explicit:
            shown = {h for _t, _k, m in candidates
                     for i, h in enumerate(_t["headers"])
                     if i in m}
            missing = [header for header, _c in explicit.values()
                       if header not in shown]
            if missing:
                failures.append(
                    "table_data mapped table header(s) not in "
                    "the matching table: "
                    + ", ".join(repr(h) for h in missing))
        record["tables"] = len(candidates)
        record["columns"] = {}
        mismatches = []
        mismatch_total = 0
        cells_checked = 0
        rows_checked = set()
        for table, key_idx, mapping in candidates:
            headers = table["headers"]
            for i, column in mapping.items():
                record["columns"][headers[i]] = column
            # A numeric column with no data match is exactly
            # where drift hides: fail unless explicitly ignored.
            for i, header in enumerate(headers):
                if i == key_idx or i in mapping \
                        or _table_header_norm(header) in ignore:
                    continue
                if any(_table_cell_number(row[i]) is not None
                       for row in table["rows"]):
                    failures.append(
                        f"table_data table column {header!r} is "
                        f"numeric but matches no column of "
                        f"{claimed}; map it in columns or list "
                        f"it in ignore_columns")
            seen_keys = set()
            for row in table["rows"]:
                key = _table_cell_text(row[key_idx])
                norm = key.casefold()
                if not key:
                    failures.append(
                        "table_data table row has an empty "
                        f"{headers[key_idx]!r} key")
                    continue
                if norm in seen_keys:
                    failures.append(
                        f"table_data table repeats row "
                        f"{_short_repr(key)}; one row per key")
                    continue
                seen_keys.add(norm)
                data_row = data_by_key.get(norm)
                if data_row is None:
                    failures.append(
                        f"table_data table row "
                        f"{_short_repr(key)} is not in "
                        f"{claimed} ({key_column!r} keys: "
                        + ", ".join(
                            _table_cell_text(r.get(key_column, ""))
                            for r in rows[:8]) + ")")
                    continue
                rows_checked.add(norm)
                for i, column in mapping.items():
                    table_value = _table_cell_number(row[i])
                    data_value = _table_cell_number(
                        data_row.get(column))
                    if table_value is None or data_value is None:
                        failures.append(
                            f"table_data row {key!r} column "
                            f"{headers[i]!r}: table shows "
                            f"{_short_repr(row[i])}, {claimed} "
                            f"{column!r} is "
                            f"{_short_repr(data_row.get(column))}; "
                            f"both must be numeric")
                        continue
                    cells_checked += 1
                    difference = abs(table_value - data_value)
                    allowed = tolerance + relative * abs(data_value)
                    if difference > allowed:
                        mismatch_total += 1
                        if len(mismatches) < _TABLE_DATA_SHOWN:
                            mismatches.append({
                                "row": _mask_secret_shaped_text(
                                    key)[:100],
                                "column": headers[i],
                                "data_column": column,
                                "table_value": str(table_value),
                                "data_value": str(data_value),
                                "difference": str(difference),
                            })
                        failures.append(
                            f"table_data row {key!r} column "
                            f"{headers[i]!r}: table shows "
                            f"{table_value}, {claimed} "
                            f"{column!r} is {data_value} "
                            f"(difference {difference} > "
                            f"tolerance {allowed})")
        record["rows_checked"] = len(rows_checked)
        record["cells_checked"] = cells_checked
        if mismatches:
            record["mismatches"] = mismatches
        if mismatch_total > len(mismatches):
            record["mismatches_total"] = mismatch_total
        if not entry.get("allow_subset"):
            missing_rows = [r for norm, r in data_by_key.items()
                            if norm not in rows_checked]
            if missing_rows:
                failures.append(
                    f"table_data table omits "
                    f"{len(missing_rows)} row(s) of {claimed}: "
                    + ", ".join(
                        _short_repr(_table_cell_text(
                            r.get(key_column, "")))
                        for r in missing_rows[:8])
                    + " (allow_subset: true if the table is "
                      "deliberately partial)")
        if cells_checked == 0:
            failures.append(
                f"table_data checked no numeric cells against "
                f"{claimed}; the matching table asserts nothing")
    # Cap formatted mismatch failures like parse failures: a
    # wholly drifted table must not flood the receipt.
    if len(failures) > _TABLE_DATA_SHOWN + 5:
        kept = failures[:_TABLE_DATA_SHOWN + 5]
        kept.append(
            f"... and {len(failures) - len(kept)} more "
            f"table_data failure(s)")
        failures = kept
    return evidence, failures


# ------------------------------------------------------------ document ---

def _check_document(check, base_dir, bundle_dir,
                    no_commands=False):
    """Document proof: PDF/DOCX/XLSX/MD/TXT actually contains the claim.

    {type: document, path, min_pages?, contains,
    consistent_values?}
    Text is extracted (pdftotext or minimal PDF parser; zip+XML for
    Office formats) and contains/not_contains/regex/min_length run on
    the extracted text, never on raw bytes. Page bounds only pass when
    a real page count is known; unknown pages FAIL rather than guess.
    """
    from .document import DocumentError, extract_document

    path = _resolve(check["path"], base_dir)
    evidence = {"path": path, "exists": os.path.isfile(path)}
    if not evidence["exists"]:
        return evidence, [f"document does not exist: {path}"]
    evidence["bytes"] = os.path.getsize(path)
    evidence["sha256"] = _sha256(path)
    try:
        doc = extract_document(path)
    except DocumentError as exc:
        return evidence, [str(exc)]
    text = doc.pop("text")
    doc_secrets = _labelled_values_in_text(text)
    evidence.update(_scrub_obj_secret_values(doc, doc_secrets))
    evidence["text_length"] = len(text)
    evidence["excerpt"] = _mask_secret_shaped_text(
        _scrub_secret_values(
            text[:_TRUNC + 4096], doc_secrets))[:_TRUNC]
    failures = []
    pages = doc.get("pages")
    if not _has_visible_content(text) \
            and not (doc["format"] == "pdf" and pages):
        # An empty deliverable proves nothing: a blank .md, a DOCX
        # with no run text, a sheet with no cell values. A scanned
        # PDF is the exception — real pages, no text layer — so it
        # can still prove page bounds while `contains` fails
        # honestly. A DOCX page count is only app.xml metadata: a
        # blank DOCX claiming Pages=5 in metadata proved min_pages
        # and not_contains with no content at all.
        failures.append(
            f"document contains no extractable text "
            f"({doc['format']}, {evidence['bytes']} bytes); an empty "
            f"document cannot prove a deliverable")
    if not _has_visible_content(text) \
            and check.get("not_contains") is not None:
        # Absence from an empty text layer is not absence from the
        # document: a scanned PDF's pages may carry the forbidden
        # text as an image. not_contains needs text to search.
        failures.append(
            "document has no extractable text, so not_contains "
            "cannot be proven (the forbidden text could be in "
            "scanned/image content)")
    for field_name, test, wording in (
            ("pages", lambda p, v: p == v, "=="),
            ("min_pages", lambda p, v: p >= v, ">="),
            ("max_pages", lambda p, v: p <= v, "<=")):
        want = check.get(field_name)
        if want is None:
            continue
        if pages is None:
            # Name the missing tool: "page count unknown" alone
            # read as a corrupt PDF when pdfinfo was simply off
            # PATH and the built-in parser could not count either
            # (loop304).
            tool_note = ""
            if doc["format"] == "pdf":
                tool_note = (
                    "; pdfinfo is missing (install poppler-utils) "
                    "and the built-in parser could not count pages"
                    if not safe_which("pdfinfo") else
                    "; pdfinfo could not count pages and neither "
                    "could the built-in parser")
            failures.append(
                f"page count unknown for {doc['format']} document, "
                f"cannot prove {field_name} {wording} {want}"
                f"{tool_note}")
        elif not test(pages, want):
            failures.append(f"document has {pages} page(s), "
                            f"want {field_name} {wording} {want}")
    failures += _contains_failures(text, check, "document text")
    if check.get("regex"):
        try:
            matched, matched_visible = _regex_search(
                _nfc(str(check["regex"])), _search_norm(text))
        except TimeoutError as exc:
            failures.append(str(exc))
            matched = None
        except re.error as exc:
            failures.append(f"invalid regex: {exc}")
            matched = None
        if matched is not None:
            evidence["regex_matched"] = matched
            if matched and not matched_visible:
                failures.append(
                    f"regex {_short_repr(str(check['regex']))} "
                    f"matched only whitespace/invisible "
                    f"characters; it proves nothing about the "
                    f"content")
            elif not matched:
                failures.append(
                    f"document text does not match regex "
                    f"{_short_repr(str(check['regex']))}")
    evidence["content_length"] = _content_length(text)
    unique_length, duplicate_excluded = _unique_content_length(text)
    evidence["unique_content_length"] = unique_length
    if duplicate_excluded:
        evidence["duplicate_content_excluded"] = duplicate_excluded
    if check.get("min_length") is not None \
            and unique_length < check["min_length"]:
        failures.append(
            f"document text unique content length "
            f"{unique_length} < min "
            f"{check['min_length']} (grapheme-ish characters; "
            f"invisible/combining padding and repeated copied "
            f"sentences/lines do not count)")
    if check.get("citations") is not None:
        citation_evidence, citation_failures = \
            _citation_failures(text, check, base_dir, bundle_dir,
                               no_commands=no_commands)
        if citation_evidence:
            evidence["citations"] = citation_evidence
        failures += citation_failures
    if check.get("consistent_values") is not None:
        cv_evidence, cv_failures = _consistent_values_failures(
            check, base_dir, text)
        evidence["consistent_values"] = cv_evidence
        failures += cv_failures
    if check.get("table_data") is not None:
        td_evidence, td_failures = _table_data_failures(
            check, base_dir, text)
        evidence["table_data"] = td_evidence
        failures += td_failures
    comp_evidence, comp_failures = _completeness_failures(
        text, check, "document")
    if "title_found" in comp_evidence:
        comp_evidence["title_found"] = _mask_secret_shaped_text(
            _scrub_secret_values(comp_evidence["title_found"],
                                 doc_secrets))[:200]
    evidence.update(comp_evidence)
    failures += comp_failures
    copied = _copy_evidence(path, bundle_dir, "document")
    if copied:
        evidence["bundle_copy"] = copied
    return evidence, [_scrub_secret_values(f, doc_secrets)
                      for f in failures]
