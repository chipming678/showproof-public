"""Explain and lint a claim WITHOUT running any check.

`explain` answers, in plain language: what will be verified, and what
could make each check fail? It never executes commands, fetches URLs,
or opens evidence files — safe to run on an untrusted claim before
deciding whether to `check` it.

`lint` warns about weak proof: checks that would pass even if the work
were fake, missing, or stale. Warnings are advice, not verdicts; a
lint-clean claim can still FAIL, and a warned claim can still PASS.
"""
from __future__ import annotations

import os
import re
from collections import Counter

from .report import (_bound_echo, _known_secret_values,
                     _scrub_known_secrets, display_path, log_safe,
                     redact_paths, redact_text,
                     shell_quote_path)
# Shared calibration: lint and strength must agree on what is trivial.
from .strength import (VISUAL_WORDS, _ANCHOR_FIX, _COPIED_FIX,
                       _RUNNER_PIN_FIX,
                       _GENERIC_EQUALS_WORDS,
                       _claim_coverage_gap, _data_url,
                       _equals_points,
                       _is_sensitive_key, _needle_points,
                       _path_key, _placeholder_search,
                       _prefiltered_search, _regex_any_only,
                       _regex_points, _self_baseline, _self_diff,
                       _trivial_audio_bounds,
                       audio_bound_fraction,
                       command_assessment, fixture_path,
                       generated_path, generic_column,
                       generic_equals, generic_header,
                       generic_member, glob_member_factor,
                       deliverable_coverage_gap,
                       deliverable_coverage_message,
                       git_self_pin_gap,
                       independent_anchor, inline_self_carrying,
                       source_text_gap,
                       provided_input_gap,
                       non_web_url,
                       proof_strength, redact_secrets,
                       reserved_example_url,
                       secret_shaped_in,
                       self_referential_path, size_only_check,
                       strength_line,
                       trivial_sha256, vendored_path,
                       wide_audio_bounds)

# One C scan for the digit gate below; the per-character
# any(ch.isdigit()) walk ran on every explain/lint string.
# Non-ASCII text already takes the redact branch, and ASCII
# isdigit is exactly [0-9], so the gate is unchanged.
_ASCII_DIGIT_RE = re.compile(r"[0-9]")


def _shown_url(url) -> str:
    """URL with credentials redacted (userinfo and sensitive
    query/fragment parameters): explain output gets shared.
    A file:// URL is a local path, so it gets path redaction."""
    if isinstance(url, str) and url.lower().startswith("file://"):
        return display_path(url)
    return redact_secrets(str(url))


