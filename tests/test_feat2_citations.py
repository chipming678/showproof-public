"""Citation proof on text/document checks (feat2/dec17-1).

citations extracts cited URLs from the document and verifies
each through the url runner: dead link fails, fabricated quote
fails, no citations when required fails. Local stub server only,
no real network; SSRF safe-mode blocking is inherited.
"""
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_check  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.explain import explain_claim, lint_claim  # noqa: E402
from showproof.strength import proof_strength  # noqa: E402


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        routes = {
            "/paper": (200, "text/html",
                       "<html><body>The measured rate was "
                       "42 units &amp; rising.</body></html>"),
            "/other": (200, "text/plain", "A second source."),
            "/gone": (404, "text/plain", "not here"),
        }
        if self.path == "/redir":
            self.send_response(302)
            self.send_header("Location", "/paper")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        code, ctype, body = routes.get(
            self.path, (404, "text/plain", "nope"))
        raw = body.encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture(scope="module")
def base_url():
    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    thread = threading.Thread(target=server.serve_forever,
                              daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()


def _doc(tmp_path, text, name="report.md"):
    path = tmp_path / name
    path.write_text(text, encoding="utf-8")
    return str(path)


def test_honest_citations_and_quote_pass(tmp_path, base_url):
    path = _doc(tmp_path, (
        "# Report\n\nThe rate rose [1](%s/paper). "
        "See also %s/other.\n" % (base_url, base_url)))
    result = run_check(
        {"type": "text", "path": path,
         "citations": {"min": 2, "quotes": [
             {"url": base_url + "/paper",
              "quote": "The measured rate was 42 units"}]}},
        base_dir=str(tmp_path))
    assert result.passed, result.failures
    evidence = result.evidence["citations"]
    assert evidence["found"] == 2
    assert evidence["verified"] == 2
    assert evidence["quotes_checked"] == 1


def test_dead_link_and_fabricated_quote_fail(tmp_path, base_url):
    path = _doc(tmp_path,
                "Claim [1](%s/gone) and [2](%s/paper).\n"
                % (base_url, base_url))
    result = run_check(
        {"type": "document", "path": path,
         "citations": {"quotes": [
             {"url": base_url + "/paper",
              "quote": "The measured rate was 99 units"}]}},
        base_dir=str(tmp_path))
    assert not result.passed
    joined = "\n".join(result.failures)
    assert "citation" in joined and "404" in joined
    assert "quoted text not found" in joined


def test_no_citations_when_required_fails(tmp_path):
    path = _doc(tmp_path, "# Report\n\nUnsourced claims only.\n")
    result = run_check(
        {"type": "text", "path": path, "citations": True},
        base_dir=str(tmp_path))
    assert not result.passed
    assert any("cites 0 URL" in f for f in result.failures)


def test_code_and_images_are_not_citations(tmp_path, base_url):
    path = _doc(tmp_path, (
        "![chart](%s/paper)\n\n```\ncurl %s/other\n```\n\n"
        "Inline `%s/paper` example.\n"
        % (base_url, base_url, base_url)))
    result = run_check(
        {"type": "text", "path": path, "citations": True},
        base_dir=str(tmp_path))
    assert not result.passed
    assert result.evidence["citations"]["found"] == 0


def test_redirect_citation_and_quote_anchor(tmp_path, base_url):
    path = _doc(tmp_path, "Source [1](%s/redir).\n" % base_url)
    ok = run_check(
        {"type": "text", "path": path, "citations": True},
        base_dir=str(tmp_path))
    assert ok.passed, ok.failures
    # A quote naming a URL the document never cites fails even
    # though that page exists.
    bad = run_check(
        {"type": "text", "path": path,
         "citations": {"quotes": [
             {"url": base_url + "/other",
              "quote": "A second source."}]}},
        base_dir=str(tmp_path))
    assert not bad.passed
    assert any("does not cite" in f for f in bad.failures)


def test_safe_mode_blocks_loopback_citation(tmp_path, base_url):
    path = _doc(tmp_path, "Source [1](%s/paper).\n" % base_url)
    result = run_check(
        {"type": "text", "path": path, "citations": True},
        base_dir=str(tmp_path), no_commands=True)
    assert not result.passed
    assert any("--no-commands" in f for f in result.failures)


def test_claim_validation(tmp_path, base_url):
    def claim(check):
        return {"task": "t", "checks": [check]}

    parse_claim(claim({"type": "text", "path": "r.md",
                       "citations": True}))
    parse_claim(claim({"type": "document", "path": "r.md",
                       "citations": {"min": 2, "quotes": [
                           {"url": base_url + "/paper",
                            "quote": "42 units"}]}}))
    for bad in (False, {"min": 0}, {"min": 51}, {"bogus": 1},
                {"quotes": [{"url": "ftp://x", "quote": "q"}]},
                {"quotes": [{"url": base_url, "quote": "  "}]},
                {"timeout": 0}, {"expect_status": "9xx"}):
        with pytest.raises(ClaimError):
            parse_claim(claim({"type": "text", "path": "r.md",
                               "citations": bad}))
    with pytest.raises(ClaimError):
        parse_claim(claim({"type": "text", "text": "inline",
                           "citations": True}))


def test_strength_explain_lint(tmp_path, base_url):
    bare = parse_claim({"task": "t", "checks": [
        {"type": "text", "path": "r.md", "min_length": 500}]})
    cited = parse_claim({"task": "t", "checks": [
        {"type": "text", "path": "r.md", "min_length": 500,
         "citations": {"min": 3, "quotes": [
             {"url": base_url + "/paper",
              "quote": "The measured rate was 42 units"}]}}]})
    assert proof_strength(cited)["score"] \
        > proof_strength(bare)["score"]
    explained = str(explain_claim(cited))
    assert "every cited" in explained
    assert "42 units" in explained
    warnings = lint_claim(cited)
    assert not any("resolve, not that they support" in str(w)
                   for w in warnings)
    link_only = parse_claim({"task": "t", "checks": [
        {"type": "text", "path": "r.md", "citations": True}]})
    assert any("resolve, not that they support" in str(w)
               for w in lint_claim(link_only))
