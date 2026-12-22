"""The data check runner (csv / tsv / json / sqlite).

Extracted mechanically from checks.py: _check_data and
_check_data_sqlite, data parsing (_parse_data), column typing
(_value_matches_type, COLUMN_TYPES), and visible-content judging
of cells and headers. The document runner and its
citations/completeness/consistent-values/table helpers stay in
checks.py: citations verify through the url runner there, so
moving them would cycle.

checks.py re-exports every name defined here, so existing imports
(`from .checks import _check_data`, `checks._parse_data`, ...)
keep working and keep naming the same objects. This module
imports only the standard library plus .checks_core (_resolve,
_copy_evidence, secret-shaped masking, _evidence_column_name,
_loads_strict, _path_kind), .checks_network and .checks_text
at top level, so there is no import cycle. New code
should import from here directly. Monkeypatch where a name is
looked up: _check_data resolves _value_matches_type /
_ASCII_VISIBLE_RE / _NUMBER_RE in this module, so patches aimed
at that caller belong here, not on checks.
"""

from __future__ import annotations

import csv
import datetime
import hashlib
import io
import math
import os
import re
import sqlite3
import time
import unicodedata
import urllib.parse

from .checks_core import (
    _copy_evidence,
    _evidence_column_name,
    _loads_strict,
    _mask_secret_shaped,
    _mask_secret_shaped_text,
    _path_kind,
    _resolve,
)
from .checks_network import (
    _evidence_text,
    _is_credential_name,
    _mask_credential_values,
    _scrub_obj_secret_values,
    _scrub_secret_values,
)
from .checks_text import (
    _READ_CAP,
    _WS_RE,
    _as_list,
    _bom_encoding,
    _char_weight,
    _contains_failures,
    _forbidden_haystack,
    _forbidden_norm,
    _forbidden_norms,
    _has_splitter,
    _lookalike_fold,
    _nfc,
    _short_repr,
)


# ---------------------------------------------------------------- data ---

_NULL_STRINGS = {"", "null", "none", "na", "n/a", "nan", "nil"}


# ANSI escape sequences render as nothing in a terminal: a cell
# holding only "\x1b[31m\x1b[0m" is blank however many bytes it has.
_ANSI_ESCAPE_RE = re.compile(
    r"\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\|$)"
    r"|[@-Z\\-_])")
_ASCII_VISIBLE_RE = re.compile(r"[!-~]")
_ASCII_SPACE_RE = re.compile(r"\s")


def _has_visible_chars(text: str) -> bool:
    """Any character a reader can see in a cell/header name:
    not whitespace, control, invisible format, a combining mark
    standing alone, or an ANSI escape sequence. Legit text exits
    on its first character; only invisible padding scans whole."""
    if "\x1b" in text:
        text = _ANSI_ESCAPE_RE.sub("", text)
    if text.isascii():
        return _ASCII_VISIBLE_RE.search(text) is not None
    return any(_char_weight(ch) and not ch.isspace() for ch in text)


def _is_null(value) -> bool:
    """Null = missing/None, or an empty/null-ish string. 0 and False
    are real values, never null. A string with no visible
    characters (zero-width/BOM/bidi padding, control bytes, a lone
    combining mark, ANSI escapes alone) is empty to every reader,
    so it is null too: before, "\\u200b\\u200b" proved no_nulls_in
    and a string column, and "N\\u200bULL" dodged the null
    spellings the same way it dodges a human reviewer."""
    if value is None:
        return True
    if isinstance(value, float) and math.isnan(value):
        return True
    if isinstance(value, str):
        # Whole-cell fast path: an all-printable ASCII token with
        # no space is exactly its visible characters, so it is
        # null only as a short exact spelling. This is the
        # ordinary CSV cell (ids, numbers, names); strip() copying
        # it plus the rescans below cost ~2.5x this on 2M cells.
        # Anything with spaces/controls/non-ASCII falls through.
        if len(value) <= 64 and value.isascii() \
                and value.isprintable() and " " not in value:
            return len(value) <= 4 \
                and value.lower() in _NULL_STRINGS
        # Head fast path before strip()/isascii() scan (and copy)
        # the whole cell: five leading ASCII printable non-space
        # characters are five visible characters, more than the
        # longest null spelling, whatever follows -- including a
        # megabyte-long field, which the old order scanned twice
        # to learn what its first five characters already proved.
        if len(value) > 4:
            head = value[:5]
            if head.isascii() and head.isprintable() \
                    and " " not in head:
                return False
        stripped = value.strip()
        if not stripped:
            return True
        if "\x1b" in stripped:
            stripped = _ANSI_ESCAPE_RE.sub("", stripped).strip()
            if not stripped:
                return True
        # Collect up to 5 visible characters (the longest null
        # spelling is 4): legit text exits after its first few
        # characters, never lower()ing or scanning a huge field.
        # Invisible/control padding inside a spelling does not
        # rescue it ("N\u200bULL", "N\x01ULL" are null), but
        # visible separation does ("n u l l", "null\u0301" are
        # strings a reader can tell apart from null).
        blocked = False
        if stripped.isascii():
            # Fast paths for the ordinary cell (this runs per cell
            # of every dataset): five leading visible characters
            # settle it -- more than the longest null spelling --
            # and a short all-visible token is null only as an
            # exact spelling. Both skip the finditer/group/append
            # walk below, which cost more than the CSV parse on a
            # 200k-row file. Anything with spaces, controls or
            # other invisible ASCII falls through unchanged.
            # ASCII printable-minus-space is exactly [!-~], and
            # isprintable() checks it in C (a genexpr per cell
            # cost as much as the regex walk it replaced).
            if len(stripped) > 4:
                head = stripped[:5]
                if head.isprintable() and " " not in head:
                    return False
            elif stripped.isprintable() and " " not in stripped:
                return stripped.lower() in _NULL_STRINGS
            # finditer stops at the fifth visible character
            # instead of scanning a long field to the end.
            visible = []
            for match in _ASCII_VISIBLE_RE.finditer(stripped):
                visible.append(match.group())
                if len(visible) > 4:
                    break
            if len(visible) <= 4:
                blocked = _ASCII_SPACE_RE.search(stripped) is not None
        else:
            visible = []
            for ch in stripped:
                if _char_weight(ch) and not ch.isspace():
                    visible.append(ch)
                    if len(visible) > 4:
                        break
                elif ch.isspace() or unicodedata.category(ch) \
                        in ("Mn", "Me", "Mc") \
                        or "\U0001f3fb" <= ch <= "\U0001f3ff":
                    blocked = True
        if len(visible) > 4:
            return False
        if not visible:
            return True
        if blocked:
            return False
        joined = "".join(visible)
        if joined.lower() in _NULL_STRINGS:
            return True
        # A lookalike respelling reads as the null spelling to
        # every reviewer (fullwidth/circled/math/small-caps
        # "NULL", Greek-upsilon "n\u03c5ll", fraction-slash
        # "n\u2044a", fullwidth "na"): it proved no_nulls_in and
        # a string column while "N\u200bULL" was already null.
        # Fold like the forbidden search does; spellings outside
        # the documented set ("<null>", "null.") stay values.
        return not joined.isascii() and _lookalike_fold(
            joined, fold_ws=False).lower() in _NULL_STRINGS
    return False


