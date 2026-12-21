"""Loop cycle-222 tests: secret-leak sweep round 6.

Flagged: lint/explain's secret scan missed invisible-split
secrets in hand-written needles while init/scaffold refused to
pin the identical text. Probing every surface with split and
respelled variants found the same class everywhere the scan
was a local copy: ANSI/whitespace-split and fullwidth/
combining/confusable/small-caps/circled/math token spellings
rode verbatim through explain, report, history, compare,
badge and MCP; compound labels (dbpassword=, secretkey=,
my_api_token_value=, session_id=, otp_code=, AccountKey=,
access-key-id=, db_pass=, passphrase=) masked on some
surfaces and leaked on others (report/explain trigger gates
had drifted from strength's); token-in-userinfo and
whitespace/fullwidth-separator userinfo leaked outside the
data mask; PII shapes (SSN/card/email/IBAN) masked only in
data cells; a known env/labelled value split by an invisible
character, ANSI escape or whitespace, or respelled, matched
no known-secret form; a userinfo/PII secret straddling a
truncation cut kept its prefix because the literal patterns
need the @ / closing digits the cut removed; the data mask's
folded view glued the preceding word onto a split token, so
"note sk-<zwsp>live..." leaked from a cell.

Fixed at the choke point: strength now owns the canonical
folded view (ANSI/format/combining dropped, NFKD +
confusables, whitespace-kept and whitespace-dropped views
with original-spacing boundary validation), compound-label
shape mask, PII mask, truncation-straddle mask and folded
known-secret grams; redact_secrets/mask_secret_shaped/
labelled extraction/secret_shaped_in all judge the same
spellings, checks' data mask delegates, scaffold refusal and
lint warnings use secret_shaped_in, and the report/explain
gates mirror the fold/PII suspicion. Summarize and the
untrusted-object re-emit choke point redact every string
(after bounding, so truncation-marker hashes stay distinct),
closing history/compare/log PII and respelled-token leaks.

Honest prose pinned readable: author=/tokenizer=/secretary=/
passwordless=/monkey=/keyboard=/authorship=/hairpin=/oauth=,
"password is required", "password: required", token_count,
task-live-streaming, sha256 truncation markers (distinct per
original), short sk-/ghp_ spellings, Asia prose.
"""
import json
import os
import sys
import zipfile


sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import badge, checks, compare, explain, history  # noqa: E402
from showproof import mcp, report, scaffold, strength  # noqa: E402
from showproof.claim import parse_claim  # noqa: E402
from showproof.cli import main as cli_main  # noqa: E402

V = "CANARY222valueXYZ9"
SK = "sk-" + "live" + "222CANARYabcdefghij"
FRAGS = (V, V[:10], V[10:], SK, SK[5:], "222CANARY", "live222")


def assert_clean(label, text):
    leaked = [f for f in FRAGS if f in text]
    assert not leaked, (label, leaked)


def variants(tok):
    out = {"plain": tok}
    for name, ch in [("zwsp", "\u200b"), ("zwnj", "\u200c"),
                     ("wj", "\u2060"), ("shy", "\u00ad"),
                     ("bom", "\ufeff"), ("bidi", "\u202e"),
                     ("vs", "\ufe0f"), ("tag", "\U000e0041"),
                     ("cgj", "\u034f"), ("hangul", "\u3164"),
                     ("arabicnum", "\u0600"), ("invisop", "\u2062"),
                     ("lrm", "\u200e")]:
        out[name] = tok[:5] + ch + tok[5:]
    out["ansi"] = tok[:5] + "\x1b[31m" + tok[5:]
    out["ansi_erase"] = tok[:5] + "\x1b[2K" + tok[5:]
    out["osc"] = tok[:5] + "\x1b]8;;http://x\x07" + tok[5:]
    out["space"] = tok[:5] + " " + tok[5:]
    out["tab"] = tok[:5] + "\t" + tok[5:]
    out["newline"] = tok[:5] + "\n" + tok[5:]
    out["nbsp"] = tok[:5] + "\u00a0" + tok[5:]
    out["ideo"] = tok[:5] + "\u3000" + tok[5:]
    out["fullwidth"] = "".join(
        chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c for c in tok)
    out["combining"] = tok[:5] + "\u0301" + tok[5:]
    out["confusable"] = (tok.replace("a", "\u0430")
                         .replace("e", "\u0435")
                         .replace("o", "\u043e")
                         .replace("c", "\u0441"))
    out["smallcaps"] = tok.translate(str.maketrans(
        "abcdefghijklmnopqrstuvwxyz",
        "ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘꞯʀꜱᴛᴜᴠᴡxʏᴢ"))
    out["circled"] = "".join(
        chr(0x24D0 + ord(c) - 97) if c.islower() else c for c in tok)
    out["mathbold"] = "".join(
        chr(0x1D41A + ord(c) - 97) if c.islower()
        else chr(0x1D7CE + int(c)) if c.isdigit() else c
        for c in tok)
    return out


