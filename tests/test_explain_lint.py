"""Tests for `showproof explain` and `showproof lint`.

explain must run NOTHING (no command execution, no fetches) and lint
must catch weak proof: visual task without visual evidence, echo-only
commands, too-short needles, missing freshness limit.

Run: pytest tests/test_explain_lint.py  OR  python3 tests/test_explain_lint.py
"""
import json
import os
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.claim import parse_claim
from showproof.explain import explain_claim, explain_text, lint_claim

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _claim(data):
    data.setdefault("task", "test task")
    return parse_claim(data)


def _messages(warnings):
    return " | ".join(w["message"] for w in warnings)


# ---------------------------------------------------------------- explain

def test_explain_covers_each_check_in_plain_language():
    claim = _claim({
        "task": "Polish the short",
        "claim": "Video is 1080x1920 with captions",
        "checks": [
            {"type": "video", "path": "out.mp4", "min_duration": 30,
             "min_width": 1080, "min_height": 1920, "has_audio": True},
            {"type": "command", "command": "python3 -m pytest -q",
             "stdout_contains": "passed"},
        ],
    })
    info = explain_claim(claim)
    assert info["task"] == "Polish the short"
    assert len(info["checks"]) == 2
    video, command = info["checks"]
    assert any("30 seconds" in item for item in video["will_verify"])
    assert any("1080px" in item for item in video["will_verify"])
    assert any("black" in item for item in video["could_fail"])
    assert any("pytest" in item for item in command["will_verify"])
    assert any("different code" in item for item in command["could_fail"])
    text = explain_text(claim)
    assert "Will verify:" in text and "Could fail if:" in text
    assert "Nothing has been run yet" in text


def test_explain_runs_nothing():
    # A command check that would create a file if executed; explain and
    # lint must leave the filesystem untouched.
    with tempfile.TemporaryDirectory() as tmp:
        marker = os.path.join(tmp, "PWNED")
        claim_path = os.path.join(tmp, "claim.json")
        with open(claim_path, "w") as fh:
            json.dump({"task": "x", "checks": [
                {"type": "command",
                 "command": f"touch {marker}"},
                {"type": "url", "url": "http://127.0.0.1:9/nope",
                 "contains": "hello world"},
            ]}, fh)
        env = dict(os.environ,
                   PYTHONPATH=os.path.abspath(os.path.join(ROOT, "src")))
        for sub in ("explain", "lint"):
            proc = subprocess.run(
                [sys.executable, "-m", "showproof", sub, claim_path],
                capture_output=True, text=True, cwd=ROOT, env=env,
                timeout=60)
            # A bare subprocess exits 1 on "No module named showproof",
            # which would pass the (0, 1) check without running anything.
            assert "No module named" not in proc.stderr, proc.stderr
            assert proc.returncode in (0, 1), proc.stderr
        assert not os.path.exists(marker), "explain/lint executed a command!"


def test_explain_mentions_freshness_and_security():
    claim = _claim({
        "max_age_seconds": 3600,
        "checks": [
            {"type": "image", "path": "shot.png", "min_width": 800},
            {"type": "command", "command": "make test"},
        ],
    })
    text = explain_text(claim)
    assert "fresh" in text and "1 hour" in text
    assert "only check claims you trust" in text


# ------------------------------------------------------------------- lint

def test_lint_visual_task_without_visual_evidence():
    claim = _claim({
        "task": "Rendered the animated video with captions",
        "checks": [
            {"type": "file", "path": "out.mp4", "min_bytes": 100000},
            {"type": "command", "command": "ffprobe out.mp4"},
        ],
    })
    warnings = lint_claim(claim)
    assert "visual" in _messages(warnings)
    # Adding a video check silences that warning.
    claim2 = _claim({
        "task": "Rendered the animated video with captions",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "video", "path": "out.mp4", "min_duration": 30,
             "min_width": 1080},
            {"type": "command", "command": "ffprobe out.mp4"},
        ],
    })
    assert "visual evidence" not in _messages(lint_claim(claim2))


def test_lint_echo_only_command():
    for command in ("echo ok", "echo 'all tests passed'", ["echo", "done"],
                    "true", "printf done"):
        claim = _claim({"checks": [
            {"type": "command", "command": command},
            {"type": "file", "path": "a.txt", "min_bytes": 50},
        ]})
        assert "echo-only" in _messages(lint_claim(claim)), command
    # A real command, and echo chained after real work, are fine.
    for command in ("python3 -m pytest -q", "make build && echo built"):
        claim = _claim({"checks": [
            {"type": "command", "command": command},
            {"type": "file", "path": "a.txt", "min_bytes": 50},
        ]})
        assert "echo-only" not in _messages(lint_claim(claim)), command


def test_lint_short_needle():
    claim = _claim({"checks": [
        {"type": "file", "path": "app.py", "contains": "def"},
        {"type": "command", "command": "pytest -q",
         "stdout_contains": "ok"},
    ]})
    messages = _messages(lint_claim(claim))
    assert messages.count("very short") == 2
    claim2 = _claim({"checks": [
        {"type": "file", "path": "app.py", "contains": "def export_csv"},
        {"type": "command", "command": "pytest -q",
         "stdout_contains": "12 passed"},
    ]})
    assert "very short" not in _messages(lint_claim(claim2))