def _data_format(check, path):
    """Explicit format normalized (case/space-insensitive, ndjson is
    jsonl); an unrecognized explicit format is returned as-is so the
    caller can reject it instead of silently parsing it as JSONL
    (the old else-branch did exactly that for format: tsv/CSV)."""
    fmt = check.get("format")
    if fmt is None or fmt == "":
        ext = os.path.splitext(path)[1].lower()
        return {".csv": "csv", ".json": "json",
                ".jsonl": "jsonl", ".ndjson": "jsonl",
                ".db": "sqlite", ".sqlite": "sqlite",
                ".sqlite3": "sqlite"}.get(ext)
    if isinstance(fmt, str):
        normalized = fmt.strip().lower()
        if normalized == "ndjson":
            return "jsonl"
        if normalized in ("csv", "json", "jsonl", "sqlite"):
            return normalized
    return fmt


# Parse failures shown in the receipt, and the point where parsing a
# hopeless file stops: past _PARSE_STOP failures the verdict is FAIL
# regardless, and a 16MB file of 8M bad lines must not hang the check
# for minutes just to count them exactly.
_PARSE_SHOWN = 20
_PARSE_STOP = 1000


def _cap_failures(failures, extra=0, stopped=False):
    """A file with 100k bad rows must not produce a 100k-line receipt.
    `extra` counts failures beyond those kept in `failures` (callers
    stop formatting messages once _PARSE_SHOWN are kept)."""
    if stopped:
        return failures[:_PARSE_SHOWN] + [
            f"... and at least {extra} more parse failure(s); "
            f"parsing stopped early, row/column counts are "
            f"lower bounds"]
    if extra > 0:
        return failures[:_PARSE_SHOWN] + [
            f"... and {extra} more parse failure(s)"]
    return failures


def _parse_data_rows(fmt, text):
    """Return (rows, columns, parse_failures). Rows are dicts."""
    rows = []
    _count, columns, failures = _parse_data(fmt, text, rows.append)
    return rows, columns, failures


def _parse_data(fmt, text, sink=None, extra_scan=None):
    """Parse a dataset, calling sink(row_dict) per accepted row.

    Return (row_count, columns, parse_failures). The data check
    passes a stats sink and retains no rows: materializing them
    cost ~230MB RSS for a 2MB CSV of 1M tiny rows, so a file at
    the 16MB cap could OOM the verifier it was meant to bound.
    Scaffold still collects rows via _parse_data_rows."""
    # BOM already consumed at decode (_read_text); a leading
    # \ufeff here is a second BOM, not an encoding signature.
    if fmt == "csv":
        if "\x00" in text:
            # NUL is binary content in a text costume (the plain-
            # document check already refuses it); the csv module
            # happily carried it inside a field, so a binary file
            # with a CSV-shaped head passed rows/columns proof.
            return 0, [], ["CSV contains NUL bytes; not a text "
                            "dataset"]
        # A legit long-text field exceeds csv's 128KB default limit;
        # the file itself is already bounded by _READ_CAP.
        if csv.field_size_limit() < _READ_CAP:
            csv.field_size_limit(_READ_CAP)
        # StringIO(newline="") + strict: splitlines() mangled quoted
        # fields containing embedded newlines/unicode line breaks,
        # and non-strict parsing silently accepted unclosed quotes.
        # Streamed, not records-then-rows: holding both doubled the
        # memory of a many-row file for no benefit.
        reader = csv.reader(io.StringIO(text, newline=""), strict=True)
        columns = None
        count, failures, total, stopped = 0, [], 0, False
        try:
            for record in reader:
                # Blank lines are skipped: truly empty, or a
                # single field with no visible characters
                # (whitespace, zero-width, control padding; a
                # quoted "" is an explicit empty field, not a
                # blank line). The latter used to count as a row
                # in a one-column CSV (padding min_rows with
                # spaces, and a header-only file plus spaces
                # passed the default min_rows) while the same
                # line was a ragged-row failure in a multi-column
                # CSV. An all-empty row (",,") is still a real
                # row of nulls: dropping it let no_nulls_in pass
                # over hidden null rows.
                if not record or (len(record) == 1 and record[0]
                                  and not _has_visible_chars(
                                      record[0])):
                    continue
                if columns is None:
                    columns = [c.strip() for c in record]
                    if not any(_has_visible_chars(c)
                               for c in columns):
                        return 0, [], ["CSV header row is empty"]
                    if len(set(columns)) != len(columns):
                        return 0, columns, [
                            f"CSV header has duplicate columns: "
                            f"{_short_repr(_mask_secret_shaped([c[:512] for c in columns]))}"]
                    if not all(_has_visible_chars(c)
                               for c in columns):
                        total = 1
                        empty_at = [i + 1 for i, c in enumerate(columns)
                                    if not _has_visible_chars(c)]
                        failures.append(
                            f"CSV header has empty column name(s) at "
                            f"position(s) {_short_repr(empty_at)}: "
                            f"{_short_repr(_mask_secret_shaped([c[:512] for c in columns]))}")
                    continue
                if len(record) != len(columns):
                    total += 1
                    if len(failures) < _PARSE_SHOWN:
                        failures.append(
                            f"CSV line {reader.line_num} has "
                            f"{len(record)} field(s), header has "
                            f"{len(columns)}")
                    if total > _PARSE_STOP:
                        stopped = True
                        break
                    continue
                count += 1
                if sink is not None:
                    sink(dict(zip(columns, record)))
        except csv.Error as exc:
            return 0, [], [f"CSV parse error near line "
                            f"{reader.line_num}: {exc}"]
        if columns is None:
            return 0, [], ["CSV is empty: no header row"]
        return count, columns, _cap_failures(
            failures, total - len(failures), stopped)
    if fmt == "json":
        try:
            data = _loads_strict(text)
        except (ValueError, RecursionError) as exc:
            return 0, [], [f"invalid JSON: {exc}"]
        if isinstance(data, dict):
            wrappers = [key for key in ("rows", "data", "records")
                        if isinstance(data.get(key), list)]
            present = [key for key in ("rows", "data", "records")
                       if data.get(key) is not None]
            if wrappers and len(present) > 1:
                # {"rows": [good], "data": [bad]} proved whichever
                # list the priority order picked, while a consumer
                # reading the other key saw different data. A
                # non-null non-list sibling ({"rows": "junk",
                # "data": [good]}) is the same ambiguity: one
                # reader sees rows, another sees junk. A null
                # sibling is absent-ish and does not mask a list.
                return 0, [], [
                    f"JSON data is ambiguous: multiple row keys "
                    f"present ({', '.join(present)}); keep exactly "
                    f"one of rows/data/records"]
            if wrappers:
                if extra_scan is not None:
                    # Sibling keys/values beside the row list are
                    # still file content a not_contains gate must
                    # see parsed: an escaped lookalike needle in
                    # {"rows": [...], "note": "S\\u0415CRET"}
                    # evaded both the raw gate and the row sink.
                    for key, value in data.items():
                        if key != wrappers[0]:
                            # One {key: value} dict, not two bare
                            # scans: a credential-named sibling
                            # ({"rows": [...], "password": X})
                            # must keep its label attached to X
                            # so X is collected for masking.
                            extra_scan({key: value})
                data = data[wrappers[0]]
            else:
                return 0, [], ["JSON data must be a list of objects "
                                "(or an object with a rows/data/records list)"]
        if not isinstance(data, list):
            return 0, [], [f"JSON data must be a list of objects, "
                            f"got {type(data).__name__}"]
        count, failures, total, empty_key_rows = 0, [], 0, 0
        column_set = {}
        for i, item in enumerate(data):
            if isinstance(item, dict):
                count += 1
                if any(not _has_visible_chars(key) for key in item):
                    empty_key_rows += 1
                for key in item:
                    column_set.setdefault(key)
                if sink is not None:
                    sink(item)
            else:
                total += 1
                if len(failures) < _PARSE_SHOWN:
                    failures.append(
                        f"JSON row {i} is {type(item).__name__}, "
                        f"want object")
        if empty_key_rows:
            # An empty/invisible-only key is a column no claim can
            # name (claim validation rejects blank names, so a
            # scaffolded claim was invalid); CSV already fails
            # an empty header name. Rows still count, as there.
            total += 1
            failures.insert(0, f"JSON data has {empty_key_rows} "
                               f"row(s) with an empty column name")
        # Incremental dict, not `key not in columns`: heterogeneous
        # rows (a fresh key per row) made column collection O(n^2).
        return count, list(column_set), _cap_failures(
            failures, total - len(failures))
    if fmt != "jsonl":
        return 0, [], [f"unknown data format {_short_repr(fmt)}; "
                        f"want csv, json, or jsonl"]
    # JSONL lines end at \n, \r\n, or \r only. splitlines() also
    # breaks on U+2028/U+2029/U+0085, which are legal unescaped
    # inside a JSON string: one such character turned a valid row
    # into two invalid lines.
    count, failures, total, stopped = 0, [], 0, False
    empty_key_rows = 0
    column_set = {}
    # StringIO(newline="") streams those terminators without
    # materializing a list of every line in a 16MB file.
    for i, line in enumerate(io.StringIO(text, newline=""), start=1):
        stripped = line.strip()
        if not stripped or not _has_visible_chars(stripped):
            # Blank lines are skipped, including invisible-only
            # ones (zero-width, ANSI colour alone): CSV already
            # treats such a line as blank, and JSONL whitespace
            # blanks were skipped, but an invisible blank line
            # failed the whole dataset as invalid JSON.
            continue
        if stripped[0] not in '{["-0123456789tfn':
            # No JSON value starts with this character (NaN and
            # Infinity included): invalid without paying for a
            # full parse attempt per garbage line.
            total += 1
            if len(failures) < _PARSE_SHOWN:
                failures.append(
                    f"JSONL line {i} is invalid JSON: unexpected "
                    f"character {_short_repr(stripped[0])}")
        else:
            try:
                item = _loads_strict(line)
            except (ValueError, RecursionError) as exc:
                total += 1
                if len(failures) < _PARSE_SHOWN:
                    failures.append(
                        f"JSONL line {i} is invalid JSON: {exc}")
            else:
                if isinstance(item, dict):
                    count += 1
                    if any(not _has_visible_chars(key)
                           for key in item):
                        empty_key_rows += 1
                    for key in item:
                        column_set.setdefault(key)
                    if sink is not None:
                        sink(item)
                else:
                    total += 1
                    if len(failures) < _PARSE_SHOWN:
                        failures.append(
                            f"JSONL line {i} is "
                            f"{type(item).__name__}, want object")
        if total > _PARSE_STOP:
            stopped = True
            break
    if empty_key_rows:
        total += 1
        failures.insert(0, f"JSONL data has {empty_key_rows} "
                           f"row(s) with an empty column name")
    return count, list(column_set), _cap_failures(
        failures, total - len(failures), stopped)


