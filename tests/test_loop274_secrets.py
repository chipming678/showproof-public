"""Loop cycle-274 tests: secret masking parity round 7.

Cross-surface audit after the settle/data/archive/claimparse/
bundle/command masking fixes: a corpus of labelled, split,
respelled, glued and adjacent-token secret/PII shapes pushed
through every surface (terminal, JSON, markdown, HTML bundle,
JUnit, SARIF, GitHub summary, history/log/trend, compare,
badge, MCP, lint/explain, scaffold, error messages).

Leaks found: adjacent labels the assignment patterns never
knew ("api_key -> <v>", "[api_key] <v>", '"api_key" "<v>"',
"api_key - <v>", "token -- <v>" spelled with an em dash, a
label on the line above its value, "ENV API_KEY <v>"),
filename/path labels ("password-<v>.txt", "secret_<v>.log",
"/token/<v>/x"), camel-glued labels ("ApiKey<v>", "token<v>",
"<v>token"), dotted/slashed labels ("api.key=", "api/key="),
spaced labels ("a p i _ k e y = <v>"), leet labels on the
mask surface ("p@ssw0rd=", "ap1_key="), encoded labels and
separators ("api%5Fkey%3D<v>", "api_key&#58;<v>",
'{"api\\u005fkey": "<v>"}'), entity-encoded values (only the
first &#NN; masked, the rest reconstructed the value),
quoted JSON and "--api-key <v>" on the mask surface, the
sk_ respelling, a glued "xxsk-live..." prefix, a
punctuation-split token ("sk-""" """liv.e274CA.NARY..."), a
spaced-dot JWT, dotted SSN/card, lowercase/dashed IBAN, and
the "[at] ... dot ..." email spelling. Report's scrub gate
also never loaded the scrubber for leet/encoded/dotted/
spaced labels or obfuscated email, so those rode into every
receipt emitter even where strength masked them.

Fixed at the choke point: one adjacent/glued-label pass in
strength serves redact, mask, extraction (bare repeats) and
detection (lint/scaffold); PII/token shapes widened in
strength and mirrored in checks' data copy; report's gate
mirrors the new markers. Honest prose pinned readable on
every surface. Unlabelled bare base64 / bare query values /
bare 9-digit ids stay readable by design: indistinguishable
from hashes and ordinary ids until a label or known-secret
form names them (known forms still scrub).
"""
import base64
import json
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import badge, checks, compare, explain, history  # noqa: E402
from showproof import mcp, report, scaffold, strength  # noqa: E402
from showproof.claim import ClaimError, parse_claim  # noqa: E402
from showproof.cli import main as cli_main  # noqa: E402

V = "CANARY274valueXYZ9"
SK = "sk-" + "live274CANARYabcdefghij"
JWT = ("eyJ" + "hbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0."
       "SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c")
FRAGS = (V, V[:11], V[11:], "CANARY274", SK, SK[8:],
         "SflKxwRJSMeKKF2Q", "078-05", "078.05", "078051120",
         "4111-1111", "4111.1111", "411111111111",
         "jane.doe274", "DE89370400440532013000",
         "de89370400440532013000", "370400440532")


def assert_clean(label, text):
    leaked = [f for f in FRAGS if f in text]
    assert not leaked, (label, leaked)


def _pct(s):
    return "".join("%%%02X" % ord(c) for c in s)


def _ent(s):
    return "".join("&#%d;" % ord(c) for c in s)


CORPUS = {
    "arrow": f"api_key -> {V}",
    "fat_arrow": f"api_key => {V}",
    "pipe": f"api_key|{V}",
    "colon_eq": f"api_key:={V}",
    "bracket_label": f"[api_key] {V}",
    "paren_label": f"(api_key) {V}",
    "quoted_pair": f'"api_key" "{V}"',
    "dash_sep": f"api_key - {V}",
    "emdash": f"token \u2014 {V}",
    "newline_val": f"api_key\n{V}",
    "space_val": f"ENV API_KEY {V}",
    "filename_dash": f"password-{V}.txt",
    "filename_under": f"secret_{V}.log",
    "path_segment": f"/token/{V}/x",
    "glued_token": f"token{V}",
    "glued_password": f"password{V}",
    "glued_camel": f"ApiKey{V}",
    "glued_bearer": f"Bearer{V}",
    "glued_suffix": f"{V}token",
    "dotted_label": f"api.key={V}",
    "slash_label": f"api/key={V}",
    "spaced_label": f"a p i _ k e y = {V}",
    "leet_pass": f"p@ssw0rd={V}",
    "leet_apikey": f"ap1_key={V}",
    "pct_label_sep": f"api%5Fkey%3D{V}",
    "entity_colon": f"api_key&#58;{V}",
    "pct_colon": f"api_key%3A{V}",
    "json_uesc_label": '{"api\\u005fkey": "%s"}' % V,
    "json_plain": json.dumps({"api_key": V}),
    "entity_value": f"api_key={_ent(V)}",
    "pct_value": f"api_key={_pct(V)}",
    "hex_value": f"api_key={V.encode().hex()}",
    "b64_value": "api_key=" + base64.b64encode(
        V.encode()).decode(),
    "flag_space": f"--api-key {V}",
    "env_export": f"export API_KEY={V}",
    "env_ps": f'$env:API_KEY="{V}"',
    "url_userinfo": f"https://user:{V}@host.example/x",
    "url_query": f"https://h.example/x?api_key={V}#frag",
    "url_fragment": f"https://h.example/x#access_token={V}",
    "url_jsession": f"https://h.example/x;jsessionid={V}",
    "sk_" + "underscore": "note " + SK.replace("-", "_") + " done",
    "sk_glued": f"xx{SK}yy",
    "sk_dotted": "note " + ".".join(
        SK[i:i + 6] for i in range(0, len(SK), 6)) + " done",
    "jwt_bare": f"note {JWT} done",
    "jwt_spaced_dots": "note " + JWT.replace(".", " . ") + " done",
    "two_secrets": f"api_key={V} token={SK}",
    "bare_repeat": f"api_key -> {V} and again {V} here",
}

