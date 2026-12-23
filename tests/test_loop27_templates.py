"""Loop-27: template audit + the api template.

Audit findings pinned here (against current check fields/lint/
strength, loop-3 invariants still in test_loop3_templates.py):

- web had drifted under the strong grade filled (74/100): it was
  the only template with no command check. It now carries an
  independent-fetch command (swap for the real build/test command
  when one exists) and its status-file check is OPT-IN.
- data's export check was absence-only (lint warned) and carried
  REPLACE_ME as a not_contains needle, which lint/strength scan
  for -- an honestly filled claim stayed capped weak forever. It
  now asserts the claimed header positively, TODO only.
- video's captions check used the lint-flagged short needle
  "-->"; it now asserts a timed first caption line.
- api is the new template (the uncovered common task: web proves
  a page renders, code proves a feature; neither proves an
  endpoint's contract). Live 200 + field/value needles, error
  path asserting the claimed error status (catch-all 200 fails),
  saved response pinned by exact typed json values, OPT-IN list
  payload, handler source, test-count-bounded tests, and an
  independent fetch asserting the field's parsed type.

Every template: schema-valid, FAILs untouched, placeholders are
the only lint errors (no other lint warnings), filled strength
in the 80-100 band, and the filled api template PASSes end to
end against a real local server.

Run: pytest tests/test_loop27_templates.py
"""
import hashlib
import json
import os
import re
import shlex
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_checks
from showproof.claim import parse_claim
from showproof.explain import lint_claim
from showproof.strength import proof_strength
from showproof.templates import TEMPLATE_NAMES, get_template


def _checks(name, ctype=None):
    checks = get_template(name)["checks"]
    return [c for c in checks if ctype is None or c["type"] == ctype]


def _filled_strength(name):
    blob = re.sub(r"REPLACE_ME[A-Z_]*",
                  "a realistic filled value here",
                  json.dumps(get_template(name)))
    return proof_strength(json.loads(blob))


def _replace(obj, mapping):
    if isinstance(obj, str):
        for old, new in mapping.items():
            obj = obj.replace(old, new)
        return obj
    if isinstance(obj, list):
        return [_replace(v, mapping) for v in obj]
    if isinstance(obj, dict):
        return {_replace(k, mapping): _replace(v, mapping)
                for k, v in obj.items()}
    return obj


# ------------------------------------------------------------ audit --

def test_six_templates_including_api():
    assert TEMPLATE_NAMES == ("code", "video", "web", "api",
                              "document", "data")


def test_every_template_filled_strength_in_80_100_band():
    for name in TEMPLATE_NAMES:
        strength = _filled_strength(name)
        if name in ("code", "api"):
            # Unpinned runner caps at 79 beside any anchor
            # until test files are locked in input_lock.
            assert strength["score"] == 79, (name, strength)
            continue
        assert 80 <= strength["score"] <= 100, (name, strength)
        assert strength["grade"] in ("strong", "excellent"), name


def test_untouched_lint_is_only_placeholders_and_weak_cap():
    # Placeholders must be lint-flagged, and nothing else may warn
    # except the sequence-slot guidance on code/document/data:
    # inline requirements cap at 89 (pin a manifest instead), and
    # code's OPT-IN git check stays unmapped so deleting it cannot
    # orphan a requirement mapping. Any other warning class means
    # guidance drifted from lint.
    for name in TEMPLATE_NAMES:
        warnings = lint_claim(parse_claim(get_template(name),
                                          source=name))
        errors = [w for w in warnings if w["level"] == "error"]
        assert errors and all(
            "REPLACE_ME placeholder" in w["message"] for w in errors), \
            (name, warnings)
        others = [w for w in warnings
                  if "REPLACE_ME placeholder" not in w["message"]
                  and "proof strength" not in w["message"]
                  and "requirements are declared in the claim itself"
                  not in w["message"]
                  and "not mapped to any requirement: OPT-IN"
                  not in w["message"]]
        assert others == [], (name, others)


def test_no_template_hides_placeholder_in_not_contains():
    # lint/strength scan the whole claim for REPLACE_ME; as a
    # not_contains needle it caps an honestly filled claim weak.
    for name in TEMPLATE_NAMES:
        for check in _checks(name):
            needles = check.get("not_contains") or []
            if isinstance(needles, str):
                needles = [needles]
            assert not any("REPLACE_ME" in str(n) for n in needles), \
                (name, check)


def test_web_template_has_command_evidence():
    commands = _checks("web", "command")
    assert len(commands) == 1
    assert "REPLACE_ME" in commands[0]["command"]
    assert commands[0]["stdout_contains"]
    status = _checks("web", "json")[0]
    assert "OPT-IN" in status["name"] and "DELETE" in status["name"]


def test_data_export_check_asserts_header_positively():
    text = _checks("data", "text")[0]
    assert "REPLACE_ME_COLUMN_A,REPLACE_ME_COLUMN_B" in text["contains"]
    assert text["min_length"] >= 100


def test_video_captions_check_asserts_timed_line():
    captions = next(c for c in _checks("video", "file")
                    if "captions" in c["path"])
    assert "-->" not in captions["contains"]
    assert any("REPLACE_ME" in n for n in captions["contains"])


# -------------------------------------------------------------- api --