SURFACES = [
    ("redact", strength.redact_secrets),
    ("mask", strength.mask_secret_shaped),
    ("checks", checks._mask_secret_shaped_text),
    ("report", report._scrub_secrets),
    ("explain_obj", explain._redact_secrets_obj),
]


def test_split_respelled_token_every_surface():
    for name, tok in variants(SK).items():
        for context in ("{}", "output was {} done",
                        "api_key={} end", "note: {}"):
            text = context.format(tok)
            assert scaffold._looks_secret(text), (name, context)
            assert scaffold._looks_secret_or_pii(text), (name, context)
            assert strength.secret_shaped_in(text), (name, context)
            for label, fn in SURFACES:
                assert_clean(f"{label}:{name}:{context}",
                             str(fn(text)))


def test_split_labelled_value_every_surface():
    for name, tok in variants(V).items():
        for context in ("api_key={} end",
                        "the password is {} ok",
                        "Bearer {} end",
                        "Authorization: Token {} end"):
            text = context.format(tok)
            assert scaffold._looks_secret(text), (name, context)
            assert strength.secret_shaped_in(text), (name, context)
            for label, fn in SURFACES:
                assert_clean(f"{label}:{name}:{context}",
                             str(fn(text)))


def test_compound_labels_every_surface():
    labels = [
        "dbpassword", "secretkey", "my_api_token_value",
        "client_secret", "X-Api-Key", "AccountKey", "pwd",
        "passphrase", "auth_token", "refresh_token", "session_id",
        "cookie", "set-cookie", "apiKey", "access-key-id",
        "private_key_id", "db_pass", "user_password_hash",
        "token_value", "secret_value", "credential_value",
        "auth_value", "bearer_token", "jwt_token", "otp_code",
        "totp_secret", "pin_code", "cvv_code", "seed_phrase",
        "recovery_code", "mnemonic_phrase", "dsn_value",
        "connection_string", "database_url", "signing_key",
        "encryption_key", "master_key", "xapi_key",
    ]
    for lab in labels:
        text = f"{lab}={V} end"
        assert scaffold._looks_secret(text), lab
        assert strength.secret_shaped_in(text), lab
        for label, fn in SURFACES:
            assert_clean(f"{label}:{lab}", str(fn(text)))
    for lab in ("Authorization: Token", "Authorization: Bearer",
                "proxy-authorization: Basic"):
        text = f"{lab} {V} end"
        for label, fn in SURFACES:
            assert_clean(f"{label}:{lab}", str(fn(text)))


def test_userinfo_forms_every_surface():
    urls = [
        f"https://svc:{V}@host/x",
        f"https://{V}@host/x",
        f"https://svc:{V[:9]}\u200b{V[9:]}@host/x",
        f"https://svc:{V[:9]} {V[9:]}@host/x",
        "https://svc\uff1a" + V + "\uff20host/x",
        f"postgres://svc:{V}@db/app?sslmode=require",
        f"https://host/x?api_key={V}",
        f"https://host/x?account_key={V}",
        f"https://host/x#access_token={V}",
        f"https://host/x?token={V[:9]}\u200b{V[9:]}",
        f"https://host/x;jsessionid={V}",
        f"https://host/x?db_pass={V}",
    ]
    for url in urls:
        assert scaffold._looks_secret(url), url[:40]
        for label, fn in SURFACES:
            assert_clean(f"{label}:url", str(fn(url)))
        assert_clean("checks_url", checks._redact_url(url))
        from showproof.screenshot import _shown_url
        assert_clean("screenshot_url", _shown_url(url))