PII = {
    "ssn_dotted": "ssn 078.05.1120",
    "ssn_labelled_bare9": "ssn=078051120",
    "card_dotted": "card 4111.1111.1111.1111",
    "iban_lower": "iban de89370400440532013000",
    "iban_dashed": "iban DE89-3704-0044-0532-0130-00",
    "email_at_bracket": "jane.doe274 [at] realmail.example",
    "email_at_word": "jane.doe274 at realmail dot example",
}

SURFACES = [
    ("redact", strength.redact_secrets),
    ("mask", strength.mask_secret_shaped),
    ("report", report._scrub_secrets),
    ("redact_text", report.redact_text),
    ("explain", lambda t: str(explain._redact_secrets_obj(t))),
    ("checks_mask", checks._mask_secret_shaped_text),
    ("mcp", lambda t: str(mcp._scrub_secrets_obj(t))),
]


def test_corpus_every_text_surface():
    for name, text in {**CORPUS, **PII}.items():
        assert strength.secret_shaped_in(text), name
        assert scaffold._looks_secret_or_pii(text), name
        for label, fn in SURFACES:
            out = str(fn(text))
            assert_clean(f"{label}:{name}", out)
            for enc in (_pct(V), _ent(V), V.encode().hex(),
                        base64.b64encode(V.encode()).decode()):
                assert enc not in out, (label, name)


def test_corpus_receipt_emitters(tmp_path):
    blob = " | ".join(CORPUS.values()) + " | " + " | ".join(
        PII.values())
    evidence_file = tmp_path / f"password-{V}.txt"
    evidence_file.write_text("evidence body", encoding="utf-8")
    claim = {"task": f"prove it {blob}",
             "checks": [{"type": "file", "path": "a.txt",
                         "min_bytes": 1}]}
    results = [{
        "name": f"check api_key -> {V}", "type": "file",
        "status": "fail",
        "detail": f"detail [token] {V} {SK}",
        "duration_seconds": 0.1,
        "evidence": {"path": str(evidence_file),
                     "note": f"secret_{V}.log",
                     "api_key": V,
                     "nested": {"label": f"api_key -> {V}"}},
    }]
    emitters = {
        "terminal": report.terminal_verdict(claim, results),
        "json": report.json_report(claim, results),
        "markdown": report.markdown_receipt(claim, results),
        "github": report.github_summary_md(claim, results),
        "junit": report.junit_xml(claim, results),
        "sarif": report.sarif_json(
            claim, results, claim_path=f"password-{V}.json"),
    }
    for label, out in emitters.items():
        assert_clean(label, out)
    bundle = tmp_path / "bundle"
    summary = report.write_bundle(claim, results, str(bundle))
    # evidence_map keys are the caller's own source paths (the
    # shared bundle files exclude the map); its values are the
    # scrubbed copy names and must be clean.
    assert_clean("bundle_map_values",
                 json.dumps(list(summary["evidence_map"].values())))
    summary.pop("evidence_map")
    assert_clean("bundle_summary", json.dumps(summary))
    for path in sorted(bundle.rglob("*")):
        assert_clean("bundle_name", path.name)
        if path.is_file():
            assert_clean(f"bundle:{path.name}",
                         path.read_text(encoding="utf-8",
                                        errors="replace"))


def test_corpus_history_compare_badge():
    blob = " | ".join(list(CORPUS.values())[:12])
    claim = {"task": f"prove {blob}",
             "checks": [{"type": "file", "path": "a.txt"}]}
    results = [{"name": f"c {blob}", "type": "file",
                "status": "pass", "detail": blob,
                "duration_seconds": 0.1, "evidence": {}}]
    entry = history.make_entry(
        claim, results, claim_path=f"secret_{V}.json")
    assert_clean("history_entry", json.dumps(entry))
    forged = [dict(entry), dict(entry, task=blob,
                                claim=f"password-{V}.json")]
    assert_clean("log", history.format_log(forged))
    trend = history.analyze_trend(forged)
    assert_clean("trend", json.dumps(trend))
    assert_clean("trend_text", history.format_trend(trend))
    receipt = json.loads(report.json_report(claim, results))
    forged_receipt = dict(receipt, task=blob)
    diff = compare.compare_receipts(
        forged_receipt, receipt,
        old_source=f"password-{V}.json",
        new_source=f"secret_{V}.json")
    assert_clean("compare", json.dumps(diff))
    assert_clean("compare_text", compare.format_compare(diff))
    for label in (f"api_key -> {V}", f"password-{V}",
                  f"[token] {V}", "jane.doe274 [at] realmail.example"):
        assert_clean("badge", badge.render_badge(
            "PASS", 1, 1, label=label))