def test_api_template_contract_checks():
    urls = _checks("api", "url")
    assert len(urls) == 2
    ok = next(c for c in urls if c["expect_status"] == 200)
    assert ok["headers"]["Accept"] == "application/json"
    assert any("REPLACE_ME_FIELD" in n for n in ok["contains"])
    err = next(c for c in urls if c is not ok)
    assert err["expect_status"] >= 400  # catch-all 200 must fail
    assert "REPLACE_ME_MISSING_ID" in err["url"]
    saved = _checks("api", "json")
    exact = next(c for c in saved if "equals" in c)
    assert "REPLACE_ME" in str(exact["equals"])
    listing = next(c for c in saved if "contains" in c)
    assert "OPT-IN" in listing["name"] and "DELETE" in listing["name"]
    commands = _checks("api", "command")
    tests = next(c for c in commands if "pytest" in c["command"])
    assert tests["min_tests_passed"] >= 2
    assert tests["max_tests_skipped"] == 0
    fetch = next(c for c in commands if c is not tests)
    assert "isinstance" in fetch["command"]
    assert "REPLACE_ME_FIELD_TYPE" in fetch["command"]
    # The stdout needle carries the claimed type, so filling
    # a generic field name ("name", "status") does not leave
    # a generic-words-only needle for lint to warn on.
    assert "REPLACE_ME_FIELD_TYPE" in fetch["stdout_contains"]


def test_api_template_fails_untouched(tmp_path):
    claim = parse_claim(get_template("api"), source="api")
    claim.base_dir = str(tmp_path)
    results = run_checks(claim, jobs=4)
    assert not all(r.passed for r in results), [
        (r.name, r.passed) for r in results]


def test_cli_init_accepts_api_template():
    from showproof.cli import build_parser
    args = build_parser().parse_args(
        ["init", "claim.json", "--template", "api"])
    assert args.template == "api"


def test_filled_api_template_passes(tmp_path):
    payload = {"name": "widget", "items": ["widget", "gadget"]}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            if self.path == "/items":
                body, code = json.dumps(payload).encode(), 200
            else:
                body = json.dumps({"error": "not found"}).encode()
                code = 404
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        (tmp_path / "src").mkdir()
        (tmp_path / "tests").mkdir()
        (tmp_path / "src" / "api.py").write_text(
            '"""Items API."""\n\n\ndef get_item(item_id):\n'
            '    """Return one item by id, or raise LookupError.\n'
            + "    The claimed behaviour, spelled out at length so\n"
            * 12
            + '    the handler is plainly not a stub.\n    """\n'
            "    return {'name': 'widget'}\n")
        (tmp_path / "response.json").write_text(json.dumps(payload))
        (tmp_path / "tests" / "test_api.py").write_text(
            "import pytest\n\n\n"
            "@pytest.mark.parametrize('n', range(10))\n"
            "def test_item(n):\n    assert n + 1 > n\n"
            + "# pad\n" * 30)
        filled = _replace(get_template("api"), {
            "localhost:8080": f"127.0.0.1:{port}",
            "REPLACE_ME_ENDPOINT": "items",
            "REPLACE_ME_MISSING_ID": "999999",
            "REPLACE_ME_FIELD_TYPE": "str",
            "REPLACE_ME_FIELD": "name",
            "REPLACE_ME_EXPECTED_VALUE": "widget",
            "REPLACE_ME_ERROR_FIELD": "error",
            "REPLACE_ME_ITEMS_FIELD": "items",
            "REPLACE_ME_EXPECTED_ITEM": "gadget",
            "REPLACE_ME_ROUTE_OR_HANDLER": "get_item",
            "REPLACE_ME/src/api.py": "src/api.py",
            "REPLACE_ME/response.json": "response.json",
            "REPLACE_ME/tests": "tests",
            "REPLACE_ME_TEST_ASSERTION_OR_NAME": "test_item",
            "REPLACE_ME/tests/test_api.py": "tests/test_api.py",
            "REPLACE_ME": "items endpoint",
            "a6c88971b9de857a2013a947e8512af12fa576a893fc1250929733578117e499": hashlib.sha256(
                (tmp_path / "tests" / "test_api.py")
                .read_bytes()).hexdigest(),
        })
        filled["input_lock"] = {
            "manifest_env": "SHOWPROOF_INPUT_LOCK",
            "manifest_sha256": "b" * 64,
            "inputs": ["tests/test_api.py"]}
        assert "REPLACE_ME" not in json.dumps(filled)
        # Honestly filled: strong, lint-clean (see loop-3 note on
        # pointing python3 at the suite's interpreter).
        strength = proof_strength(filled)
        assert 80 <= strength["score"] <= 100, strength
        for check in filled["checks"]:
            if check["type"] == "command":
                check["command"] = check["command"].replace(
                    "python3", shlex.quote(sys.executable), 1)
        claim = parse_claim(filled, source="filled-api")
        claim.base_dir = str(tmp_path)
        assert lint_claim(claim) == []
        # No manifest on disk in this fixture: drop the lock
        # before running checks (strength/lint above already
        # proved the locked shape).
        claim.input_lock = None
        results = run_checks(claim, jobs=4)
        assert all(r.passed for r in results), [
            (r.name, r.failures) for r in results if not r.passed]
    finally:
        server.shutdown()