COLUMN_TYPES = ("int", "number", "bool", "string", "date")
_INT_RE = re.compile(r"^[+-]?[0-9]+$")
_NUMBER_RE = re.compile(
    r"^[+-]?([0-9]+\.?[0-9]*|\.[0-9]+)([eE][+-]?[0-9]+)?$")


def _value_matches_type(value, typename: str, fmt: str) -> bool:
    """One non-null value vs a claimed column type.

    CSV values are strings, so they are parse-checked ("42" is an
    int, "4.2" is not; "nan"/"1_000" are not numbers). JSON/JSONL
    values must be natively typed: a JSON string "42" does NOT
    prove an int column. date is an ISO-8601 date/datetime string
    in every format. bool is never an int/number."""
    if typename == "date":
        if not isinstance(value, str):
            return False
        raw = value.strip()
        if len(raw) > 128 or not raw.isascii():
            return False
        # Python 3.11 widened fromisoformat (basic YYYYMMDD, week
        # dates, hour-only/basic offsets, any fractional digits);
        # the 3.10 floor rejects those spellings, so the same cell
        # proved a date column on 3.12 and failed it on 3.10.
        # Normalize the 3.11+ spellings to the extended form every
        # supported Python parses; invalid values still fail below.
        norm = raw
        week = re.match(r"^(\d{4})-W(\d{2})(?:-(\d))?(?=$|[Tt ])",
                        norm)
        if week:
            try:
                norm = datetime.date.fromisocalendar(
                    int(week.group(1)), int(week.group(2)),
                    int(week.group(3) or 1)).isoformat() \
                    + norm[week.end():]
            except ValueError:
                return False
        basic = re.match(r"^(\d{4})(\d{2})(\d{2})(?=$|[Tt ])",
                         norm)
        if basic:
            norm = (f"{basic.group(1)}-{basic.group(2)}-"
                    f"{basic.group(3)}" + norm[basic.end():])
        # Basic time HHMM[SS] after the separator.
        norm = re.sub(r"([Tt ])(\d{2})(\d{2})(\d{2})?"
                      r"(?=$|[.,]|[+-]|[Zz])",
                      lambda m: (f"{m.group(1)}{m.group(2)}:"
                                 f"{m.group(3)}"
                                 + (f":{m.group(4)}"
                                    if m.group(4) else "")),
                      norm, count=1)
        # Fractional seconds: 3.10 wants exactly 3 or 6 digits.
        norm = re.sub(r"[.,](\d+)",
                      lambda m: "." + (m.group(1) + "000000")[:6],
                      norm, count=1)
        # Hour-only / basic offsets: +05 and +0500 -> +05:00.
        # Datetimes only: a bare date ends in -DD, not an offset.
        if re.search(r"[Tt ]\d", norm):
            norm = re.sub(r"([+-]\d{2})$", r"\1:00", norm)
            norm = re.sub(r"([+-]\d{2})(\d{2})$", r"\1:\2", norm)
        try:
            datetime.date.fromisoformat(norm)
            return True
        except ValueError:
            pass
        # A datetime must carry a time: fromisoformat also accepts
        # a bare date with an offset ("2026-01-02+05:00", "...Z"),
        # which is not an ISO-8601 date or datetime -- the offset
        # has no time to offset, and consumers disagree on it.
        if not re.search(r"[Tt ]\d", raw):
            return False
        # fromisoformat normalizes an offset of +05:60 to +06:00
        # (timedelta arithmetic), but ISO-8601 offset minutes and
        # seconds run 00-59: "+05:60" is a typo other parsers
        # reject, not a timezone.
        offset = re.search(
            r"[+-]\d{2}(?::?(\d{2}))?(?::?(\d{2}))?$", raw)
        if offset and any(part is not None and int(part) > 59
                          for part in offset.groups()):
            return False
        try:
            datetime.datetime.fromisoformat(
                norm[:-1] + "+00:00"
                if norm.endswith(("Z", "z")) else norm)
            return True
        except ValueError:
            return False
    if fmt == "csv":
        if typename == "string":
            return isinstance(value, str)
        raw = str(value).strip()
        if typename == "int":
            return bool(_INT_RE.match(raw))
        if typename == "number":
            # An integer literal is finite however many digits it
            # has (a JSON int column proves number the same way);
            # float() overflow made a 400-digit CSV integer fail
            # number while passing int. Exponent/decimal forms
            # still must fit a finite float ("1e999" is not one).
            # Int first: an integer literal always matches the
            # number pattern too, so the common integer-valued
            # column pays one regex per cell, not two plus float.
            if _INT_RE.match(raw):
                return True
            return bool(_NUMBER_RE.match(raw)) \
                and math.isfinite(float(raw))
        if typename == "bool":
            return len(raw) <= 5 and raw.lower() in ("true", "false")
        return False
    if typename == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if typename == "number":
        if isinstance(value, bool):
            return False
        if isinstance(value, int):
            # Finite by definition; math.isfinite() on a 4000-digit
            # JSON int raises OverflowError converting to float.
            return True
        return isinstance(value, float) and math.isfinite(value)
    if typename == "bool":
        return isinstance(value, bool)
    if typename == "string":
        return isinstance(value, str)
    return False


