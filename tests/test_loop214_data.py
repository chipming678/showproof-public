"""Loop-214 adversarial tests: data check round 9.

Bugs exposed and fixed here: secret-shaped masking missed
compound assignment labels (``client_secret=``, ``refresh_token=``,
``pwd=``, ``AccountKey=``, ``Authorization: Token ...``),
telegram/Discord/xapp token shapes, PGP private-key headers and
token-in-username userinfo; a token split by a zero-width/ANSI/
space/newline splitter or respelled fullwidth rendered as the
token while the literal scan saw fragments; PII shapes (SSN,
Luhn-valid payment card, email, IBAN) rode the type-mismatch
example and evidence column names verbatim. Scaffold distinct
rows were syntactic, so 50 respelled copies of one record
(leading zeros, trailing spaces, case flips, 1 vs 1.0, null
spellings) PASSed every scaffolded check on a gutted dataset --
distinct is canonical now, shared verbatim with the recount.
A semicolon/tab/pipe-delimited file renamed .csv scaffolded a
one-literal-column PASS; scaffolding refuses it. A PII-shaped
column name / JSON string pin no longer copies into the claim.

Pins: ordinary prose (``author=``, ``tokenizer=``, ``secret
recipe``), a Luhn-failing card number, an unissued-area SSN and
a long order id stay readable; a genuine one-column text CSV
with varying semicolons still scaffolds; UTF-32/16 BOMs parse,
double BOM / latin-1 / overlong UTF-8 fail, duplicate JSON keys
and truncated final lines fail, week dates prove ``date`` while
ordinal dates do not.

Run: pytest tests/test_loop214_data.py OR
     python3 tests/test_loop214_data.py
"""
import json
import os
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import _value_matches_type, run_check  # noqa: E402
from showproof.report import (  # noqa: E402
    github_summary_md, json_report, junit_xml, markdown_receipt,
    sarif_json, terminal_verdict, write_bundle)
from showproof.scaffold import (  # noqa: E402
    ScaffoldError, scaffold_from_artifact)

CANARY = "ZQXWcanary98765"


def _tmp():
    return tempfile.mkdtemp(prefix="showproof-loop214-data-")


def _write(directory, name, data):
    path = os.path.join(directory, name)
    with open(path, "wb") as fh:
        fh.write(data if isinstance(data, bytes) else data.encode())
    return path


def _run(directory, name, **kw):
    return run_check({"type": "data", "path": name, **kw},
                     base_dir=directory)


def _blob(result):
    return json.dumps(result.evidence, default=str) + \
        " ".join(result.failures)


# ------------------------------------------------- secret shapes --

def test_compound_label_and_new_token_shapes_mask():
    d = _tmp()
    values = [
        f"client_secret={CANARY}",
        f"refresh_token={CANARY}",
        f"pwd={CANARY}",
        f"AccountKey={CANARY}FFFFFFFFFFFFFFFFFFFF==",
        f"Authorization: Token {CANARY}",
        f"https://{CANARY}@host.example/file",
        f"123456789:AA{CANARY}CCCCCCCCCCCCCCCCCC",
        f"xapp-1-{CANARY}EEEEEEEEEEEEEEE",
        f"xoxe.xoxp-1-{CANARY}DDDDDDDDDDDDDDD",
        f"mfa.{CANARY}" + "J" * 60,
        "-----BEGIN " + "PGP PRIVATE KEY BLOCK-----",
    ]
    for i, value in enumerate(values):
        _write(d, f"s{i}.csv", f'note\n"{value}"\n')
        result = _run(d, f"s{i}.csv", column_types={"note": "int"})
        assert not result.passed, value
        assert CANARY not in _blob(result), (value, result.failures)
        assert "***" in result.failures[0], result.failures


def test_splitter_and_lookalike_tokens_mask():
    d = _tmp()
    token = "ghp_" + "A" * 36
    values = [
        token[:10] + "\u200b" + token[10:],      # zero-width split
        token[:10] + "\x1b[31m" + token[10:],    # ANSI colour split
        token[:10] + " " + token[10:],           # space split
        token[:10] + "\n" + token[10:],          # embedded newline
        "ｇｈｐ_" + "A" * 36,                    # fullwidth respelling
        "ghp_" + "A" * 10 + "\u0301" + "A" * 26,  # combining mark
    ]
    for i, value in enumerate(values):
        _write(d, f"t{i}.csv", f'note\n"{value}"\n')
        result = _run(d, f"t{i}.csv", column_types={"note": "int"})
        assert not result.passed, repr(value)
        # No usable fragment: neither half of the token survives.
        assert "A" * 20 not in _blob(result), result.failures
        assert "***" in result.failures[0], result.failures
    # A split token as a column name masks in evidence too.
    _write(d, "col.csv", f"{token[:10]}\u200b{token[10:]},id\nx,1\n")
    result = _run(d, "col.csv", columns=["id"])
    assert result.passed, result.failures
    assert "A" * 20 not in _blob(result), result.evidence
    assert result.evidence["columns"] == ["***", "id"]