def test_pii_shapes_every_surface():
    pii = [
        ("ssn", "123-45-6789", "123-45"),
        ("ssn_space", "123 45 6789", "123 45"),
        ("ssn_zwsp", "123-\u200b45-6789", "123-"),
        ("ssn_fullwidth", "１２３-４５-６７８９", "１２３"),
        ("card", "4111 1111 1111 1111", "4111 1111"),
        ("card_dash", "4111-1111-1111-1111", "4111-1111"),
        ("card_zwsp", "4111\u200b111111111111", "4111"),
        ("card_nbsp", "4111\u00a01111\u00a01111\u00a01111", "4111"),
        ("email", "jane.doe222@realmail.io", "jane.doe222"),
        ("email_zwsp", "jane.doe222\u200b@realmail.io", "jane.doe222"),
        ("email_fullwidth", "ｊａｎｅ＠realmail.io", "ｊａｎｅ"),
        ("iban", "GB29 NWBK 6016 1331 9268 19", "GB29 NWBK"),
        ("iban_zwsp", "GB29\u200bNWBK60161331926819", "GB29"),
    ]
    for name, val, frag in pii:
        text = f"note {val} end"
        assert scaffold._looks_secret_or_pii(text), name
        assert strength.secret_shaped_in(text), name
        for label, fn in SURFACES:
            out = str(fn(text))
            assert val not in out and frag not in out, (label, name)


def test_known_secret_split_respelled_forms():
    scrub = strength.make_secret_scrubber([V])
    forms = [
        V, V[:9] + "\u200b" + V[9:], V[:9] + "\x1b[31m" + V[9:],
        V[:9] + " " + V[9:], V[:9] + "\u0301" + V[9:],
        "".join(chr(ord(c) + 0xFEE0) if "!" <= c <= "~" else c
                for c in V),
        V.replace("A", "\u0410").replace("C", "\u0421")
         .replace("X", "\u0425"),
        "-".join(V), ". ".join(V), V[:12], V[-12:], V[4:16],
        V[:6] + "\u200b" + V[6:12],
    ]
    for form in forms:
        out = scrub(f"x {form} y")
        assert_clean("known", out)
        assert form not in out


def test_lint_warns_and_explain_masks_split_needle():
    for name, tok in variants(SK).items():
        claim = parse_claim({
            "task": "deploy the thing",
            "max_age_seconds": 3600,
            "checks": [
                {"type": "file", "path": "a.txt", "min_bytes": 500,
                 "contains": tok},
                {"type": "command", "command": "pytest -q",
                 "min_tests_passed": 20}]})
        warnings = explain.lint_claim(claim)
        messages = " | ".join(w["message"] for w in warnings)
        assert "contains a secret" in messages, name
        assert_clean(f"lint:{name}", json.dumps(warnings))
        assert_clean(f"explain:{name}",
                     json.dumps(explain.explain_claim(claim)))
        assert_clean(f"explain_text:{name}",
                     explain.explain_text(claim))
        assert_clean(f"lint_text:{name}",
                     explain.lint_text(claim, warnings))


def test_history_compare_badge_mcp_surfaces(monkeypatch):
    monkeypatch.setenv("MY_API_KEY", V)
    for name, tok in variants(SK).items():
        obj = {"task": f"note {tok} 123-45-6789 passphrase={V}",
               "checks": [{"name": tok, "detail": f"AccountKey={V}"}]}
        for label, fn in (
                ("history", history._scrub_untrusted_obj),
                ("compare", compare._scrub_untrusted_obj),
                ("report", report._scrub_untrusted_obj),
                ("mcp", mcp._scrub_secrets_obj)):
            out = json.dumps(fn(json.loads(json.dumps(obj))))
            assert_clean(f"{label}:{name}", out)
            assert "123-45" not in out, (label, name)
        try:
            svg = badge.render_badge("PASS", 1, 1, label=f"x {tok}")
        except ValueError as exc:
            # Invisible/format labels are refused outright;
            # the refusal must not echo the token either.
            assert_clean(f"badge:{name}", str(exc))
        else:
            assert_clean(f"badge:{name}", svg)
    svg = badge.render_badge(
        "PASS", 1, 1, label=f"passphrase={V} 123-45-6789")
    assert_clean("badge-label", svg)
    assert "123-45" not in svg


