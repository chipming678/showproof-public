"""PR sticky-comment receipt: one comment per PR, updated in place.

Renders a compact markdown receipt from a summary dict (the
receipt.json shape) with a hidden HTML marker, then upserts it via
the GitHub API: list issue comments, PATCH the one carrying the
marker, POST a new one when none does. Token comes from the
environment only, never a flag (flags leak into process lists and
logs). No network in dry-run. Fail closed: missing token/repo/PR
is an error, never a silent skip.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request

MARKER = "<!-- showproof:pr-comment -->"
_REPO_RE = re.compile(r"^[\w.-]+/[\w.-]+$")
_PR_REF_RE = re.compile(r"^refs/pull/(\d+)/(?:merge|head)$")
_MAX_CHECKS_LISTED = 20
_MAX_DETAIL_CHARS = 160


class PrCommentError(ValueError):
    """Usage/configuration error (exit 2 at the CLI)."""


def _clean(text, cap=_MAX_DETAIL_CHARS):
    text = " ".join(str(text or "").split())
    text = text.replace("|", "\\|").replace("`", "'")
    # A forged marker inside claim text must not split the comment
    # identity: strip HTML comment openers from echoed fields.
    text = text.replace("<!--", "< !--")
    if len(text) > cap:
        text = text[:cap - 1] + "…"
    return text


def render_pr_comment(summary: dict) -> str:
    """Compact markdown receipt with hidden upsert marker."""
    if not isinstance(summary, dict):
        raise PrCommentError("receipt must be a JSON object")
    verdict = summary.get("verdict")
    if verdict not in ("PASS", "FAIL"):
        raise PrCommentError(
            "receipt has no PASS/FAIL verdict; refusing to post")
    passed = summary.get("passed")
    total = summary.get("total")
    strength = summary.get("proof_strength") or {}
    score = strength.get("score") if isinstance(strength, dict) else None
    grade = strength.get("grade") if isinstance(strength, dict) else None
    # A light receipt's sticky comment must not headline as a
    # full PASS (the non-claims already lead with the label).
    light_suffix = (" (light mode, not full proof)"
                    if summary.get("mode") == "light" else "")
    lines = [MARKER, f"## showproof: {verdict}{light_suffix}"]
    task = _clean(summary.get("task"), 200)
    if task:
        lines.append(f"**Task:** {task}")
    bits = []
    if isinstance(passed, int) and isinstance(total, int):
        bits.append(f"checks {passed}/{total} passed")
    if isinstance(score, (int, float)) and not isinstance(score, bool):
        bits.append(f"proof strength {score:g}/100"
                    + (f" ({_clean(grade, 30)})" if grade else ""))
    # Silent strength coach token (recomputed, not trusted from
    # the receipt): only when strength <80 or a component is weak.
    if isinstance(strength, dict):
        from .strength import next_best_token
        coach = next_best_token(strength)
        if coach:
            bits.append(f"next:{coach}")
    gate = summary.get("strength_gate")
    if isinstance(gate, dict) and "passed" in gate:
        bits.append("strength gate "
                    + ("PASS" if gate["passed"] else "FAIL"))
    if bits:
        lines.append(" · ".join(bits))
    checks = summary.get("checks")
    if isinstance(checks, list) and checks:
        lines.append("")
        shown = checks[:_MAX_CHECKS_LISTED]
        for check in shown:
            if not isinstance(check, dict):
                continue
            status = str(check.get("status") or "?").upper()
            name = _clean(check.get("name") or check.get("type")
                          or "check", 120)
            detail = _clean(check.get("detail"))
            lines.append(f"- [{status}] {name}"
                         + (f": {detail}" if detail else ""))
        if len(checks) > len(shown):
            lines.append(f"- …and {len(checks) - len(shown)} more "
                         "checks in the evidence bundle")
    non_claims = summary.get("non_claims")
    if isinstance(non_claims, list) and non_claims:
        lines.append("")
        lines.append("**Does not prove:**")
        for item in non_claims[:6]:
            lines.append(f"- {_clean(item, 300)}")
    lines.append("")
    lines.append("_Posted by showproof; updated in place on each run._")
    return "\n".join(lines) + "\n"


def resolve_target(repo=None, pr=None, environ=None):
    """(repo, pr_number) from flags, else GitHub Actions env."""
    env = os.environ if environ is None else environ
    repo = repo or env.get("GITHUB_REPOSITORY") or ""
    if not _REPO_RE.match(repo):
        raise PrCommentError(
            "no valid repo (owner/name): pass --repo or set "
            "$GITHUB_REPOSITORY")
    if pr is None:
        raw = env.get("SHOWPROOF_PR_NUMBER") or ""
        if raw.isdigit():
            pr = int(raw)
        else:
            match = _PR_REF_RE.match(env.get("GITHUB_REF") or "")
            pr = int(match.group(1)) if match else None
    if not isinstance(pr, int) or isinstance(pr, bool) or pr <= 0:
        raise PrCommentError(
            "no valid PR number: pass --pr, set "
            "$SHOWPROOF_PR_NUMBER, or run on a pull_request ref")
    return repo, pr


def _request(method, url, token, payload=None, opener=None):
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Bearer {token}")
    req.add_header("Accept", "application/vnd.github+json")
    req.add_header("X-GitHub-Api-Version", "2022-11-28")
    if data is not None:
        req.add_header("Content-Type", "application/json")
    open_fn = opener or urllib.request.urlopen
    try:
        with open_fn(req, timeout=30) as resp:
            body = resp.read()
    except urllib.error.HTTPError as exc:
        raise PrCommentError(
            f"GitHub API {method} failed: HTTP {exc.code}") from exc
    except (urllib.error.URLError, OSError) as exc:
        raise PrCommentError(
            f"GitHub API {method} failed: {exc}") from exc
    try:
        return json.loads(body) if body else None
    except ValueError as exc:
        raise PrCommentError(
            "GitHub API returned non-JSON response") from exc


def upsert_pr_comment(body, repo, pr, token, api_url=None,
                      opener=None):
    """Create or update the marker comment. Returns 'created'/'updated'."""
    if not token:
        raise PrCommentError(
            "no GitHub token: set $GITHUB_TOKEN (or use --dry-run); "
            "refusing to skip silently")
    base = (api_url or os.environ.get("GITHUB_API_URL")
            or "https://api.github.com").rstrip("/")
    if not base.startswith("https://"):
        raise PrCommentError("API URL must be https")
    comments_url = f"{base}/repos/{repo}/issues/{pr}/comments"
    page = 1
    while True:
        comments = _request(
            "GET", f"{comments_url}?per_page=100&page={page}",
            token, opener=opener)
        if not isinstance(comments, list):
            raise PrCommentError("GitHub API comment list malformed")
        for comment in comments:
            if isinstance(comment, dict) \
                    and MARKER in str(comment.get("body") or "") \
                    and isinstance(comment.get("id"), int):
                _request(
                    "PATCH",
                    f"{base}/repos/{repo}/issues/comments/"
                    f"{comment['id']}",
                    token, {"body": body}, opener=opener)
                return "updated"
        if len(comments) < 100:
            break
        page += 1
        if page > 50:
            raise PrCommentError(
                "too many PR comments to scan for the marker")
    _request("POST", comments_url, token, {"body": body},
             opener=opener)
    return "created"