_SQLITE_ROW_CAP = 10000
_SQLITE_DB_CAP = 256 * 1024 * 1024


def _check_data_sqlite(check, path, evidence):
    """SQLite database proof: one read-only SELECT, asserted rows.

    {type: data, format: sqlite, path, query, params: [...],
     min_rows, max_rows, columns: [...], no_nulls_in: [...],
     equals: <first cell of first row>, not_contains: [...]}

    The database is opened read-only (mode=ro) with an authorizer
    that denies every write/DDL/attach/pragma action, so a claim
    can never mutate the evidence it judges. Only a single
    SELECT/WITH statement runs; params are bound, never spliced.
    Evidence records the query, columns, row count (capped), and
    the first rows with credential columns and secret-shaped
    values masked. A query with no FROM (SELECT 1) proves nothing
    about the database and fails: the receipt must be about the
    artifact, not arithmetic the claim carries itself.
    """
    failures = []
    if evidence["bytes"] > _SQLITE_DB_CAP:
        return evidence, [
            f"sqlite database is {evidence['bytes']} bytes, over "
            f"the {_SQLITE_DB_CAP // (1024*1024)}MB verification cap"]
    with open(path, "rb") as fh:
        header = fh.read(16)
    if header != b"SQLite format 3\x00":
        return evidence, [
            f"data file is not a SQLite database (bad header): "
            f"{path}"]
    digest = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            digest.update(chunk)
    evidence["sha256"] = digest.hexdigest()
    query = check.get("query")
    if not isinstance(query, str) or not query.strip():
        return evidence, ["data format sqlite requires a query"]
    stripped = query.strip().rstrip(";").strip()
    if ";" in stripped:
        return evidence, ["data query must be a single SELECT "
                          "statement (no semicolons)"]
    first = stripped.split(None, 1)[0].lower() if stripped else ""
    if first not in ("select", "with"):
        return evidence, [
            f"data query must be a read-only SELECT, got "
            f"{_short_repr(first)}"]
    if not re.search(r"\bfrom\b", stripped, re.IGNORECASE):
        return evidence, [
            "data query has no FROM: it proves nothing about "
            "the database (SELECT 1 passes on any file)"]
    evidence["query"] = _evidence_text(stripped, 500)
    params = check.get("params") or []
    uri = "file:" + urllib.parse.quote(os.path.abspath(path)) \
        + "?mode=ro"
    deadline = time.monotonic() + 10.0
    try:
        conn = sqlite3.connect(uri, uri=True, timeout=5.0)
    except sqlite3.Error as exc:
        return evidence, [f"cannot open sqlite database: {exc}"]
    try:
        def authorizer(action, _a1, _a2, _db, _src):
            allowed = (sqlite3.SQLITE_SELECT, sqlite3.SQLITE_READ,
                       sqlite3.SQLITE_FUNCTION,
                       sqlite3.SQLITE_RECURSIVE)
            return (sqlite3.SQLITE_OK if action in allowed
                    else sqlite3.SQLITE_DENY)
        conn.set_authorizer(authorizer)
        conn.set_progress_handler(
            lambda: 1 if time.monotonic() > deadline else 0, 10000)
        try:
            cursor = conn.execute(stripped, list(params))
            columns = [d[0] for d in cursor.description or []]
            rows = cursor.fetchmany(_SQLITE_ROW_CAP + 1)
        except sqlite3.Error as exc:
            return evidence, [f"sqlite query failed: {exc}"]
    finally:
        conn.close()
    truncated = len(rows) > _SQLITE_ROW_CAP
    if truncated:
        rows = rows[:_SQLITE_ROW_CAP]
    evidence["columns"] = columns[:100]
    evidence["column_count"] = len(columns)
    evidence["rows"] = len(rows)
    if truncated:
        evidence["rows_truncated"] = True
    from .strength import redact_secrets

    def shown_cell(column, value):
        if _is_credential_name(column):
            return "***"
        if isinstance(value, bytes):
            return f"<{len(value)} bytes>"
        if isinstance(value, str):
            return _evidence_text(redact_secrets(value), 200)
        return value
    evidence["sample_rows"] = [
        {column: shown_cell(column, value)
         for column, value in zip(columns, row)}
        for row in rows[:5]]
    min_rows = check.get("min_rows", 1)
    evidence["min_rows"] = min_rows
    if len(rows) < min_rows:
        failures.append(f"sqlite query returned {len(rows)} row(s), "
                        f"want min_rows {min_rows}")
    max_rows = check.get("max_rows")
    if max_rows is not None:
        if truncated:
            failures.append(
                f"sqlite query returned over {_SQLITE_ROW_CAP} "
                f"rows, want max_rows {max_rows}")
        elif len(rows) > max_rows:
            failures.append(
                f"sqlite query returned {len(rows)} row(s), "
                f"want max_rows {max_rows}")
    for column in check.get("columns") or []:
        if column not in columns:
            failures.append(
                f"missing column {_short_repr(column)}; actual "
                f"columns: {_short_repr(columns[:8])}")
    for column in check.get("no_nulls_in") or []:
        if column not in columns:
            failures.append(
                f"no_nulls_in column {_short_repr(column)} not "
                f"in query result")
        else:
            idx = columns.index(column)
            nulls = sum(1 for row in rows if _is_null(row[idx]))
            if nulls:
                failures.append(
                    f"column {_short_repr(column)} has {nulls} "
                    f"null(s) of {len(rows)} rows, want none")
    if "equals" in check:
        actual = rows[0][0] if rows and columns else None
        evidence["equals_actual"] = shown_cell(
            columns[0] if columns else "", actual)
        if not rows or actual != check["equals"]:
            failures.append(
                f"sqlite first cell is "
                f"{_short_repr(evidence['equals_actual'])}, want "
                f"equals {_short_repr(check['equals'])}")
    for needle in _as_list(check.get("not_contains")):
        needle = str(needle)
        if any(isinstance(value, str) and needle in value
               for row in rows for value in row):
            failures.append(
                f"sqlite result contains forbidden "
                f"{_short_repr(needle)}")
    return evidence, failures



