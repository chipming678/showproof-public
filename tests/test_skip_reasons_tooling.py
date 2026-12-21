"""Skip-reason proof tooling: scripts/skip_reasons.py (static scan +
-rs log aggregation) and scripts/run_tests_sharded.py (per-shard
exact skip reasons)."""
import importlib.util
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name):
    spec = importlib.util.spec_from_file_location(
        name, ROOT / "scripts" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


sr = _load("skip_reasons")
sharded = _load("run_tests_sharded")

RS_LOG = """\
....ss                                                                  [100%]
=========================== short test summary info ============================
SKIPPED [2] tests/test_a.py:10: ffmpeg/ffprobe required
SKIPPED [1] tests/test_b.py:20: git not installed
SKIPPED [3] tests/test_c.py:30: ffmpeg/ffprobe required
SKIPPED [1] tests/test_d.py:40: reason: with a colon in it
4 passed, 7 skipped in 0.10s
"""


def test_parse_rs_exact_reasons_and_counts():
    rows = sr.parse_rs(RS_LOG)
    assert rows == [
        (2, "tests/test_a.py:10", "ffmpeg/ffprobe required"),
        (1, "tests/test_b.py:20", "git not installed"),
        (3, "tests/test_c.py:30", "ffmpeg/ffprobe required"),
        (1, "tests/test_d.py:40", "reason: with a colon in it"),
    ]
    # Aggregation collapses the same reason across shards/files and
    # orders deterministically: count desc, then reason text.
    assert sr.aggregate([(r, n) for n, _l, r in rows]) == [
        ("ffmpeg/ffprobe required", 5),
        ("git not installed", 1),
        ("reason: with a colon in it", 1),
    ]
    total, agg = sharded.skip_summary(RS_LOG)
    assert total == 7 and agg[0] == ("ffmpeg/ffprobe required", 5)


def test_parse_rs_ignores_non_skip_lines():
    assert sr.parse_rs("4 passed, 7 skipped\nSKIPPED something\n") == []
    assert sharded.skip_summary("") == (0, [])


def test_static_scan_kinds_and_concatenated_reason(tmp_path):
    f = tmp_path / "test_sample.py"
    f.write_text(
        "import pytest\n"
        "pytestmark = pytest.mark.skipif(True, reason='ffmpeg/'\n"
        "                                'ffprobe required')\n"
        "@pytest.mark.skipif(True, reason='git not installed')\n"
        "def test_a():\n"
        "    pytest.skip('mkfifo unavailable on this platform')\n"
        "def test_b():\n"
        "    pytest.importorskip('yaml')\n"
        "def test_c():\n"
        "    pytest.importorskip('yaml', reason='PyYAML not installed')\n",
        encoding="utf-8")
    sites = sr.scan([tmp_path], tmp_path)
    assert [(s.kind, s.reason) for s in sites] == [
        ("skipif", "ffmpeg/ffprobe required"),
        ("skipif", "git not installed"),
        ("skip-call", "mkfifo unavailable on this platform"),
        ("importorskip", "could not import 'yaml'"),
        ("importorskip", "PyYAML not installed"),
    ]
    assert sr.problems(sites) == []


def test_check_flags_missing_nonliteral_and_vague(tmp_path):
    f = tmp_path / "test_bad.py"
    f.write_text(
        "import pytest\n"
        "REASON = 'computed elsewhere entirely'\n"
        "@pytest.mark.skipif(True)\n"
        "def test_a(): pass\n"
        "@pytest.mark.skipif(True, reason=REASON)\n"
        "def test_b(): pass\n"
        "@pytest.mark.skipif(True, reason='signals')\n"
        "def test_c(): pass\n"
        "def test_d():\n"
        "    pytest.skip()\n",
        encoding="utf-8")
    bad = sr.problems(sr.scan([tmp_path], tmp_path))
    assert len(bad) == 4
    assert "missing or non-literal" in bad[0]
    assert "missing or non-literal" in bad[1]
    assert "vague reason 'signals'" in bad[2]
    assert "missing or non-literal" in bad[3]


def test_repo_skip_reasons_are_all_clear():
    # The audit gate: every declaration in this repo carries a
    # literal, non-vague reason, so -rs output is always exact.
    sites = sr.scan([ROOT / "tests"], ROOT)
    assert len(sites) > 200
    assert sr.problems(sites) == []


def test_shard_plan_matches_external_runner_partition():
    files = [f"tests/test_{i:02d}.py" for i in range(10)]
    plan = sharded.shard_plan(files, 4)
    # 1-based index i -> shard i % 4 (awk 'NR % n == i' semantics).
    assert plan[0] == [files[3], files[7]]
    assert plan[1] == [files[0], files[4], files[8]]
    assert sorted(f for shard in plan for f in shard) == files
    assert sharded.shard_plan(files, 4) == plan  # deterministic


def test_cli_from_log_and_check_exit_codes(tmp_path):
    log = tmp_path / "shard-0.log"
    log.write_text(RS_LOG, encoding="utf-8")
    out = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "skip_reasons.py"),
         "--from-log", str(log)],
        capture_output=True, text=True, timeout=60)
    assert out.returncode == 0
    assert "7 skipped test(s), 3 distinct reason(s)" in out.stdout
    assert "5  ffmpeg/ffprobe required" in out.stdout

    bad = tmp_path / "tests"
    bad.mkdir()
    (bad / "test_bad.py").write_text(
        "import pytest\n"
        "@pytest.mark.skipif(True, reason='no zsh')\n"
        "def test_a(): pass\n", encoding="utf-8")
    out = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "skip_reasons.py"),
         "--check", str(bad)],
        capture_output=True, text=True, timeout=60, cwd=tmp_path)
    assert out.returncode == 1
    assert "vague reason 'no zsh'" in out.stdout


def test_sharded_runner_prints_exact_skips_per_shard_and_total(tmp_path):
    repo = tmp_path / "repo"
    (repo / "tests").mkdir(parents=True)
    (repo / "src").mkdir()
    (repo / "tests" / "test_a.py").write_text(
        "import pytest\n"
        "@pytest.mark.skipif(True, reason='ffmpeg/ffprobe required')\n"
        "def test_skipped(): pass\n"
        "def test_ok(): assert True\n", encoding="utf-8")
    (repo / "tests" / "test_b.py").write_text(
        "import pytest\n"
        "def test_skipped():\n"
        "    pytest.skip('git not installed')\n", encoding="utf-8")
    state = tmp_path / "state"
    cmd = [sys.executable, str(ROOT / "scripts" / "run_tests_sharded.py"),
           str(repo), "--shards", "2", "--state-dir", str(state),
           "--pytest", f"{sys.executable} -m pytest"]
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stdout + out.stderr
    # Per-shard exact reasons, then the cross-shard aggregate.
    assert "shard 0 skips: 1 skipped" in out.stdout
    assert "shard 1 skips: 1 skipped" in out.stdout
    assert "ALL SHARDS SKIPS: 2 skipped test(s), 2 distinct" in out.stdout
    assert "ffmpeg/ffprobe required" in out.stdout
    assert "git not installed" in out.stdout
    assert "1 passed, 2 skipped in " in out.stdout
    assert "ALL SHARDS PASSED" in out.stdout
    assert str(state) not in out.stdout
    # Rerun resumes from markers but still reports exact skips
    # from the saved logs instead of dropping them.
    out = subprocess.run(cmd, capture_output=True, text=True, timeout=300)
    assert out.returncode == 0, out.stdout + out.stderr
    assert "already passed, skipping" in out.stdout
    assert "ALL SHARDS SKIPS: 2 skipped test(s)" in out.stdout
