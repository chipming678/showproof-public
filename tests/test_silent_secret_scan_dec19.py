"""Silent secret/PII scan (dec19 worker2): every run_checks scans
the claim file and referenced text evidence with no new command,
flag, or check type. Credentials FAIL as one extra result,
personal data WARNs on a passing result, clean files add no
result, and no finding ever carries the value.

Calibration is pinned both ways: honest fixtures (env lookups,
placeholders, example emails, hashes, prose) stay silent, fake
secrets are caught, validated PII warns without failing.
"""
import json

from showproof.checks import run_checks
from showproof.claim import load_claim, parse_claim
from showproof.cli import _normalize
from showproof.report import compact_verdict, json_report, \
    terminal_verdict
from showproof.secretscan import scan_claim, scan_text

FAKE_TOKEN = "ghp_" + "A1b2" * 9
FAKE_KEY = "abcd1234" + "efgh5678"


def _write_claim(tmp_path, evidence_text, check_extra=None,
                 claim_extra=None):
    (tmp_path / "out.txt").write_text(evidence_text)
    check = {"type": "file", "name": "output exists",
             "path": "out.txt", "min_bytes": 10,
             "contains": "hello world"}
    check.update(check_extra or {})
    claim = {"task": "produce output", "claim": "output is real",
             "checks": [check]}
    claim.update(claim_extra or {})
    path = tmp_path / "claim.json"
    path.write_text(json.dumps(claim, indent=2))
    return load_claim(str(path)), claim


def _scan_result(results):
    found = [r for r in results if r.type == "secret-scan"]
    assert len(found) <= 1
    return found[0] if found else None


def test_honest_claim_and_evidence_add_no_result(tmp_path):
    claim, _ = _write_claim(
        tmp_path,
        "hello world\napi_key = os.environ['API_KEY']\n"
        "contact ada@example.com\nsha256: " + "a1" * 32 + "\n")
    results = run_checks(claim)
    assert [r.passed for r in results] == [True]
    assert _scan_result(results) is None


def test_secret_in_evidence_fails_without_printing_it(tmp_path):
    claim, claim_dict = _write_claim(
        tmp_path, f"hello world\nkey {FAKE_TOKEN}\n")
    results = run_checks(claim)
    scan = _scan_result(results)
    assert scan is not None and not scan.passed
    assert scan.evidence["findings"][0]["category"] == "known-token"
    assert scan.evidence["findings"][0]["source"] == "out.txt"
    assert scan.evidence["findings"][0]["lines"] == [2]
    normalized = [_normalize(r) for r in results]
    for surface in (repr(results), terminal_verdict(
            claim_dict, normalized),
            json_report(claim_dict, normalized),
            compact_verdict(claim_dict, normalized)):
        assert FAKE_TOKEN not in surface


def test_secret_in_claim_file_fails(tmp_path):
    claim, _ = _write_claim(
        tmp_path, "hello world, honest evidence here\n",
        claim_extra={"task": f"deploy with api_key={FAKE_KEY}"})
    results = run_checks(claim)
    scan = _scan_result(results)
    assert scan is not None and not scan.passed
    assert FAKE_KEY not in repr(results)


def test_pii_in_evidence_warns_but_passes(tmp_path):
    claim, claim_dict = _write_claim(
        tmp_path,
        "hello world\ncontact ada.lovelace@realmail.com\n")
    results = run_checks(claim)
    scan = _scan_result(results)
    assert scan is not None and scan.passed
    assert scan.warnings and "email" in scan.warnings[0]
    assert "ada.lovelace" not in repr(results)
    normalized = [_normalize(r) for r in results]
    assert normalized[-1]["detail"].startswith("warning: ")
    assert "[warn]" in compact_verdict(claim_dict, normalized)
    assert "warning:" in terminal_verdict(claim_dict, normalized)


def test_inline_claim_is_scanned():
    claim = parse_claim({
        "task": "t", "claim": "c",
        "checks": [{"type": "command", "name": "run",
                    "command": "true",
                    "env": {"API_KEY": FAKE_KEY}}]})
    results = run_checks(claim, no_commands=True)
    scan = _scan_result(results)
    assert scan is not None and not scan.passed
    assert scan.evidence["findings"][0]["source"] == "<claim>"


def test_binary_evidence_is_skipped(tmp_path):
    blob = tmp_path / "shot.png"
    blob.write_bytes(b"\x89PNG\x00\x01" + FAKE_TOKEN.encode())
    claim = parse_claim({
        "task": "t", "claim": "c",
        "checks": [{"type": "file", "name": "shot",
                    "path": "shot.png", "min_bytes": 5}]},
        source="claim.json")
    claim.base_dir = str(tmp_path)
    results = run_checks(claim)
    assert _scan_result(results) is None