def _check_data(check, base_dir, bundle_dir):
    """Tabular dataset proof: rows, columns, null counts.

    {type: data, path, format: csv|json|jsonl, min_rows,
     columns: [...], no_nulls_in: [...],
     column_types: {col: int|number|bool|string|date}}
    format inferred from extension when omitted. min_rows defaults to 1:
    an empty export is not proof. Evidence records row count, column
    names (first 100, each length/control bounded;
    column_count/columns_truncated carry the rest; claimed
    column_types/type_mismatches likewise first 100 with
    *_truncated counts), and per-column
    null counts (missing/None/empty/null-ish/invisible-only
    strings; 0 and false are values, not nulls). Claimed column
    names match canonically (NFC), so a decomposed header proves
    a composed claim; CSV
    claims are stripped like CSV headers are, JSON names are exact.
    column_types checks every non-null value (nulls are
    no_nulls_in's job, but a column with zero non-null values proves
    no type and fails). Rows are streamed into stats, never
    retained. A file with over 1000 parse failures stops parsing
    early (parse_truncated): the verdict is already FAIL and
    downstream row/column assertions are skipped rather than stated
    from partial counts. Assertion failures are capped like parse
    failures: a claim naming 20,000 missing columns must not
    produce a 20,000-line receipt.
    """
    path = _resolve(check["path"], base_dir)
    # exists/kind like the file check: isfile() reported a
    # directory, FIFO, or broken symlink at the dataset path as
    # "does not exist" with exists:false, hiding what is there.
    kind = _path_kind(path)
    evidence = {"path": path, "exists": kind != "missing",
                "kind": kind}
    if kind in ("symlink", "broken symlink"):
        evidence["is_symlink"] = True
        evidence["resolved_path"] = os.path.realpath(path)
        evidence["target_kind"] = _path_kind(
            evidence["resolved_path"])
    if not os.path.isfile(path):
        if kind == "missing":
            return evidence, [f"data file does not exist: {path}"]
        return evidence, [
            f"data path is not a regular file ({kind}): {path}"]
    evidence["bytes"] = os.path.getsize(path)
    fmt = _data_format(check, path)
    if fmt is None:
        return evidence, [f"cannot infer data format from {path!r}; "
                          f"set format: csv, json, or jsonl"]
    if fmt not in ("csv", "json", "jsonl", "sqlite"):
        return evidence, [f"data format must be csv, json, jsonl, "
                          f"or sqlite, got {_short_repr(fmt)}"]
    evidence["format"] = fmt
    if fmt == "sqlite":
        return _check_data_sqlite(check, path, evidence)
    if evidence["bytes"] > _READ_CAP:
        # Parsing a prefix would let rows/nulls past the cap hide.
        # Reject before hashing: sha256 of a multi-GB file to
        # refuse it turned the cap into a hang.
        return evidence, [
            f"data file is {evidence['bytes']} bytes, over the "
            f"{_READ_CAP // (1024*1024)}MB verification cap; rows "
            f"past the cap cannot be proven"]
    # Read once, hash the bytes actually parsed: hashing and
    # reading separately let a file swapped/grown between the two
    # pass with a sha256 describing different bytes than the rows.
    with open(path, "rb") as fh:
        raw = fh.read(_READ_CAP + 1)
    if len(raw) > _READ_CAP:
        return evidence, [
            f"data file grew past the "
            f"{_READ_CAP // (1024*1024)}MB verification cap while "
            f"being read; rows past the cap cannot be proven"]
    evidence["bytes"] = len(raw)
    evidence["sha256"] = hashlib.sha256(raw).hexdigest()
    try:
        text = raw.decode(_bom_encoding(raw), errors="strict")
    except UnicodeDecodeError as exc:
        return evidence, [f"data file is not valid UTF-8/16/32 "
                          f"text: {exc}"]
    # Streamed stats, one pass over present values. Nulls for a
    # column = rows - present-and-non-null. Type stats are keyed
    # by actual column name: which claim resolves to it (exact or
    # unique NFC match) is only known once every column is seen,
    # so collect for any actual name a claim could resolve to.
    column_types = check.get("column_types") or {}
    claimed_nfc = {}
    for claimed in column_types:
        if isinstance(claimed, str):
            key = claimed.strip() if fmt == "csv" else claimed
            claimed_nfc.setdefault(_nfc(key), set()).add(
                column_types[claimed])
    non_null = {}
    type_stats = {}
    typenames_cache = {}
    banned = [str(n) for n in _as_list(check.get("not_contains"))]
    banned_found = set()
    # Parsed values, not just raw text: a JSONL cell can
    # unicode-escape the forbidden needle past a raw search.
    # Needles are normalized once and each distinct string is
    # scanned once (keys repeat every row): the old per-cell,
    # per-needle _parsed_not_contains_failures call took ~14s on
    # 20k rows x 200 needles, and its ASCII fast-skip was unsound
    # -- "SE\u200bCRET" in a JSON string cell (raw text holds the
    # \u200b escape, not the character) skipped the parsed scan
    # because the needle was not literally in the value, while
    # search normalization removes the zero-width character and
    # the needle is right there. Forbidden normalization, not
    # plain search normalization: a JSON cell can also escape a
    # lookalike spelling ("S\\u0415CRET", fullwidth, NBSP for a
    # space) past the raw gate, and _search_norm does not fold
    # those -- the json check's parsed scan already used
    # _forbidden_norm, this one did not. ANSI/control splitters
    # are zero-width too ("SE\\x1b[31mCRET" renders SECRET), as
    # in every other forbidden search. The fast path below is
    # only taken when normalization cannot change the outcome:
    # ASCII string with no control splitters, ASCII needle, and
    # no whitespace variant in the value for a needle with a
    # space to fold onto.
    banned_norm = [(needle, _forbidden_norms(needle))
                   for needle in dict.fromkeys(banned)]
    scan_cache = {}

    def scan_string(text):
        cached = scan_cache.get(text)
        if cached is not None:
            banned_found.update(cached)
            return
        found = set()
        normalized = None
        clean_ascii = text.isascii() \
            and not _has_splitter(text)
        has_ws_variant = bool(_WS_RE.search(text)) \
            if clean_ascii else False
        for needle, variants in banned_norm:
            if needle in banned_found:
                continue
            if not any(variants):
                found.add(needle)  # trivial needle: raw gate fails it
            elif clean_ascii and all(
                    variant.isascii()
                    and (" " not in variant
                         or not has_ws_variant)
                    for variant in variants):
                if any(variant in text for variant in variants):
                    found.add(needle)
            else:
                if normalized is None:
                    normalized = _forbidden_haystack(
                        text, fold_ws=any(
                            " " in variant
                            for _, variants_ in banned_norm
                            for variant in variants_))
                if any(variant in normalized
                       for variant in variants):
                    found.add(needle)
        if len(scan_cache) < 8192 and len(text) <= 4096:
            scan_cache[text] = found
        banned_found.update(found)

    def scan_value(value):
        if not banned_norm or len(banned_found) >= len(banned_norm):
            return
        stack = [value]
        while stack and len(banned_found) < len(banned_norm):
            item = stack.pop()
            if isinstance(item, str):
                scan_string(item)
            elif isinstance(item, dict):
                stack.extend(item.keys())
                stack.extend(item.values())
            elif isinstance(item, (list, tuple)):
                stack.extend(item)

    is_null = _is_null

    credential_values = set()
    # Exact credential scalars (any length, numeric PINs too, list
    # items under a credential key): the scrub set above only
    # holds strings of 6+ chars and stops at 256, so a short or
    # numeric credential duplicated in an innocent column, or the
    # 300th distinct password duplicated there, printed verbatim
    # as a type-mismatch example. Exact values are only ever
    # compared/masked, never substring-scrubbed wholesale, so the
    # cap can be far larger; past it, examples are masked whole
    # (credential_overflow) rather than risk an unrecorded one.
    credential_exact = set()
    credential_exact_chars = [0]
    credential_overflow = [False]
    key_sensitive = {}

    def record_credential(value):
        if isinstance(value, bool) or value is None:
            return
        if isinstance(value, str) and len(value) >= 6 \
                and len(credential_values) < 256:
            credential_values.add(value)
        if value in credential_exact:
            return
        size = len(value) if isinstance(value, str) else 8
        if len(credential_exact) >= 8192 \
                or credential_exact_chars[0] + size > 1_000_000:
            credential_overflow[0] = True
            return
        credential_exact.add(value)
        credential_exact_chars[0] += size

    def collect_credentials(items):
        # (key, value) pairs of one row / wrapper sibling. Walk
        # containers so scalars under a credential key anywhere
        # inside count, including list items under the key
        # itself ({"password": ["hunter2secret"]} recorded
        # nothing before: the nested walk only knew keys inside
        # the list, of which there are none).
        budget = 20000
        stack = []
        for key, value in items:
            sensitive = key_sensitive.get(key)
            if sensitive is None:
                sensitive = key_sensitive[key] = \
                    _is_credential_name(key)
            # Plain scalar cells need no walk; containers may
            # hide a credential key inside at any depth.
            if sensitive or isinstance(value, (dict, list, tuple)):
                stack.append((value, sensitive))
        while stack:
            if budget <= 0:
                # Unwalked remainder could hide a credential
                # whose duplicate must not print as an example.
                credential_overflow[0] = True
                return
            budget -= 1
            value, sensitive = stack.pop()
            if isinstance(value, dict):
                children = [
                    (child, sensitive or _is_credential_name(key))
                    for key, child in value.items()]
            elif isinstance(value, (list, tuple)):
                children = [(child, sensitive) for child in value]
            elif sensitive:
                record_credential(value)
                continue
            else:
                continue
            if len(children) > budget:
                credential_overflow[0] = True
                children = children[:budget]
            stack.extend(children)

    # CSV rows all share the header's keys and hold only strings,
    # so which columns are credential-named is settled once:
    # collect_credentials re-walked every key of every row (dict
    # lookup + container test per cell) to record nothing on an
    # ordinary dataset. JSON/JSONL rows vary, so they keep the
    # general walk.
    csv_credential_keys = [None]

    def sink(row):
        if banned_norm:
            scan_value(row)
        # Credential-column cells: a duplicate in an innocent
        # column, a not_contains needle quoting the value, or
        # a parse failure quoting the row must not carry it.
        if fmt == "csv":
            keys = csv_credential_keys[0]
            if keys is None:
                keys = csv_credential_keys[0] = [
                    key for key in row
                    if _is_credential_name(key)]
            for key in keys:
                record_credential(row[key])
        else:
            collect_credentials(row.items())
        for key, value in row.items():
            if is_null(value):
                non_null.setdefault(key, 0)
                continue
            non_null[key] = non_null.get(key, 0) + 1
            if not column_types:
                continue
            typenames = typenames_cache.get(key)
            if typenames is None:
                found = set()
                if key in column_types:
                    found.add(column_types[key])
                found |= claimed_nfc.get(_nfc(key), set())
                # Cache the stat list itself beside its typename:
                # the setdefault chain re-hashed key+typename for
                # every cell of every row.
                typenames = typenames_cache[key] = tuple(
                    (typename,
                     type_stats.setdefault(key, {}).setdefault(
                         typename, [0, 0, None]))
                    for typename in found)
            for typename, stat in typenames:
                stat[0] += 1
                if not _value_matches_type(value, typename, fmt):
                    stat[1] += 1
                    if stat[2] is None:
                        stat[2] = value

    def extra_scan(sibling):
        scan_value(sibling)
        collect_credentials(sibling.items())

    row_count, columns, failures = _parse_data(
        fmt, text, sink, extra_scan=extra_scan)
    if banned_norm and len(banned_found) < len(banned_norm):
        # Column names themselves: the sink only sees them as row
        # keys, so a header-only CSV (or a column appearing in no
        # accepted row) never had its name scanned -- a forbidden
        # needle lookalike/ANSI-split in the header passed.
        for column in columns:
            scan_string(column)
            if len(banned_found) >= len(banned_norm):
                break
    # Exact credential forms (len >= 4) for masking duplicates
    # wherever dataset/claim text is quoted: evidence column
    # names, actual-column lists, claimed type names, mismatch
    # examples. The scrub set above caps at 256 values of 6+
    # chars, so a header naming the 300th password as a
    # substring ("note_<pw>_x") leaked in evidence columns
    # while failures (extra-form scrubbed) masked it.
    exact_forms, folded_forms = [], []
    for value in credential_exact:
        try:
            form = value if isinstance(value, str) else str(value)
        except ValueError:
            continue  # int past the str() digit limit
        if len(form) >= 4:
            exact_forms.append(form.lower())
            folded_forms.append(_forbidden_norm(form).lower())

    def _split_duplicate(raw):
        """A credential respelled with a splitter/lookalike
        inside it ("hunter2\\u200bsecret", fullwidth) as a
        substring of raw: literal scans miss it, the folded
        view does not."""
        if not folded_forms or raw.isascii() \
                and not _has_splitter(raw):
            return False
        folded = _forbidden_norm(raw).lower()
        lowered = raw.lower()
        return any(form and form in folded
                   and literal not in lowered
                   for form, literal
                   in zip(folded_forms, exact_forms))

    def _form_prefix_suffix(text):
        """Text ends with a >=8-char prefix of a credential
        form: a truncation cut left a usable partial secret."""
        if not exact_forms or len(text) < 8:
            return False
        suffixes = tuple(text[-k:] for k in range(
            8, min(len(text), 200) + 1))
        return any(len(form) > 8 and form.startswith(suffixes)
                   for form in exact_forms)

    def mask_exact_name(raw, shown):
        if shown == "***":
            return shown
        if exact_forms and _split_duplicate(raw):
            return "***"
        lowered, masked = shown.lower(), shown
        for form in exact_forms:
            if form in lowered:
                masked = re.sub(re.escape(form), "***", masked,
                                flags=re.IGNORECASE)
                lowered = masked.lower()
        if masked == shown and exact_forms \
                and "...<+" in shown and _form_prefix_suffix(
                    shown.split("...<+")[0]):
            return "***"
        if len(raw) > 512:
            # Shown name masked a 512-char window; state the
            # real truncation size past the 200-char cap.
            masked = re.sub(r"\.\.\.<\+\d+ chars>$",
                            f"...<+{len(raw) - 200} chars>",
                            masked)
        return masked

    def _shown_key(name):
        return " ".join(_lookalike_fold(_nfc(name)).split())

    def dedupe_shown(shown, used, counts):
        base = _shown_key(shown)
        if base in used:
            # Suffixes count per base, not per spelling:
            # "id", "id ", " id" must not yield both "id #2"
            # and " id#2" for two different twins.
            suffix = counts.get(base, 1) + 1
            while _shown_key(f"{shown}#{suffix}") in used:
                suffix += 1
            counts[base] = suffix
            shown = f"{shown}#{suffix}"
        used.add(_shown_key(shown))
        return shown

    shown_pairs = []
    used_names, name_counts = set(), {}
    for column in columns[:100]:
        # A column named exactly a credential value is that
        # value, whatever the scrub set's cap/length floor did.
        # A secret-shaped name masks before the length cap, so
        # truncation cannot leave a usable token prefix; dedupe
        # below then suffixes two masked twins apart.
        shown = "***" if column in credential_exact else \
            mask_exact_name(column, _evidence_column_name(
                _mask_secret_shaped_text(column[:512])))
        # Dedupe on the lookalike-folded form: composed and
        # decomposed spellings of one name render identically,
        # and so do homoglyph/fullwidth twins ("id" beside a
        # Cyrillic-i "id"), so the receipt must not list what
        # looks like the same column twice with no way to tell
        # their null counts apart. Whitespace twins too: "id"
        # beside "id " / " id" / "a  b" beside "a b" differ
        # only where a reader cannot reliably see it.
        shown = dedupe_shown(shown, used_names, name_counts)
        shown_pairs.append((column, shown))
    evidence.update({
        "rows": row_count,
        "columns": [shown for _column, shown in shown_pairs],
        "column_count": len(columns),
        "null_counts": {shown: row_count - non_null.get(column, 0)
                        for column, shown in shown_pairs},
        # Sink may have counted rows a later CSV parse error
        # discarded (columns == [] then); never report a
        # negative or phantom total for a failed parse.
        "null_total": (row_count * len(columns)
                       - sum(non_null.get(c, 0) for c in columns))
        if columns else 0,
    })
    if len(columns) > len(shown_pairs):
        evidence["columns_truncated"] = len(columns) - len(shown_pairs)
    min_rows = check.get("min_rows", 1)
    evidence["min_rows"] = min_rows
    parse_truncated = any(
        f.endswith("row/column counts are lower bounds")
        for f in failures)
    if parse_truncated:
        evidence["parse_truncated"] = True
    else:
        # Canonical (NFC) column matching: exact spelling wins, a
        # unique canonical match proves the claim, and two actual
        # columns that canonicalize alike make a non-exact claim
        # ambiguous instead of silently picking one. CSV headers
        # are stripped at parse, so a CSV claim copied verbatim
        # from the header (" id ") is stripped the same way;
        # JSON keys are exact, spaces included.
        column_set = set(columns)
        canonical = {}
        for column in columns:
            canonical.setdefault(_nfc(column), []).append(column)

        def resolve(column):
            if fmt == "csv" and isinstance(column, str):
                column = column.strip()
            if column in column_set:
                return column
            if isinstance(column, str):
                matches = canonical.get(_nfc(column), [])
                if len(matches) == 1:
                    return matches[0]
            return None

        # Actual-column lists mask secret-shaped names before
        # repr truncation (a token starting near the cut would
        # otherwise leave a usable prefix); only the names --
        # resolve() still sees the real ones. Bounded and lazy:
        # _short_repr shows at most 8 items, so masking every
        # name of a 60k-column header (seconds, on a passing
        # check too) bought nothing the receipt could print.
        actual_shown_cache = []

        def actual_shown():
            if not actual_shown_cache:
                parts, size = [], 2
                for column in columns[:8]:
                    masked = _mask_secret_shaped_text(column[:512])
                    part = _short_repr(mask_exact_name(
                        column, masked[:256]
                        + ("...<+" if len(masked) > 256 else "")), 60)
                    parts.append(part)
                    size += len(part) + 2
                    if size > 200:
                        break
                more = (f", ...<+{len(columns) - len(parts)} "
                        f"items>"
                        if len(columns) > len(parts) else "")
                actual_shown_cache.append(
                    "[" + ", ".join(parts) + more + "]")
            return actual_shown_cache[0]
        assertions = []
        if row_count < min_rows:
            assertions.append(f"data has {row_count} row(s), "
                              f"want min_rows {min_rows}")
        claimed_actual = {}
        for column in check.get("columns") or []:
            actual = resolve(column)
            if actual is None:
                assertions.append(
                    f"missing column {_short_repr(column)}; "
                    f"actual columns: {actual_shown()}")
            elif actual in claimed_actual:
                # Two claimed names resolving to one actual column
                # (composed + decomposed, or "id" + " id " in CSV)
                # assert two columns; a one-column dataset proved
                # both. Distinct claimed columns must be distinct
                # actual columns -- a dataset really carrying both
                # twins resolves each exactly and still passes.
                assertions.append(
                    f"columns {_short_repr(claimed_actual[actual])} "
                    f"and {_short_repr(column)} resolve to the "
                    f"same column {_short_repr(actual)}; claimed "
                    f"columns must be distinct")
            else:
                claimed_actual[actual] = column
        claimed_null_actual = {}
        for column in check.get("no_nulls_in") or []:
            actual = resolve(column)
            # Distinct-resolution guard, same as columns: NFC
            # twins naming one actual column are a duplicate
            # assertion, not a two-column proof. Failing keeps
            # proof counting honest across all column fields.
            if actual is not None and \
                    actual in claimed_null_actual:
                assertions.append(
                    f"no_nulls_in columns "
                    f"{_short_repr(claimed_null_actual[actual])} "
                    f"and {_short_repr(column)} resolve to the "
                    f"same column {_short_repr(actual)}; claimed "
                    f"columns must be distinct")
                continue
            if actual is not None:
                claimed_null_actual[actual] = column
            if actual is None:
                assertions.append(
                    f"no_nulls_in column {_short_repr(column)} not "
                    f"in data; actual columns: "
                    f"{actual_shown()}")
            else:
                nulls = row_count - non_null.get(actual, 0)
                if nulls:
                    assertions.append(
                        f"column {_short_repr(column)} has "
                        f"{nulls} null(s) of "
                        f"{row_count} rows, want none")
        if column_types:
            # Evidence copies are bounded like the column
            # listing: a claim naming 20,000 column_types (or
            # one 100KB name) duplicated all of it into the
            # receipt, the exact blowup the assertion cap
            # exists to prevent. First 100, names escaped/
            # length-bounded, truncation counted.
            shown_types = {}
            used_type_names, type_name_counts = set(), {}
            mismatches = {}
            mismatches_total = 0

            def mask_exact(value, depth=0):
                if isinstance(value, bool):
                    return value
                if isinstance(value, (str, int, float)) \
                        and value in credential_exact:
                    return "***"
                if depth > 55:
                    return value
                if isinstance(value, dict):
                    return {key: mask_exact(item, depth + 1)
                            for key, item in value.items()}
                if isinstance(value, (list, tuple)):
                    return [mask_exact(item, depth + 1)
                            for item in value]
                return value

            def mask_shaped_windowed(value, depth=0):
                # Example repr shows 80 chars; masking a huge
                # cell (or nested string) whole hung in the
                # shaped scan (a 200KB hex field never
                # finished). A 512-char window covers every
                # shape that can reach the shown cut.
                if isinstance(value, str):
                    return _mask_secret_shaped_text(value[:512])
                if depth > 55:
                    return value
                if isinstance(value, dict):
                    return {mask_shaped_windowed(key, depth + 1)
                            if isinstance(key, str) else key:
                            mask_shaped_windowed(item, depth + 1)
                            for key, item in value.items()}
                if isinstance(value, (list, tuple)):
                    return [mask_shaped_windowed(item, depth + 1)
                            for item in value]
                return value

            claimed_type_actual = {}
            for column, typename in column_types.items():
                shown_name = None
                if len(shown_types) < 100:
                    shown_name = "***" if \
                        column in credential_exact else \
                        mask_exact_name(
                            column, _evidence_column_name(
                                _mask_secret_shaped_text(column[:512])))
                    shown_name = dedupe_shown(
                        shown_name, used_type_names,
                        type_name_counts)
                    shown_types[shown_name] = typename
                actual = resolve(column)
                # Distinct-resolution guard, same as columns:
                # NFC twins over one actual column (even with
                # different type assertions) are duplicate/
                # ambiguous claims, not a two-column proof.
                if actual is not None and \
                        actual in claimed_type_actual:
                    assertions.append(
                        f"column_types columns "
                        f"{_short_repr(claimed_type_actual[actual])} "
                        f"and {_short_repr(column)} resolve to "
                        f"the same column {_short_repr(actual)}; "
                        f"claimed columns must be distinct")
                    continue
                if actual is not None:
                    claimed_type_actual[actual] = column
                if actual is None:
                    assertions.append(
                        f"column_types column "
                        f"{_short_repr(column)} not in data; actual "
                        f"columns: {actual_shown()}")
                    continue
                checked, bad, first_bad = type_stats.get(
                    actual, {}).get(typename, [0, 0, None])
                mismatches_total += 1
                if shown_name is not None:
                    mismatches[shown_name] = bad
                if bad:
                    # The example cell under a credential-named
                    # column is the secret itself, not an example
                    # -- whatever its type: a nested {"x": secret},
                    # a list, or a numeric PIN leaked verbatim
                    # when only strings were masked.
                    # A non-credential column can still carry a
                    # nested credential ({"config": {"pwd": ...}}):
                    # mask credential-named values inside the
                    # example instead of printing it raw. An
                    # exact duplicate of a credential scalar
                    # (short/numeric/list-item/wrapper-sibling,
                    # or past the scrub set's 256 cap) masks
                    # too; past the exact cap no example can be
                    # proven innocent, so it masks whole.
                    if _is_credential_name(column) \
                            or _is_credential_name(actual) \
                            or credential_overflow[0]:
                        shown_text = "***"
                    else:
                        # Secret-shaped substrings mask before
                        # repr truncation too: an innocent column
                        # holding ghp_.../a DSN/JWT printed it
                        # verbatim, and a token starting near the
                        # 80-char cut would leave a usable prefix.
                        shown_bad = mask_shaped_windowed(mask_exact(
                            _mask_credential_values(first_bad)))
                        shown_text = _short_repr(shown_bad, 80)
                        if isinstance(first_bad, str) \
                                and len(first_bad) > 512:
                            # Masking windowed the cell; state
                            # the real truncation size.
                            if "...<+" in shown_text:
                                shown_text = re.sub(
                                    r"\.\.\.<\+\d+ chars>$",
                                    f"...<+{len(first_bad) - 80} "
                                    f"chars>", shown_text)
                            else:
                                shown_text += (
                                    f"...<+{len(first_bad) - 512} "
                                    f"more chars>")
                        # Substring duplicate ("xx<secret>xx"):
                        # only examples surviving the assertion
                        # cap are ever shown, so only they pay
                        # the scan over exact credential forms.
                        if exact_forms and len(assertions) \
                                < _PARSE_SHOWN:
                            lowered = shown_text.lower()
                            for form in exact_forms:
                                if form in lowered:
                                    shown_text = re.sub(
                                        re.escape(form), "***",
                                        shown_text,
                                        flags=re.IGNORECASE)
                                    lowered = shown_text.lower()
                            # Splitter/lookalike respelling of a
                            # credential duplicate, or a partial
                            # credential straddling the repr cut:
                            # fragments reconstruct it, so the
                            # example masks whole.
                            if isinstance(first_bad, str) \
                                    and _split_duplicate(first_bad):
                                shown_text = "***"
                            elif "...<+" in shown_text \
                                    and _form_prefix_suffix(
                                        shown_text.split(
                                            "...<+")[0].rstrip(
                                                "'\"")):
                                shown_text = "***"
                    assertions.append(
                        f"column {_short_repr(column)} has {bad} "
                        f"value(s) that are not {typename} (first: "
                        f"{shown_text}) of {checked} "
                        f"non-null rows")
                elif not checked:
                    assertions.append(
                        f"column {_short_repr(column)} has no "
                        f"non-null values; type {typename} is "
                        f"unproven")
            evidence["column_types"] = shown_types
            if len(column_types) > len(shown_types):
                evidence["column_types_truncated"] = \
                    len(column_types) - len(shown_types)
            evidence["type_mismatches"] = mismatches
            if mismatches_total > len(mismatches):
                evidence["type_mismatches_truncated"] = \
                    mismatches_total - len(mismatches)
        if len(assertions) > _PARSE_SHOWN:
            assertions = assertions[:_PARSE_SHOWN] + [
                f"... and {len(assertions) - _PARSE_SHOWN} more "
                f"data assertion failure(s)"]
        failures += assertions
    # Raw text too (CSV header/comments the row sink never sees),
    # deduped against the parsed-value hits.
    gate = _contains_failures(
        text, {"not_contains": check.get("not_contains")}, "data")
    gate += [f"data contains forbidden {_short_repr(needle)}"
             for needle in banned if needle in banned_found]
    failures += [f for f in dict.fromkeys(gate) if f not in failures]
    copied = _copy_evidence(path, bundle_dir, "data")
    if copied:
        evidence["bundle_copy"] = copied
    data_secrets = sorted(credential_values)
    if data_secrets:
        evidence = {
            key: value if key in ("path", "resolved_path",
                                  "bundle_copy", "sha256")
            else _scrub_obj_secret_values(value, data_secrets)
            for key, value in evidence.items()}
        failures = [_scrub_secret_values(f, data_secrets)
                    for f in failures]
    # Exact credential forms the scrub set never held (short,
    # numeric, or past its 256 cap) can still ride a failure
    # verbatim -- an actual-columns list quoting a column named
    # the 300th password, a missing-column claim naming a PIN.
    # Long forms scrub as substrings; short ones only as the
    # quoted repr a failure would carry, so ordinary words a
    # short password happens to equal stay readable elsewhere.
    extra_forms = []
    for value in credential_exact:
        if isinstance(value, str) and value in credential_values:
            continue
        try:
            form = value if isinstance(value, str) else str(value)
        except ValueError:
            continue
        if len(form) >= 6:
            extra_forms.append((form.lower(), "***"))
        elif len(form) >= 4:
            extra_forms.append((f"'{form.lower()}'", "'***'"))
    if extra_forms and failures:
        scrubbed = []
        for failure in failures:
            lowered = failure.lower()
            for form, replacement in extra_forms:
                if form in lowered:
                    failure = re.sub(re.escape(form), replacement,
                                     failure, flags=re.IGNORECASE)
                    lowered = failure.lower()
            scrubbed.append(failure)
        failures = scrubbed
    # Backstop for every other failure quoting dataset or claim
    # text (a forbidden needle that is itself a token, a claimed
    # column named one, a parse error quoting a header): the
    # shaped forms above mask wherever they ride.
    failures = [_mask_secret_shaped_text(f) for f in failures]
    return evidence, failures
