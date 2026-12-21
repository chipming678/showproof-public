"""Performance/resource regressions (swarm round 2, agent 5).

- _is_null whole-cell fast path must agree with the slow path
  on every spelling class.
- _wait_relay must wake on relay activity instead of paying a
  full sleep-poll slice, and must still respect its timeout.
- Parallel command checks keep claim order.
"""
import json
import os
import time

import pytest

from showproof.checks import _is_null, _wait_relay, run_checks
from showproof.claim import load_claim


@pytest.mark.parametrize("value,expected", [
    ("", True), ("null", True), ("NULL", True), ("n/a", True),
    ("na", True), ("nil", True), ("none", True), ("nan", True),
    ("0", False), ("42", False), ("12345", False),
    ("name123", False), ("hello", False), ("x", False),
    ("nullx", False), ("nullable", False),
    (" null ", True), ("  ", True), ("n u l l", False),
    ("N\u200bULL", True), ("\u200b\u200b", True),
    ("café", False), ("a b", False), ("a\tb", False),
    ("\x1b[31m\x1b[0m", True), ("  padded-value  ", False),
    (None, True), (0, False), (False, False),
])
def test_is_null_fast_path_agrees(value, expected):
    assert _is_null(value) is expected


def test_wait_relay_wakes_on_activity():
    read_fd, write_fd = os.pipe()
    try:
        relay = {"fd": read_fd, "eof": False}
        os.write(write_fd, b'{"exit": 0}\n')
        start = time.perf_counter()
        _wait_relay(relay, 5.0)
        # Ready fd: select returns immediately, not after 5s.
        assert time.perf_counter() - start < 1.0
    finally:
        os.close(read_fd)
        os.close(write_fd)


def test_wait_relay_respects_timeout():
    read_fd, write_fd = os.pipe()
    try:
        relay = {"fd": read_fd, "eof": False}
        start = time.perf_counter()
        _wait_relay(relay, 0.2)
        elapsed = time.perf_counter() - start
        assert 0.15 <= elapsed < 2.0
    finally:
        os.close(read_fd)
        os.close(write_fd)


def test_wait_relay_eof_falls_back_to_sleep():
    start = time.perf_counter()
    _wait_relay({"fd": -1, "eof": True}, 0.1)
    assert time.perf_counter() - start >= 0.05


def test_parallel_command_order_preserved(tmp_path):
    checks = [
        {"type": "command",
         "command": f"sleep {0.20 - i * 0.02:.2f}; echo out{i}",
         "stdout_contains": f"out{i}"}
        for i in range(8)
    ]
    claim_path = tmp_path / "claim.json"
    claim_path.write_text(json.dumps({"task": "par", "checks": checks}))
    results = run_checks(load_claim(str(claim_path)), jobs=8)
    assert all(r.passed for r in results)
    assert [r.evidence["stdout"].strip() for r in results] == \
        [f"out{i}" for i in range(8)]