def test_scan_is_deterministic_regardless_of_check_order(tmp_path):
    (tmp_path / "a.txt").write_text(f"key {FAKE_TOKEN}\n")
    (tmp_path / "b.txt").write_text("mail ada@realmail.com\n")
    checks = [{"type": "file", "path": "a.txt"},
              {"type": "file", "path": "b.txt"}]
    claim = parse_claim({"task": "t", "claim": "c",
                         "checks": checks})
    claim.base_dir = str(tmp_path)
    first = scan_claim(claim, checks, str(tmp_path))
    second = scan_claim(claim, list(reversed(checks)),
                        str(tmp_path))
    assert first == second
    assert [f["source"] for f in first["findings"]] == \
        ["a.txt", "b.txt"]


def test_oversized_evidence_warns_truncated(tmp_path, monkeypatch):
    import showproof.secretscan as secretscan
    monkeypatch.setattr(secretscan, "_MAX_SCAN_BYTES", 64)
    claim, _ = _write_claim(tmp_path, "hello world " * 100)
    results = run_checks(claim)
    scan = _scan_result(results)
    assert scan is not None and scan.passed
    assert any("size cap" in w for w in scan.warnings)


HONEST = [
    "api_key = os.environ['API_KEY']",
    "API_KEY=${API_KEY}",
    "password: required",
    "the secretary tokenized the passwordless login",
    "contact ada@example.com or bob@test.invalid",
    "sha256: " + "a1" * 32,
    "order 1234567890123 total 42",
    "postgres://app:changeme@localhost:5432/db",
    "token = response.json()['token']",
    "secret = get_secret('prod')",
    "password_file = /etc/app/password.txt",
    "api_key_env = PROD_API_KEY",
    "Authorization: Bearer <your-token-here>",
    "call +1 555-0100 for the demo",
    "monkey = abc12345678",
    "max_item = max(items, key=lambda x: x[1])",
    "xs.sort(key=lambda x: -x)",
    "sorted(rows, key=lambda r: r[0], reverse=True)",
    "sorted(xs, key=canon_keys.__getitem__)",
    "sorted(xs, key=itemgetter(1))",
    "# private agreement\\n_canon_key_cache = {}\\n"
    "_canon_order_cache = {}",
    "REPLACE_ME api_key: REPLACE_ME",
    "labels such as client_secret=… / api_key=… are masked",
    "scrubs secrets (Bearer/Basic/Token/ApiKey tokens)",
    "token $GITHUB_TOKEN is read from the environment",
    # Scheme word + prose is not a credential (the scaffold
    # recount script's canon comments tripped this in CI
    # round 2: "basic YYYYMMDD" / "basic times/offsets").
    "basic YYYYMMDD, week dates",
    "basic times/offsets, any fractional digits",
    "basic authentication is enabled",
    "token authentication",
    "the basic configuration file",
]

FAKE_SECRETS = [
    "key " + FAKE_TOKEN,
    "sk-live-" + "a1B2" * 8,
    "AKIA" + "A1B2C3D4E5F6G7H8",
    "-----BEGIN " + "RSA PRIVATE KEY-----",
    f"api_key = '{FAKE_KEY}'",
    f'{{"API_KEY": "{FAKE_KEY}"}}',
    "password: hunter2hunter",
    "postgres://app:s3cr3tPass99@db.prod.internal:5432/db",
    "Authorization: Bearer abcdef1234567890XYZ",
    f"https://api.example.com/x?api_key={FAKE_KEY}",
    f"the api key is {FAKE_KEY}",
    f"api_key\n{FAKE_KEY}",
    "Basic dXNlcjpwYXNzd29yZA==",
    "Basic dXNl cjp wYXNz",
    "Token abcdef123456",
]

PII = [
    "contact ada.lovelace@realmail.com",
    # Not the canonical published examples (4242..., 123-45-6789,
    # GB29...): those are example values, silent like
    # example.com / 555 numbers (see the Dec 20 FP hunt tests).
    "card 4539 1488 0343 6467",
    "ssn 234-56-7890",
    "iban DE44 5001 0517 5407 3249 31",
    "phone: +62 812-3456-7890",
]


def test_calibration_honest_fixtures_pass():
    for text in HONEST:
        assert scan_text(text, "f.txt") == [], text


def test_calibration_fake_secrets_caught():
    for text in FAKE_SECRETS:
        findings = scan_text(text, "f.txt")
        assert any(f["severity"] == "fail" for f in findings), text
        assert FAKE_KEY not in repr(findings)
        assert FAKE_TOKEN not in repr(findings)


def test_calibration_pii_warns_only():
    for text in PII:
        findings = scan_text(text, "f.txt")
        assert findings, text
        assert all(f["severity"] == "warn" for f in findings), text