def test_corpus_lint_explain_scaffold_errors(tmp_path, capsys,
                                              monkeypatch):
    for name, text in list(CORPUS.items())[:20]:
        claim = parse_claim({
            "task": "deploy the thing", "max_age_seconds": 3600,
            "checks": [{"type": "file", "path": "a.txt",
                        "min_bytes": 500, "contains": text},
                       {"type": "command", "command": "pytest -q",
                        "min_tests_passed": 20}]})
        warnings = explain.lint_claim(claim)
        assert_clean(f"lint:{name}", json.dumps(warnings))
        assert_clean(f"explain:{name}",
                     json.dumps(explain.explain_claim(claim)))
        assert_clean(f"explain_text:{name}",
                     explain.explain_text(claim))
    # Error messages echoing a rejected URL / task stay masked.
    with pytest.raises(ClaimError) as excinfo:
        parse_claim({"task": "x", "checks": [
            {"type": "url",
             "url": f"ftp://user:{V}@host/?api_key={V}"}]})
    assert_clean("claim_error", str(excinfo.value))
    monkeypatch.chdir(tmp_path)
    target = tmp_path / "claim.json"
    try:
        code = cli_main(["init", "--task",
                         f"deploy api_key -> {V}",
                         "--force", str(target)])
    except SystemExit as exc:
        code = exc.code
    out, err = capsys.readouterr()
    assert_clean("init_error", out + err)
    if target.exists():
        assert_clean("init_file",
                     target.read_text(encoding="utf-8"))
    assert code != 0 or not target.exists() or \
        V not in target.read_text(encoding="utf-8")


def test_env_secret_known_forms_every_emitter(monkeypatch):
    monkeypatch.setenv("MY_API_KEY", V)
    claim = {"task": "prove it",
             "checks": [{"type": "command", "command": "run",
                         "env": {"API_KEY": V}}]}
    encoded = base64.b64encode(V.encode()).decode()
    results = [{"name": "cmd", "type": "command", "status": "fail",
                "detail": f"out {V} {encoded} {V[::-1]}",
                "duration_seconds": 0.1,
                "evidence": {"stdout": f"key is {V}"}}]
    for label, out in {
            "terminal": report.terminal_verdict(claim, results),
            "json": report.json_report(claim, results),
            "markdown": report.markdown_receipt(claim, results),
            "github": report.github_summary_md(claim, results),
            "junit": report.junit_xml(claim, results),
            "sarif": report.sarif_json(claim, results)}.items():
        assert_clean(label, out)
        assert encoded not in out, label


HONEST = [
    "author=alice", "tokenizer=fast", "secretary=general",
    "passwordless login", "monkey=business", "keyboard=us",
    "authorship=unknown", "hairpin=curve", "oauth=enabled",
    "password is required", "password: required",
    "token_count=5", "the token count is five",
    "task-live-streaming notes", "risk-management review",
    "secret recipe for soup", "password-reset.txt",
    "secret-recipe.md", "api key rotation is scheduled",
    "[token] count is 5", "look at example dot com",
    "disk-drive-rotation", "version 1.2.3 released",
    "primary_key=5", "sort_key=name", "the secretary said hello",
    "author: Jane Doe wrote it", "Asia travel notes",
    "order 4111 items shipped", "call the office at noon",
]


def test_honest_prose_readable_every_surface():
    for text in HONEST:
        for label, fn in SURFACES:
            assert str(fn(text)) == text, (label, text)
        assert not scaffold._looks_secret_or_pii(text), text
        assert not strength.secret_shaped_in(text), text
    # Exact PWD is the shell cwd, not a password (redact_text
    # still display-paths the home prefix, by design).
    assert strength.redact_secrets("PWD=/home/someone274") == \
        "PWD=/home/someone274"
    assert strength.mask_secret_shaped("PWD=/home/someone274") == \
        "PWD=/home/someone274"
    claim = {"task": "token count and secret recipe review",
             "checks": [{"type": "file", "path": "a.txt"}]}
    results = [{"name": "author check", "type": "file",
                "status": "pass",
                "detail": "password-reset.txt reviewed",
                "duration_seconds": 0.1, "evidence": {}}]
    for out in (report.terminal_verdict(claim, results),
                report.json_report(claim, results),
                report.markdown_receipt(claim, results),
                report.github_summary_md(claim, results)):
        assert "token count and secret recipe review" in out
        assert "password-reset.txt reviewed" in out