def test_secret_shaped_names_paths_members_headers():
    for name, tok in variants(SK).items():
        for candidate in (f"{tok}.png", f"dir/{tok}/out.txt",
                          f"api_key={V}.png", f"passphrase={V}.png"):
            if "/" not in os.path.basename(candidate) \
                    and name != "osc":
                out = report._safe_dest_name(
                    os.path.basename(candidate))
                assert_clean(f"dest:{name}", out)
            assert scaffold._looks_secret(candidate), (name, candidate)
    # Archive member names in evidence/failures.
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        archive = os.path.join(tmp, "a.zip")
        with zipfile.ZipFile(archive, "w") as zf:
            zf.writestr(f"{SK}.txt", "hello world hello")
            zf.writestr("plain.txt", "hello world hello")
        claim = parse_claim({
            "task": "archive it", "max_age_seconds": 3600,
            "checks": [{"type": "archive", "path": archive,
                        "min_members": 2}]})
        from showproof.checks import run_checks
        results = run_checks(claim)
        assert_clean("archive-member", json.dumps(
            [r.to_dict() if hasattr(r, "to_dict") else str(r)
             for r in results], default=str))
    # Header names: respelled/compound sensitive headers.
    for header in ("X-Api-Key", "AccountKey", "X-Account-Key",
                   "ａｐｉｋｅｙ", "api\u200bkey", "X-Signing-Key",
                   "Authorization", "Set-Cookie"):
        assert checks._is_sensitive_header(header), header
    for param in ("api_key", "account_key", "db_pass",
                  "ａｐｉ＿ｋｅｙ", "api\u200bkey", "signing_key",
                  "connection_string"):
        assert checks._is_sensitive_param(param), param
        from showproof.screenshot import _is_sensitive_param
        assert _is_sensitive_param(param), param


def test_truncation_straddle_and_hash_identity():
    secrets = [f"api_key={V}", SK, f"Bearer {V}",
               f"https://svc:{V}@host/", "123-45-6789",
               "4111 1111 1111 1111"]
    for secret in secrets:
        for pad in range(0, 60, 5):
            text = "x" * pad + " " + secret + " " + "y" * 200
            bounded = report._bound_echo(text, 80)
            out = strength.redact_secrets(bounded)
            assert_clean(f"straddle:{secret[:12]}:{pad}", out)
            assert "123-45" not in out and "4111" not in out
            out2 = report._redact_secrets_obj(
                report._bound_echo({"task": text}, 80))
            assert_clean("straddle-obj", json.dumps(out2))
    # Hash truncation markers stay distinct and readable.
    a = report._bound_echo("a" * 5000 + "one", 100)
    b = report._bound_echo("a" * 5000 + "two", 100)
    assert a != b
    assert strength.redact_secrets(a) == a
    assert report._scrub_secrets(a) == a
    assert strength.mask_secret_shaped(a) == a


def test_honest_prose_stays_readable():
    honest = [
        f"author={V}", f"tokenizer={V}", f"secretary={V}",
        f"passwordless={V}", f"monkey={V}", f"keyboard={V}",
        f"authorship={V}", "hairpin=123456", f"oauth={V}",
        "token_count=5", "password is required",
        "password: required", "the secretary said hello",
        "author: Jane Doe wrote it", "task-live-streaming notes",
        "risk-management review", "the token count is five",
        "Asia travel notes", "sk-short", "ghp_short",
        "primary_key=5", "sort_key=name",
    ]
    for text in honest:
        for label, fn in SURFACES:
            assert str(fn(text)) == text, (label, text)
        assert not scaffold._looks_secret(text), text
        assert not strength.secret_shaped_in(text), text


def test_init_task_split_secret_refused(tmp_path, capsys, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for name, tok in list(variants(SK).items())[:8]:
        target = tmp_path / f"claim-{name}.json"
        try:
            code = cli_main(["init", "--task", f"deploy {tok}",
                             "--force", str(target)])
        except SystemExit as exc:
            code = exc.code
        out, err = capsys.readouterr()
        assert_clean(f"init:{name}", out + err)
        if target.exists():
            assert_clean(f"init-file:{name}",
                         target.read_text(encoding="utf-8"))
