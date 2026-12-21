"""Silent-features false-positive hunt (Dec 20 swarm, worker 6).

Honest fixtures for every silent feature -- drift guard,
secret/PII scan, repeat-risk, strength coach, non-claim
suggest, fingerprint/cache -- must stay silent; the dishonest
twins must still be caught. Exposed false positives get fixed,
not noted (owner rule), without weakening the catches.
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import drift  # noqa: E402
from showproof.checks import _repeat_risk  # noqa: E402
from showproof.fingerprint import implicated_tools  # noqa: E402
from showproof.report import claim_hash, non_claims  # noqa: E402
from showproof.secretscan import scan_text  # noqa: E402
from showproof.strength import next_best_check  # noqa: E402

# Published documentation credentials, split so the literals do
# not trip external secret scanners.
STRIPE_DOCS_KEY = "sk_" + "test_" + "4eC39HqLyjWDarjtT1zdp7dc"
JWT_IO_EXAMPLE = (
    "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"
    ".eyJzdWIiOiIxMjM0NTY3ODkwIiwibmFtZSI6IkpvaG4gRG9lIiwiaWF0"
    "IjoxNTE2MjM5MDIyfQ"
    ".SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c")

HONEST_TEXT = [
    # lambda / recount-like code
    'rows.sort(key=lambda r: r["token_count"])',
    'key=lambda event: event["password_changed_at"]',
    'sorted(items, key=lambda x: (x.secret_score, x.name))',
    'total = sum(1 for r in rows if r["token"] == "ok")',
    'counts = Counter(r["api_key_status"] for r in rows)',
    'x = creds["password"]',
    # glow gradients / design tokens
    ".hero{background:radial-gradient(circle at 50% 40%,"
    " #7dd3fc 0%, #0ea5e9 45%, transparent 70%);"
    "box-shadow:0 0 42px rgba(56,189,248,.55)}",
    ":root{--glow:#facc15;--token-radius:12px;"
    "--secret-sauce:#b45309}",
    'token: "color/glow/primary"',
    'design_token = "glow-gradient-500"',
    # legit env names / credential metadata, not values
    'api_key_env = "OPENAI_API_KEY"',
    "token_env: GITHUB_TOKEN",
    'secret_name = "prod/database/password"',
    'password_hint = "the usual one"',
    'password_policy = "min 12 chars, one digit"',
    'session_id_format = "uuid4 hex, 32 chars"',
    'cookie_name = "session_id"',
    "token_count = 12345678",
    'api_key = os.getenv("API_KEY", "")',
    "Set-Cookie: theme=dark; Path=/; SameSite=Lax",
    "cookie: theme=dark",
    # dates / numbers resembling PII, canonical examples
    "released 2026-12-20, build 20261220.1842",
    "tel: 2026-12-20",
    "card 4242 4242 4242 4242 (stripe test)",
    "order 4111-1111-1111-1111 is the visa test card",
    "ssn example 123-45-6789 in the docs",
    "iban example DE89 3704 0044 0532 0130 00",
    "iban example GB29 NWBK 6016 1331 9268 19",
    "phone: +1 555-010-1234",
    "noreply@github.com sent the notice",
    "bot@users.noreply.github.com",
    "coords 37.7749, -122.4194; isbn 978-3-16-148410-0",
    # published documentation credentials, exact values only
    f'api_key: "{STRIPE_DOCS_KEY}"',
    f"jwt example {JWT_IO_EXAMPLE}",
]

# Fake secret fixtures are assembled from split fragments at
# runtime: the values the scanner sees are identical, but no
# credential-shaped literal sits in source for external push
# protection / secret scanners to flag.
_FAKE_LIVE = "sk-" + "live-" + "9f8e7d6c5b4a3210fedcba98"
_FAKE_TEST = "sk_" + "test_" + "9f8e7d6c5b4a3210fedcba98"
_FAKE_PASS = "hunter2" + "hunter"

DISHONEST_TEXT = [
    f'api_key = "{_FAKE_LIVE}"',
    f'api_key = "{_FAKE_TEST}"',  # not the docs key
    f"password: {_FAKE_PASS}",
    f'password_value = "{_FAKE_PASS}"',
    'secret_key = "abc123' + 'def456ghi789"',
    'token_value = "abc123' + 'def456"',
    'design_token = "live-key-' + '123456789"',
    'api_key = "live-key-' + '123456789"',
    "--api-key: " + "sk-" + "live-" + "9f8e7d6c5b4a3210;",
    'headers["Authorization"] = "Bearer '
    + 'abcdef1234567890ABCDEF"',
    '{"password": "' + _FAKE_PASS + '"}',
    "Set-Cookie: session=" + "abcdef1234567890; Path=/",
    "postgres://app:" + "s3cretpass@db.internal:5432/prod",
]

PII_WARN_TEXT = [
    "contact jane.doe@realcompany.com",
    "card 4539 1488 0343 6467",
    "ssn 234-56-7890",
    "iban DE44 5001 0517 5407 3249 31",
    "phone: +44 20 7946 0958",
]

HONEST_COMMANDS = [
    "date -d '2026-01-01' +%s",
    "date -u -d '2026-12-20 00:00:00 UTC' +%Y-%m-%d",
    "date --date='2026-01-01'",
    "date -d '2026-01-01 +1 day' +%s",
    "echo '$RANDOM'",
    "grep -r '$EPOCHSECONDS' src/",
    "echo '$(date)'",
    r"echo \$RANDOM",
    "find . -name '*.py' | sort | head -5",
    "ls -U | sort | head -1",
    "ls | sort | head -3",
    "find . -name x -print0 | sort -z | head -c 100",
    "python3 -c \"import random; rng=random.Random(42);"
    " print(rng.random())\"",
    "python3 -c \"import numpy as np;"
    " rng=np.random.default_rng(42); print(rng.random())\"",
    "python3 -c \"print('random.random() is unseeded')\"",
    "node -e \"console.log('Math.random()')\"",
    "node -e \"fetch('http://[::1]:8000/x')\"",
    "openssl rand --help",
    "sort -R --help",
    "ls -U --help",
    "git fetch --help",
    "git ls-remote .",
    "git fetch ../sibling",
    "git pull .",
    "curl -s http://[::1]:8000/health",
    "pytest --shuffle --seed=42 -q",
    "python3 -c \"import random; random.seed('fixed');"
    " print(random.randint(1,6))\"",
]

DISHONEST_COMMANDS = [
    "date +%s",
    "date -d yesterday +%s",
    "date -d 'next friday'",
    "echo $RANDOM",
    'echo "$RANDOM"',
    "echo \"'$RANDOM'\"",
    "echo '$RANDOM' $RANDOM",
    "find . | head -5",
    "ls -U | head | sort",
    "ls -U | sort -s -k1 | head",
    "ls -Uh",
    "sort -Rh file",
    "python3 -c \"import random; print(random.random())\"",
    "python3 -c \"import random; rng=random.Random();"
    " print(rng.random())\"",
    "python3 -c \"import numpy as np;"
    " rng=np.random.default_rng(); print(rng.random())\"",
    "python3 -c \"eval('import random; random.random()')\"",
    "curl https://example.com",
    "git fetch origin",
    "git fetch",
    "shuf input.txt",
]


def test_secret_scan_honest_fixtures_silent():
    for text in HONEST_TEXT:
        assert scan_text(text, "f.txt") == [], text


def test_secret_scan_dishonest_still_fail():
    for text in DISHONEST_TEXT:
        findings = scan_text(text, "f.txt")
        assert any(f["severity"] == "fail" for f in findings), text


def test_pii_non_example_still_warns_only():
    for text in PII_WARN_TEXT:
        findings = scan_text(text, "f.txt")
        assert findings, text
        assert all(f["severity"] == "warn" for f in findings), text


def test_repeat_risk_honest_commands_silent():
    for command in HONEST_COMMANDS:
        assert _repeat_risk(command) is None, command


def test_repeat_risk_dishonest_still_warn():
    for command in DISHONEST_COMMANDS:
        assert _repeat_risk(command) is not None, command


def _drift_setup():
    now = 1766000000
    stamp = datetime.datetime.fromtimestamp(
        now - 3600, datetime.timezone.utc).strftime(
            "%Y-%m-%dT%H:%M:%SZ")
    claim = {"task": "fix the bug",
             "checks": [{"type": "file", "path": "a.txt",
                         "contains": "ok"}]}
    results = [{"type": "file", "name": "a", "status": "pass",
                "evidence": {"path": "a.txt",
                             "sha256": "a" * 64}}]
    prior = {"verdict": "PASS", "claim_hash": claim_hash(claim),
             "checked_at": stamp, "task": "fix the bug",
             "total": 1,
             "checks": [{"type": "file", "name": "a",
                         "status": "pass",
                         "evidence": {"path": "a.txt",
                                      "sha256": "a" * 64}}]}
    snap = [{"path": "receipt.json", "explicit": True,
             "receipt": prior, "error": None}]
    return now, claim, results, snap


def test_drift_honest_reruns_silent():
    now, claim, results, snap = _drift_setup()
    assert drift.drift_warnings(snap, claim, results, now=now) == []
    # Evidence renamed, same content hash: not drift.
    renamed = [{"type": "file", "name": "a", "status": "pass",
                "evidence": {"path": "b.txt", "sha256": "a" * 64}}]
    assert drift.drift_warnings(snap, claim, renamed, now=now) == []
    # Old but unchanged, no declared freshness limit: not drift.
    assert drift.drift_warnings(
        snap, claim, results, now=now + 86400 * 365) == []


def test_drift_changed_evidence_still_warns():
    now, claim, _results, snap = _drift_setup()
    changed = [{"type": "file", "name": "a", "status": "pass",
                "evidence": {"path": "a.txt", "sha256": "b" * 64}}]
    warnings = drift.drift_warnings(snap, claim, changed, now=now)
    assert warnings and "evidence changed" in warnings[0]


def _not_checked(checks, score=95):
    claim = {"task": "t", "checks": checks}
    results = [{"type": c["type"], "status": "pass", "evidence": {}}
               for c in checks]
    return [line for line in non_claims(claim, results,
                                        {"score": score})
            if line.startswith("Not checked")]


def test_nonclaim_covered_areas_silent():
    assert _not_checked([{"type": "file", "path": "app.py"},
                         {"type": "command",
                          "command": "pytest"}]) == []
    assert _not_checked([{"type": "file", "path": "index.html"},
                         {"type": "screenshot",
                          "path": "shot.png"}]) == []
    assert _not_checked([{"type": "file", "path": "logo.png"},
                         {"type": "image",
                          "path": "logo.png"}]) == []
    assert _not_checked([{"type": "file", "path": "clip.mp4"},
                         {"type": "video", "path": "clip.mp4"},
                         {"type": "audio",
                          "path": "clip.mp4"}]) == []


def test_nonclaim_uncovered_still_suggests():
    assert _not_checked([{"type": "file", "path": "logo.png"},
                         {"type": "image", "path": "other.png"}])
    assert _not_checked([{"type": "file", "path": "clip.mp4"}])


def _strength(score, **overrides):
    comps = {"coverage": (20, 20, ""), "specificity": (30, 30, ""),
             "visual": (15, 15, ""), "freshness": (15, 15, ""),
             "command": (20, 20, "")}
    comps.update(overrides)
    return {"score": score, "components": {
        key: {"points": p, "max": m, "detail": d}
        for key, (p, m, d) in comps.items()}}


def test_strength_coach_strong_and_neutral_silent():
    assert next_best_check(_strength(100)) is None
    neutral = _strength(
        85, visual=(7.5, 15, "half credit: not a visual task"),
        freshness=(7.5, 15, "no file-like evidence"))
    assert next_best_check(neutral) is None


def test_strength_coach_weak_still_suggests():
    weak = _strength(85, visual=(0, 15, "no visual check"))
    coach = next_best_check(weak)
    assert coach and coach["check"] == "add-visual-dims"


def test_fingerprint_implicated_tools():
    assert implicated_tools([{"type": "file", "path": "x.py"}]) == ()
    assert implicated_tools(
        [{"type": "document", "path": "a.PDF"}]) == (
            "pdfinfo", "pdftotext")
    assert implicated_tools(
        [{"type": "document", "path": "a.txt"}]) == ()
