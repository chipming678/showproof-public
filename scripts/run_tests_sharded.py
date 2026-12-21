#!/usr/bin/env python3
"""Run the pytest suite in sequential, resumable shards — with the
exact skipped-test reasons printed per shard and in total.

A restart/OOM loses one shard, not everything: passed shards leave
a marker + log in the state dir and are skipped on rerun (delete
the state dir to force a fresh run). Partition is deterministic:
sorted ``tests/test_*.py``, file i (1-based) goes to shard i % N —
the same split the external shell runner used, so existing state
dirs stay meaningful.

Every shard runs ``pytest -q -rs``: the ``-rs`` summary lines are
parsed back out of the shard log (see skip_reasons.py) and the
exact skip reasons are aggregated and printed per shard, then once
more across all shards (resumed shards included, from their saved
logs). A green run therefore still says what did *not* run here
and why — a bare "N skipped" is not a receipt.

Usage: run_tests_sharded.py [repo] [--shards N] [--state-dir DIR]
       [--pytest PATH] [--timeout SECS] [--dry-run] [-- PYTEST...]
Env: PYTEST, SHARD_TIMEOUT. TMPDIR defaults to <state>/tmp so
pytest temp never fills a small /tmp. Stdlib only.
Exit 0 = all shards passed, 1 = a shard failed, 2 = bad input.
"""
import argparse
import hashlib
import os
import re
import shlex
import subprocess
import time
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from skip_reasons import aggregate, parse_rs  # noqa: E402


def shard_plan(files, shards):
    """Deterministic partition: 1-based index i -> shard i % shards."""
    plan = [[] for _ in range(shards)]
    for i, f in enumerate(files, start=1):
        plan[i % shards].append(f)
    return plan


def shard_fingerprint(repo, shard):
    h = hashlib.sha256()
    paths = [repo / f for f in shard]
    for base in (repo / "src",):
        if base.is_dir():
            paths += sorted(p for p in base.rglob("*") if p.is_file()
                            and "__pycache__" not in p.parts)
    for path in paths:
        h.update(str(path.relative_to(repo)).encode())
        h.update(path.read_bytes())
    return h.hexdigest()


def passed_count(log_text):
    counts = re.findall(r"(\d+) passed(?:,| in )", log_text)
    return int(counts[-1]) if counts else 0


def skip_summary(log_text):
    """(total_skipped, [(reason, count), ...]) from one shard log."""
    pairs = [(reason, n) for n, _loc, reason in parse_rs(log_text)]
    return sum(n for _, n in pairs), aggregate(pairs)


def _print_skips(label, log_text):
    total, rows = skip_summary(log_text)
    if not total:
        print(f"{label}: 0 skipped")
        return total, rows
    print(f"{label}: {total} skipped, {len(rows)} distinct reason(s)")
    for reason, n in rows:
        print(f"  {n:5}  {reason}")
    return total, rows


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    extra = []
    if "--" in argv:
        cut = argv.index("--")
        argv, extra = argv[:cut], argv[cut + 1:]
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("repo", nargs="?",
                    default=str(Path(__file__).resolve().parent.parent))
    ap.add_argument("--shards", type=int, default=8)
    ap.add_argument("--state-dir")
    ap.add_argument("--pytest", default=os.environ.get("PYTEST", "python3 -m pytest"))
    ap.add_argument("--timeout", type=int,
                    default=int(os.environ.get("SHARD_TIMEOUT", "1800")))
    ap.add_argument("--dry-run", action="store_true",
                    help="print the shard plan and exit")
    args = ap.parse_args(argv)
    if args.shards < 1:
        print("error: --shards must be >= 1", file=sys.stderr)
        return 2
    repo = Path(args.repo).resolve()
    files = sorted(str(p.relative_to(repo))
                   for p in (repo / "tests").glob("test_*.py"))
    if not files:
        print(f"error: no tests/test_*.py in {repo}", file=sys.stderr)
        return 2
    plan = shard_plan(files, args.shards)
    state = Path(args.state_dir) if args.state_dir else (
        Path.home() / ".cache" / f"test-shards-{repo.name}")
    if args.dry_run:
        for i, shard in enumerate(plan):
            print(f"shard {i}/{args.shards}: {len(shard)} files")
        return 0
    state.mkdir(parents=True, exist_ok=True)
    tmp = Path(os.environ.get("TMPDIR") or state / "tmp")
    tmp.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "TMPDIR": str(tmp),
           "PYTHONPATH": str(repo / "src") + (
               os.pathsep + os.environ["PYTHONPATH"]
               if os.environ.get("PYTHONPATH") else ""),
           "MALLOC_TRIM_THRESHOLD_": "65536",
           "OMP_NUM_THREADS": os.environ.get("OMP_NUM_THREADS", "2"),
           "OPENBLAS_NUM_THREADS":
               os.environ.get("OPENBLAS_NUM_THREADS", "2")}

    started = time.monotonic()
    fail = False
    all_pairs = []
    total_passed = 0
    for i, shard in enumerate(plan):
        if not shard:
            continue
        marker, log = state / f"shard-{i}.passed", state / f"shard-{i}.log"
        fingerprint = shard_fingerprint(repo, shard)
        if (marker.exists() and log.exists()
                and marker.read_text(encoding="utf-8").strip()
                == fingerprint):
            print(f"shard {i}/{args.shards}: already passed, skipping")
            text = log.read_text(encoding="utf-8", errors="replace")
            _print_skips(f"shard {i} skips (saved log)", text)
            all_pairs += [(r, n) for n, _l, r in parse_rs(text)]
            total_passed += passed_count(text)
            continue
        print(f"shard {i}/{args.shards}: {len(shard)} files", flush=True)
        cmd = [*shlex.split(args.pytest), *shard, "-q", "-rs", *extra]
        try:
            with open(log, "w", encoding="utf-8") as fh:
                rc = subprocess.run(cmd, cwd=repo, env=env, stdout=fh,
                                    stderr=subprocess.STDOUT,
                                    timeout=args.timeout).returncode
        except subprocess.TimeoutExpired:
            rc = -1
            with open(log, "a", encoding="utf-8") as fh:
                fh.write(f"\nshard timed out after {args.timeout}s\n")
        except OSError as exc:
            print(f"error: cannot run {args.pytest}: {exc}",
                  file=sys.stderr)
            return 2
        text = log.read_text(encoding="utf-8", errors="replace")
        tail = [ln for ln in text.splitlines() if ln.strip()][-5:]
        if rc == 0:
            print(tail[-1] if tail else "(no output)")
            marker.write_text(fingerprint + "\n", encoding="utf-8")
        else:
            print(f"shard {i} FAILED rc={rc} (log: {log})")
            print("\n".join(tail))
            fail = True
        _print_skips(f"shard {i} skips", text)
        all_pairs += [(r, n) for n, _l, r in parse_rs(text)]
        total_passed += passed_count(text)

    total = sum(n for _, n in all_pairs)
    rows = aggregate(all_pairs)
    print(f"ALL SHARDS SKIPS: {total} skipped test(s), "
          f"{len(rows)} distinct reason(s)")
    for reason, n in rows:
        print(f"  {n:5}  {reason}")
    print(f"{total_passed} passed, {total} skipped "
          f"in {time.monotonic() - started:.2f}s")
    print("SOME SHARDS FAILED; rerun to retry only those" if fail
          else "ALL SHARDS PASSED")
    return 1 if fail else 0


if __name__ == "__main__":
    raise SystemExit(main())
