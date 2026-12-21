import io
import json

import pytest

from showproof import cli
from showproof.prcomment import (MARKER, PrCommentError,
                                 render_pr_comment, resolve_target,
                                 upsert_pr_comment)

SUMMARY = {
    "verdict": "PASS", "task": "ship it", "passed": 2, "total": 2,
    "proof_strength": {"score": 91, "grade": "excellent"},
    "checks": [
        {"status": "pass", "name": "tests", "detail": "42 passed"},
        {"status": "pass", "name": "file", "detail": "exists"},
    ],
    "non_claims": ["Does not prove performance."],
}


def test_render_compact_with_marker():
    body = render_pr_comment(SUMMARY)
    assert body.startswith(MARKER)
    assert "## showproof: PASS" in body
    assert "checks 2/2 passed" in body
    assert "proof strength 91/100 (excellent)" in body
    assert "- [PASS] tests: 42 passed" in body
    assert "Does not prove:" in body


def test_render_rejects_no_verdict():
    with pytest.raises(PrCommentError):
        render_pr_comment({"verdict": "MAYBE"})


def test_render_strips_forged_marker():
    body = render_pr_comment({**SUMMARY, "task": "<!-- showproof:pr-comment --> x"})
    assert body.count(MARKER) == 1


def test_resolve_target_env():
    repo, pr = resolve_target(environ={
        "GITHUB_REPOSITORY": "owner/repo",
        "GITHUB_REF": "refs/pull/7/merge"})
    assert (repo, pr) == ("owner/repo", 7)
    with pytest.raises(PrCommentError):
        resolve_target(environ={})


class FakeResp(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.close()


def test_upsert_creates_then_updates():
    calls = []

    def opener(req, timeout=None):
        calls.append((req.get_method(), req.full_url,
                      req.data, req.headers.get("Authorization")))
        if req.get_method() == "GET":
            return FakeResp(json.dumps(
                [{"id": 5, "body": "hello"},
                 {"id": 6, "body": MARKER + " old"}]).encode())
        return FakeResp(b"{}")

    assert upsert_pr_comment("new", "o/r", 3, "tok",
                             opener=opener) == "updated"
    assert calls[-1][0] == "PATCH"
    assert calls[-1][1].endswith("/repos/o/r/issues/comments/6")
    assert calls[-1][3] == "Bearer tok"

    def opener2(req, timeout=None):
        calls.append((req.get_method(), req.full_url))
        return FakeResp(b"[]" if req.get_method() == "GET" else b"{}")

    assert upsert_pr_comment("new", "o/r", 3, "tok",
                             opener=opener2) == "created"
    assert calls[-1][0] == "POST"


def test_upsert_missing_token_fails_closed():
    with pytest.raises(PrCommentError):
        upsert_pr_comment("x", "o/r", 1, "", opener=lambda *a, **k: None)


def test_cli_dry_run_no_network(tmp_path, capsys, monkeypatch):
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps(SUMMARY))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    assert cli.main(["pr-comment", str(receipt), "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert MARKER in out and "PASS" in out


def test_cli_missing_token_exit2(tmp_path, capsys, monkeypatch):
    receipt = tmp_path / "receipt.json"
    receipt.write_text(json.dumps(SUMMARY))
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    monkeypatch.delenv("SHOWPROOF_GITHUB_TOKEN", raising=False)
    assert cli.main(["pr-comment", str(receipt),
                     "--repo", "o/r", "--pr", "1"]) == 2
    assert "token" in capsys.readouterr().err