def _redact_secrets_obj(obj, _depth=0):
    """Every string in explain/lint output through redact_secrets,
    and any value stored under a credential-named key replaced
    outright (an equals pin of {"api_key": ...}, env/header values
    if they are ever emitted)."""
    if _depth > 30:
        return obj
    if isinstance(obj, str):
        # redact_secrets catches labelled credentials; known
        # token shapes (sk-..., ghp_..., AKIA...) are secrets
        # even unlabelled in a needle/task and must not echo.
        if _prefiltered_search(
                _SECRET_HINT_RE, _SECRET_HINT_ANCHORS, obj,
                anchored=True) or not obj.isascii() \
                or "@" in obj or "truncated" in obj \
                or _ASCII_DIGIT_RE.search(obj):
            # Non-ASCII / PII-shaped / digit-bearing strings may
            # carry a split or respelled secret with no ASCII
            # hint substring; redact_secrets folds and decides.
            obj = redact_secrets(obj)
        return _escape_bidi(obj)
    if isinstance(obj, dict):
        return {key: ("***" if _is_sensitive_key(key)
                      else _redact_secrets_obj(value, _depth + 1))
                for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [_redact_secrets_obj(value, _depth + 1)
                for value in obj]
    return obj


def _shown_path(value, claim, *, directory=False):
    """Claim-declared path as explain may emit it: resolved against
    the claim file's directory first (that is what the path means),
    then display_path() — cwd-relative inside, bare name outside,
    so an absolute or sibling-escaping claim path never leaks."""
    if not isinstance(value, str) or not value:
        return value
    if os.path.isabs(value) or value.startswith("~") \
            or re.match(r"^[A-Za-z][A-Za-z0-9+.-]*://", value):
        return display_path(value, directory=directory)
    base = getattr(claim, "base_dir", ".") or "."
    return display_path(os.path.join(base, value), directory=directory)


VISUAL_TYPES = {"image", "screenshot", "video", "video-score", "diff"}
FRESH_TYPES = {"file", "image", "screenshot", "video", "video-score",
               "diff", "audio", "document", "data", "text", "json",
               "archive"}

# Words in task/claim text that imply the deliverable is visual:
# VISUAL_WORDS in strength, shared so lint and the score agree
# on what sounds visual (they had drifted: poster/movie warned
# here but earned non-visual half credit there).
_VISUAL_RE = re.compile(
    r"\b(" + "|".join(re.escape(w) for w in VISUAL_WORDS) + r")\b",
    re.IGNORECASE)

# Trivial/masked command detection lives in strength.command_assessment
# so lint warnings and proof-strength points never disagree.
# Needles this short match almost any real file by accident.
_SHORT_NEEDLE = 4

# Generic success/status/code/UI words: a needle made only of
# these ("success", "passed", "function", "Home") is present in
# almost any stub, however long the word is -- _needle_points
# gives it 2.5, past the stock-needle warning's <=1.0 line.
# Shared success vocabulary with strength's generic-equals set,
# plus code keywords and page furniture a needle alone proves
# nothing with. A needle carrying a specific token or a digit
# ("def export_csv", "200 OK", "Ran 42 tests") is not generic.
_GENERIC_NEEDLE_WORDS = _GENERIC_EQUALS_WORDS | frozenset({
    "works", "working", "function", "return", "class", "def",
    "import", "assert", "test", "tests", "testing", "hello",
    "welcome", "home", "about", "contact", "menu", "search",
    "login", "logout", "output", "value", "values", "data",
    "file", "page", "title", "name", "error", "warning",
    "loading", "submit", "cancel", "save", "edit", "delete",
    "view", "list", "details", "total", "count", "amount"})


def _generic_needle(needle: str) -> bool:
    if _placeholder_search(needle) or re.search(r"\d", needle):
        return False
    words = re.findall(r"[a-z]+", needle.lower())
    return bool(words) and all(
        w in _GENERIC_NEEDLE_WORDS for w in words)

# Secret-looking text (mirrors scaffold._SECRET_VALUE_RE): claims
# and evidence bundles get shared, so a credential pasted into a
# needle/task/equals pin leaks with them even though explain/lint
# output itself redacts it. Assignment-shaped or known-token-
# shaped only, so prose *about* passwords does not warn.
_SECRET_SHAPED_RE = re.compile(
    r"\b(?:secret|password|passwd|token|api[_-]?key|access[_-]?key|"
    r"auth|credential|private[_-]?key)"
    r"(?:[_-](?:key|token|secret|password))?\s*[:=]\s*\S{6,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----"
    r"|\bsk-[A-Za-z0-9_-]{8,}"
    r"|(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{8,}"
    r"|AIza[0-9A-Za-z_-]{20,}"
    r"|glpat-[0-9A-Za-z_-]{16,}"
    r"|npm_[0-9A-Za-z]{20,}"
    r"|pypi-[0-9A-Za-z_-]{16,}"
    r"|hf_[0-9A-Za-z]{20,}"
    r"|shpat_[0-9a-fA-F]{16,}"
    r"|SG\.[0-9A-Za-z_-]{16,}\.[0-9A-Za-z_-]{16,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|\bBearer\s+[A-Za-z0-9._-]{16,}"
    r"|\bBasic\s+(?=[A-Za-z0-9+/]*[0-9+/=])[A-Za-z0-9+/=]{16,}"
    # URL/DSN userinfo password (scheme://user:password@host);
    # scaffold refuses/pin-skips the same shape (keep in step).
    r"|://[^\s/:@]+:[^\s/@]+@"
    r"|whsec_[A-Za-z0-9]{16,}"
    r"|(?-i:ASIA[0-9A-Z]{16})"
    r"|ya29\.[0-9A-Za-z_-]{16,}"
    r"|(?-i:AGE-SECRET-KEY-1[0-9A-Z]{20,})"
    r"|gsk_[A-Za-z0-9]{20,}"
    r"|xai-[A-Za-z0-9]{20,}"
    r"|pplx-[A-Za-z0-9]{20,}"
    r"|dop_v1_[a-f0-9]{32,}"
    r"|sq0(?:atp|csp)-[0-9A-Za-z_-]{16,}"
    r"|r8_[A-Za-z0-9]{20,}"
    r"|eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}\."
    r"[A-Za-z0-9_-]*",
    re.IGNORECASE)


# One hint scan gates the two redaction regexes: explain output
# for a needle-stuffed claim is tens of thousands of generated
# strings, almost none credential-shaped, and each paid a
# trigger search plus a secret-shaped sub. The hint covers
# every trigger/shape prefix above plus redact_secrets' labels.
_SECRET_HINT_RE = re.compile(
    r"token|secret|passw|passcode|passphrase|pwd|otp|totp|mfa|"
    r"pin|cvv|ssn|mnemonic|dsn|recovery|backup|seed|account|"
    r"access|signing|encryption|master|db[-_]?pass|"
    r"api|auth|credential|private|session|"
    r"cookie|signature|bearer|basic\s|sk[-_]|rk_|AIza|glpat-|"
    r"npm_|pypi-|hf_|shpat_|SG\.|gh[pousr]_|github_pat_|AKIA|"
    r"xox[baprs]-|eyJ|whsec_|(?-i:ASIA)|ya29\.|"
    r"(?-i:AGE-SECRET-KEY)|gsk_|xai-|pplx-|dop_v1_|"
    r"sq0(?:atp|csp)-|r8_|xapp-|mfa\.|BEGIN|://|"
    r"[?&;#](?:key|code|sig|jwt)=",
    re.IGNORECASE)
# Necessary-condition cores for the hint (see
# strength._prefiltered_search): lowered substring scans settle
# ordinary explain strings without the alternation search.
_SECRET_HINT_CORES = (
    "token", "secret", "passw", "passcode", "passphrase", "pwd",
    "otp", "totp", "mfa", "pin", "cvv", "ssn", "mnemonic", "dsn",
    "recovery", "backup", "seed", "account", "access", "signing",
    "encryption", "master", "dbpass", "db-pass", "db_pass",
    "api", "auth", "credential",
    "private", "session", "cookie", "signature", "bearer",
    "basic", "sk-", "sk_", "rk_", "aiza", "glpat-", "npm_",
    "pypi-", "hf_", "shpat_", "sg.", "gho_", "ghp_", "ghu_",
    "ghs_", "ghr_", "github_pat_", "akia", "asia", "xoxb-",
    "xoxa-", "xoxp-", "xoxr-", "xoxs-", "eyj", "whsec_",
    "ya29.", "age-secret-key", "gsk_", "xai-", "pplx-",
    "dop_v1_", "sq0", "r8_", "xapp-", "mfa.", "begin", "://",
    "key=", "code=", "sig=", "jwt=")
# Every hint alternative starts at a core occurrence (query
# alternatives one char before their core).
_SECRET_HINT_ANCHORS = tuple(
    (core, 1) if core in ("key=", "code=", "sig=", "jwt=")
    else core for core in _SECRET_HINT_CORES)
# Bidi/format controls that reorder displayed text (a check
# named "safe\u202egnp.exe" renders as another filename in a
# terminal/issue). Escaped visibly in explain/lint output;
# ordinary unicode (accents, CJK, emoji ZWJ) is untouched.
_BIDI_RE = re.compile(
    "[\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069]")


def _escape_bidi(text: str) -> str:
    if not text.isascii() and _BIDI_RE.search(text):
        return _BIDI_RE.sub(
            lambda m: f"\\u{ord(m.group(0)):04x}", text)
    return text


def _needles(value) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _fmt_age(seconds) -> str:
    seconds = float(seconds)
    if seconds < 90:
        value, unit = seconds, "second"
    elif seconds < 3600:
        value, unit = seconds / 60, "minute"
    elif seconds < 129600:
        value, unit = seconds / 3600, "hour"
    else:
        value, unit = seconds / 86400, "day"
    return f"{value:g} {unit}" + ("" if value == 1 else "s")


def _check_name(check: dict, index: int) -> str:
    # Unnamed checks carry the same generated type+target label the
    # verdict prints ("file: out.txt", per docs/claim-format.md),
    # prefixed with the index so the check is findable in the claim
    # file: "checks[0] (file)" told a first-time author neither
    # which artifact a lint warning meant nor matched the receipt
    # line they would compare it against. Targets ride through the
    # explain/lint redaction passes like every other string here.
    if check.get("name"):
        name = check["name"]
    else:
        from .claim import _generated_label
        # log_safe: a path/command carrying a newline or bidi
        # control must not forge a verdict line in the heading
        # (authored names are already validated single-line).
        name = log_safe(
            f"checks[{index}] {_generated_label(check)}")
    if isinstance(name, str) and len(name) > 200:
        # A 100k-char name repeated in every lint warning /
        # explain entry is output denial of service; the
        # claim file still carries the full name.
        name = name[:200] + "…[name truncated]"
    return name


# ---------------------------------------------------------------------------
# explain
# ---------------------------------------------------------------------------

def _explain_citations(check: dict, will: list,
                       could: list) -> None:
    """Will/could lines for a text/document citations field."""
    raw = check.get("citations")
    if not raw:
        return
    config = raw if isinstance(raw, dict) else {}
    minimum = config.get("min", 1)
    expect = config.get("expect_status", "2xx")
    will.append(
        f"it cites at least {minimum} URL(s) and every cited "
        f"URL resolves (HTTP {expect} after redirects; markdown "
        f"links, reference definitions, hrefs and bare URLs "
        f"count, image embeds and code spans do not)")
    could.append(
        "a cited URL is dead, blocked, or answers the wrong "
        "status (fabricated or rotted citation), or the "
        "document cites fewer URLs than claimed")
    quotes = config.get("quotes")
    if isinstance(quotes, list):
        for entry in quotes:
            if not isinstance(entry, dict):
                continue
            will.append(
                f"the quote {entry.get('quote')!r} appears on "
                f"the cited page {entry.get('url')!r}")
            could.append(
                "the quoted text is not on that page "
                "(fabricated or paraphrased quote), or the "
                "document does not cite that URL")

def _completeness_explain(check, will, could):
    """Document-completeness will/could lines (text/document)."""
    sections = check.get("sections")
    if isinstance(sections, list) and sections:
        will.append("it has section headings "
                    + ", ".join(repr(s) for s in sections)
                    + " in that order")
        could.append("a section heading is missing, out "
                     "of order, or has no body text")
    if check.get("title") is not None:
        will.append(f"its title is {check['title']!r}")
        could.append("the title differs or is absent")
    elif check.get("require_title") is True:
        will.append("it has a title (opening heading/line)")
        could.append("it opens with body text, no title")
    if check.get("min_words") is not None:
        will.append(f"it has at least {check['min_words']} "
                    f"words outside code blocks")
        could.append("it is shorter (stub or truncated) "
                     "or padded with repeated words")
    if check.get("no_placeholders") is True:
        exempt = check.get(
            "allow_placeholders_in_code") is True
        will.append("no placeholders remain (TODO/TBD/TBC/"
                    "FIXME/REPLACE_ME/lorem/XXX/[insert ...]/"
                    "{{...}})"
                    + (" outside fenced/inline code, which is "
                       "exempt as examples" if exempt else
                       ", code blocks included"))
        could.append("a placeholder is still in the text")
    if check.get("min_tables") is not None:
        will.append(f"it has at least {check['min_tables']} "
                    f"table(s) (markdown pipe or "
                    f"tab-separated)")
        could.append("fewer tables are present")
    if check.get("tables_non_empty") is True:
        will.append("every table has a data row with a "
                    "non-empty cell")
        could.append("a table is header-only/empty")


def _explain_check(check: dict, claim) -> tuple:
    """(what will be verified, [what could fail]) for one check."""
    ctype = check.get("type", "?")
    path = _shown_path(check.get("path", ""), claim)
    will, could = [], []

    if ctype == "file":
        will.append(f"the file {path!r} exists")
        could.append("the file is missing")
        if check.get("exists") is False:
            # The engine returns on absence alone: size/content/hash
            # assertions beside exists:false are never evaluated.
            will = [f"nothing exists at {path!r} (no file, directory, "
                    f"or symlink)"]
            could = ["something still exists there"]
            dead = [f for f in ("min_bytes", "max_bytes", "contains",
                                "not_contains", "sha256")
                    if check.get(f) is not None]
            if dead:
                could.append(
                    f"NOTE: {', '.join(dead)} beside exists:false "
                    f"is never checked — absence is the whole "
                    f"assertion")
            return will, could
        if check.get("min_bytes") != 0:
            will.append("it is not empty (0 bytes fails unless "
                        "min_bytes: 0 claims emptiness)")
            could.append("it is an empty stub")
        if check.get("min_bytes") is not None:
            will.append(f"it is at least {check['min_bytes']} bytes")
            could.append("it is empty or a stub smaller than that")
        if check.get("max_bytes") is not None:
            will.append(f"it is at most {check['max_bytes']} bytes")
            could.append("it is bigger than that")
        for needle in _needles(check.get("contains")):
            will.append(f"it contains the text {needle!r}")
            could.append(f"the text {needle!r} is not in it")
        for needle in _needles(check.get("not_contains")):
            will.append(f"it does not contain {needle!r}")
            could.append(f"the forbidden text {needle!r} is in it")
        if check.get("sha256"):
            will.append("its sha256 hash matches the claimed hash exactly")
            could.append("the file changed since the hash was taken")
    elif ctype == "command":
        cmd = check.get("command", "")
        shown = redact_text(
            cmd if isinstance(cmd, str) else " ".join(map(str, cmd)))
        will.append(f"running `{shown}` succeeds"
                    + (f" in {_shown_path(check['cwd'], claim, directory=True)!r}"
                       if check.get("cwd") else ""))
        could.append("the command is not found or crashes")
        expect = check.get("expect_exit", 0)
        will.append(f"it exits with code {expect}")
        could.append("it exits with a different code (tests failing, "
                     "build broken)")
        for needle in _needles(check.get("stdout_contains")):
            will.append(f"its stdout contains {needle!r}")
            could.append(f"{needle!r} never appears in its stdout "
                         f"(stderr does not count)")
        for needle in _needles(check.get("stderr_contains")):
            will.append(f"its stderr contains {needle!r}")
            could.append(f"{needle!r} never appears in its stderr "
                         f"(stdout does not count)")
        for field_name, stream in (
                ("stdout_not_contains", "stdout"),
                ("stderr_not_contains", "stderr")):
            for needle in _needles(check.get(field_name)):
                will.append(f"its {stream} does not contain "
                            f"{needle!r} (lookalike/homoglyph "
                            f"spellings count as containing it)")
                could.append(f"the forbidden text {needle!r} "
                             f"appears in its {stream}")
            if _needles(check.get(field_name)):
                # Absence from a truncated capture is not absence
                # from the stream: the engine FAILs as
                # unverifiable rather than passing on a prefix.
                could.append(f"its {stream} is truncated past the "
                             f"searched capture, so absence of "
                             f"the forbidden text cannot be "
                             f"verified")
        if check.get("min_tests_passed") is not None:
            will.append(f"at least {check['min_tests_passed']} tests "
                        f"actually passed, counted from the test "
                        f"runner's own summary (pytest, unittest, "
                        f"jest, vitest, cargo, mocha, dotnet, "
                        f"phpunit, rspec, node, deno, surefire, "
                        f"nextest, playwright, exunit, minitest, "
                        f"crystal, flutter, testthat, scalatest, "
                        f"vstest, bun, junit-platform, pest, "
                        f"go -v, gtest, catch2, doctest, cucumber, "
                        f"busted, testng, jasmine, robot, meson, "
                        f"autotools, ginkgo, trial, tap)")
            could.append("fewer tests passed — the suite ran zero "
                         "tests, was filtered away, or mostly "
                         "skipped, and exit 0 hid it")
            could.append("the output has no recognisable test-count "
                         "summary, so the count cannot be verified")
            could.append("the output is truncated past the "
                         "searched capture, or stdout/stderr "
                         "summaries disagree, so the count "
                         "cannot be verified from a prefix")
        if check.get("max_tests_skipped") is not None:
            will.append(f"at most {check['max_tests_skipped']} tests "
                        f"were skipped")
            could.append("more tests were skipped than allowed "
                         "(skipped tests prove nothing)")
        env = check.get("env")
        if isinstance(env, dict) and env:
            # Keys only: values may be secrets and explain output
            # gets shared (the engine records keys only too).
            will.append("it runs with environment variables set: "
                        + ", ".join(sorted(str(k) for k in env))
                        + " (values not shown)")
            if "SHOWPROOF_CHAIN_KEY" in env:
                could.append("NOTE: the claim sets "
                             "SHOWPROOF_CHAIN_KEY itself, overriding "
                             "the verifier key the engine withholds "
                             "from command checks")
        timeout = check.get("timeout", 120)
        could.append(f"it runs longer than the timeout ({timeout}s"
                     + ("" if "timeout" in check else ", the default")
                     + ")")
        assessed = command_assessment(check)
        if assessed.get("negated"):
            could.append("NOTE: command is negated (`!`): it "
                         "passes when the command fails, so a "
                         "green result is a failure report, not "
                         "proof the work succeeds")
        for mode in assessed["weak_modes"]:
            could.append(f"NOTE: weak command mode — {mode}")
        if check.get("min_tests_passed") is not None \
                and assessed["test_runner"] is False:
            could.append("NOTE: min_tests_passed beside a "
                         "command that is not a test runner: "
                         "any summary it prints is text the "
                         "program chose to print, not a "
                         "runner's count, and earns no "
                         "test-count proof")
        if assessed.get("provenance") == "unverifiable":
            could.append("NOTE: test-count bounds are "
                         "unverifiable as claimed: the summary "
                         "producer is not an identifiable runner "
                         "and no expect_runner declaration names "
                         "it, so the bounds will FAIL; add "
                         "expect_runner naming the runner the "
                         "wrapper/tool invokes live, or "
                         "expect_runner custom, or run the "
                         "runner directly")
        elif assessed.get("provenance") == "declared-custom":
            could.append("NOTE: expect_runner custom is "
                         "declared trust: bounds are checked, "
                         "but the runner identity is not "
                         "verified and strength caps the credit")
        elif assessed.get("provenance") == "self-printed":
            could.append("NOTE: the command carries a "
                         "summary-shaped literal, so the "
                         "test-count summary is self-printed "
                         "and the bounds will FAIL")
        for reason in assessed["dangerous"]:
            could.append(f"NOTE: destructive/remote-code command — "
                         f"{reason}")
        could.append("NOTE: this runs real code with your permissions — "
                     "only check claims you trust; --no-commands "
                     "(safe mode) blocks it and fails the check")
    elif ctype == "git":
        will.append(f"{path!r} is inside a git repository")
        could.append("it is not a git repo")
        if check.get("clean") is True:
            will.append("the working tree is clean (nothing uncommitted)")
            could.append("there are uncommitted or untracked changes")
        elif check.get("clean") is False:
            will.append("the working tree is DIRTY (uncommitted or "
                        "untracked changes exist)")
            could.append("the tree is clean — this asserts "
                         "uncommitted work, not committed proof")
        if check.get("branch"):
            will.append(f"the current branch is {check['branch']!r}")
            could.append("a different branch is checked out")
        if check.get("contains_commit"):
            will.append(f"commit {check['contains_commit']!r} is in history")
            could.append("that commit is not in this repo's history")
        if check.get("changed_files_max") is not None:
            will.append(f"at most {check['changed_files_max']} files differ "
                        f"from HEAD")
            could.append("more files changed than allowed (scope creep)")
        guard = check.get("test_guard")
        if guard is True or isinstance(guard, dict):
            base = (guard.get("base") if isinstance(guard, dict)
                    else None) or check.get("contains_commit") \
                or "HEAD"
            will.append(
                f"tests were not weakened since {base!r} "
                f"(test_guard: no deleted test files, assertion "
                f"drop, added skips, or lost tests past any "
                f"declared allowance)")
            could.append(
                "tests were deleted, loosened, or skipped since "
                "the guard base")
    elif ctype in ("image", "screenshot"):
        if ctype == "screenshot" and check.get("url"):
            viewport_w = check.get("viewport_width", 1280)
            viewport_h = check.get("viewport_height", 800)
            will.append(f"a screenshot of {_shown_url(check['url'])} "
                        f"is captured with headless Chromium at "
                        f"{viewport_w}x{viewport_h}"
                        + (" (default viewport)"
                           if "viewport_width" not in check
                           and "viewport_height" not in check else "")
                        + (f" into {path!r} (overwriting it)"
                           if check.get("path") else
                           " into the evidence bundle"))
            could.append("Chromium is missing or the page fails to load")
            if check.get("chromium_path"):
                will.append(
                    f"the claim-supplied executable "
                    f"{_shown_path(check['chromium_path'], claim)!r} "
                    f"is run as Chromium")
                could.append("NOTE: chromium_path is code execution "
                             "by another name — --no-commands "
                             "(safe mode) blocks it and fails the "
                             "check; only check claims you trust")
            elif check.get("path"):
                could.append("NOTE: --no-commands (safe mode) "
                             "blocks url captures (url+path would "
                             "also write to a claim-chosen path) "
                             "and fails the check")
            else:
                could.append("NOTE: --no-commands (safe mode) "
                             "blocks url capture entirely "
                             "(Chromium subresources/redirects/"
                             "file:// cannot be confined to "
                             "public addresses) and fails the "
                             "check")
            url_text = str(check["url"])
            if _data_url(check):
                could.append("NOTE: a data:/javascript:/about: "
                             "URL carries its own page, so the "
                             "screenshot renders what the claim "
                             "itself supplies and earns no "
                             "visual proof")
            if url_text.lower().startswith(("http://", "https://")):
                if check.get("expect_status") is not None:
                    will.append(f"the URL's final HTTP status is "
                                f"{check['expect_status']}")
                    could.append("the final status differs (error "
                                 "page, login redirect)")
                else:
                    will.append("the URL's final HTTP status is "
                                "2xx (the default: a styled 404/"
                                "login page is not proof)")
                    could.append("the page returns an error status "
                                 "or is unreachable (a browser "
                                 "error page is not blank, so this "
                                 "is probed separately)")
            elif check.get("expect_status") is not None:
                could.append("expect_status cannot be verified "
                             "for a file: url and fails the check")
            if check.get("wait_ms") is not None:
                will.append(f"capture waits {check['wait_ms']}ms "
                            f"for the page to settle")
            _viewports = check.get("viewports")
            if isinstance(_viewports, list) and _viewports:
                will.append(
                    "the page is captured and DOM-probed at "
                    + ", ".join(
                        f"{v.get('name')} {v.get('width')}x"
                        f"{v.get('height')}"
                        for v in _viewports if isinstance(v, dict))
                    + " (each shot not blank at exact size)")
                could.append("a viewport renders blank, clipped, "
                             "or at the wrong size")
            if check.get("require_text"):
                will.append(
                    "the rendered page visibly contains "
                    + ", ".join(repr(x) for x in
                                check["require_text"][:5])
                    + " at every viewport (DOM text, not OCR)")
                could.append("required text is missing or hidden")
            for _field, _what in (
                    ("no_console_errors", "no console errors"),
                    ("no_horizontal_overflow",
                     "no horizontal overflow"),
                    ("no_clipped_elements",
                     "no clipped text or fold-sliced controls"),                    ("no_overlap",
                     "no overlapping interactive elements")):
                if check.get(_field) is True:
                    will.append(f"the page has {_what} at every "
                                f"viewport")
                    could.append(f"the page violates {_what}")
            if check.get("timeout") is not None:
                could.append(f"capture runs longer than the "
                             f"timeout ({check['timeout']}s)")
        else:
            will.append(f"the image {path!r} exists and decodes")
            could.append("the image is missing or corrupt")
            if ctype == "screenshot" and not check.get("baseline"):
                could.append("NOTE: a path-only screenshot is not "
                             "bound to any page — a screenshot of "
                             "a different page, or a drawn "
                             "representation of one, passes; "
                             "capture from url or add a baseline "
                             "to bind it (generator metadata, when "
                             "present, is recorded as a provenance "
                             "warning)")
            if ctype == "screenshot" and \
                    check.get("expect_status") is not None:
                could.append("expect_status with no url is never "
                             "probed — it asserts nothing here")
        for field_name, word in (("width", "exactly"), ("min_width", "at least"),
                                 ("max_width", "at most")):
            if check.get(field_name) is not None:
                will.append(f"its width is {word} {check[field_name]}px")
                could.append("the width is wrong (wrong export size)")
        for field_name, word in (("height", "exactly"),
                                 ("min_height", "at least"),
                                 ("max_height", "at most")):
            if check.get(field_name) is not None:
                will.append(f"its height is {word} {check[field_name]}px")
                could.append("the height is wrong (wrong export size)")
        if check.get("not_blank") is False:
            will.append("blank content is allowed (not_blank: "
                        "false), but it must still decode")
            could.append("it does not decode")
        else:
            will.append("it is not blank (real picture content, "
                        "measured by brightness variance"
                        + (f", min_stdev {check['min_stdev']}"
                           if check.get("min_stdev") is not None
                           else "") + ")")
            could.append("it is blank, solid-colour, or a failed render")
        if ctype in ("image", "screenshot"):
            if check.get("no_edge_clipping") is True:
                will.append("no label-sized foreground component "
                            "touches the edge (clipped labels/"
                            "content fail; full-bleed bars and "
                            "photos are excluded)")
                could.append("a label or content element is cut "
                             "off at the edge")
            if check.get("no_label_collisions") is True:
                will.append("no label components collide, crowd, "
                            "merge, or overlap a subject/figure "
                            "(colour-segmented label proxy, not "
                            "OCR)")
                could.append("labels cover each other or the "
                             "subject (inner-planet labels over "
                             "the sun, stacked rows too close)")
            if check.get("no_subtitle_intrusion") is True:
                will.append("no label component crosses into "
                            "the bottom subtitle safe zone")
                could.append("a label touches the subtitle band")
            if check.get("safe_margin_px") is not None:
                will.append("foreground content keeps at least "
                            f"{check['safe_margin_px']}px safe "
                            "margin from every edge")
                could.append("content crowds or crosses the "
                             "safe margin")
            if check.get("min_contrast_ratio") is not None:
                will.append("local edge contrast is at least "
                            f"{check['min_contrast_ratio']}:1")
                could.append("labels/text are too pale to read")
            if check.get("min_color_diversity") is not None:
                will.append("colour diversity is at least "
                            f"{check['min_color_diversity']} "
                            "effective colours")
                could.append("the image is near-monochrome/flat")
            if check.get("max_blank_region_ratio") is not None:
                blank_cap = check["max_blank_region_ratio"]
                shown = (f"{blank_cap:.0%}"
                         if isinstance(blank_cap, (int, float))
                         and not isinstance(blank_cap, bool)
                         else repr(blank_cap))
                will.append("blank/background region is at most "
                            f"{shown} of the image")
                could.append("most of the canvas is empty")
            for _field, _label in (
                    ("min_palette_hues", "palette hue families"),
                    ("min_palette_harmony", "palette harmony"),
                    ("min_subject_coverage", "subject coverage"),
                    ("min_composition_balance",
                     "composition balance"),
                    ("min_hierarchy_layers", "hierarchy layers"),
                    ("min_gradient_texture",
                     "gradient/texture presence")):
                if check.get(_field) is not None:
                    will.append(
                        f"aesthetic richness: {_label} is at "
                        f"least {check[_field]} (deterministic "
                        "palette/subject/composition proxy, "
                        "not taste)")
                    could.append(
                        f"the picture is plain, garish, tiny-"
                        f"subject, unbalanced or flat on "
                        f"{_label}")
            for _field, _side in (
                    ("max_empty_band_ratio", "any side"),
                    ("max_empty_top_ratio", "top"),
                    ("max_empty_bottom_ratio", "bottom"),
                    ("max_empty_left_ratio", "left"),
                    ("max_empty_right_ratio", "right")):
                if check.get(_field) is not None:
                    cap = check[_field]
                    shown = (f"{cap:.0%}" if isinstance(
                        cap, (int, float))
                        and not isinstance(cap, bool)
                        else repr(cap))
                    will.append(
                        f"empty {_side} band is at most {shown} "
                        "of the frame (content bounding box "
                        "fills the composition)")
                    could.append(
                        f"a large empty {_side} band ships "
                        "(viewport/crop not fitted to content)")
            if check.get(
                    "max_interior_empty_region_ratio") is not None:
                cap = check["max_interior_empty_region_ratio"]
                shown = (f"{cap:.0%}" if isinstance(
                    cap, (int, float))
                    and not isinstance(cap, bool)
                    else repr(cap))
                will.append(
                    "largest interior empty panel region is at "
                    f"most {shown} of the content bounding box")
                could.append(
                    "a framed panel/section is mostly empty "
                    "inside an otherwise filled composition")
            if ctype == "screenshot" and not any(
                    check.get(field_name) is not None
                    for field_name in ("no_edge_clipping",
                                       "safe_margin_px",
                                       "min_contrast_ratio")):
                could.append("a clipped or pale label passes: no "
                             "visual-QA bound is claimed (warnings "
                             "are recorded in evidence only)")
        if ctype == "screenshot" and check.get("baseline"):
            max_diff = check.get("max_mean_diff", 2.0)
            will.append(
                f"it matches the baseline "
                f"{_shown_path(check['baseline'], claim)!r} "
                f"(same dimensions, mean difference at most "
                f"{max_diff}/255"
                + (", the default bound"
                   if "max_mean_diff" not in check else "")
                + (f", at most {check['max_changed_fraction']} of "
                   f"pixels visibly changed"
                   if check.get("max_changed_fraction") is not None
                   else "") + ")")
            could.append("it differs from the baseline (wrong "
                         "page, login wall, visual regression), "
                         "or the baseline is the shot itself")
        if ctype == "image" and isinstance(
                check.get("chart"), dict):
            chart = check["chart"]
            series = chart.get("series")
            if isinstance(series, list):
                named = ", ".join(
                    f"{e.get('label')}={e.get('value')}"
                    for e in series if isinstance(e, dict))
                source = f"the claimed series ({named})"
            else:
                source = (f"the data file {chart.get('data')!r} "
                          f"({chart.get('label_column')}/"
                          f"{chart.get('value_column')})")
            scale = chart.get("scale") or "linear"
            will.append(
                f"it is a {scale}-scale bar chart whose "
                f"measured bar length ratios match {source} "
                f"from baseline {chart.get('baseline', 0)} "
                f"within tolerance "
                f"{chart.get('tolerance', 0.08)}")
            could.append(
                "a bar is the wrong height, bars are reordered "
                "or missing, or the bars are not one solid "
                "colour separable from the background")
            if scale == "log":
                will.append(
                    "the log scale is disclosed as "
                    f"{chart.get('scale_label')!r} in the spec")
                could.append(
                    "the log axis is undisclosed, so readers "
                    "compare bar lengths as if linear")
            if chart.get("value_labels") is True:
                will.append(
                    "every value label appears in the spec, "
                    "so tiny bars still carry readable numbers")
            else:
                could.append(
                    "tiny bars carry no verified value labels "
                    "and cannot be judged from length alone "
                    "(readability warning in evidence)")
            if chart.get("min_bar_px") is not None:
                will.append(
                    f"every visible bar is at least "
                    f"{chart['min_bar_px']}px long")
            if chart.get("min_label_px") is not None:
                will.append(
                    f"spec label font sizes are at least "
                    f"{chart['min_label_px']}px")
            if chart.get("order") in ("descending",
                                      "ascending"):
                will.append(
                    f"bars are in {chart['order']} value order")
            if chart.get("spec"):
                will.append(
                    "every series label"
                    + (f", the title {chart['title']!r}"
                       if chart.get("title") else "")
                    + f" appears in the chart spec "
                      f"{chart['spec']!r} (text proof, no OCR)")
                could.append(
                    "a label or the title is missing from the "
                    "spec, so the rendered words are unverified")
            else:
                could.append(
                    "NOTE: no chart spec named, so labels/title "
                    "are not verified — bar lengths and order "
                    "only")
            if chart.get("baseline") and scale != "log":
                could.append(
                    f"NOTE: baseline {chart['baseline']} "
                    f"truncates the axis; bars are measured "
                    f"from it but visually exaggerate "
                    f"differences")
    elif ctype == "video":
        will.append(f"the video {path!r} exists and ffprobe can read it")
        could.append("the video is missing, corrupt, or ffprobe is absent")
        if check.get("min_duration") is not None:
            will.append(f"it runs at least {check['min_duration']} seconds")
            could.append("it is shorter (truncated render)")
        if check.get("max_duration") is not None:
            will.append(f"it runs at most {check['max_duration']} seconds")
            could.append("it runs longer than claimed")
        for field_name, word in (("width", "exactly"),
                                 ("min_width", "at least"),
                                 ("max_width", "at most")):
            if check.get(field_name) is not None:
                will.append(f"its width is {word} {check[field_name]}px")
                could.append("the resolution is wrong")
        for field_name, word in (("height", "exactly"),
                                 ("min_height", "at least"),
                                 ("max_height", "at most")):
            if check.get(field_name) is not None:
                will.append(f"its height is {word} {check[field_name]}px")
                could.append("the resolution is wrong")
        if check.get("has_audio") is True:
            will.append("it has an audio stream")
            could.append("the render has no sound track")
        elif check.get("has_audio") is False:
            will.append("it has NO audio stream")
            could.append("the render carries a sound track")
        if check.get("aspect_ratio") is not None:
            will.append(f"its displayed aspect ratio is "
                        f"{check['aspect_ratio']} (rotation-aware)")
            could.append("it is the wrong shape for the platform "
                         "(e.g. square/landscape claimed as 9:16)")
        if check.get("min_fps") is not None:
            will.append(f"it runs at least {check['min_fps']} fps")
            could.append("it is a low-fps slideshow export")
        if check.get("max_fps") is not None:
            will.append(f"it runs at most {check['max_fps']} fps")
            could.append("the frame rate is above the platform cap")
        for field_name in ("video_codec", "audio_codec"):
            if check.get(field_name) is not None:
                will.append(f"its {field_name.replace('_', ' ')} is "
                            f"{check[field_name]}")
                could.append("the codec will not play/embed where "
                             "it is being posted")
        for _field, _label in (
                ("min_palette_hues", "palette hue families"),
                ("min_palette_harmony", "palette harmony"),
                ("min_subject_coverage", "subject coverage"),
                ("min_composition_balance", "composition balance"),
                ("min_hierarchy_layers", "hierarchy layers"),
                ("min_gradient_texture",
                 "gradient/texture presence")):
            if check.get(_field) is not None:
                will.append(
                    f"median sampled-frame aesthetic richness: "
                    f"{_label} is at least {check[_field]}")
                could.append(
                    f"sampled frames are plain/garish/flat on "
                    f"{_label}")
        will.append("a frame is extracted as visual evidence"
                    + (f" at {check['frame_at']}s"
                       if check.get("frame_at") is not None else "")
                    + " and is not black/blank")
        could.append("the extracted frame is black (render produced "
                     "nothing visible)")
        if check.get("not_static") is True:
            will.append("sampled frames show structural change "
                        "(edges/picture area move — grain, "
                        "brightness pulsing, or an overlay over "
                        "one still is not motion)")
            could.append("the video is a static image with sound")
            could.append("too few frames can be sampled/decoded "
                         "to verify it moves")
    elif ctype == "video-score":
        if check.get("profile") == "sfx":
            will.append(f"slopgone scores {path!r} at least "
                        f"{check.get('min_score')}/100 under the sfx "
                        f"profile (declared SFX-only: speech timing "
                        f"and captions skipped, sparse-SFX loudness "
                        f"window, format/motion/peak still judged)")
        else:
            will.append(f"slopgone scores {path!r} at least "
                        f"{check.get('min_score')}/100 (dead air, "
                        f"captions, loudness, hook, format)")
        if check.get("captions_burned"):
            will.append("captions are declared burned-in and "
                        "credited as declared, not measured "
                        "(the receipt records the captions source)")
        elif check.get("profile") != "sfx":
            will.append("captions are measured on the judged "
                        "(default, else first) soft-subtitle "
                        "track -- cue coverage and text density "
                        "over speech seconds, so a one-cue stub "
                        "fails and a bitmap track is unverified; "
                        "no captions at all fails the captions "
                        "leg and caps the score at 84")
            could.append("there is no audio track, or captions "
                         "are missing/stub/unmeasurable")
        will.append("visual-quality legs warn (never cap) on "
                    "edge-clipped labels, low contrast, a "
                    "centre-stuck/tiny subject, judder, "
                    "single-scene monotony, and plain/garish "
                    "aesthetic richness; resolution/fps "
                    "floors are not gated by the score -- pin "
                    "min_width/min_height/min_fps on a paired "
                    "video check")
        for _field, _label in (
                ("min_palette_hues", "palette hue families"),
                ("min_palette_harmony", "palette harmony"),
                ("min_subject_coverage", "subject coverage"),
                ("min_composition_balance", "composition balance"),
                ("min_hierarchy_layers", "hierarchy layers"),
                ("min_gradient_texture",
                 "gradient/texture presence")):
            if check.get(_field) is not None:
                will.append(
                    f"median sampled-frame aesthetic richness: "
                    f"{_label} is at least {check[_field]} "
                    "(claimed floor fails, unlike the warn leg)")
                could.append(
                    f"sampled frames are plain/garish/flat on "
                    f"{_label}")
        will.append("colour is SDR bt709 post-ready: HDR "
                    "(PQ/HLG/Dolby Vision) fails the colour leg "
                    "and caps the score at 84")
        could.append("the colour is HDR (post-ready is SDR "
                     "bt709)")
        if check.get("audio_stream") is not None:
            will.append(
                f"silence/loudness legs judge audio stream "
                f"{check['audio_stream']} (0-based among audio "
                "streams), not the disposition-default track")
            could.append(
                f"there is no audio stream "
                f"{check['audio_stream']} to judge")
        if check.get("timeout") is not None:
            could.append(f"scoring runs longer than the timeout "
                         f"({check['timeout']}s)")
        could.append("the score is below the bar, or scoring errors")
    elif ctype == "diff":
        will.append(f"images {_shown_path(check.get('before'), claim)!r} "
                    f"and {_shown_path(check.get('after'), claim)!r} "
                    f"are compared pixel by pixel")
        could.append("either image is missing or unreadable")
        if check.get("max_mean_diff") is not None:
            will.append(f"they match (mean difference at most "
                        f"{check['max_mean_diff']}/255)")
            could.append("they look different (regression or wrong file)")
        elif check.get("min_mean_diff") is None \
                and check.get("min_changed_fraction") is None:
            will.append("they match (mean difference at most "
                        "2/255, the default bound)")
            could.append("they look different (regression or wrong file)")
        if check.get("min_mean_diff") is not None:
            will.append(f"they actually changed (mean difference at "
                        f"least {check['min_mean_diff']}/255)")
            could.append("they are identical (the edit never happened)")
        if check.get("max_changed_fraction") is not None:
            will.append(
                f"at most {check['max_changed_fraction']} of "
                f"pixels changed visibly")
            could.append("a region changed completely")
        if check.get("min_changed_fraction") is not None:
            will.append(
                f"at least {check['min_changed_fraction']} of "
                f"pixels changed visibly")
            could.append("only a global tint shifted")
        if check.get("same_dimensions") is not None:
            will.append(
                "their dimensions are "
                + ("the same" if check["same_dimensions"]
                   else "different"))
    elif ctype == "audio":
        will.append(f"the audio {path!r} exists and ffprobe can read it")
        could.append("the file is missing or has no audio stream")
        if check.get("min_duration") is not None:
            will.append(f"it runs at least {check['min_duration']} seconds")
            could.append("it is shorter than claimed")
        if check.get("max_duration") is not None:
            will.append(f"it runs at most {check['max_duration']} seconds")
            could.append("it runs longer than claimed")
        if check.get("not_silent", True):
            will.append("it is not silent (real, audible sound)")
            could.append("it is silent or near-silent")
        else:
            will.append("silence is allowed (not_silent: false)")
            could.append("NOTE: a silent track passes this part")
        if check.get("min_lufs") is not None:
            will.append(f"loudness is at least {check['min_lufs']} LUFS")
            could.append("it is too quiet")
        if check.get("max_lufs") is not None:
            will.append(f"loudness is at most {check['max_lufs']} LUFS")
            could.append("it is too loud / clipping territory")
        if check.get("max_true_peak_db") is not None:
            will.append(f"true peak is at most "
                        f"{check['max_true_peak_db']} dBTP")
            could.append("inter-sample overs clip on playback/encode")
        if check.get("max_dc_offset") is not None:
            will.append(f"DC offset is at most "
                        f"{check['max_dc_offset']} of full scale")
            could.append("a DC offset wastes headroom / clicks")
        if check.get("max_clipped_ratio") is not None:
            will.append(f"at most {check['max_clipped_ratio']} of "
                        f"the worst channel's samples sit in the "
                        f"top 1 dB bucket, or flat-topped past "
                        f"a pure sine's peak-bucket share at any "
                        f"level")
            could.append("the audio is hard-clipped")
        for field_name in ("audio_codec", "channels", "sample_rate"):
            if check.get(field_name) is not None:
                will.append(f"{field_name} is {check[field_name]!r}")
                could.append(f"the {field_name} is something else")
        if check.get("audio_stream") is not None:
            # A selector, not an assertion about the track: it
            # names which stream every other audio bound judges,
            # overriding the disposition-default track (explicit
            # 0 included), and fails if that stream does not exist.
            will.append(
                f"audio stream {check['audio_stream']} (0-based "
                "among audio streams) is the judged track, not "
                "the disposition-default track")
            could.append(
                f"there is no audio stream "
                f"{check['audio_stream']} to judge")
        if check.get("max_events_per_second") is not None:
            will.append(f"at most {check['max_events_per_second']} "
                        f"sound onsets per second")
            could.append("effects fire wall-to-wall")
        if check.get("min_silence_ratio") is not None:
            will.append(f"at least {check['min_silence_ratio']} of "
                        f"the track is quiet between sounds")
            could.append("sound fills nearly every moment")
        if check.get("max_silence_ratio") is not None:
            will.append(f"at most {check['max_silence_ratio']} of "
                        f"the track is silent (not a click padded "
                        f"with silence)")
            could.append("the track is mostly silence")
        if check.get("max_end_spike_db") is not None:
            will.append(f"the ending is at most "
                        f"{check['max_end_spike_db']} dB louder than "
                        f"the body")
            could.append("a forced finale/charge-up climaxes at "
                         "the end")
        if check.get("max_tail_slope_db_per_second") is not None:
            will.append("loudness does not swell through the last "
                        "quarter")
            could.append("a charge-up swell builds to nothing")
        if check.get("min_motion_correlation") is not None:
            will.append("loudness tracks visual motion")
            could.append("sound energy ignores what is on screen")
        if check.get("timeout") is not None:
            could.append(f"analysis runs longer than the timeout "
                         f"({check['timeout']}s)")
    elif ctype == "url":
        method = str(check.get("method", "GET")).upper()
        will.append(f"{_shown_url(check.get('url'))} answers an "
                    f"HTTP {method} request"
                    + ("" if "method" in check else " (default)"))
        could.append("the server is down, unreachable, or too slow")
        could.append("NOTE: --no-commands (safe mode) fetches "
                     "only public addresses -- loopback/private/"
                     "link-local/cloud-metadata targets, including "
                     "via DNS or redirects, FAIL blocked; without "
                     "safe mode this fetches exactly what it names")
        headers = check.get("headers")
        if isinstance(headers, dict) and headers:
            will.append("it is fetched with headers: "
                        + ", ".join(sorted(str(k) for k in headers))
                        + " (values not shown)")
        if check.get("follow_redirects", True):
            will.append("redirects are followed to the final page")
            could.append("a redirect lands on a login/error page")
        else:
            will.append("redirects are NOT followed — the 3xx "
                        "response itself is asserted")
            could.append("the server answers 200 directly, or "
                         "redirects somewhere else")
        expect = check.get("expect_status", 200)
        will.append(f"it returns status {expect}"
                    + ("" if "expect_status" in check
                       else " (the default)"))
        could.append("it returns a different status (404, 500, redirect "
                     "to a login page)")
        timeout = check.get("timeout", 15)
        could.append(f"it takes longer than the timeout "
                     f"({timeout}s"
                     + ("" if "timeout" in check else ", the default")
                     + ", total deadline)")
        if method == "HEAD" and (check.get("contains")
                                 or check.get("not_contains")):
            could.append("NOTE: a HEAD response has no body, so "
                         "contains/not_contains cannot pass")
        for needle in _needles(check.get("contains")):
            will.append(f"the page body contains {needle!r}")
            could.append(f"{needle!r} is not on the page (wrong page, "
                         f"error page, stale deploy)")
        for needle in _needles(check.get("not_contains")):
            will.append(f"the page body does not contain {needle!r}")
            could.append(f"the forbidden text {needle!r} is on the page")
        expect_headers = check.get("expect_headers")
        if isinstance(expect_headers, dict):
            for name, value in expect_headers.items():
                will.append(
                    f"the final response header {name!r} is "
                    f"{value!r}")
                could.append(
                    f"header {name!r} is missing or has a "
                    f"different value (wrong deploy, missing "
                    f"security header)")
        absent_headers = check.get("not_expect_headers")
        if isinstance(absent_headers, list):
            for name in absent_headers:
                will.append(
                    f"the final response has no {name!r} header")
                could.append(
                    f"header {name!r} is present (leaked server "
                    f"banner, stale config)")
        env_headers = check.get("headers_from_env")
        if isinstance(env_headers, dict) and env_headers:
            will.append(
                "secret headers are sent from environment "
                "variables: "
                + ", ".join(f"{k} (${v})" for k, v in
                            sorted(env_headers.items()))
                + " (values never shown)")
            could.append(
                "a named environment variable is unset, so the "
                "check fails before fetching")
        assertions = check.get("json_assertions")
        if isinstance(assertions, list):
            for entry in assertions:
                if not isinstance(entry, dict):
                    continue
                path = entry.get("path")
                if "equals" in entry:
                    will.append(
                        f"the JSON body at {path!r} equals "
                        f"{entry['equals']!r}")
                if "contains" in entry:
                    will.append(
                        f"the JSON body at {path!r} contains "
                        f"{entry['contains']!r}")
                if "type" in entry:
                    will.append(
                        f"the JSON body at {path!r} is type "
                        f"{entry['type']}")
                if "exists" in entry:
                    will.append(
                        f"the JSON path {path!r} is "
                        f"{'present' if entry['exists'] else 'absent'}")
                could.append(
                    f"the JSON body at {path!r} differs (wrong "
                    f"data, stale deploy, error payload)")
    elif ctype == "json":
        if inline_self_carrying(check):
            will.append("the inline data carried by the claim "
                        "itself parses as JSON (no artifact "
                        "file is read)")
            could.append("NOTE: inline data is supplied by "
                         "the claim, so asserting on it "
                         "passes by construction and earns "
                         "no proof — point path at the "
                         "artifact instead")
        else:
            will.append(f"{path!r} exists and parses as JSON")
            could.append("the file is missing or is not valid JSON")
        if check.get("key") is not None:
            if check.get("exists") is False:
                will.append(f"the key {check['key']!r} is ABSENT")
                could.append(f"the key {check['key']!r} is present")
                if "equals" in check or "contains" in check:
                    could.append("NOTE: equals/contains beside "
                                 "exists:false can never pass — "
                                 "an absent value equals nothing")
            else:
                will.append(f"the key {check['key']!r} is present")
                could.append(f"the key {check['key']!r} is absent")
        elif "exists" in check:
            could.append("NOTE: exists without a key asserts "
                         "nothing and fails the check")
        if "equals" in check:
            will.append(f"its value equals {check['equals']!r}")
            could.append("the value is something else")
        if "contains" in check:
            will.append(f"its value contains {check['contains']!r}")
            could.append("the expected value is not in there")
        for needle in _needles(check.get("not_contains")):
            will.append(f"the file text does not contain {needle!r}")
            could.append(f"the forbidden text {needle!r} is in it")
    elif ctype == "text":
        if inline_self_carrying(check):
            will.append("the inline string carried by the "
                        "claim itself is the text judged (no "
                        "artifact file is read)")
            could.append("NOTE: inline text is supplied by "
                         "the claim, so asserting on it "
                         "passes by construction and earns "
                         "no proof — point path at the "
                         "artifact instead")
        else:
            will.append(f"the text file {path!r} exists")
            could.append("the file is missing")
        for needle in _needles(check.get("contains")):
            will.append(f"it contains {needle!r}")
            could.append(f"{needle!r} is not in it")
        for needle in _needles(check.get("not_contains")):
            will.append(f"it does not contain {needle!r}")
            could.append(f"the forbidden text {needle!r} is in it")
        if check.get("regex"):
            will.append(f"it matches the pattern /{check['regex']}/")
            could.append("nothing in the file matches the pattern")
        if check.get("min_length") is not None:
            will.append(f"it is at least {check['min_length']} "
                        f"visible characters")
            could.append("it is shorter (stub or truncated) "
                     "or padded with repeated words")
        _explain_citations(check, will, could)
        _completeness_explain(check, will, could)
    elif ctype == "document":
        will.append(f"the document {path!r} exists and its text "
                    f"can be extracted (PDF/DOCX/XLSX/MD/TXT)")
        could.append("the file is missing, corrupt, or an "
                     "unsupported format")
        for needle in _needles(check.get("contains")):
            will.append(f"the extracted text contains {needle!r}")
            could.append(f"{needle!r} is not in the document")
        for needle in _needles(check.get("not_contains")):
            will.append(f"the extracted text does not contain "
                        f"{needle!r}")
            could.append(f"the forbidden text {needle!r} is in it")
        if check.get("regex"):
            will.append(f"the extracted text matches the pattern "
                        f"/{check['regex']}/")
            could.append("nothing in the document matches the pattern")
        if check.get("min_length") is not None:
            will.append(f"the extracted text is at least "
                        f"{check['min_length']} unique visible "
                        f"characters (copied repeats count once)")
            could.append("it is shorter (stub, truncated, or "
                         "padded with copied repeats)")
        entries = check.get("consistent_values")
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                label = entry.get("label")
                files = entry.get("files")
                others = ", ".join(
                    str(f) for f in files) if isinstance(
                        files, list) else "the listed files"
                want = (f" and equals {entry['value']!r}"
                        if "value" in entry else "")
                will.append(
                    f"the value {label!r} is present in this "
                    f"document and in {others}, and agrees "
                    f"everywhere{want} (formatting like $1,000 "
                    f"vs 1000 counts as agreement)")
                could.append(
                    f"{label!r} is missing from one of the "
                    f"files, states two values in one file, or "
                    f"differs between files")
        entries = check.get("table_data")
        if isinstance(entries, list):
            for entry in entries:
                if not isinstance(entry, dict):
                    continue
                rounding = (
                    f"rounded to {entry['decimals']} decimal "
                    f"place(s)" if entry.get("decimals") is not None
                    else f"within tolerance "
                         f"{entry.get('tolerance', 0)}"
                         + (f" + {entry['relative_tolerance']} "
                            f"relative"
                            if entry.get("relative_tolerance")
                            else ""))
                will.append(
                    f"every numeric cell of the markdown table "
                    f"matching {entry.get('data')!r} agrees with "
                    f"its data row/column, {rounding}")
                could.append(
                    "a table cell differs from the data beyond "
                    "the stated rounding, a row/column is "
                    "missing or unmatched, or keys repeat")
        for field_name, word in (("pages", "exactly"),
                                 ("min_pages", "at least"),
                                 ("max_pages", "at most")):
            if check.get(field_name) is not None:
                will.append(f"it has {word} {check[field_name]} "
                            f"page(s)")
                could.append("the page count differs, or is "
                             "unknown for this format (unknown "
                             "fails rather than guesses)")
        _explain_citations(check, will, could)
        _completeness_explain(check, will, could)
    elif ctype == "data":
        raw_fmt = check.get("format")
        # The engine normalizes case/space and ndjson->jsonl;
        # explain names the format that will actually parse.
        fmt = (raw_fmt.strip().lower().replace("ndjson", "jsonl")
               if isinstance(raw_fmt, str) and raw_fmt.strip()
               else "inferred from the extension")
        will.append(f"the dataset {path!r} exists and parses as "
                    f"tabular data ({fmt})")
        could.append("the file is missing or does not parse")
        min_rows = check.get("min_rows", 1)
        will.append(f"it has at least {min_rows} data row(s)"
                    + ("" if "min_rows" in check
                       else " (the default)"))
        could.append("it has fewer rows (empty or truncated export)")
        for column in _needles(check.get("columns")):
            will.append(f"it has a column {column!r}")
            could.append(f"the column {column!r} is missing")
        column_types = check.get("column_types")
        if isinstance(column_types, dict):
            for column, kind in column_types.items():
                will.append(f"column {column!r} non-null values "
                            f"are {kind} typed")
                could.append(f"column {column!r} is missing, "
                             f"holds other types, or has no "
                             f"non-null values to prove the type")
        for column in _needles(check.get("no_nulls_in")):
            will.append(f"column {column!r} has no null/empty "
                        f"values")
            could.append(f"column {column!r} has gaps")
        for needle in _needles(check.get("not_contains")):
            will.append(f"it does not contain {needle!r}")
            could.append(f"the forbidden text {needle!r} is in it")
    elif ctype == "archive":
        raw_fmt = check.get("format")
        fmt = (raw_fmt.strip().lower()
               if isinstance(raw_fmt, str) and raw_fmt.strip()
               else "detected from the bytes (zip or tar)")
        will.append(f"the archive {path!r} exists, parses as {fmt}, "
                    f"and every member's contents verify (nothing "
                    f"is extracted)")
        could.append("the file is missing, corrupt, truncated, or "
                     "not a zip/tar archive")
        will.append("no member is unsafe (traversal, absolute, "
                    "backslash, link, device/fifo, setuid/setgid, "
                    "pax capability/ACL/xattr/filemode/realsize, "
                    "unknown pax hdrcharset, "
                    "duplicate or "
                    "case/unicode-twin, ancestor-directory "
                    "collision, Windows-rewritten, "
                    "invisible-format-name, "
                    "directory-payload, multi-volume, encrypted, "
                    "unsupported-method, or stored-size-lying "
                    "members always fail; truncated/garbage-padded "
                    "member streams and non-zero tar padding fail; "
                    "prepended/trailing/"
                    "orphan zip structure, unicode-path/ASi "
                    "extra-field renames, and appended tar data "
                    "fail too; nested zip/tar members "
                    "are scanned under their outer path and a "
                    "nested cab/deb/iso-style archive fails "
                    "unverifiable, renamed or not)")
        could.append("an unsafe or duplicate member is present, "
                     "including inside a nested archive")
        min_members = check.get("min_members", 1)
        will.append(f"it has at least {min_members} file member(s)"
                    + ("" if "min_members" in check
                       else " (the default)"))
        could.append("it has fewer file members (empty or "
                     "directory-only package)")
        if check.get("max_members") is not None:
            will.append(f"it has at most {check['max_members']} "
                        f"file member(s)")
            could.append("it has more file members than claimed")
        if check.get("max_total_bytes") is not None:
            will.append(f"its members total at most "
                        f"{check['max_total_bytes']} uncompressed "
                        f"byte(s)")
            could.append("its uncompressed total exceeds the bound")
        for pattern in _needles(check.get("contains")):
            will.append(f"a member matches {pattern!r}")
            could.append(f"no member matches {pattern!r}")
        for pattern in _needles(check.get("not_contains")):
            will.append(f"no member matches {pattern!r}")
            could.append(f"a forbidden member matches {pattern!r}")
        if check.get("sha256"):
            will.append("its sha256 matches the claimed pin")
            could.append("its sha256 differs from the pin")
    else:
        will.append(f"a {ctype!r} check runs")
        could.append("the check type is unknown to this version")

    max_age = check.get("max_age_seconds", claim.max_age_seconds)
    # Engine freshness (_freshness_failures): file-backed types only,
    # skipped entirely for exists:false, both sides of a diff, and a
    # future-dated mtime fails instead of counting as age 0.
    if ctype in FRESH_TYPES and max_age is not None \
            and check.get("exists") is not False \
            and not inline_self_carrying(check) \
            and (check.get("path") or ctype == "diff"):
        subject = ("both images are" if ctype == "diff"
                   else "the evidence is")
        will.append(f"{subject} fresh (modified within the last "
                    f"{_fmt_age(max_age)})")
        could.append("the evidence is stale — an old file recycled as "
                     "new proof")
        could.append("the evidence is future-dated (mtime ahead "
                     "of now cannot prove freshness)")
        could.append("the operator's --max-age-seconds ceiling "
                     "tightens this window at check time "
                     "(strictest limit wins)")
    # De-duplicate, keep order.
    could = list(dict.fromkeys(could))
    return will, could


def _truncate_lines(lines: list, limit: int = 30) -> list:
    """Display cap for one check's will/could list. A check may
    carry 1,000 needles per field; listing every one made
    explain output (and its redaction passes) the denial of
    service. The summary line is honest about the cut; lint
    and check still evaluate every needle."""
    if len(lines) <= limit:
        return lines
    return lines[:limit] + [
        f"… and {len(lines) - limit} more assertion(s) not "
        f"listed (display truncated; every needle is still "
        f"linted and checked)"]


def _truncate_text(value, limit: int = 2000):
    if isinstance(value, str) and len(value) > limit:
        return value[:limit] + "…[truncated]"
    return value


def explain_claim(claim) -> dict:
    """Structured plain-language explanation. Runs nothing."""
    checks = []
    sources = getattr(claim, "check_sources", []) or []
    for i, check in enumerate(claim.checks):
        # Pre-truncate huge needle/column lists before building
        # a will/could string per needle (2000 checks x 1000
        # needles built 4M strings only to truncate them).
        extra = 0
        shown_check = check
        for field_name in ("contains", "not_contains",
                           "stdout_contains", "stderr_contains",
                           "stdout_not_contains",
                           "stderr_not_contains", "columns",
                           "no_nulls_in"):
            value = check.get(field_name)
            if isinstance(value, list) and len(value) > 35:
                if shown_check is check:
                    shown_check = dict(check)
                extra += len(value) - 35
                shown_check[field_name] = value[:35]
        will, could = _explain_check(shown_check, claim)
        could = _truncate_lines(could)
        if extra:
            hidden = extra + max(0, len(will) - 30)
            will = will[:30] + [
                f"… and {hidden} more needles or columns not "
                f"listed (display truncated; every needle is "
                f"still linted and checked)"]
        else:
            will = _truncate_lines(will)
        entry = {
            "index": i,
            "name": _check_name(check, i),
            "type": check.get("type", "?"),
            "will_verify": will,
            "could_fail": could,
        }
        if i < len(sources) and sources[i] \
                and sources[i] != getattr(claim, "source_path", ""):
            # Included-suite check: name its origin file so a
            # reviewer can tell which suite asserted what.
            entry["source"] = sources[i]
        checks.append(entry)
    # Execution-risk label, up front: explain is the safe look
    # at an untrusted claim, so it must say plainly what
    # `check` would execute/fetch before anyone runs it. The
    # per-check NOTE lines say it too, buried; this is the
    # label a reviewer scanning the top cannot miss.
    _raw_checks = [c for c in claim.checks if isinstance(c, dict)]
    _executes = any(
        c.get("type") == "command"
        or (c.get("type") == "screenshot"
            and (c.get("url") or c.get("chromium_path")))
        for c in _raw_checks)
    _fetches = any(c.get("type") == "url" or c.get("citations")
                   for c in _raw_checks)
    if _executes:
        execution_risk = (
            "high: `check` runs claim-supplied code with your "
            "permissions (command checks / screenshot capture). "
            "For an untrusted claim use --no-commands (safe "
            "mode): those checks FAIL blocked, never run.")
    elif _fetches:
        execution_risk = (
            "network: `check` fetches claim-supplied URLs. "
            "For an untrusted claim use --no-commands (safe "
            "mode), which fetches public addresses only.")
    else:
        execution_risk = None
    from .requirements import coverage as _req_coverage
    # Explain output gets pasted into issues/chat: source/includes
    # and any path embedded in task/name/needles go through the
    # same redaction as a receipt, and labelled credentials
    # (URL ?api_key=, Bearer ..., API_KEY=...) are redacted too.
    # Exact-scrub too: a task/name quoting a claim env/header
    # value bare carries no label for redact_secrets to match.
    # Bound after scrubbing, like summarize(): each will/could
    # line quotes the claim's path/command/url/needle verbatim,
    # and 30 capped lines of 200KB each is still a flood.
    return _bound_echo(_scrub_known_secrets(
        _redact_secrets_obj(redact_paths({
        "task": _truncate_text(claim.task),
        "claim": _truncate_text(claim.claim),
        "agent": _truncate_text(claim.agent),
        "source": claim.source_path,
        "includes": list(getattr(claim, "includes", []) or []),
        "max_age_seconds": claim.max_age_seconds,
        **({"input_lock": {
            "inputs": list(
                (getattr(claim, "input_lock", None) or {})
                .get("inputs") or []),
            "note": "locked provided inputs are verified "
                    "against the pre-work manifest before and "
                    "after checks; edited/replaced/deleted/"
                    "symlink-swapped inputs FAIL"}}
           if getattr(claim, "input_lock", None) else {}),
        "requirements": _req_coverage(claim),
        "checks": checks,
        **({"execution_risk": execution_risk}
           if execution_risk else {}),
        "note": "Nothing was run. This is what `showproof check` would "
                "verify, and how it could fail. PASS requires every "
                "check to pass and the judged evidence to still be "
                "the same files at the end of the run (identity "
                "re-verify: evidence swapped mid-run fails).",
    })), _known_secret_values({"task": claim.task,
                         "claim": claim.claim,
                         "agent": claim.agent,
                         "checks": claim.checks})))


def explain_text(claim) -> str:
    info = explain_claim(claim)
    lines = []
    if info["task"]:
        lines.append(f"Task: {info['task']}")
    if info["claim"] and info["claim"] != info["task"]:
        lines.append(f"Claim: {info['claim']}")
    if info["agent"]:
        lines.append(f"Agent: {info['agent']}")
    if info.get("includes"):
        lines.append(f"Includes {len(info['includes'])} claim file(s): "
                     + ", ".join(info["includes"]))
    lines.append(f"{len(info['checks'])} check(s) will be verified. "
                 f"Nothing has been run yet.")
    _req = info.get("requirements") or {}
    if _req.get("declared"):
        _np = [row["id"] for row in _req.get("items") or []
               if row.get("status") == "not_proven"]
        lines.append(
            f"Requirements: {_req.get('total', 0)} declared "
            f"({'pinned manifest' if _req.get('pinned') else 'in the claim itself, not pinned'}), "
            f"{_req.get('proven', 0)} mapped to checks"
            + (f", NOT PROVEN: {', '.join(_np)} -- verdict "
               f"will be PARTIAL, never PASS, until each is "
               f"mapped to a passing check" if _np else
               " -- every requirement must be proved by its "
               "mapped checks for a PASS")
            + ".")
    else:
        lines.append("Requirements: not declared -- a PASS "
                     "would cover only these checks, not a "
                     "requirements list.")
    if info.get("execution_risk"):
        lines.append(f"Execution risk: {info['execution_risk']}")
    if info.get("input_lock"):
        locked = info["input_lock"].get("inputs") or []
        lines.append(
            "Locked provided inputs (verified against the "
            "pre-work manifest before and after checks; "
            "edited/replaced/deleted/symlink-swapped FAILs): "
            + (", ".join(locked) if locked
               else "as listed in the manifest"))
    for entry in info["checks"]:
        lines.append("")
        lines.append(f"{entry['index'] + 1}. [{entry['type']}] "
                     f"{entry['name']}"
                     + (f" (from {entry['source']})"
                        if entry.get("source") else ""))
        lines.append("   Will verify:")
        lines += [f"     - {item}" for item in entry["will_verify"]]
        lines.append("   Could fail if:")
        lines += [f"     - {item}" for item in entry["could_fail"]]
    lines.append("")
    # Name the actual claim file (already display-redacted in info)
    # so the next command can be copied verbatim; a placeholder
    # made first-time users guess which path to substitute.
    source = info.get("source") or ""
    if source.startswith("-"):
        # shell_quote_path leaves -rf.json bare and argparse would
        # read it as flags; ./ keeps it a path.
        source = "./" + source
    target = shell_quote_path(source) if source else "<claim file>"
    lines.append("Verdict rule: PASS only if every check passes "
                 "and the judged evidence is unchanged at the "
                 "end of the run. "
                 f"Run it with: showproof check {target}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# lint
# ---------------------------------------------------------------------------

def _warn(warnings, level, check_name, message):
    warnings.append({"level": level, "check": check_name,
                     "message": message})


def _any_query_in_texts(queries, texts, budget, same=False):
    """(found, truncated): does any query occur inside a text?

    Pairwise comparison is quadratic in needle count (a check
    may carry 1000 needles per field across three fields, and
    lint on 2000 such checks hung >90s). Join the texts with a
    separator no query/text contains, count every 4-gram of
    the joined haystack once (C-speed findall + Counter), and
    only verify a query by searching the haystack when its
    rarest gram occurs more often than the query itself
    accounts for -- a containing text would contribute an
    extra occurrence of every gram. Distinct needles almost
    always settle on the gram count alone. Verification
    searches are budgeted in haystack characters; past the
    budget the answer is (False, True) and lint says the
    scan was truncated instead of silently passing it.
    `same` is the substring-needle case (queries are the
    texts; an occurrence outside the query's own span is a
    proper substring of another needle)."""
    queries = list(dict.fromkeys(q for q in queries if q))
    texts = list(dict.fromkeys(t for t in texts if t))
    if not queries or not texts or (same and len(texts) < 2):
        return False, False
    longest = max(len(t) for t in texts)
    if same:
        # A proper substring is strictly shorter than its
        # container: equal-length distinct needles (the
        # stuffed-claim shape) settle without the gram count,
        # and only shorter-than-longest needles can be
        # contained at all.
        queries = [q for q in queries if len(q) < longest]
        if not queries:
            return False, False
    elif min(len(q) for q in queries) > longest:
        # No query fits inside any single text, and the
        # separator below is chosen absent from every query,
        # so none can occur across texts either.
        return False, False
    joined_texts = "".join(texts)
    joined_queries = joined_texts if same else "".join(queries)
    separator = None
    for code in range(0xE000, 0xE100):
        candidate = chr(code)
        if candidate not in joined_texts \
                and candidate not in joined_queries:
            separator = candidate
            break
    if separator is None:  # needles cover the whole PUA block
        return False, True
    haystack = separator.join(texts)
    spans = {}
    if same:
        start = 0
        for text in texts:
            spans[text] = start
            start += len(text) + 1
    by_size = {}
    for query in queries:
        by_size.setdefault(min(4, len(query)), []).append(query)
    for size, group in by_size.items():
        gram_re = re.compile(rf"(?=(.{{{size}}}))", re.DOTALL)
        counter = Counter(gram_re.findall(haystack))
        for query in group:
            grams = gram_re.findall(query)
            rarest = min(set(grams), key=counter.__getitem__)
            if same:
                if counter[rarest] <= grams.count(rarest):
                    continue
            elif not counter[rarest]:
                continue
            if budget[0] < len(haystack):
                return False, True
            budget[0] -= len(haystack)
            if same:
                start = spans[query]
                at = haystack.find(query)
                if at != start \
                        or haystack.find(query, start + 1) != -1:
                    return True, False
            elif query in haystack:
                return True, False
    return False, False


def _has_substring_needle(needles, budget=None):
    """(found, truncated): one needle a proper substring of
    another. See _any_query_in_texts for the algorithm."""
    if budget is None:
        budget = [50_000_000]
    return _any_query_in_texts(needles, needles, budget,
                               same=True)


def _content_bearing(check) -> bool:
    """A check asserting artifact content a padded stub cannot
    satisfy: a specific needle/shape (strength's size-only
    calibration, so lint and score agree), a pinned JSON value,
    or a decode/spec assertion on media. A bare path, an opt-out
    alone, a stock/short needle, and a size recount command do
    not qualify."""
    if not isinstance(check, dict) \
            or check.get("exists") is False \
            or inline_self_carrying(check):
        return False
    ctype = check.get("type")
    if ctype in ("file", "text", "document", "data", "archive"):
        return not size_only_check(check)
    if ctype == "json":
        return "equals" in check or bool(check.get("contains"))
    if ctype in ("video", "video-score", "audio", "image",
                 "screenshot"):
        if ctype == "screenshot" and check.get("url"):
            return False
        return any(
            value is not None and value is not False
            for key, value in check.items()
            if key not in ("type", "name", "path",
                           "max_age_seconds", "exists"))
    return False


_UNFORMATTED_NUMBER_RE = re.compile(
    r"(?<![\w.,/-])(\$|\u20ac|\u00a3)?(\d{4,})(\.\d+)?"
    r"(\s*(?:km|kg|mb|gb|users?|people|items?|rows?|"
    r"dollars?|usd|eur|gbp|%))?(?![\w/-])",
    re.IGNORECASE)


def _unformatted_large_numbers(text):
    """[(shown, formatted)] for large display numbers in claim-
    visible UI/report text written without thousands grouping.
    Five-plus digits always count; four digits count only with
    a currency/unit context, so years and counts stay quiet.
    Lint never opens evidence files, so this judges the strings
    the claim itself pins (contains/require_text/title); the
    consistent_values runner records the same warning from the
    actual source text in evidence."""
    found = []
    if not isinstance(text, str):
        return found
    for match in _UNFORMATTED_NUMBER_RE.finditer(text):
        digits = match.group(2)
        if len(digits) < 5 and not (match.group(1)
                                    or match.group(4)):
            continue
        if int(digits) < 1000:
            continue
        shown = match.group(0).strip()
        formatted = (match.group(1) or "") + f"{int(digits):,}" \
            + (match.group(3) or "") + (match.group(4) or "")
        if (shown, formatted) not in found:
            found.append((shown, formatted))
        if len(found) >= 3:
            break
    return found


def lint_claim(claim, strength=None) -> list:
    """Warnings about weak proof. Returns [{level, check, message}].

    `strength` lets a caller that already scored the claim (the
    CLI prints the score too) share that one proof_strength pass
    instead of lint + lint_text + the JSON emitter each
    re-scoring a huge claim from scratch."""
    warnings = []
    # Shared verification budget (haystack chars) for the
    # substring/contradiction needle scans; see
    # _any_query_in_texts. Exhaustion is reported, not silent.
    scan_budget = [50_000_000]
    scan_truncated = False
    checks = claim.checks
    # Validation caps a claim at 20,000 needles total, but
    # lint_claim also accepts a Claim built without validation.
    # Past the cap, per-needle scans (secret shapes, substring,
    # contradiction, short needles, duplicate canon) stop at
    # the budget and lint says so, instead of hanging on
    # 2000 checks x 1000 needles.
    needle_fields = ("contains", "not_contains",
                     "stdout_contains", "stderr_contains",
                     "stdout_not_contains", "stderr_not_contains")
    total_needles = sum(
        len(check[field_name])
        if isinstance(check.get(field_name), list)
        else 1 if check.get(field_name) is not None else 0
        for check in checks if isinstance(check, dict)
        for field_name in needle_fields)
    needles_scanned = 0
    if total_needles > 20000:
        _warn(warnings, "warn", "claim",
              f"claim carries {total_needles} needles, over "
              f"the 20,000 total-needles cap validation "
              f"enforces: per-needle lint is truncated past "
              f"the first 20,000 needles. Split the claim or "
              f"drop redundant needles.")
    types = [c.get("type") for c in checks]
    text = f"{claim.task} {claim.claim}"
    # Requirements coverage: mapping holes already fail at load;
    # what lint must name is the honest-but-not-done state --
    # NOT PROVEN requirements (error: verdict PARTIAL, strength
    # capped, never PASS), self-declared inline requirements,
    # and named checks no requirement maps to. No requirements
    # at all stays silent here (back-compat); the receipt says
    # not_declared instead of nagging every legacy claim.
    from .requirements import coverage as _req_cov
    from .requirements import unmapped_check_names as _unmapped
    _cov = _req_cov(claim)
    if _cov["declared"] and _cov["status"] == "invalid":
        _warn(warnings, "error", "claim",
              f"requirements declared but invalid/unresolved: "
              f"{_cov.get('error')}; coverage cannot be judged "
              f"and the claim cannot PASS.")
    elif _cov["declared"]:
        for _row in _cov["items"]:
            if _row["status"] == "not_proven":
                _warn(warnings, "error", "claim",
                      f"requirement {_row['id']} NOT PROVEN: "
                      f"{_row['text']} (declared not_proven: "
                      f"{_row.get('not_proven_reason', '')}); "
                      f"partial requirements coverage "
                      f"({_cov['proven']}/{_cov['total']} "
                      f"mapped) caps strength below the 80 "
                      f"gate and the verdict will be PARTIAL, "
                      f"never PASS -- map it to a check that "
                      f"proves it, or the work is not done.")
        if not _cov.get("pinned"):
            _warn(warnings, "warn", "claim",
                  "requirements are declared in the claim "
                  "itself, not pinned from a person/separate "
                  "process: strength caps at 89 and the "
                  "receipt says so. Pin a manifest "
                  "(requirements: {file, sha256}) when someone "
                  "else defines the bar.")
        _extra = _unmapped(claim)
        if _extra:
            _warn(warnings, "warn", "claim",
                  f"check(s) not mapped to any requirement: "
                  f"{', '.join(_extra[:6])}"
                  f"{', ...' if len(_extra) > 6 else ''}; "
                  f"extra evidence is fine, but it proves no "
                  f"declared requirement -- map it or drop "
                  f"the name confusion; a checked deliverable "
                  f"left unmapped caps strength at 79.")
    # A file size floor beside a content-bearing check on the
    # SAME artifact is a truncation guard, not size-only proof:
    # padding a stub to the floor still fails the sibling
    # (scaffold's measured claims are exactly this shape --
    # video/document/data content plus an 80% size floor, which
    # lint promised clean). A size floor with no such sibling,
    # or only a stock-needle/size-recount sibling, still warns.
    base_dir = getattr(claim, "base_dir", ".") or "."
    size_floor_paths = {
        _path_key(check.get("path"), base_dir)
        for check in checks
        if isinstance(check, dict)
        and check.get("type") == "file"
        and check.get("min_bytes") is not None
        and not check.get("contains")
        and not check.get("sha256")
        and isinstance(check.get("path"), str)
        and check.get("path")}
    content_paths = {
        _path_key(check.get("path"), base_dir)
        for check in checks
        if size_floor_paths
        and isinstance(check, dict)
        and isinstance(check.get("path"), str)
        and _path_key(check.get("path"), base_dir)
        in size_floor_paths
        and _content_bearing(check)}

    # Visual task, no visual evidence.
    visual_words = sorted({m.group(0).lower()
                           for m in _VISUAL_RE.finditer(text)})
    if visual_words and not (set(types) & VISUAL_TYPES):
        _warn(warnings, "warn", "claim",
              f"task sounds visual ({', '.join(visual_words[:4])}) but no "
              f"check carries visual evidence (image/screenshot/video/"
              f"diff). A file existing does not prove it looks right — "
              f"add a screenshot, image, or video check and view the "
              f"evidence.")

    # Claim-term coverage: strong checks about other work are
    # shallow proof of this claim (strength caps them moderate).
    # Name the uncovered terms so the fix is one check, not a
    # rewrite; names/absence needles/echo do not count.
    coverage_gap = _claim_coverage_gap(claim, checks)
    if coverage_gap is not None:
        # Every uncovered term may be display-unsafe (a path in
        # the task); then name none rather than "terms ()".
        shown_terms = ", ".join(coverage_gap["uncovered"][:6])
        named = f" ({shown_terms})" if shown_terms else ""
        _warn(warnings, "warn", "claim",
              "checks do not mention the claimed work's key "
              f"terms{named}: proof strength cannot exceed 74 "
              "(moderate) "
              "however strong the checks are, because they "
              "could pass with the claimed work missing. Add a "
              "check asserting on the claimed artifact, output, "
              "or behaviour, or narrow task/claim to what is "
              "checked. Check names, absence needles, and echo "
              "commands do not count as coverage.")

    # Freshness: file-like evidence with no age limit can be recycled.
    fresh_checks = [
        c for c in checks if c.get("type") in FRESH_TYPES
        and c.get("exists") is not False
        and not inline_self_carrying(c)
        and not (c.get("type") == "screenshot"
                 and not c.get("path"))]
    if fresh_checks and claim.max_age_seconds is None and not any(
            c.get("max_age_seconds") is not None for c in fresh_checks):
        _warn(warnings, "warn", "claim",
              "no freshness limit: old evidence would pass as new. "
              "Set max_age_seconds (top level or per file check).")
    # Effective window per fresh check: a per-check limit
    # overrides the claim-level one in the engine, so a huge
    # claim-level window every check tightens is dead text, not
    # a freshness hole — and a huge per-check window under a
    # tight claim-level limit is the real hole.
    ages = [a for a in [
        c.get("max_age_seconds", claim.max_age_seconds)
        for c in fresh_checks if c.get("exists") is not False]
        if isinstance(a, (int, float)) and not isinstance(a, bool)]
    if ages and max(ages) > 30 * 86400:
        _warn(warnings, "warn", "claim",
              f"max_age_seconds window is {_fmt_age(max(ages))}: that "
              f"is a freshness limit in name only — evidence from a "
              f"previous run would pass as new proof. Narrow it to a "
              f"day or less.")
    # Document numbers claimed but unpinned: task/claim/check name
    # says numbers match a source, yet the document check carries
    # no consistent_values/table_data -- dropping the pin while
    # keeping the numbers claim (other-agent bundle retest: PASS
    # 93, README numbers never cross-checked). A derived recount
    # command naming the document also pins them.
    _numbers_claim = re.compile(
        r"numbers?\s+(?:match|matching|agree|consistent)"
        r"|matching\s+(?:the\s+)?(?:sample|source|data)"
        r"|figures?\s+(?:match|agree)|totals?\s+match",
        re.IGNORECASE)
    for check in checks:
        if not isinstance(check, dict) \
                or check.get("type") != "document" \
                or check.get("consistent_values") \
                or check.get("table_data"):
            continue
        _doc_text = f"{text} {check.get('name') or ''}"
        if not _numbers_claim.search(_doc_text):
            continue
        _doc_path = str(check.get("path") or "")
        _recount = any(
            isinstance(c, dict) and c.get("type") == "command"
            and _doc_path and _doc_path in str(c.get("command") or "")
            and re.search(r"recount|consistent|match",
                          str(c.get("command") or "")
                          + str(c.get("name") or ""), re.IGNORECASE)
            for c in checks)
        if not _recount:
            _warn(warnings, "warn",
                  str(check.get("name") or "document"),
                  "document numbers are claimed to match a source "
                  "but no consistent_values pins them: sections/"
                  "tables prove shape, not figures, so drifted "
                  "README numbers pass. Add consistent_values "
                  "naming source + README/report per number, "
                  "table_data, or a derived recount command.")
    # Cross-command needle: a test-runner command asserting a
    # needle that belongs to another command's output (the entry
    # point's "Total revenue: ..." on the unittest check) can
    # never come from that command's own stdout -- or passes only
    # because the runner echoes it. Needles must come from the
    # command they sit on.
    _cmd_checks = [c for c in checks if isinstance(c, dict)
                   and c.get("type") == "command"]
    _runner_re = re.compile(
        r"\b(?:unittest|pytest|jest|vitest|mocha|go\s+test|"
        r"cargo\s+test|npm\s+(?:run\s+)?test)\b", re.IGNORECASE)
    _runner_out = re.compile(
        r"^(?:Ran\s+\d+\s+tests?|OK\b|FAILED\b|\d+\s+passed|"
        r"test result:|PASS\b|FAIL\b)", re.IGNORECASE)
    for check in _cmd_checks:
        if not _runner_re.search(str(check.get("command") or "")):
            continue
        _own = {n for n in _needles(check.get("stdout_contains"))
                if isinstance(n, str)}
        _others = {n for c in _cmd_checks if c is not check
                   for n in _needles(c.get("stdout_contains"))
                   if isinstance(n, str)}
        for needle in sorted(_own & _others):
            if _runner_out.search(needle.strip()):
                continue
            _warn(warnings, "warn",
                  str(check.get("name") or "command"),
                  f"stdout_contains needle {needle!r} belongs to "
                  "another command check's output, not this test "
                  "runner's: a needle must come from the command "
                  "it sits on. Assert runner output here (Ran N "
                  "tests / OK / N passed) and leave result "
                  "needles on the entry-point command.")
    # Exact duplicates (name/freshness aside) are one assertion.
    seen_checks = set()
    for check in checks if total_needles <= 20000 else []:
        canon = repr(sorted(
            ((k, repr(v)) for k, v in check.items()
             if k not in ("name", "max_age_seconds"))))
        if canon in seen_checks:
            _warn(warnings, "warn", "claim",
                  "duplicate check: the same assertion appears more "
                  "than once and scores once. Replace the copy with "
                  "an independent check.")
            break
        seen_checks.add(canon)

    if len(checks) == 1:
        _warn(warnings, "warn", "claim",
              "only one check: easy to pass by accident. Add an "
              "independent second check (content + command).")

    # Both fields, always (skill rule): task says what was asked,
    # claim says what the receipt must prove. A task-only draft
    # is incomplete, and claim-only is masked by the parser
    # copying claim into task -- the raw mapping is the only
    # place the missing field is still visible, so read presence
    # from it when it carries either field.
    _raw = getattr(claim, "raw", None)
    if isinstance(_raw, dict) and ("task" in _raw
                                   or "claim" in _raw):
        _task_text = _raw.get("task")
        _claim_text = _raw.get("claim")
    else:
        _task_text = claim.task
        _claim_text = claim.claim
    _has_task = isinstance(_task_text, str) \
        and bool(_task_text.strip())
    _has_claim = isinstance(_claim_text, str) \
        and bool(_claim_text.strip())
    if not _has_task and not _has_claim:
        _warn(warnings, "warn", "claim",
              "no task/claim text: a receipt nobody can read proves "
              "nothing to a human. State what was done.")
    elif not _has_claim:
        _warn(warnings, "warn", "claim",
              "no claim text: a task-only draft is incomplete -- "
              "both task and claim are required. State what the "
              "receipt must prove in claim.")
    elif not _has_task:
        _warn(warnings, "warn", "claim",
              "no task text: a claim-only draft is incomplete -- "
              "both task and claim are required. State what was "
              "asked in task.")
    # REPLACE_ME in the top-level text: strength caps it weak,
    # but the per-check placeholder scan never sees task/claim,
    # so filling every check and leaving the template task
    # linted with only a generic weak-strength line (and agent
    # was not capped at all). Name the field, error level,
    # like the per-check placeholder.
    for _field, _value in (("task", _task_text),
                           ("claim", _claim_text),
                           ("agent", getattr(claim, "agent", ""))):
        if isinstance(_value, str) and _value \
                and _placeholder_search(_value):
            _warn(warnings, "error", "claim",
                  f"{_field} still contains a REPLACE_ME "
                  f"placeholder from `showproof init` (however "
                  f"respelled) — replace it with the real "
                  f"{'task' if _field == 'task' else _field} "
                  f"text.")

    if secret_shaped_in(text):
        _warn(warnings, "warn", "claim",
              "task/claim text looks like it contains a secret "
              "(credential/PII-shaped value, however split or "
              "respelled): claims and evidence "
              "bundles get shared, and explain/lint redaction "
              "does not scrub the claim file itself. Remove it "
              "and rotate it if it was real.")

    for i, check in enumerate(checks):
        name = _check_name(check, i)
        ctype = check.get("type")
        needles_scanned += sum(
            len(check[field_name])
            if isinstance(check.get(field_name), list)
            else 1 if check.get(field_name) is not None else 0
            for field_name in needle_fields)
        scan_needles = needles_scanned <= 20000
        if scan_needles:
            # not_contains: REPLACE_ME is a gate asserting absence
            # (scaffold sets it), not an unfilled placeholder. The
            # command stdout/stderr_not_contains gates are the same
            # shape and get the same exemption.
            blob = " ".join(str(v) for k, v in check.items()
                            if k not in ("not_contains",
                                         "stdout_not_contains",
                                         "stderr_not_contains"))
            if _placeholder_search(blob):
                _warn(warnings, "error", name,
                      "still contains a REPLACE_ME placeholder from "
                      "`showproof init` (however respelled) — replace "
                      "it with real evidence.")
            # One scan per field over the joined needles, not
            # one per needle (20,000 scans on a stuffed claim).
            # The separator is chosen so a shape cannot form
            # across needles: ";" breaks token/label values,
            # and the leading "and" is a prose-continuation
            # word the whitespace-dropped view stops at, so a
            # needle ending "password is" beside a token-like
            # needle does not join into a labelled secret.
            # (The old NUL separator did the opposite: it is
            # fold-suspicious, so every honest joined field
            # paid the full folded+labelled scan, and the
            # folded view dropped the NUL and collapsed the
            # spaces, joining "api_key=" to the next needle
            # into a cross-needle false hit.)
            secret_fields = []
            for f in ("contains", "not_contains",
                      "stdout_contains", "stderr_contains",
                      "stdout_not_contains",
                      "stderr_not_contains", "equals", "regex"):
                values = [n for n in _needles(check.get(f))
                          if isinstance(n, str)]
                if f == "equals" and check.get(f) is not None \
                        and not isinstance(check[f], str):
                    values.append(str(check[f]))
                if values:
                    joined = " and ; ".join(values)
                    # Same scan that masks receipts, split and
                    # respelled spellings included: a hand-
                    # written needle carrying an invisible-
                    # split token warned nothing while scaffold
                    # refused to pin the identical text.
                    if len(joined) <= 50000 and \
                            secret_shaped_in(joined) or \
                            len(joined) > 50000 and any(
                                secret_shaped_in(v)
                                for v in values):
                        secret_fields.append(f)
            if secret_fields:
                _warn(warnings, "warn", name,
                      f"{', '.join(secret_fields)} looks like it "
                      f"contains a secret (credential/PII-shaped "
                      f"value, however split or respelled): "
                      f"claims and evidence bundles get "
                      f"shared, and explain/lint redaction does "
                      f"not scrub the claim file itself. Assert a "
                      f"non-secret marker instead, and rotate it "
                      f"if it was real.")

        if ctype == "command":
            assessed = command_assessment(check)
            if assessed["trivial"]:
                _warn(warnings, "warn", name,
                      f"command is echo-only/trivial "
                      f"(`{assessed['shown']}`): it passes even if "
                      f"the work does not exist. Run the real thing "
                      f"— tests, build, or the program itself.")
            elif assessed["masked"]:
                _warn(warnings, "warn", name,
                      f"command failure is masked "
                      f"(`{assessed['shown']}`): the trailing "
                      f"command decides the exit code, so the check "
                      f"passes even when the real command fails. "
                      f"Drop the `|| true` / `; echo` / `| cat` tail "
                      f"(or chain with `&&`).")
            if assessed.get("negated"):
                _warn(warnings, "warn", name,
                      f"command is negated (`{assessed['shown']}`): "
                      f"`!` inverts the exit code, so the check "
                      f"passes when the command fails and earns no "
                      f"test-count proof. Run it unnegated, or use "
                      f"expect_exit to state a failure expectation.")
            for needle in assessed.get("self_printed", []):
                _warn(warnings, "warn", name,
                      f"output needle {needle!r} is printed by "
                      f"the command itself (echo/printf/literal "
                      f"print, the grep pattern, or handed to the "
                      f"program verbatim as an argument/env "
                      f"value): it appears "
                      f"whether or not the work is real and earns "
                      f"no proof. Assert output only the real "
                      f"work produces.")
            for mode in assessed["weak_modes"]:
                _warn(warnings, "warn", name,
                      f"weak command mode (`{assessed['shown']}`): "
                      f"{mode}.")
            if check.get("min_tests_passed") is not None \
                    and assessed["test_runner"] is False:
                _warn(warnings, "warn", name,
                      "min_tests_passed beside a command that "
                      "is not a test runner: a summary printed "
                      "by the program itself is not a runner's "
                      "count, so it earns no test-count proof. "
                      "Run the suite, or assert output instead.")
            if assessed.get("provenance") == "unverifiable":
                _warn(warnings, "warn", name,
                      "test-count bounds unverifiable: the "
                      "command is a wrapper/tool/local/unknown "
                      "program with no expect_runner "
                      "declaration, so min_tests_passed/"
                      "max_tests_skipped will FAIL. Add "
                      "expect_runner naming the runner it "
                      "invokes live (for example \"unittest\" "
                      "for a wrapper script, \"make\" for "
                      "ci.sh -> make test), or expect_runner "
                      "\"custom\" for a declared custom "
                      "runner, or run the runner directly.")
            elif assessed.get("provenance") == "declared-custom":
                _warn(warnings, "warn", name,
                      "expect_runner custom is declared trust: "
                      "test-count bounds are checked but the "
                      "runner identity is unverified, so "
                      "strength caps the command credit at 8 "
                      "and bounds earn no bonus. Prefer a "
                      "named runner or a direct invocation.")
            elif assessed.get("provenance") == "self-printed":
                _warn(warnings, "warn", name,
                      "summary-shaped literal in the command: "
                      "the test-count summary is self-printed "
                      "and min_tests_passed/max_tests_skipped "
                      "will FAIL. Remove the printed summary "
                      "and run the real test runner.")
            for reason in assessed["dangerous"]:
                _warn(warnings, "warn", name,
                      f"dangerous command (`{assessed['shown']}`): "
                      f"{reason}. Lint does not block it, but "
                      f"checking this claim has side effects — "
                      f"confirm the target is intended.")
            env = check.get("env")
            if isinstance(env, dict) \
                    and "SHOWPROOF_CHAIN_KEY" in env:
                _warn(warnings, "warn", name,
                      "command env sets SHOWPROOF_CHAIN_KEY: the "
                      "engine withholds the verifier's chain key "
                      "from command checks, and the claim "
                      "overriding it can sign history entries "
                      "with a claim-chosen key.")
            if check.get("min_tests_passed") == 1:
                _warn(warnings, "warn", name,
                      "min_tests_passed is 1: a suite filtered down "
                      "to a single test passes. If the suite really "
                      "has 1 test, keep 1 -- honest, warning only, "
                      "move on; never raise it to silence lint. "
                      "Otherwise set it near the suite's real size "
                      "or add tests.")
            if check.get("expect_exit", 0) != 0:
                # Error-path proof is legitimate when the failure
                # output is pinned: exit code + distinctive needle
                # proves the intended error, not any crash. Bare
                # non-zero exit proves only that something failed.
                _err_needles = []
                for _k in ("stdout_contains", "stderr_contains"):
                    _v = check.get(_k)
                    _err_needles += _v if isinstance(_v, list) else [_v]
                if not any(isinstance(n, str) and len(n) >= 8
                           for n in _err_needles):
                    _warn(warnings, "warn", name,
                          f"expect_exit is {check['expect_exit']}, not 0, "
                          f"with no distinctive stdout/stderr needle: "
                          f"any crash passes. Pin the intended error "
                          f"message (stderr_contains), or wrap in a "
                          f"test asserting the failure.")
            if check.get("max_tests_skipped") is not None \
                    and check.get("min_tests_passed") is None:
                _warn(warnings, "warn", name,
                      "max_tests_skipped without min_tests_passed: a "
                      "suite that ran zero tests (0 passed, 0 "
                      "skipped) still passes. Add min_tests_passed.")
            if isinstance(check.get("max_tests_skipped"), int) \
                    and isinstance(check.get("min_tests_passed"),
                                   int) \
                    and check["max_tests_skipped"] > 10 \
                    and check["max_tests_skipped"] \
                    > check["min_tests_passed"]:
                _warn(warnings, "warn", name,
                      f"max_tests_skipped is "
                      f"{check['max_tests_skipped']} against "
                      f"min_tests_passed "
                      f"{check['min_tests_passed']}: more tests "
                      f"may skip than must pass. Bound skips "
                      f"near zero.")
            if check.get("min_tests_passed") is not None \
                    and check.get("expect_exit", 0) != 0:
                _warn(warnings, "warn", name,
                      "min_tests_passed with a non-zero expect_exit: "
                      "the counts are still verified, but a failing "
                      "suite is odd proof of done work.")

        if inline_self_carrying(check):
            _warn(warnings, "warn", name,
                  "inline text/data is carried by the claim "
                  "itself: the claim supplies both the haystack "
                  "and the assertion, so it passes by "
                  "construction and earns no proof. Point path "
                  "at the artifact file the work produced.")
        _path_value = check.get("path")
        if self_referential_path(_path_value):
            _warn(warnings, "warn", name,
                  "check asserts on the claim/receipt/evidence "
                  "files themselves (claim.json, *.claim.json, "
                  "receipt.json, .showproof/): a needle there "
                  "is text the claimant or the verifier just "
                  "wrote, not the claimed work (strength "
                  "counts it at a quarter). Point the check "
                  "at the deliverable.")
        elif vendored_path(_path_value):
            _warn(warnings, "warn", name,
                  "check asserts on a vendored/dependency/cache "
                  "path (node_modules, vendor, .venv, "
                  "site-packages, ...): that content ships with "
                  "the dependency and proves installation, not "
                  "the claimed work. Point the check at the "
                  "artifact the work produced.")
        elif fixture_path(_path_value):
            _warn(warnings, "warn", name,
                  "check asserts on a fixture/snapshot path "
                  "(fixtures/, testdata/, __snapshots__/, "
                  "golden/...): that is test-authored expected "
                  "data, so a needle there proves the fixture "
                  "was written, not that the claimed work "
                  "produces it. Point the check at the "
                  "deliverable (strength counts it at a "
                  "quarter).")
        elif generated_path(_path_value) and not any(
                c.get("type") == "command" for c in checks):
            _warn(warnings, "warn", name,
                  "check asserts on generated output "
                  "(dist/build/target/...) with no command check "
                  "rebuilding it: a hand-written or stale file "
                  "in the output dir passes. Add the build "
                  "command, or assert on the source too.")
        if ctype == "url" and isinstance(
                check.get("expect_headers"), dict) \
                and check["expect_headers"] and all(
                    generic_header(k)
                    for k in check["expect_headers"]):
            _warn(warnings, "warn", name,
                  "expect_headers asserts only stock server "
                  "headers (server/date/content-type/...): any "
                  "server sends those, claimed deploy or not. "
                  "Assert a header only the claimed build sets.")
        if ctype == "document" and check.get("contains") \
                and len(_needles(check.get("contains"))) == 1 \
                and not check.get("regex") \
                and not (isinstance(check.get("min_length"),
                                    (int, float))
                         and check["min_length"] >= 200) \
                and not (isinstance(check.get("min_pages"),
                                    (int, float))
                         and check["min_pages"] >= 2) \
                and not check.get("sections") \
                and not check.get("title") \
                and not (isinstance(check.get("min_words"),
                                    (int, float))
                         and check["min_words"] >= 50):
            _warn(warnings, "warn", name,
                  "document check asserts a single needle with "
                  "no length/page bound: a title-only stub "
                  "passes. Add a section needle, min_length, "
                  "or min_pages.")
        _url_value = check.get("url")
        if isinstance(_url_value, str) and re.search(
                r"\b(deploy|deployed|live|production|prod|"
                r"public|hosted|published|online)\b", text,
                re.IGNORECASE) and (
                _url_value.strip().lower().startswith("file://")
                or re.search(
                    r"://(localhost|127\.\d+\.\d+\.\d+|::1|"
                    r"\[::1\]|0\.0\.0\.0)([:/]|$)",
                    _url_value, re.IGNORECASE)):
            _warn(warnings, "warn", name,
                  "task claims deployed/live work but this "
                  "check probes a loopback/file:// address: "
                  "that proves the local copy, not the "
                  "deployed one. Point it at the public URL.")

        if ctype == "file":
            if check.get("exists") is False:
                dead = [f for f in ("min_bytes", "max_bytes",
                                    "contains", "not_contains",
                                    "sha256")
                        if check.get(f) is not None]
                if dead:
                    _warn(warnings, "warn", name,
                          f"exists:false with {', '.join(dead)}: "
                          f"the engine returns on absence alone, "
                          f"so those assertions are never "
                          f"checked. Drop them or assert the "
                          f"file exists.")
            if check.get("exists") is not False \
                    and check.get("min_bytes") is None \
                    and not check.get("contains") \
                    and not check.get("sha256"):
                _warn(warnings, "warn", name,
                      "file check only proves existence: an empty stub "
                      "passes. Add min_bytes, contains, or sha256.")
            supplemented = isinstance(check.get("path"), str) \
                and _path_key(check.get("path"), base_dir) \
                in content_paths
            if isinstance(check.get("min_bytes"), (int, float)) \
                    and check["min_bytes"] < 100 \
                    and not check.get("contains") \
                    and not check.get("sha256") \
                    and not supplemented:
                _warn(warnings, "warn", name,
                      f"min_bytes is {check['min_bytes']}: a tiny "
                      f"stub passes. Use a size the real artifact "
                      f"would exceed, or assert content.")
            elif check.get("min_bytes") is not None \
                    and not check.get("contains") \
                    and not check.get("sha256") \
                    and not supplemented:
                _warn(warnings, "warn", name,
                      "file check asserts size only (min_bytes, "
                      "no contains/sha256): padding a stub to "
                      "the claimed size passes, so it earns "
                      "no strength credit. Assert content "
                      "only the real artifact carries.")

        if ctype == "screenshot" and check.get("chromium_path"):
            _warn(warnings, "warn", name,
                  "chromium_path names a claim-supplied "
                  "executable: checking runs it with your "
                  "permissions (safe mode --no-commands blocks "
                  "it and fails the check). Only check claims "
                  "you trust, or drop it to use the system "
                  "Chromium.")
        if ctype == "screenshot" and _self_baseline(check):
            _warn(warnings, "warn", name,
                  "screenshot baseline is the screenshot itself: "
                  "a diff against itself proves nothing and the "
                  "engine fails it. Point baseline at the "
                  "known-good image.")
        if ctype == "screenshot" and check.get("baseline") \
                and not _self_baseline(check):
            # Effective bounds: max_mean_diff defaults to 2.0,
            # so a loose changed-fraction alone is still bound
            # by the mean; warn only when BOTH are loose.
            mean_bound = check.get("max_mean_diff", 2.0)
            changed_bound = check.get("max_changed_fraction")
            if isinstance(mean_bound, (int, float)) \
                    and mean_bound >= 50 \
                    and (changed_bound is None
                         or (isinstance(changed_bound, (int, float))
                             and changed_bound >= 0.5)):
                _warn(warnings, "warn", name,
                      f"baseline bound is too loose to catch a "
                      f"wrong page (max_mean_diff {mean_bound}/255"
                      + (f", max_changed_fraction "
                         f"{changed_bound}" if changed_bound
                         is not None else "")
                      + "): almost any page matches. Set a real "
                      "regression bound (mean diff of a few "
                      "points, changed fraction of a few "
                      "percent).")
        if ctype in ("image", "screenshot"):
            if not any(check.get(f) is not None for f in
                       ("width", "height", "min_width", "min_height")):
                _warn(warnings, "warn", name,
                      "no dimension assertion: a thumbnail or wrong-size "
                      "export passes. Add min_width/min_height.")
        if ctype == "screenshot" and check.get("path") \
                and not check.get("url") \
                and not check.get("baseline"):
            _warn(warnings, "warn", name,
                  "screenshot is a path-only file with no url "
                  "capture and no baseline: nothing binds it to "
                  "the claimed page, so a screenshot of a "
                  "different page (or a stock image, or a drawn "
                  "representation of the page) passes and "
                  "visual credit caps. Capture from url, or add "
                  "a baseline of the approved page.")

        if ctype == "git":
            if check.get("clean") is False:
                _warn(warnings, "warn", name,
                      "git clean is false: this asserts a dirty "
                      "tree (uncommitted work), the opposite of "
                      "committed proof. Use clean: true for "
                      "shipped work.")
            guard_on = check.get("test_guard") is True or \
                isinstance(check.get("test_guard"), dict)
            if not guard_on and not any(
                    check.get(f) is not None for f in
                    ("clean", "branch", "contains_commit",
                     "changed_files_max")):
                _warn(warnings, "warn", name,
                      "git check asserts nothing about the repo "
                      "(no clean/branch/contains_commit/"
                      "changed_files_max/test_guard): any repo "
                      "passes.")
            if guard_on:
                guard = check["test_guard"]
                guard_base = guard.get("base") \
                    if isinstance(guard, dict) else None
                if not guard_base \
                        and not check.get("contains_commit"):
                    _warn(warnings, "warn", name,
                          "test_guard has no base and the check "
                          "pins no contains_commit: only "
                          "uncommitted weakening since HEAD is "
                          "guarded, committed weakening is not. "
                          "Set test_guard.base to the pre-task "
                          "commit.")
            if isinstance(check.get("changed_files_max"),
                          (int, float)) \
                    and check["changed_files_max"] > 1000:
                _warn(warnings, "warn", name,
                      f"changed_files_max is "
                      f"{check['changed_files_max']}: a bound "
                      f"that wide excludes no scope creep.")
            # Branch+clean with companion content checks is the
            # sanctioned same-repo shape (a HEAD pin is a
            # self-pin): the empty repo it warns about cannot
            # pass those checks. Warn only when the git check
            # is the claim's sole proof of content.
            if not check.get("contains_commit") and any(
                    check.get(f) is not None for f in
                    ("clean", "branch", "changed_files_max")) \
                    and not any(t != "git" for t in types):
                _warn(warnings, "warn", name,
                      "git check pins no commit "
                      "(contains_commit): a clean tree on the "
                      "claimed branch is also an empty repo. "
                      "If pinning, pin the parent/pre-claim "
                      "commit -- never HEAD itself, which "
                      "committing claim.json changes -- or "
                      "keep branch+clean only.")

        if ctype == "git" and check.get("contains_commit"):
            pin = str(check["contains_commit"]).strip()
            if len(pin) >= 7 and " " not in pin \
                    and not pin.startswith("HEAD") \
                    and pin != check.get("branch") \
                    and not _placeholder_search(pin) and (
                    not re.fullmatch(r"[0-9a-fA-F]{7,40}", pin)
                    or len(set(pin.lower())) == 1
                    or pin.lower() in ("deadbee", "deadbeef",
                                       "1234567", "abcdefg")):
                _warn(warnings, "warn", name,
                      f"contains_commit {pin!r} does not look "
                      f"like a commit SHA (hex, 7-40 chars): "
                      f"a placeholder pin either fails or "
                      f"proves a commit that is not the work. "
                      f"Pin the parent/pre-claim commit, or "
                      f"keep branch+clean only.")
        if ctype == "document" and check.get("contains"):
            doc_needles = [n for n in
                           _needles(check.get("contains"))
                           if isinstance(n, str)]
            if doc_needles and all(
                    _needle_points(n) <= 1.0
                    and not _placeholder_search(n)
                    for n in doc_needles):
                _warn(warnings, "warn", name,
                      "document needles are stock headings/"
                      "boilerplate (Introduction, Conclusion, "
                      "...): almost any document carries them, "
                      "including in hidden/metadata text. "
                      "Assert a sentence only the claimed "
                      "document shows.")
        if ctype in ("text", "document"):
            sections = check.get("sections")
            _stock_sections = {
                "introduction", "summary", "conclusion",
                "overview", "background", "methodology",
                "results", "discussion", "risks", "appendix",
                "references", "abstract", "executive summary"}
            if isinstance(sections, list) and sections and all(
                    isinstance(s, str)
                    and s.strip().casefold() in _stock_sections
                    for s in sections) \
                    and not check.get("contains") \
                    and not check.get("title"):
                _warn(warnings, "warn", name,
                      "sections are stock headings only "
                      "(Introduction, Summary, Conclusion, "
                      "...): a stub with those headings in "
                      "order passes. Add a contains sentence "
                      "or an exact title only the claimed "
                      "document shows.")
            if (sections or check.get("title")
                    or check.get("require_title") is True
                    or check.get("min_words") is not None) \
                    and check.get("no_placeholders") is not True:
                _warn(warnings, "warn", name,
                      "document completeness without "
                      "no_placeholders: a draft with TODO/"
                      "TBD/lorem ipsum left in still passes. "
                      "Add no_placeholders: true (with "
                      "allow_placeholders_in_code if quoted "
                      "examples legitimately show them).")
            if check.get("allow_placeholders_in_code") is True:
                _warn(warnings, "warn", name,
                      "allow_placeholders_in_code exempts "
                      "fenced/inline code from the placeholder "
                      "gate: an unfinished example inside code "
                      "passes. Keep it only when the document "
                      "quotes placeholders as examples.")
            if isinstance(check.get("min_words"), (int, float)) \
                    and check["min_words"] < 50:
                _warn(warnings, "warn", name,
                      f"min_words is {check['min_words']}: a "
                      f"stub paragraph passes. Use a floor "
                      f"near the claimed document length.")
        if ctype == "video":
            if check.get("min_duration") is None:
                _warn(warnings, "warn", name,
                      "video check has no min_duration: a "
                      "1-second clip at full resolution passes. "
                      "Add min_duration near the claimed length "
                      "(and min_width/min_height).")

        if ctype == "audio" and check.get("min_duration") is None:
            # not_silent defaults on, so a bare audio check is not
            # existence-only — but a 0.2s beep passes as a finished
            # voiceover. Same shape as the bare-video warning.
            _warn(warnings, "warn", name,
                  "audio check has no min_duration: a sub-second "
                  "blip passes as the finished track. Add "
                  "min_duration near the claimed length.")

        if ctype in ("video", "video-score"):
            for _field, _floor, _label in (
                    ("min_palette_hues", 2, "hue families"),
                    ("min_palette_harmony", 0.3, "palette harmony"),
                    ("min_subject_coverage", 0.01,
                     "subject coverage"),
                    ("min_composition_balance", 0.5,
                     "composition balance"),
                    ("min_hierarchy_layers", 3, "hierarchy layers"),
                    ("min_gradient_texture", 0.01,
                     "gradient/texture")):
                _value = check.get(_field)
                if isinstance(_value, (int, float)) and \
                        not isinstance(_value, bool) and \
                        _value < _floor:
                    _warn(warnings, "warn", name,
                          f"{_field} is {_value}: under the "
                          f"{_floor} {_label} floor, plain/"
                          "garish/flat sampled frames pass. Pin "
                          "it from viewed frames.")
        if ctype == "video-score" and isinstance(
                check.get("min_score"), (int, float)) \
                and check["min_score"] < 50:
            _warn(warnings, "warn", name,
                  f"min_score {check['min_score']} is below 50 (slop "
                  f"territory): almost any render passes. Raise the bar.")
        elif ctype == "video-score" and isinstance(
                check.get("min_score"), (int, float)) \
                and check["min_score"] < 65:
            _warn(warnings, "warn", name,
                  f"min_score {check['min_score']} is below 65 "
                  f"(\"close\"): capped fakes -- a constant tone "
                  f"under a test pattern caps at 64 -- still "
                  f"pass this gate. Raise it to at least 65, "
                  f"85 for post-ready.")

        if ctype == "video-score" and not any(
                c.get("type") in ("video", "audio")
                and c.get("path") == check.get("path")
                and isinstance(c.get("min_duration"),
                               (int, float))
                and c["min_duration"] >= 2 for c in checks):
            _warn(warnings, "warn", name,
                  "video-score with no duration assertion on "
                  "the same path (a video/audio check with "
                  "min_duration): a polished 1-second clip "
                  "scores like the claimed film. Pair it with "
                  "a video check asserting min_duration.")

        if ctype == "video-score" and check.get("profile") == "sfx" \
                and not any(c.get("type") == "audio"
                            and c.get("path") == check.get("path")
                            for c in checks):
            _warn(warnings, "warn", name,
                  "sfx profile skips the speech-timing checks, so "
                  "nothing bounds the silence or event density: pair "
                  "it with an audio check on the same path "
                  "(min_silence_ratio, max_events_per_second, "
                  "max_end_spike_db) or forced/wall-to-wall sound "
                  "passes unmeasured.")

        if ctype == "url" and str(
                check.get("method", "GET")).upper() == "HEAD" \
                and (check.get("contains")
                     or check.get("not_contains")):
            _warn(warnings, "warn", name,
                  "HEAD request with contains/not_contains: a "
                  "HEAD response has no body, so this check can "
                  "never pass. Use GET, or drop the needles "
                  "and assert the status only.")
        if ctype == "screenshot" \
                and check.get("expect_status") is not None \
                and not (isinstance(check.get("url"), str)
                         and check["url"].strip().lower()
                         .startswith(("http://", "https://"))):
            _warn(warnings, "warn", name,
                  "screenshot expect_status with no http(s) "
                  "url: nothing probes a status, so it asserts "
                  "nothing. Point url at the served page or "
                  "drop expect_status.")
        if ctype == "screenshot" and isinstance(
                check.get("viewports"), list) \
                and check["viewports"]:
            _widths = [v.get("width") for v in check["viewports"]
                       if isinstance(v, dict)
                       and isinstance(v.get("width"), int)]
            if len(check["viewports"]) == 1:
                _warn(warnings, "warn", name,
                      "screenshot viewports has one entry: that is "
                      "a single-size capture, not responsive proof. "
                      "Add a mobile viewport (e.g. 390x844) or "
                      "drop viewports for viewport_width/height.")
            elif _widths and all(w > 600 for w in _widths):
                _warn(warnings, "warn", name,
                      "screenshot viewports are all desktop widths "
                      "(>600px): mobile layout is unproven. Add a "
                      "narrow viewport (e.g. 390x844).")
        if ctype == "screenshot" and check.get("url") \
                and not any(check.get(f) is not None for f in (
                    "viewports", "require_text", "no_console_errors",
                    "no_horizontal_overflow", "no_clipped_elements",
                    "no_overlap")):
            _warn(warnings, "warn", name,
                  "screenshot url capture proves pixels only: "
                  "console errors, missing text, overflow and "
                  "clipping pass unseen. Add viewports (desktop + "
                  "mobile), require_text, no_console_errors and "
                  "no_horizontal_overflow for UI proof.")
        if ctype == "url" and str(
                check.get("method", "GET")).upper() == "HEAD" \
                and check.get("json_assertions"):
            _warn(warnings, "warn", name,
                  "HEAD request with json_assertions: a HEAD "
                  "response has no body, so this check can never "
                  "pass. Use GET.")
        if ctype == "url" and isinstance(
                check.get("headers"), dict):
            from .checks import _is_sensitive_header
            literal_secrets = sorted(
                str(k) for k in check["headers"]
                if _is_sensitive_header(str(k)))
            if literal_secrets:
                _warn(warnings, "warn", name,
                      "url headers carry literal secret header(s) "
                      + ", ".join(literal_secrets)
                      + " in the claim file: move them to "
                      "headers_from_env so the secret lives in "
                      "the environment, not the claim.")
        if ctype == "url" and not check.get("contains") \
                and not check.get("json_assertions"):
            _warn(warnings, "warn", name,
                  "url check has no contains: any page returning the "
                  "expected status passes, including a login or error "
                  "page. Assert text only the real page shows, or "
                  "json_assertions for an API body.")
        if non_web_url(check):
            _warn(warnings, "warn", name,
                  "url check scheme is not http(s) (file:/ftp:/"
                  "data:): that reads a local file or carries "
                  "its own body, not a served page, so it earns "
                  "boilerplate credit. Point it at the served "
                  "http(s) URL, or use a file/text check.")
        elif ctype == "url" and reserved_example_url(check):
            _warn(warnings, "warn", name,
                  "url check probes a reserved example domain "
                  "(example.com/org/net and subdomains, "
                  "*.example): the stock "
                  "placeholder page passes whatever needle it "
                  "carries, so it earns boilerplate credit. "
                  "Point it at the claimed page.")
        if ctype == "screenshot" and reserved_example_url(check):
            _warn(warnings, "warn", name,
                  "screenshot of a reserved example domain "
                  "(example.com/org/net and subdomains, "
                  "*.example): the stock "
                  "placeholder page at full dimensions is not "
                  "the claimed page, so visual credit caps. "
                  "Screenshot the claimed page.")

        if ctype == "json" and "equals" not in check \
                and "contains" not in check \
                and check.get("exists") is not False:
            _warn(warnings, "warn", name,
                  "json check asserts no value (equals/contains): the "
                  "key existing with a wrong value passes.")

        # A placeholder needle scores 0, so it reads as stock/
        # short here -- but it is not a stock needle, it is an
        # unfilled template slot already error-flagged above
        # (the stock-needle warnings exempt placeholders the
        # same way). Warn only once every needle is real: a
        # filled short/stock needle still warns, and a stock
        # needle beside a placeholder path still warns.
        if ctype in ("file", "text", "document") \
                and check.get("contains") \
                and size_only_check(check) \
                and not any(isinstance(n, str)
                            and _placeholder_search(n)
                            for n in _needles(
                                check.get("contains"))):
            _warn(warnings, "warn", name,
                  "size/shape assertions beside only stock or "
                  "short needles: padding a stub to the "
                  "claimed size carries those needles too, so "
                  "it earns no strength credit. Assert a "
                  "sentence only the real artifact shows.")
        if ctype == "text" and not check.get("contains") \
                and not check.get("regex") \
                and not check.get("citations") \
                and not check.get("sections") \
                and not check.get("title"):
            _warn(warnings, "warn", name,
                  "text check asserts no content (contains/regex): "
                  "any file of the claimed length passes, "
                  "whatever it says, so it earns no "
                  "strength credit. Assert a sentence only "
                  "the real output shows.")
        if ctype == "document" and not check.get("contains") \
                and not check.get("regex") \
                and not check.get("citations") \
                and not check.get("consistent_values") \
                and not check.get("table_data") \
                and not check.get("sections") \
                and not check.get("title"):
            _warn(warnings, "warn", name,
                  "document check asserts no content "
                  "(contains/regex): any document of the claimed "
                  "length/pages passes, whatever it says.")
        if ctype in ("text", "document") \
                and check.get("citations"):
            _cit = check["citations"]
            _quotes = _cit.get("quotes") \
                if isinstance(_cit, dict) else None
            if not _quotes:
                _warn(warnings, "warn", name,
                      "citations prove the cited URLs resolve, "
                      "not that they support the document: a "
                      "live homepage passes. Add citations "
                      "quotes pinning the quoted text to its "
                      "cited page for the load-bearing claims.")
        if ctype in ("text", "document", "file", "url",
                     "screenshot"):
            _display_texts = []
            for _field in ("contains", "require_text", "title",
                           "sections"):
                _value = check.get(_field)
                if isinstance(_value, str):
                    _display_texts.append(_value)
                elif isinstance(_value, list):
                    _display_texts.extend(
                        v for v in _value if isinstance(v, str))
            _unformatted = []
            for _text in _display_texts:
                for _pair in _unformatted_large_numbers(_text):
                    if _pair not in _unformatted:
                        _unformatted.append(_pair)
            if _unformatted:
                _warn(warnings, "warn", name,
                      "unformatted large number(s) in UI/report "
                      "text pinned by this check: "
                      + ", ".join(
                          f"{shown!r} (write {formatted!r})"
                          for shown, formatted in _unformatted[:3])
                      + ". Thousands grouping is readability, "
                      "not correctness: consistent_values still "
                      "treats 139820 and 139,820 as the same "
                      "value, but readers should not have to "
                      "count digits.")
        if ctype == "document" and isinstance(
                check.get("consistent_values"), list):
            for entry in check["consistent_values"]:
                if not isinstance(entry, dict):
                    continue
                label = str(entry.get("label") or "").strip()
                if label.lower() in ("total", "value", "amount",
                                     "count", "number",
                                     "result") \
                        and not entry.get("pattern"):
                    _warn(warnings, "warn", name,
                          f"consistent_values label {label!r} "
                          f"is generic: the first labelled "
                          f"number may be a different figure "
                          f"in each file. Use a specific label "
                          f"or add a pattern that pins the "
                          f"exact line.")
                if "value" not in entry:
                    _warn(warnings, "warn", name,
                          f"consistent_values {label!r} has no "
                          f"expected value: files agreeing on a "
                          f"wrong number still pass. Add value "
                          f"when the correct figure is known.")
                _files = entry.get("files")
                if isinstance(_files, list):
                    # Distinct other files, not list length:
                    # ["README.md", "./README.md"] and naming
                    # the document itself under a respelled
                    # path ("./report.md") are the single-file
                    # shape wearing two entries. Path identity
                    # is lexical (_path_key), as elsewhere.
                    _doc_key = _path_key(check.get("path"),
                                         base_dir)
                    _distinct = {
                        _path_key(f, base_dir)
                        for f in _files
                        if isinstance(f, str) and f.strip()}
                    _distinct.discard(_doc_key)
                    _distinct.discard("")
                    # Document itself is implicit first source:
                    # README document + files [sample.csv] is
                    # source+README. Warn only when no source
                    # beyond a README copy is named.
                    _sources = {
                        k for k in _distinct
                        if os.path.basename(
                            k.replace("\\", "/")).lower()
                        not in ("readme", "readme.md",
                                "readme.txt", "readme.rst")}
                    if not _sources:
                        _warn(warnings, "warn", name,
                              f"consistent_values {label!r} is a "
                              f"single-file entry: the document "
                              f"agreeing with one other copy (e.g. "
                              f"README only, however the path is "
                              f"spelled) proves no number "
                              f"against its source. Name the "
                              f"source plus README/report in "
                              f"files, or derive the figure with "
                              f"a recount command.")
        if ctype == "document" and isinstance(
                check.get("table_data"), list):
            for entry in check["table_data"]:
                if not isinstance(entry, dict):
                    continue
                if entry.get("allow_subset") is True:
                    _warn(warnings, "warn", name,
                          "table_data allow_subset: data rows "
                          "missing from the table still pass; "
                          "only the shown rows are proven "
                          "against the data.")
                relative = entry.get("relative_tolerance")
                if isinstance(relative, (int, float)) \
                        and not isinstance(relative, bool) \
                        and relative > 0.05:
                    _warn(warnings, "warn", name,
                          f"table_data relative_tolerance "
                          f"{relative} lets table cells drift "
                          f"more than 5% from the data; state "
                          f"the actual rounding (decimals or a "
                          f"tighter tolerance) instead.")
                if entry.get("ignore_columns"):
                    _warn(warnings, "warn", name,
                          "table_data ignore_columns leaves "
                          "numeric table column(s) unchecked "
                          "against the data: "
                          + ", ".join(
                              str(c) for c in
                              entry["ignore_columns"][:4])
                          + ".")
        if ctype == "image" and isinstance(
                check.get("chart"), dict):
            chart = check["chart"]
            if chart.get("baseline") \
                    and chart.get("scale") != "log":
                _warn(warnings, "warn", name,
                      f"chart axis baseline "
                      f"{chart['baseline']} truncates the "
                      f"bars: lengths are measured from it, "
                      f"but the picture exaggerates "
                      f"differences between values. Start "
                      f"the axis at zero unless the "
                      f"truncation is the point and labelled.")
            if not chart.get("spec"):
                _warn(warnings, "warn", name,
                      "chart proof without a spec verifies "
                      "bar lengths and order only: the labels "
                      "and title under the bars are unread "
                      "(no OCR). Name spec (chart spec/source "
                      "text) to verify them.")
            tolerance = chart.get("tolerance")
            if isinstance(tolerance, (int, float)) \
                    and tolerance > 0.15:
                _warn(warnings, "warn", name,
                      f"chart tolerance {tolerance} is loose: "
                      f"a bar drawn {round(tolerance * 100)} "
                      f"ratio points off still passes. "
                      f"Tighten toward 0.08 or below.")
            series = chart.get("series")
            if isinstance(series, list):
                values = [e.get("value") for e in series
                          if isinstance(e, dict)
                          and isinstance(e.get("value"),
                                         (int, float))
                          and not isinstance(e.get("value"),
                                             bool)]
                positives = [v for v in values if v > 0]
                if positives and max(positives) / min(positives) >= 20:
                    if chart.get("scale") == "linear" \
                            and chart.get("value_labels") is not True:
                        _warn(warnings, "warn", name,
                              "chart values span 20x or more "
                              "on a linear scale: smallest "
                              "bars will be tiny and unreadable "
                              "from length alone. Linear + value "
                              "labels keeps lengths comparable; "
                              "disclosed log + value labels makes "
                              "small values readable but compresses "
                              "length differences. Either proves; "
                              "pick by what readers must compare.")
                    if chart.get("scale") == "log":
                        _warn(warnings, "warn", name,
                              "chart uses a log scale: small "
                              "values read well but bar lengths "
                              "compress differences (linear + value "
                              "labels is the comparable-length "
                              "alternative). Keep the log disclosure "
                              "on the chart itself and label every "
                              "value for exact reading.")
                if len(values) >= 6 and values != sorted(values) \
                        and values != sorted(values,
                                             reverse=True) \
                        and chart.get("order", "as-listed") \
                        == "as-listed":
                    _warn(warnings, "warn", name,
                          "chart bars are not sorted by value: "
                          "descending order usually reads "
                          "faster unless category/time order "
                          "is the point. Claim order when "
                          "sorted.")
        if ctype == "archive" and not check.get("contains"):
            _warn(warnings, "warn", name,
                  "archive check asserts no members (contains): any "
                  "non-empty safe zip/tar passes, whatever it "
                  "packages. Name the deliverable members, e.g. "
                  "contains: ['dist/*.whl'].")
        if ctype == "archive" and isinstance(
                check.get("max_total_bytes"), (int, float)) \
                and not isinstance(check.get("max_total_bytes"),
                                   bool) \
                and check["max_total_bytes"] > 1024 ** 3:
            _warn(warnings, "warn", name,
                  "archive max_total_bytes is past the 1GiB "
                  "verification cap: the cap fails first, so the "
                  "bound can never bind. Set a bound the package "
                  "could actually break.")
        if ctype == "archive" and isinstance(
                check.get("max_members"), (int, float)) \
                and not isinstance(check.get("max_members"), bool) \
                and check["max_members"] > 100_000:
            _warn(warnings, "warn", name,
                  "archive max_members is past the 100,000-member "
                  "verification cap: the cap fails first, so the "
                  "bound can never bind.")
        if ctype == "archive" and check.get("contains") and all(
                glob_member_factor(p) < 1.0
                for p in _needles(check.get("contains"))):
            _warn(warnings, "warn", name,
                  "archive contains patterns are only glob "
                  "patterns (leading-wildcard or anchored "
                  "prefix): any package with a matching "
                  "member anywhere passes, so they earn "
                  "discounted credit by literal anchor. Name "
                  "at least one exact claimed member path.")
        if ctype == "data" and not check.get("columns") \
                and not check.get("column_types") \
                and not check.get("no_nulls_in"):
            _warn(warnings, "warn", name,
                  "data check asserts no shape (columns/"
                  "column_types/no_nulls_in): any table with "
                  "enough rows passes, whatever it holds.")
        if ctype == "archive" and check.get("contains") and all(
                generic_member(p)
                for p in _needles(check.get("contains"))):
            _warn(warnings, "warn", name,
                  "archive contains only generic members "
                  "(README/LICENSE/index.html/...): any "
                  "package carries those, claimed deliverable "
                  "or not. Name a member only the claimed "
                  "build packages.")
        if ctype == "data" and (check.get("columns")
                                or check.get("column_types")
                                or check.get("no_nulls_in")) \
                and not (isinstance(check.get("min_rows"),
                                    (int, float))
                         and check["min_rows"] >= 10):
            _warn(warnings, "warn", name,
                  "data shape (columns/column_types/"
                  "no_nulls_in) with min_rows under 10: a "
                  "header plus one fabricated row satisfies "
                  "every column assertion. Set min_rows near "
                  "the claimed count.")
        if ctype == "data":
            col_names = set()
            for field_name in ("columns", "column_types",
                               "no_nulls_in"):
                value = check.get(field_name)
                if isinstance(value, (list, dict)):
                    col_names.update(str(v) for v in value)
            if col_names and all(generic_column(c)
                                 for c in col_names):
                _warn(warnings, "warn", name,
                      "data columns are only generic names "
                      "(id/name/value/date, c1..c4, ...): any "
                      "table carries those, so they count a "
                      "quarter. Name columns only the claimed "
                      "dataset has.")
        if ctype == "json" and "equals" in check \
                and generic_equals(check["equals"]):
            _warn(warnings, "warn", name,
                  "json equals pin is generic success text "
                  "(success/completed/done/...): any stub "
                  "returns that, however exact the pin reads, "
                  "so it earns boilerplate credit. Pin a "
                  "value only the real work produces.")
        if ctype in ("file", "text", "url") \
                and check.get("contains"):
            stock = [n for n in _needles(check.get("contains"))
                     if isinstance(n, str)]
            if stock and all(
                    _needle_points(n) <= 1.0
                    and not _placeholder_search(n)
                    for n in stock):
                _warn(warnings, "warn", name,
                      "contains needles are stock page "
                      "furniture/boilerplate (Example Domain, "
                      "nav/privacy-policy strings, ...): "
                      "almost any page or stub carries them. "
                      "Assert text only the claimed work "
                      "shows.")
        # All-generic needles: every positive needle in a field
        # is a stock/short/generic word ("success", "passed",
        # "function", require_text "Home"), so a stub carries
        # them all. Context exempts the template shapes: a
        # specific sibling needle (the code template's "assert"
        # beside the test assertion), a real test count beside
        # stdout "passed", and exact pins (sha256/equals/
        # json_assertions/baseline) that prove the content
        # however weak the needle is. Fields/types the stock
        # and short-needle warnings already name are not
        # double-warned.
        _exact_pin = bool(check.get("sha256")
                          or "equals" in check
                          or check.get("json_assertions")
                          or check.get("baseline")
                          or (isinstance(
                              check.get("expect_headers"), dict)
                              and any(not generic_header(k)
                                      for k in
                                      check["expect_headers"]))
                          # A non-200 status beside '"error"' is
                          # a real error-path bound, not a stub
                          # needle (honest API shape).
                          or (isinstance(
                              check.get("expect_status"),
                              (int, float))
                              and check["expect_status"] != 200))
        if scan_needles and not _exact_pin:
            for _field in ("contains", "stdout_contains",
                           "stderr_contains", "require_text"):
                _values = [n for n in _needles(check.get(_field))
                           if isinstance(n, str) and n.strip()]
                if not _values or any(
                        _placeholder_search(n) for n in _values):
                    continue
                if _field in ("stdout_contains",
                              "stderr_contains") and isinstance(
                        check.get("min_tests_passed"),
                        (int, float)) \
                        and not isinstance(
                            check.get("min_tests_passed"), bool) \
                        and check["min_tests_passed"] >= 2:
                    continue
                if not all(_needle_points(n) <= 1.0
                           or _generic_needle(n)
                           for n in _values):
                    continue
                _already = (
                    _field == "contains"
                    and ctype in ("file", "text", "url",
                                  "document")
                    and all(_needle_points(n) <= 1.0
                            for n in _values)) or (
                    _field in ("contains", "stdout_contains",
                               "stderr_contains")
                    and all(len(n.strip()) <= _SHORT_NEEDLE
                            for n in _values))
                if _already:
                    continue
                _warn(warnings, "warn", name,
                      f"{_field} needles are generic words only "
                      f"({', '.join(repr(n) for n in _values[:3])}"
                      f"): almost any stub or page carries them, "
                      f"so they prove nothing about the claimed "
                      f"work. Assert a specific phrase only the "
                      f"real output shows"
                      + (" (or bound the run with "
                         "min_tests_passed)." if _field in (
                             "stdout_contains",
                             "stderr_contains") else "."))
        if trivial_sha256(check.get("sha256")):
            _warn(warnings, "warn", name,
                  "sha256 pin is the hash of trivial content "
                  "(empty / \"hello\" / \"{}\" / ...): it "
                  "proves the stub is exactly the stub and "
                  "earns no proof. Pin the real artifact, or "
                  "assert its content.")

        # Trivial floors / absence-only / match-anything assertions:
        # each passes on a stub, so each is named rather than scored.
        if ctype == "screenshot" and _data_url(check):
            _warn(warnings, "warn", name,
                  "screenshot of a data:/javascript:/about: "
                  "URL: the claim carries its own page, so "
                  "the capture renders what the claim "
                  "supplies and earns no visual proof. "
                  "Screenshot the served page or the file.")
        dims = [check.get(f) for f in
                ("width", "height", "min_width", "min_height")]
        dims = [d for d in dims if isinstance(d, (int, float))]
        _w = max([check[f] for f in ("width", "min_width")
                  if isinstance(check.get(f), (int, float))],
                 default=None)
        _h = max([check[f] for f in ("height", "min_height")
                  if isinstance(check.get(f), (int, float))],
                 default=None)
        if ctype in ("image", "screenshot", "video") \
                and _w is not None and _h is not None \
                and min(_w, _h) <= 64 < max(_w, _h):
            _warn(warnings, "warn", name,
                  f"dimension assertion is a strip "
                  f"({_w}x{_h}): one real dimension and a "
                  f"sliver passes a thumbnail-like export. "
                  f"Assert both dimensions at export size.")
        if ctype in ("image", "screenshot", "video") and dims \
                and max(dims) <= 32:
            _warn(warnings, "warn", name,
                  f"dimension assertion is {max(dims)}px: a thumbnail "
                  f"or 1x1 placeholder passes. Assert the export "
                  f"size (min_width/min_height).")
        if ctype in ("image", "screenshot") \
                and check.get("not_blank") is False:
            _warn(warnings, "warn", name,
                  "not_blank is false: a blank or solid-colour image "
                  "passes, so visual credit caps at thumbnail "
                  "level however large the dimensions are.")
        if ctype in ("image", "screenshot") \
                and isinstance(check.get("min_stdev"),
                               (int, float)) \
                and not isinstance(check.get("min_stdev"), bool) \
                and check["min_stdev"] < 2.0:
            _warn(warnings, "warn", name,
                  f"min_stdev is {check['min_stdev']}: under "
                  f"the blank-gate floor, a near-solid image "
                  f"passes as not blank, so visual credit "
                  f"caps at thumbnail level.")
        if ctype in ("image", "screenshot"):
            contrast = check.get("min_contrast_ratio")
            if isinstance(contrast, (int, float)) and \
                    not isinstance(contrast, bool) and contrast < 4.5:
                _warn(warnings, "warn", name,
                      f"min_contrast_ratio is {contrast}: under "
                      "the 4.5:1 readable-text floor, pale labels "
                      "can pass. Use 4.5 for UI/text screenshots.")
            blank_cap = check.get("max_blank_region_ratio")
            if isinstance(blank_cap, (int, float)) and \
                    not isinstance(blank_cap, bool) \
                    and blank_cap > 0.9:
                _warn(warnings, "warn", name,
                      f"max_blank_region_ratio is {blank_cap}: "
                      "over 90% blank canvas passes. Tighten it "
                      "to the claimed layout.")
            if ctype == "screenshot" and \
                    check.get("no_edge_clipping") is not True and \
                    check.get("safe_margin_px") is None:
                _warn(warnings, "warn", name,
                      "screenshot has no no_edge_clipping or "
                      "safe_margin_px bound: a clipped label at "
                      "the edge passes (visual-QA warnings are "
                      "recorded in evidence only).")
            for _field in ("max_empty_band_ratio",
                           "max_empty_top_ratio",
                           "max_empty_bottom_ratio",
                           "max_empty_left_ratio",
                           "max_empty_right_ratio"):
                cap = check.get(_field)
                if isinstance(cap, (int, float)) and \
                        not isinstance(cap, bool) and cap > 0.35:
                    _warn(warnings, "warn", name,
                          f"{_field} is {cap}: over 35% empty "
                          "band passes. Fit the viewport "
                          "height/crop to the content (full-page "
                          "height should end near the footer, "
                          "not far below it).")
            for _field, _floor, _label in (
                    ("min_palette_hues", 2, "hue families"),
                    ("min_palette_harmony", 0.3, "palette harmony"),
                    ("min_subject_coverage", 0.01,
                     "subject coverage"),
                    ("min_composition_balance", 0.5,
                     "composition balance"),
                    ("min_hierarchy_layers", 3, "hierarchy layers"),
                    ("min_gradient_texture", 0.01,
                     "gradient/texture")):
                _value = check.get(_field)
                if isinstance(_value, (int, float)) and \
                        not isinstance(_value, bool) and \
                        _value < _floor:
                    _warn(warnings, "warn", name,
                          f"{_field} is {_value}: under the "
                          f"{_floor} {_label} floor, a plain/"
                          "garish/flat picture passes. Pin it "
                          "from the viewed artifact.")
            interior_cap = check.get(
                "max_interior_empty_region_ratio")
            if isinstance(interior_cap, (int, float)) and \
                    not isinstance(interior_cap, bool) \
                    and interior_cap > 0.35:
                _warn(warnings, "warn", name,
                      f"max_interior_empty_region_ratio is "
                      f"{interior_cap}: over 35% of the content "
                      "bounding box can be one framed empty "
                      "panel. Tighten it to the viewed layout "
                      "(around 0.1-0.2 for panel UIs).")
            if ctype == "screenshot" and not any(
                    check.get(_field) is not None for _field in (
                        "max_empty_band_ratio",
                        "max_empty_bottom_ratio")):
                _warn(warnings, "warn", name,
                      "screenshot has no max_empty_band_ratio or "
                      "max_empty_bottom_ratio bound: a large "
                      "empty bottom (viewport taller than the "
                      "page) passes with only an evidence "
                      "warning. Pin the fitted composition.")
        if ctype == "audio" and check.get("not_silent") is False:
            _warn(warnings, "warn", name,
                  "not_silent is false: a silent track passes.")
        if ctype == "audio":
            trivial_bounds = _trivial_audio_bounds(check)
            if trivial_bounds:
                _warn(warnings, "warn", name,
                      "audio bound(s) too wide to exclude "
                      "anything: " + ", ".join(
                          f"{f}={check[f]}" for f in trivial_bounds)
                      + ". Tighten them to the claimed sound.")
            wide_bounds = wide_audio_bounds(check)
            if wide_bounds:
                _warn(warnings, "warn", name,
                      "audio bound(s) barely bind: " + ", ".join(
                          f"{f}={check[f]}" for f in wide_bounds)
                      + " — almost any track passes those, so "
                      "they earn graded (quarter) credit. "
                      "Tighten them to the claimed sound.")
            loose_bounds = [
                f for f in (
                    "min_lufs", "max_lufs", "max_true_peak_db",
                    "max_dc_offset", "max_clipped_ratio",
                    "max_events_per_second", "min_silence_ratio",
                    "max_silence_ratio", "max_end_spike_db",
                    "max_tail_slope_db_per_second",
                    "min_motion_correlation")
                if isinstance(check.get(f), (int, float))
                and not isinstance(check.get(f), bool)
                and 0.5 <= audio_bound_fraction(f, check[f]) < 1.0]
            if len(loose_bounds) >= 3:
                _warn(warnings, "warn", name,
                      "audio bound stack is loose: "
                      + ", ".join(
                          f"{f}={check[f]}" for f in loose_bounds)
                      + " each earn only half credit and cap in "
                      "aggregate, however many stack. Tighten "
                      "them to the claimed sound.")
        if check.get("sha256") and claim.max_age_seconds is None \
                and check.get("max_age_seconds") is None \
                and any(c.get("max_age_seconds") is not None
                        for c in fresh_checks):
            _warn(warnings, "warn", name,
                  "sha256 pin without a freshness limit on this "
                  "check: the exact old artifact from a previous "
                  "run passes as new proof. Set max_age_seconds "
                  "on this check (or the whole claim).")
        if ctype == "video" and check.get("not_static") is False:
            _warn(warnings, "warn", name,
                  "not_static is false: one frozen frame looped "
                  "passes as a render.")
        if ctype == "video" \
                and check.get("not_static") is not True \
                and any(check.get(f) for f in (
                    "video_codec", "audio_codec",
                    "aspect_ratio", "min_fps")):
            _warn(warnings, "warn", name,
                  "video platform-spec stack (codec/aspect/fps) "
                  "without not_static: a frozen stock clip "
                  "matches every spec without moving, so the "
                  "stack caps. Add not_static: true for a "
                  "render that must move.")
        if _self_diff(check):
            _warn(warnings, "warn", name,
                  "diff before and after are the same file: a "
                  "diff against itself proves nothing and the "
                  "engine fails it. Point before/after at the "
                  "two images being compared.")
        if ctype == "diff" and (
                (check.get("max_mean_diff") is not None
                 and check["max_mean_diff"] >= 255
                 and not check.get("min_mean_diff")
                 and not check.get("min_changed_fraction"))
                or (check.get("max_changed_fraction") is not None
                    and check["max_changed_fraction"] >= 1
                    and not check.get("min_mean_diff")
                    and not check.get("min_changed_fraction")
                    and not (isinstance(
                        check.get("max_mean_diff"), (int, float))
                        and check["max_mean_diff"] < 50))
                or check.get("min_mean_diff") == 0
                or check.get("min_changed_fraction") == 0):
            _warn(warnings, "warn", name,
                  "diff bound is trivial (max_mean_diff 255 / "
                  "max_changed_fraction 1 with no min bound, or "
                  "a min bound of 0): identical and completely "
                  "different images both pass.")
        elif ctype == "diff" and isinstance(
                check.get("min_changed_fraction"),
                (int, float)) \
                and 0 < check["min_changed_fraction"] < 0.01 \
                and not check.get("min_mean_diff"):
            _warn(warnings, "warn", name,
                  f"min_changed_fraction is "
                  f"{check['min_changed_fraction']}: a handful "
                  f"of pixels changing passes as a visible "
                  f"change. Set a fraction the claimed edit "
                  f"actually moves (percent, not per-mille).")
        elif ctype == "diff" and not _self_diff(check) \
                and not check.get("min_mean_diff") \
                and not check.get("min_changed_fraction"):
            # Match claim with both bounds loose (absent
            # max_mean_diff defaults to 2.0, so a loose
            # changed-fraction alone is still bound).
            mean_bound = check.get("max_mean_diff", 2.0)
            changed_bound = check.get("max_changed_fraction")
            if isinstance(mean_bound, (int, float)) \
                    and mean_bound >= 50 \
                    and (changed_bound is None
                         or (isinstance(changed_bound, (int, float))
                             and changed_bound >= 0.5)):
                _warn(warnings, "warn", name,
                      f"diff match bound is too loose "
                      f"(max_mean_diff {mean_bound}/255"
                      + (f", max_changed_fraction "
                         f"{changed_bound}" if changed_bound
                         is not None else "")
                      + "): completely different images pass. "
                      "Set a real match bound (mean diff of a "
                      "few points).")
        if check.get("regex") and not _placeholder_search(str(
                check["regex"])) and _regex_points(check["regex"]) == 0:
            _warn(warnings, "warn", name,
                  f"regex /{check['regex']}/ matches anything: it "
                  f"passes on every file. Assert a pattern only the "
                  f"real content matches.")
        elif check.get("regex") and not _placeholder_search(str(
                check["regex"])) and _regex_any_only(check["regex"]):
            _warn(warnings, "warn", name,
                  f"regex /{check['regex']}/ asserts only a "
                  f"character count, not content: any long "
                  f"enough file passes. Use min_length for "
                  f"length and a real pattern for content.")
        if check.get("not_contains") and not (
                any(f in check for f in
                    ("contains", "regex", "sha256", "equals",
                     "columns", "column_types", "no_nulls_in"))
                or (isinstance(check.get("min_bytes"), (int, float))
                    and check["min_bytes"] >= 100)
                or (isinstance(check.get("min_length"), (int, float))
                    and check["min_length"] >= 200)
                or (isinstance(check.get("min_pages"), (int, float))
                    and check["min_pages"] >= 2)
                or (isinstance(check.get("min_rows"), (int, float))
                    and check["min_rows"] >= 2)):
            _warn(warnings, "warn", name,
                  "absence-only check (not_contains with no positive "
                  "assertion): an invented forbidden string is "
                  "absent from every stub. Assert what IS there.")
        for field_name, label in (("min_rows", "row"),
                                  ("min_pages", "page")):
            if check.get(field_name) == 1:
                _warn(warnings, "warn", name,
                      f"{field_name} is 1: a one-{label} stub "
                      f"passes. Use the claimed count.")
        if ctype in ("video", "audio") and isinstance(
                check.get("min_duration"), (int, float)) \
                and check["min_duration"] < 1:
            _warn(warnings, "warn", name,
                  f"min_duration is {check['min_duration']}s: a "
                  f"sub-second blip passes. Use the claimed "
                  f"duration.")
        if ctype == "json" and "equals" in check and (
                check["equals"] is None
                or isinstance(check["equals"], bool)
                or check["equals"] in (0, 1, "", {}, [])
                or (isinstance(check["equals"], (list, dict))
                    and _equals_points(check["equals"]) <= 1.5)):
            _warn(warnings, "warn", name,
                  f"equals is {check['equals']!r}: a default/stub "
                  f"value passes. Pin the value only the real "
                  f"output carries.")
        if scan_needles:
            # Substring needles add nothing over the longer needle.
            positive = [n.strip() for f in
                        ("contains", "stdout_contains", "stderr_contains")
                        for n in _needles(check.get(f))
                        if isinstance(n, str) and n.strip()]
            found, truncated = _has_substring_needle(
                positive, scan_budget)
            scan_truncated = scan_truncated or truncated
            if found:
                _warn(warnings, "warn", name,
                      "substring needles: one needle is contained in "
                      "another, so it passes whenever the longer one "
                      "does and adds no proof. Use distinct needles.")

            # Contradictory needles can never pass: the forbidden
            # text sits inside the required text, so satisfying
            # contains violates not_contains (lookalike folding
            # only widens the forbidden side).
            for pos_field, neg_field in (
                    ("contains", "not_contains"),
                    ("stdout_contains", "stdout_not_contains"),
                    ("stderr_contains", "stderr_not_contains")):
                positives = [n for n in _needles(check.get(pos_field))
                             if isinstance(n, str) and n]
                negatives = [n for n in _needles(check.get(neg_field))
                             if isinstance(n, str) and n]
                found, truncated = _any_query_in_texts(
                    negatives, positives, scan_budget)
                scan_truncated = scan_truncated or truncated
                if found:
                    _warn(warnings, "warn", name,
                          f"contradictory needles: {neg_field} text "
                          f"sits inside the {pos_field} text, so "
                          f"this check can never pass. Drop one "
                          f"side.")
            # A 1-2 character forbidden needle matches almost any
            # real file/output: the check can scarcely pass.
            for field_name in ("not_contains", "stdout_not_contains",
                               "stderr_not_contains"):
                tiny = [needle for needle in _needles(
                            check.get(field_name))
                        if isinstance(needle, str)
                        and 0 < len(needle.strip()) <= 2]
                if len(tiny) > 10:
                    # 1,000 warnings for 1,000 tiny needles is
                    # output denial of service, not advice.
                    _warn(warnings, "warn", name,
                          f"{len(tiny)} {field_name} needles are "
                          f"1-2 characters (e.g. {tiny[0]!r}): so "
                          f"short they match almost anything, so "
                          f"this check can scarcely pass. Forbid "
                          f"specific phrases.")
                else:
                    for needle in tiny:
                        _warn(warnings, "warn", name,
                              f"{field_name} needle {needle!r} is "
                              f"so short it matches almost "
                              f"anything: this check can scarcely "
                              f"pass. Forbid a specific phrase.")

            # Short needles match by accident.
            for field_name in ("contains", "stdout_contains",
                               "stderr_contains"):
                short = [needle for needle in _needles(
                             check.get(field_name))
                         if isinstance(needle, str)
                         and 0 < len(needle.strip()) <= _SHORT_NEEDLE]
                if len(short) > 10:
                    _warn(warnings, "warn", name,
                          f"{len(short)} {field_name} needles are "
                          f"very short (e.g. {short[0]!r}) and will "
                          f"match almost anything. Use specific "
                          f"phrases from the real output.")
                else:
                    for needle in short:
                        _warn(warnings, "warn", name,
                              f"{field_name} needle {needle!r} is very short "
                              f"and will match almost anything. Use a "
                              f"specific phrase from the real output.")
    if scan_truncated:
        _warn(warnings, "warn", "claim",
              "needle substring/contradiction scan truncated: "
              "this claim's needles share so much text that "
              "lint stopped verifying substring/contradictory "
              "pairs past its work budget, so some may be "
              "unreported. Drop redundant needles.")
    if checks and all(
            c.get("sha256") and not any(
                c.get(f) for f in ("contains", "equals", "regex",
                                   "min_bytes", "min_members"))
            for c in checks if isinstance(c, dict)) \
            and len(checks) == len(
                [c for c in checks if isinstance(c, dict)]):
        _warn(warnings, "warn", "claim",
              "every check is a bare sha256 pin: a pin proves "
              "the file is unchanged since whoever hashed it "
              "did so, not that its content is the claimed "
              "work. Add a content/command assertion, or pin "
              "against an independently published hash.")
    _content_artifacts = {
        str(c.get("path")) for c in checks
        if isinstance(c, dict)
        and c.get("type") in ("file", "text", "json", "document",
                              "data", "archive")
        and c.get("path")}
    if len(_content_artifacts) >= 5 and not any(
            c.get("type") in ("command", "image", "screenshot",
                              "video", "video-score", "diff",
                              "url", "git")
            for c in checks if isinstance(c, dict)):
        _warn(warnings, "warn", "claim",
              f"{len(_content_artifacts)} content checks on "
              f"separate artifacts and nothing else: a pile of "
              f"similar file assertions is one kind of proof "
              f"repeated, and strength decays it. Add a "
              f"command or other-kind check.")
    if strength is None:
        strength = proof_strength(claim)
    # Own checks: a strong-looking claim whose every expected
    # value can be copied from the deliverable itself (needles,
    # equals, entry-point stdout) passes by construction.
    # Strength caps it at 79 (89 for own tests anchored only by
    # their runner); name the missing second route here so the
    # fix is one anchor check, not a rewrite. Below 75 the
    # weak/moderate warnings already carry this; warning again
    # on every small claim would be noise.
    if strength["score"] >= 75:
        gaps = deliverable_coverage_gap(claim, checks)
        if gaps:
            _warn(warnings, "warn", "claim",
                  deliverable_coverage_message(gaps))
        anchor = independent_anchor(claim, checks)
        input_gaps = provided_input_gap(
            claim, checks, anchor_kinds=anchor["kinds"])
        if input_gaps:
            _warn(warnings, "warn", "claim",
                  "provided-input coverage gap: "
                  + "; ".join(input_gaps[:3])
                  + ", so strength caps at 79. Pin the seed/"
                    "input data files a command reads with "
                    "sha256 each (data-file args count as "
                    "provided even when task/claim never says "
                    "so), tie sample and README/report totals "
                    "to it with consistent_values, or recount "
                    "from the seed -- checking only a "
                    "self-created sample proves the sample says "
                    "what was written, not that it matches the "
                    "provided data.")
        source_gap = source_text_gap(claim, checks)
        if source_gap:
            _warn(warnings, "warn", "claim",
                  "source-text assertions without a behaviour "
                  "check: " + ", ".join(source_gap[:4])
                  + " prove the code by its text, not its "
                    "behaviour, and strength caps at 79. Add "
                    "a test-run or entry-point check, or drop "
                    "the source-text check.")
        if anchor.get("unpinned_runner"):
            # Caps even beside a real anchor: that route cannot
            # prove the presented tests were not edited.
            _warn(warnings, "warn", "claim",
                  "test-runner anchor unpinned: "
                  + ", ".join(
                      anchor["unpinned_test_files"][:4])
                  + " not pinned, so green over "
                    "rewriteable tests is own-checks and "
                    "strength caps at 79. To fix, "
                  + _RUNNER_PIN_FIX + ".")
        elif not anchor["has_anchor"]:
            _warn(warnings, "warn", "claim",
                  "no independent anchor: every expected "
                  "value can be copied from the deliverable "
                  "itself (needles/equals/stdout read off "
                  "the work), so this proves the checks "
                  "pass, not that the values are right, "
                  "and strength caps at 79. To fix, "
                  + _ANCHOR_FIX + ".")
        elif anchor["own_tests"]:
            _warn(warnings, "warn", "claim",
                  "tests written and claimed in the same task "
                  "are anchored only by their own runner, with "
                  "no acceptance-spec check: green proves the "
                  "tests pass, not that they test the right "
                  "thing, and strength caps at 89. Name the "
                  "acceptance spec (a check on the spec/"
                  "requirements artifact the tests were written "
                  "against) or add a second independent route "
                  "(recount, source, baseline).")
        elif anchor["copied_expected"]:
            _warn(warnings, "warn",
                  anchor["copied_expected"][0],
                  "self-referential expected value: one exact "
                  "value is repeated as the expected side of "
                  "more than one check with no recount/source "
                  "route deriving it, so both copies can come "
                  "from the same wrong deliverable. To fix, "
                  + _COPIED_FIX + ".")
    # Git self-pin: pinning HEAD (or the HEAD SHA beside
    # clean:true with claim.json inside the repo) moves every
    # time the claim is committed/amended to satisfy it -- the
    # amend loop cannot converge, whatever the score. Warn
    # outside the strength>=75 gate above; strength caps at 79.
    for gap in git_self_pin_gap(claim, checks):
        _warn(warnings, "warn", gap["check"],
              f"git contains_commit self-pin: {gap['check']} "
              f"pins {gap['pin']!r}, the HEAD/claim commit "
              f"itself, so strength caps at 79. To fix, "
              + gap["fix"] + ".")
    # Template routing: a claim matching a template's shape but
    # weaker than it skipped init --suggest/--template. Name the
    # route + missing pieces in one compact line (token-cheap);
    # strong claims are not nagged into a template.
    if strength["score"] < 90:
        from .templates import template_route_gap
        route = template_route_gap(checks)
        if route:
            _warn(warnings, "warn", "claim",
                  f"template route: {route['template']} template "
                  f"is stronger (missing "
                  f"{', '.join(route['missing'])} -- fields absent "
                  f"from every check of that type); add those in "
                  f"place or restart from `showproof init "
                  f"claim.json --suggest`")
    if strength["weak"]:
        # Placeholder errors above already name the fix;
        # repeating generic strengthening suggestions beside
        # them is token repetition, and they mislead until
        # the scaffold is filled.
        _placeholder = any(
            w.get("level") == "error"
            and "REPLACE_ME" in w.get("message", "")
            for w in warnings)
        _warn(warnings, "warn", "claim",
              f"proof strength {strength['score']}/100 (weak): "
              f"could pass on fake work. " + " ".join(
                  s[0].upper() + s[1:] + "."
                  for s in strength["suggestions"][
                      :1 if _placeholder else 3]))
    elif strength["score"] < 80:
        # Lint cannot see whether the final check keeps its
        # strength gate, so a lint-clean 50-79 claim read as
        # ready and then failed `check --min-strength 80` (the
        # skill's default final gate) even with every check
        # passing. Name the gate here; strengthening or an
        # explicit moderate-proof justification is the fix,
        # never dropping the gate to pass.
        _warn(warnings, "warn", "claim",
              f"proof strength {strength['score']}/100 is under "
              f"the --min-strength 80 final gate: "
              f"`check --min-strength 80` will FAIL even if "
              f"every check passes. Strengthen the claim "
              f"(output assertions, consistent_values, specific "
              f"checks) or explicitly justify moderate proof "
              f"with non-claims named; do not drop the gate.")
    return _bound_echo(_scrub_known_secrets(
        _redact_secrets_obj(redact_paths(warnings)),
        _known_secret_values({"task": claim.task,
                         "claim": claim.claim,
                         "agent": claim.agent,
                         "checks": claim.checks})))


def lint_lines(warnings: list, compact: bool = False,
               check_names=None) -> list:
    """One line per distinct (level, message), check names grouped.

    A fresh template repeated the same REPLACE_ME sentence once
    per check (and generic-needle advice once per needle check):
    pure repetition, the thing the token saver exists to cut.
    Grouping keeps every check name and the full message once;
    `lint --json` still carries one object per warning. Exact
    duplicate warnings collapse into their group too. When
    ``check_names`` (every check in the claim) is given and a
    group names all of them exactly, the name list -- on a
    fresh template, hundreds of bytes of guidance names -- is
    the repetition: ``all N checks`` says the same thing.
    A subset group always lists its names."""
    groups = {}
    order = []
    for warning in warnings or []:
        if isinstance(warning, dict):
            level = str(warning.get("level") or "warn")
            check = str(warning.get("check") or "claim")
            message = str(warning.get("message") or "")
        else:
            level, check, message = "warn", "claim", str(warning)
        key = (level, message)
        if key not in groups:
            groups[key] = []
            order.append(key)
        if check not in groups[key]:
            groups[key].append(check)
    # Fix order, not discovery order: [error] blockers first
    # (stable within a level), so "fix the top item" in the
    # next-step line always names the first line printed. A
    # weak agent working top-down otherwise polished warnings
    # while REPLACE_ME errors sat below them.
    order.sort(key=lambda key: key[0] != "error")
    lines = []
    for level, message in order:
        names = groups[(level, message)]
        # "claim" is also the claim-level warning label, so a
        # check literally named claim could fake full coverage.
        if (check_names and len(names) > 1
                and "claim" not in check_names
                and len(names) == len(check_names)
                and set(names) == set(check_names)):
            shown = f"all {len(names)} checks"
        else:
            shown = ", ".join(
                redact_secrets(redact_text(name)) for name in names)
        text = redact_secrets(redact_text(message))
        if compact:
            # Lint-before-run stderr: [warn] and a lone "claim:"
            # prefix on every line is repetition; errors keep
            # their mark, real check names stay.
            mark = "[error] " if level == "error" else ""
            # Names only where grouping merged checks (there
            # they carry the which-checks information); a lone
            # warning prints as it always did in saver mode.
            who = f"{shown}: " if len(names) > 1 else ""
            lines.append(f"{mark}{who}{text}")
        else:
            lines.append(f"  [{level}] {shown}: {text}")
    return lines


def _shown_claim_arg(claim, claim_path=None) -> str:
    """Claim path as a copy-pasteable shell argument for the
    next-step command, or the `<claim>` placeholder when the
    caller has no file (library/MCP inline claims)."""
    path = claim_path or getattr(claim, "source_path", "") or ""
    if not path:
        return "<claim>"
    return shell_quote_path(display_path(path))


def lint_next_action(claim, warnings: list,
                     claim_path=None, strength=None) -> str:
    """The one exact next step after lint, as a command.

    Blind weak-model evals looped on lint (re-running it,
    rewriting the claim wholesale) and never reached
    interrogate/check, because lint output named no next
    command -- and the clean/error footers pointed at `check`,
    skipping interrogate entirely. "Then interrogate when
    clean" then became its own trap (R2 gate, 0/3 receipts):
    warnings a weak agent could not satisfy -- fields split
    across checks, an honest min_tests_passed of 1 -- read as
    a hard gate, so interrogate never ran. Warnings are advice,
    not a gate: at strength >= 80 the next step is interrogate
    even with warnings standing (fix satisfiable ones in place
    first, keep honest/intended ones). Only [error]s and
    strength under the 80 gate send the agent back to
    fix-and-re-lint first, because check cannot pass there
    anyway -- except the cap-79 deliverable-coverage trap
    (R2 re-gate 2, lint x10, interrogate never reached): when
    that cap is the only strength blocker, the warning now
    names the sufficient bound, so next is fix that bound in
    place OR interrogate next naming it an honest non-claim;
    re-linting unchanged is never the next step. Final3 run 1
    sat at the 79 cap (git HEAD self-pin + README weak bound)
    editing needles all run and only removed contains_commit
    on turn 30: a self-pin warning makes next the one-line
    deletion itself, first, before any coverage/needle work."""
    shown = _shown_claim_arg(claim, claim_path)
    if not warnings:
        return (f"showproof interrogate {shown}; "
                f"check only if clean")
    if any(w.get("level") == "error" for w in warnings
           if isinstance(w, dict)):
        return (f"fix [error]s first in place (never "
                f"rewrite wholesale); re-run: "
                f"showproof lint {shown} (advice only: "
                f"[error] cannot prove yet)")
    score = strength.get("score") if isinstance(
        strength, dict) else None
    messages = [str(w.get("message") or "") for w in warnings
                if isinstance(w, dict)]
    # Self-pin first (final3 run 1): the exit is one line, so
    # name it as next instead of generic strength advice the
    # weak model spent 30 turns not executing. Same-repo
    # contains_commit is forbidden outright here -- replacing
    # HEAD with the current sha/branch is the same loop.
    if any(m.startswith("git contains_commit self-pin:")
           for m in messages):
        also = ("; then fix the named coverage bound in "
                "place (example numbers in the README "
                "itself) -- do not chase the 79 cap by "
                "editing needles/README first"
                if any(m.startswith(
                    "deliverable coverage gap:")
                    for m in messages) else "")
        return (f"delete the contains_commit line from the "
                f"git check in {shown} now (one line; keep "
                f"branch+clean only, never replace it with "
                f"HEAD/branch/current sha -- same-repo pin "
                f"forbidden), then re-run: showproof lint "
                f"{shown}{also}")
    # Only the coverage cap blocks: no [error] (above), score
    # exactly at the 79 cap, a coverage warning standing, and
    # no other cap-79 warning (self-pin / provided-input / no
    # anchor) also holding it down. Advice warnings (template
    # route, stock needles, the under-80 gate line itself) do
    # not block interrogate.
    if score == 79 and any(
            m.startswith("deliverable coverage gap:")
            for m in messages) and not any(
            m.startswith(("git contains_commit self-pin:",
                          "provided-input coverage gap:",
                          "no independent anchor:"))
            for m in messages):
        return (f"fix the named coverage bound in place "
                f"(never rewrite wholesale) OR showproof "
                f"interrogate {shown} next naming it an "
                f"honest non-claim (79 stays; "
                f"--min-strength 80 fails unless moderate "
                f"proof justified) -- do not loop re-linting")
    if isinstance(score, (int, float)) \
            and not isinstance(score, bool) and score < 80:
        return (f"fix strength-blocking warning in place "
                f"(never rewrite wholesale); re-run: "
                f"showproof lint {shown} (<80 blocks; then "
                f"interrogate)")
    return (f"showproof interrogate {shown} next -- warnings "
            f"are not a hard gate: fix satisfiable ones in "
            f"place first, keep honest/intended ones, do not "
            f"loop re-linting; check only if interrogate clean")


def lint_text(claim, warnings: list, strength=None,
              claim_path=None) -> str:
    if strength is None:
        strength = proof_strength(claim)
    strength_dict = strength
    strength = redact_secrets(strength_line(strength))
    strength = _scrub_known_secrets(strength, _known_secret_values(
        {"task": claim.task, "claim": claim.claim,
         "agent": claim.agent, "checks": claim.checks}))
    # Inside lint, the strength line's weak-proof tail ("this
    # claim could pass even if the work were fake. Strengthen
    # the checks (see `showproof lint`)") repeats what the
    # warnings below already say, and points at the command
    # already running. The score/grade/next token stay.
    strength = strength.split(" — WEAK proof:")[0] + (" — WEAK" if " — WEAK proof:" in strength else "")
    if not warnings:
        return (f"lint: no warnings ({len(claim.checks)} check(s))."
                f"\n{strength}\nnext: "
                + lint_next_action(claim, warnings, claim_path,
                                strength=strength_dict))
    # Count errors as errors: "4 warning(s)" over three [error]
    # lines understated the REPLACE_ME blockers a new user must fix.
    errors = sum(1 for w in warnings if w.get("level") == "error")
    warns = len(warnings) - errors
    parts = ([f"{errors} error(s)"] if errors else []) \
        + ([f"{warns} warning(s)"] if warns else [])
    lines = [f"lint: {', '.join(parts)}", strength]
    lines.extend(lint_lines(
        warnings,
        check_names=[_check_name(c, i) for i, c
                     in enumerate(claim.checks)
                     if isinstance(c, dict)]
        if all(isinstance(c, dict) for c in claim.checks)
        else None))
    # Always end with the exact next step (see
    # lint_next_action): warnings-only lint used to end at the
    # last warning, and error/clean lint pointed at `check`,
    # skipping interrogate -- the loop weak agents got stuck in.
    lines.append("next: " + lint_next_action(
        claim, warnings, claim_path, strength=strength_dict))
    return "\n".join(lines)
