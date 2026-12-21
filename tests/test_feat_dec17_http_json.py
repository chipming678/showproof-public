"""HTTP API JSON assertions on the url check (feat/dec17-4).

json_assertions judge the parsed JSON body (equals/contains/
type/exists at a dot path); headers_from_env sends secret
headers by environment reference, never literal in the claim
or receipt. SSRF safe-mode blocking is inherited unchanged.
"""
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.explain import lint_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402

_SECRET = "s3cr3t-token-value-12345"
_SEEN = []


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        _SEEN.append((self.path, dict(self.headers)))
        if self.path == "/api/user":
            if self.headers.get("Authorization") != f"Bearer {_SECRET}":
                body = json.dumps({"error": "unauthorized"}).encode()
                code = 401
            else:
                body = json.dumps({
                    "user": {"name": "Ada", "id": 7,
                             "roles": ["admin", "dev"],
                             "api_key": _SECRET},
                    "ok": True, "score": 9.5, "note": None,
                }).encode()
                code = 200
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("X-Api-Version", "3")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        elif self.path == "/api/bad":
            body = b'{"a": 1, "a": 2}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
        else:
            body = b"not json"
            self.send_response(200)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)


@pytest.fixture(scope="module")
def base_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever,
                              daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _check(base_url, **extra):
    check = {"type": "url", "url": base_url + "/api/user",
             "headers_from_env": {"Authorization": "SP_TEST_TOKEN"}}
    check.update(extra)
    return check


@pytest.fixture(autouse=True)
def _token(monkeypatch):
    monkeypatch.setenv("SP_TEST_TOKEN", f"Bearer {_SECRET}")


def test_json_assertions_honest_pass(base_url):
    result = run_check(_check(
        base_url, expect_status=200,
        expect_headers={"X-Api-Version": "3"},
        json_assertions=[
            {"path": "user.name", "equals": "Ada"},
            {"path": "user.id", "type": "integer"},
            {"path": "score", "type": "number"},
            {"path": "user.roles", "contains": "admin"},
            {"path": "ok", "equals": True},
            {"path": "note", "type": "null"},
            {"path": "missing", "exists": False},
        ]))
    assert result.passed, result
    observed = result.evidence["json_assertions"]
    assert observed[0]["value"] == "Ada"
    # Env secret never lands in evidence.
    assert _SECRET not in json.dumps(result.evidence)


def test_json_assertions_wrong_value_fails(base_url):
    result = run_check(_check(base_url, json_assertions=[
        {"path": "user.name", "equals": "Grace"},
        {"path": "user.id", "type": "string"},
        {"path": "user.roles", "contains": "owner"},
        {"path": "nope.deep", "equals": 1},
    ]))
    assert not result.passed
    text = " ".join(result.failures)
    assert "user.name" in text and "Grace" in text
    assert "type integer, want string" in text
    assert "does not contain" in text
    assert "absent" in text


def test_credential_path_value_masked(base_url):
    result = run_check(_check(base_url, json_assertions=[
        {"path": "user.api_key", "equals": "wrong"}]))
    assert not result.passed
    assert _SECRET not in json.dumps(result.to_dict())
    assert result.evidence["json_assertions"][0]["value"] == "***"


def test_non_json_and_duplicate_keys_fail(base_url):
    for route in ("/other", "/api/bad"):
        result = run_check({
            "type": "url", "url": base_url + route,
            "json_assertions": [{"path": "a", "equals": 1}]})
        assert not result.passed, route
        assert "not valid JSON" in " ".join(result.failures)


def test_env_header_unset_fails_before_fetch(base_url, monkeypatch):
    monkeypatch.delenv("SP_TEST_TOKEN")
    before = len(_SEEN)
    result = run_check(_check(base_url, json_assertions=[
        {"path": "ok", "equals": True}]))
    assert not result.passed
    assert "SP_TEST_TOKEN" in " ".join(result.failures)
    assert len(_SEEN) == before  # never fetched unauthenticated


def test_safe_mode_still_blocks_loopback(base_url):
    result = run_check(_check(base_url, json_assertions=[
        {"path": "ok", "equals": True}]), no_commands=True)
    assert not result.passed
    assert result.evidence.get("network_blocked") is True


def test_claim_validation():
    good = {"task": "api", "checks": [{
        "type": "url", "url": "http://localhost:9/api",
        "headers_from_env": {"Authorization": "API_TOKEN"},
        "json_assertions": [{"path": "user.name",
                             "equals": "Ada"}]}]}
    parse_claim(good)
    for bad_entry in (
            {"path": "x"},
            {"path": "x", "exists": False, "equals": 1},
            {"path": "x", "type": "date"},
            {"path": "x", "equals": 1, "bogus": 2},
            {"equals": 1}):
        claim = {"task": "api", "checks": [{
            "type": "url", "url": "http://localhost:9/api",
            "json_assertions": [bad_entry]}]}
        with pytest.raises(ClaimError):
            parse_claim(claim)
    claim = {"task": "api", "checks": [{
        "type": "url", "url": "http://localhost:9/api",
        "headers_from_env": {"Authorization": "not a var!"}}]}
    with pytest.raises(ClaimError):
        parse_claim(claim)


def test_strength_and_lint():
    claim = parse_claim({"task": "api", "checks": [{
        "type": "url", "url": "http://localhost:9/api/user",
        "headers_from_env": {"Authorization": "API_TOKEN"},
        "json_assertions": [
            {"path": "user.name", "equals": "Ada Lovelace"},
            {"path": "user.id", "type": "integer"}]}]})
    bare = parse_claim({"task": "api", "checks": [{
        "type": "url", "url": "http://localhost:9/api/user"}]})
    assert proof_strength(claim)["score"] \
        > proof_strength(bare)["score"]
    warnings = lint_claim(claim)
    assert not any("no contains" in w["message"]
                   for w in warnings)
    literal = parse_claim({"task": "api", "checks": [{
        "type": "url", "url": "http://localhost:9/api",
        "contains": "ok",
        "headers": {"Authorization": "Bearer literal"}}]})
    assert any("headers_from_env" in w["message"]
               for w in lint_claim(literal))