def test_pii_shapes_mask():
    d = _tmp()
    cases = [
        ("123-45-6789", "***-**-6789"),
        ("4111-1111-1111-1111", "***1111"),
        ("378282246310005", "***0005"),
        ("alice@example.com", "a***@example.com"),
        ("GB29 NWBK 6016 1331 9268 19", "GB**6819"),
    ]
    for i, (value, masked) in enumerate(cases):
        _write(d, f"p{i}.csv", f"note\n{value}\n")
        result = _run(d, f"p{i}.csv", column_types={"note": "date"})
        assert not result.passed, value
        assert value not in _blob(result), (value, result.failures)
        assert masked in result.failures[0], result.failures
    # PII as a column name masks in passing evidence.
    _write(d, "col.csv", "123-45-6789,id\nx,1\n")
    result = _run(d, "col.csv", columns=["id"])
    assert result.passed, result.failures
    assert "123-45-6789" not in _blob(result)
    assert result.evidence["columns"] == ["***-**-6789", "id"]


def test_prose_and_non_pii_numbers_stay_readable():
    d = _tmp()
    values = [
        "author=banana123", "tokenizer=banana123",
        "secretary=banana123", "passwordless=banana123",
        "secret recipe for soup", "task-list management dashboard",
        "4111-1111-1111-1112",      # Luhn fails: not a card
        "900-12-3456",              # unissued SSN area
        "order 1234567890123 shipped",
    ]
    for i, value in enumerate(values):
        _write(d, f"o{i}.csv", f'note\n"{value}"\n')
        result = _run(d, f"o{i}.csv", column_types={"note": "int"})
        assert not result.passed, value
        assert value in result.failures[0], (value, result.failures)


def test_masked_on_every_receipt_surface():
    d = _tmp()
    secret = "ghp_" + "A" * 6 + "\u200b" + "B" * 30
    _write(d, "s.csv", f'note\n"{secret}"\n123-45-6789\n')
    result = _run(d, "s.csv", column_types={"note": "int"})
    assert not result.passed
    claim = {"task": "ship it", "checks": [{"type": "data"}]}
    rendered = {"type": "data", "name": "dataset", "status": "fail",
                "detail": "; ".join(result.failures),
                "evidence": result.evidence}
    bundle = os.path.join(d, "bundle")
    write_bundle(claim, [dict(rendered)], bundle)
    surfaces = {
        "terminal": terminal_verdict(claim, [dict(rendered)]),
        "json": json_report(claim, [dict(rendered)]),
        "markdown": markdown_receipt(claim, [dict(rendered)]),
        "github": github_summary_md(claim, [dict(rendered)]),
        "junit": junit_xml(claim, [dict(rendered)]),
        "sarif": sarif_json(claim, [dict(rendered)]),
        "bundle_html": open(os.path.join(
            bundle, "index.html")).read(),
        "bundle_receipt": open(os.path.join(
            bundle, "receipt.json")).read(),
        "bundle_md": open(os.path.join(bundle, "receipt.md")).read(),
    }
    for label, text in surfaces.items():
        assert "B" * 20 not in text, label
        assert "123-45-6789" not in text, label


# ------------------------------------------------------ scaffold --

def _scaffold_and_run(directory, name, content, gutted=None):
    path = _write(directory, name, content)
    claim = scaffold_from_artifact(path, task="t")
    # Scaffolded paths are relative to the cwd at scaffold time.
    base = os.getcwd()
    own = [run_check(check, base_dir=base).passed
           for check in claim["checks"]]
    assert all(own), (name, own)
    if gutted is not None:
        _write(directory, name, gutted)
        after = [(check["type"],
                  run_check(check, base_dir=base).passed)
                 for check in claim["checks"]]
        assert not all(passed for _type, passed in after), \
            (name, after)
        return after
    return own