def test_lint_no_freshness_limit():
    claim = _claim({"checks": [
        {"type": "image", "path": "shot.png", "min_width": 800},
        {"type": "file", "path": "out.txt", "min_bytes": 50},
    ]})
    assert "freshness" in _messages(lint_claim(claim))
    # Top-level or per-check limit silences it.
    for extra in ({"max_age_seconds": 3600}, {}):
        data = {"checks": [
            {"type": "image", "path": "shot.png", "min_width": 800,
             **({"max_age_seconds": 600} if not extra else {})},
            {"type": "file", "path": "out.txt", "min_bytes": 50},
        ], **extra}
        assert "freshness" not in _messages(lint_claim(_claim(data)))


def test_lint_weak_shapes():
    claim = _claim({"task": "", "checks": [
        {"type": "file", "path": "REPLACE_ME/out.txt"},
    ]})
    messages = _messages(lint_claim(claim))
    assert "REPLACE_ME" in messages
    assert "only proves existence" in messages
    assert "only one check" in messages


def test_lint_strong_claim_is_clean():
    # Both task and claim, strength over the --min-strength 80
    # gate, and a test count beside the stdout needle: the old
    # fixture (task-only, strength 60, bare "passed") is exactly
    # the shape lint now warns on.
    claim = _claim({
        "task": "Added CSV export; test suite passes",
        "claim": "CSV export writes the claimed rows and the "
                 "suite passes with its real test count",
        "max_age_seconds": 3600,
        "checks": [
            {"type": "file", "path": "src/export.py", "min_bytes": 500,
             "contains": "def export_csv(rows, path):"},
            {"type": "file", "path": "tests/test_export.py",
             "min_bytes": 400, "sha256": "a6c88971b9de857a2013a947e8512af12fa576a893fc1250929733578117e499",
             "contains": "assert export_csv(rows, path) == 3"},
            {"type": "command", "command": "python3 -m pytest -q",
             "min_tests_passed": 42, "max_tests_skipped": 0,
             "stdout_contains": "42 passed"},
            {"type": "git", "path": ".", "clean": True,
             "branch": "main",
             "contains_commit":
                 "9f2c41ab7e03d5f81a6c2b4907de13f5a8c6b201",
             "changed_files_max": 5},
        ],
    })
    assert lint_claim(claim) == []


def test_cli_explain_and_lint_exit_codes():
    with tempfile.TemporaryDirectory() as tmp:
        weak = os.path.join(tmp, "weak.claim.json")
        with open(weak, "w") as fh:
            json.dump({"task": "Rendered the video", "checks": [
                {"type": "command", "command": "echo done"}]}, fh)
        strong = os.path.join(tmp, "strong.claim.json")
        with open(strong, "w") as fh:
            json.dump({"task": "Added export",
                       "claim": "CSV export writes the claimed rows "
                                "and the suite passes",
                       "max_age_seconds": 3600,
                       "checks": [
                           {"type": "file", "path": "export.py",
                            "min_bytes": 500,
                            "contains": "def export_csv(rows, path):"},
                           {"type": "file", "path": "test_export.py",
                            "min_bytes": 400, "sha256": "a6c88971b9de857a2013a947e8512af12fa576a893fc1250929733578117e499",
                            "contains":
                                "assert export_csv(rows, path) == 3"},
                           {"type": "command",
                            "command": "python3 -m pytest -q",
                            "min_tests_passed": 42,
                            "max_tests_skipped": 0,
                            "stdout_contains": "42 passed"},
                           {"type": "git", "path": ".", "clean": True,
                            "branch": "main",
                            "contains_commit":
                                "9f2c41ab7e03d5f81a6c2b4907de13f5a8c6b201",
                            "changed_files_max": 5}]}, fh)
        env = dict(os.environ,
                   PYTHONPATH=os.path.join(ROOT, "src"))
        run = lambda *a: subprocess.run(  # noqa: E731
            [sys.executable, "-m", "showproof", *a],
            capture_output=True, text=True, cwd=tmp, env=env, timeout=60)

        proc = run("explain", weak)
        assert proc.returncode == 0 and "Will verify:" in proc.stdout
        proc = run("explain", "--json", weak)
        assert proc.returncode == 0
        assert json.loads(proc.stdout)["checks"][0]["type"] == "command"
        proc = run("lint", weak)
        assert proc.returncode == 1 and "echo-only" in proc.stdout
        proc = run("lint", "--json", weak)
        assert proc.returncode == 1
        assert json.loads(proc.stdout)["ok"] is False
        proc = run("lint", strong)
        assert proc.returncode == 0 and "no warnings" in proc.stdout
        proc = run("explain", os.path.join(tmp, "missing.json"))
        assert proc.returncode == 2


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"FAIL {name}: {exc!r}")
    total = sum(1 for n in globals() if n.startswith("test_"))
    print(f"\n{total - failures}/{total} passed")
    raise SystemExit(1 if failures else 0)