def test_scaffold_respelled_copies_fail_distinct_floor():
    d = _tmp()
    # CSV: leading zeros + trailing spaces + case flips.
    _scaffold_and_run(
        d, "people.csv",
        "id,name\n" + "\n".join(
            f"{i},person{i}" for i in range(1, 51)) + "\n",
        gutted="id,name\n" + "\n".join(
            f"{'0' * i}1,{'PERSON1' if i % 2 else 'person1 '}"
            for i in range(50)) + "\n")
    # JSON: trailing-space / case respellings of one record.
    _scaffold_and_run(
        d, "people.json",
        json.dumps([{"id": i, "name": f"person{i}"}
                    for i in range(1, 51)]),
        gutted=json.dumps([{"id": 1, "name": "person1" + " " * i}
                           for i in range(50)]))
    # JSONL: null-spelling respellings of one record.
    _scaffold_and_run(
        d, "x.jsonl",
        "\n".join(json.dumps(
            {"id": i, "note": f"n{i}" if i % 2 else None})
            for i in range(1, 51)) + "\n",
        gutted="\n".join(json.dumps({"id": 1, "note": value})
                         for value in
                         [None, "", "null", "NA", "none"] * 10) + "\n")


def test_scaffold_delimiter_lie_refused():
    d = _tmp()
    for name, content, label in [
            ("semi.csv", "id;name\n1;bob\n2;ann\n", "semicolon"),
            ("tabs.csv", "id\tname\n1\tbob\n2\tann\n", "tab"),
            ("pipe.csv", "id|name\n1|bob\n2|ann\n", "pipe")]:
        path = _write(d, name, content)
        try:
            scaffold_from_artifact(path, task="t")
        except ScaffoldError as exc:
            assert label in str(exc), exc
        else:
            raise AssertionError(f"{name} scaffolded")
    # Genuine one-column text (varying semicolons) still scaffolds
    # and passes its own claim; the data check itself still
    # honestly proves a hand-claimed literal column.
    _scaffold_and_run(
        d, "notes.csv",
        "note\nhello; world again\nfoo; bar baz; qux\n")
    _write(d, "semi.csv", "id;name\n1;bob\n")
    assert _run(d, "semi.csv", columns=["id;name"]).passed
    assert not _run(d, "semi.csv", columns=["id"]).passed


def test_scaffold_pii_not_copied_into_claim():
    d = _tmp()
    path = _write(d, "pii.csv", "123-45-6789,name\nx,bob\n")
    try:
        scaffold_from_artifact(path, task="t")
    except ScaffoldError:
        pass
    else:
        raise AssertionError("PII column name scaffolded")
    path = _write(d, "cfg.json", json.dumps(
        {"email": "alice@example.com", "region": "eu-west",
         "count": 3}))
    claim = scaffold_from_artifact(path, task="t")
    assert "alice@example.com" not in json.dumps(claim)
    pinned = [check.get("equals") for check in claim["checks"]
              if check["type"] == "json"]
    assert "eu-west" in pinned and 3 in pinned, pinned


# ---------------------------------------------------------- pins --

def test_encoding_and_truncation_pins():
    d = _tmp()
    for name, data in [
            ("u32.csv", "id,name\n1,bob\n".encode("utf-32")),
            ("u16.csv", "id,name\n1,bob\n".encode("utf-16"))]:
        _write(d, name, data)
        assert _run(d, name, columns=["id", "name"]).passed, name
    for name, data in [
            ("bom2.csv", b"\xef\xbb\xbf\xef\xbb\xbfid\n1\n"),
            ("latin.csv", "id,name\n1,café\n".encode("latin-1")),
            ("over.csv", b"id\n\xc0\xaf\n")]:
        _write(d, name, data)
        assert not _run(d, name, columns=["id"]).passed, name
    _write(d, "dup.json", '[{"id":1,"id":2}]')
    assert not _run(d, "dup.json", columns=["id"]).passed
    _write(d, "dup.jsonl", '{"id":1,"id":2}\n')
    assert not _run(d, "dup.jsonl", columns=["id"]).passed
    _write(d, "trunc.jsonl", '{"id":1}\n{"id":2')
    assert not _run(d, "trunc.jsonl", min_rows=2).passed
    _write(d, "trunc.csv", 'id,name\n1,"bob')
    assert not _run(d, "trunc.csv", min_rows=1).passed


def test_date_shape_pins():
    assert _value_matches_type("2026-W01-1", "date", "csv")
    assert _value_matches_type(
        "2026-01-02T10:00:00.123456789", "date", "csv")
    assert not _value_matches_type("2026-001", "date", "csv")
    assert not _value_matches_type(
        "2026-01-02T10:00:00+00:00[UTC]", "date", "csv")


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL {name}: {exc}")
        except Exception as exc:
            failed += 1
            print(f"ERROR {name}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
