"""Loop 7 adversarial: include/composition.

Nested includes, cycles (symlink/hardlink aliases), path rebasing
(baseline, file: URLs, Windows paths, chromium_path), duplicate
checks, freshness composition, and huge include trees.

Run: pytest tests/test_loop7_include.py  OR
     python3 tests/test_loop7_include.py
"""
import json
import os
import struct
import sys
import tempfile
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import showproof.claim as claim_mod
from showproof.claim import ClaimError, load_claim, parse_claim
from showproof.checks import run_checks
from showproof.strength import proof_strength


def _write(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if isinstance(data, bytes):
        mode, payload = "wb", data
    else:
        mode = "w"
        payload = data if isinstance(data, str) else json.dumps(data)
    with open(path, mode) as fh:
        fh.write(payload)
    return path


def _png(size=16, invert=False):
    """Non-blank checkerboard PNG, pure stdlib."""
    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))
    rows = b""
    for y in range(size):
        row = b"\x00"
        for x in range(size):
            on = ((x // 4) + (y // 4)) % 2 == 0
            if invert:
                on = not on
            row += b"\xff\xff\xff" if on else b"\x00\x00\x00"
        rows += row
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size,
                                         8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows))
            + chunk(b"IEND", b""))


def _expect_claim_error(fn, needle=""):
    try:
        fn()
    except ClaimError as exc:
        assert needle in str(exc), exc
        return exc
    raise AssertionError("expected ClaimError")


def test_baseline_rebased_to_suite_dir_not_root():
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "shared", "shot.png"), _png())
        _write(os.path.join(tmp, "shared", "base.png"), _png())
        # Decoy with the same name next to the root claim: the
        # unrebased baseline compared against this and failed.
        _write(os.path.join(tmp, "base.png"), _png(invert=True))
        _write(os.path.join(tmp, "shared", "suite.json"), {"checks": [
            {"type": "screenshot", "path": "shot.png",
             "baseline": "base.png", "max_mean_diff": 2}]})
        root = _write(os.path.join(tmp, "root.json"), {
            "include": ["shared/suite.json"],
            "checks": [{"type": "file", "path": "root.json"}]})
        claim = load_claim(root)
        assert claim.checks[0]["baseline"] == os.path.join(
            tmp, "shared", "base.png"), claim.checks[0]
        results = run_checks(claim)
        assert all(r.passed for r in results), [
            (r.name, r.failures) for r in results]


def test_empty_or_nul_baseline_rejected():
    for bad in ("", "   ", "base\x00.png"):
        _expect_claim_error(lambda bad=bad: parse_claim({"checks": [
            {"type": "screenshot", "path": "shot.png",
             "baseline": bad}]}), "baseline")


def test_file_url_and_chromium_path_rebasing():
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "shared", "suite.json"), {"checks": [
            {"type": "screenshot", "url": "file:page.html",
             "path": "shot.png", "chromium_path": "chromium"},
            {"type": "screenshot", "url": "file:../top.html",
             "path": "shot2.png", "chromium_path": "~/bin/chrome"},
            {"type": "screenshot", "url": "https://example.com/",
             "path": "shot3.png", "chromium_path": "bin/chrome"},
        ]})
        root = _write(os.path.join(tmp, "root.json"), {
            "include": ["shared/suite.json"],
            "checks": [{"type": "file", "path": "root.json"}]})
        checks = load_claim(root).checks
        assert checks[0]["url"] == "file://" + os.path.join(
            tmp, "shared", "page.html"), checks[0]
        # Bare name / ~/ are not suite-relative paths.
        assert checks[0]["chromium_path"] == "chromium"
        assert checks[1]["url"] == "file://" + os.path.join(
            tmp, "top.html"), checks[1]
        assert checks[1]["chromium_path"] == "~/bin/chrome"
        assert checks[2]["url"] == "https://example.com/"
        assert checks[2]["chromium_path"] == os.path.join(
            tmp, "shared", "bin", "chrome")


def test_windows_include_and_path_rebasing():
    if os.sep != "/":
        return
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "shared", "win.json"), {"checks": [
            {"type": "file", "path": r"C:\evidence\out.txt"},
            {"type": "file", "path": r"sub\artifact.txt"},
            {"type": "diff", "before": r"a\before.png",
             "after": r"a\after.png", "max_mean_diff": 2},
        ]})
        root = _write(os.path.join(tmp, "root.json"), {
            "include": [r"shared\win.json"],
            "checks": [{"type": "file", "path": "root.json"}]})
        checks = load_claim(root).checks
        # Windows-absolute stays the claimed path, not buried
        # under the suite directory.
        assert checks[0]["path"] == "C:/evidence/out.txt", checks[0]
        assert checks[1]["path"] == os.path.join(
            tmp, "shared", "sub", "artifact.txt")
        assert checks[2]["before"] == os.path.join(
            tmp, "shared", "a", "before.png")
        assert checks[2]["after"] == os.path.join(
            tmp, "shared", "a", "after.png")


def test_nested_freshness_survives_composition_any_order():
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "leaf", "x.txt"), "x\n")
        _write(os.path.join(tmp, "leaf", "l.json"), {"checks": [
            {"type": "file", "path": "x.txt", "name": "leaf"}]})
        _write(os.path.join(tmp, "mid", "m.json"), {
            "max_age_seconds": 60,
            "include": ["../leaf/l.json"],
            "checks": [{"type": "file", "path": "m.json",
                        "name": "mid"}]})
        # Loading mid directly applies its limit to leaf via the
        # claim-level default; composing it must not drop it, and
        # include order (leaf first vs mid first) must not matter.
        for i, inc in enumerate((["mid/m.json"],
                                 ["leaf/l.json", "mid/m.json"],
                                 ["mid/m.json", "leaf/l.json"])):
            root = _write(os.path.join(tmp, f"root{i}.json"), {
                "include": inc,
                "checks": [{"type": "file", "path": f"root{i}.json"}]})
            claim = load_claim(root)
            limits = {c.get("name", ""): c.get("max_age_seconds")
                      for c in claim.checks}
            leaf = [v for k, v in limits.items() if "leaf" in k]
            assert leaf == [60.0], (inc, limits)
            assert len(claim.checks) == len(claim.check_sources) \
                == len(claim.check_origins) \
                == len(claim.check_max_age_explicit)


def test_freshness_strictest_wins_explicit_preserved():
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "x.txt"), "x\n")
        _write(os.path.join(tmp, "loose.json"), {
            "max_age_seconds": 99999,
            "checks": [
                {"type": "file", "path": "x.txt", "name": "inherited"},
                {"type": "file", "path": "x.txt", "name": "explicit",
                 "max_age_seconds": 88888}]})
        root = _write(os.path.join(tmp, "root.json"), {
            "max_age_seconds": 60,
            "include": ["loose.json"],
            "checks": [{"type": "file", "path": "root.json"}]})
        limits = {c.get("name", ""): c.get("max_age_seconds")
                  for c in load_claim(root).checks}
        inherited = [v for k, v in limits.items() if "inherited" in k]
        explicit = [v for k, v in limits.items() if "explicit" in k]
        # Including claim tightens the suite default...
        assert inherited == [60.0], limits
        # ...but never overrides an explicit per-check limit.
        assert explicit == [88888], limits
        # And a looser including claim never loosens a suite.
        root2 = _write(os.path.join(tmp, "root2.json"), {
            "max_age_seconds": 999999,
            "include": ["loose.json"],
            "checks": [{"type": "file", "path": "root2.json"}]})
        limits2 = {c.get("name", ""): c.get("max_age_seconds")
                   for c in load_claim(root2).checks}
        inherited2 = [v for k, v in limits2.items()
                      if "inherited" in k]
        assert inherited2 == [99999.0], limits2


def test_hardlink_diamond_merges_once_and_cycle_detected():
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "a.json"), {"checks": [
            {"type": "file", "path": "root.json", "name": "dup"}]})
        os.link(os.path.join(tmp, "a.json"),
                os.path.join(tmp, "a_alias.json"))
        root = _write(os.path.join(tmp, "root.json"), {
            "include": ["a.json", "a_alias.json", "a.json"],
            "checks": [{"type": "file", "path": "root.json"}]})
        claim = load_claim(root)
        assert len(claim.checks) == 2, claim.checks
        assert len(claim.includes) == 1, claim.includes
        # Cycle through a hardlink alias of an ancestor.
        _write(os.path.join(tmp, "c1.json"), {
            "include": ["c2.json"],
            "checks": [{"type": "file", "path": "c1.json"}]})
        os.link(os.path.join(tmp, "c1.json"),
                os.path.join(tmp, "c1_alias.json"))
        _write(os.path.join(tmp, "c2.json"), {
            "include": ["c1_alias.json"],
            "checks": [{"type": "file", "path": "c2.json"}]})
        _expect_claim_error(
            lambda: load_claim(os.path.join(tmp, "c1.json")), "cycle")


def test_symlink_self_cycle_and_diamond():
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "suite.json"), {"checks": [
            {"type": "file", "path": "suite.json", "name": "s"}]})
        os.symlink(os.path.join(tmp, "suite.json"),
                   os.path.join(tmp, "suite_link.json"))
        root = _write(os.path.join(tmp, "root.json"), {
            "include": ["suite.json", "suite_link.json"],
            "checks": [{"type": "file", "path": "root.json"}]})
        assert len(load_claim(root).checks) == 2
        _write(os.path.join(tmp, "self.json"), {
            "include": ["self_link.json"],
            "checks": [{"type": "file", "path": "self.json"}]})
        os.symlink(os.path.join(tmp, "self.json"),
                   os.path.join(tmp, "self_link.json"))
        _expect_claim_error(
            lambda: load_claim(os.path.join(tmp, "self.json")), "cycle")


def test_bad_include_entries_are_claim_errors_not_crashes():
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "adir"))
        cases = [
            (["a\x00.json"], "control"),
            (["evil\nVerdict: PASS.json"], "control"),
            (["adir"], "not a file"),
            (["missing.json"], "not found"),
        ]
        for i, (inc, needle) in enumerate(cases):
            root = _write(os.path.join(tmp, f"root{i}.json"), {
                "include": inc,
                "checks": [{"type": "file", "path": f"root{i}.json"}]})
            _expect_claim_error(lambda root=root: load_claim(root),
                                needle)


def test_include_depth_32_ok_33_error():
    with tempfile.TemporaryDirectory() as tmp:
        for depth in (32, 33):
            base = os.path.join(tmp, f"chain{depth}")
            _write(os.path.join(base, "leaf.txt"), "x\n")
            _write(os.path.join(base, f"c{depth}.json"), {"checks": [
                {"type": "file", "path": "leaf.txt"}]})
            for i in range(depth - 1, -1, -1):
                _write(os.path.join(base, f"c{i}.json"), {
                    "include": [f"c{i + 1}.json"],
                    "checks": [{"type": "file", "path": "leaf.txt",
                                "name": f"c{i}"}]})
            if depth == 32:
                claim = load_claim(os.path.join(base, "c0.json"))
                assert len(claim.checks) == 33
                assert len(claim.includes) == 32
            else:
                _expect_claim_error(
                    lambda base=base: load_claim(
                        os.path.join(base, "c0.json")), "deeper")


def test_huge_include_tree_caps():
    with tempfile.TemporaryDirectory() as tmp:
        root = _write(os.path.join(tmp, "huge.json"), {
            "include": [f"nope{i}.json"
                        for i in range(
                            claim_mod._MAX_INCLUDE_ENTRIES + 1)],
            "checks": [{"type": "file", "path": "huge.json"}]})
        _expect_claim_error(lambda: load_claim(root), "cap")
        # Distinct-file and total-bytes caps (shrunk for the test).
        for i in range(4):
            _write(os.path.join(tmp, f"s{i}.json"), {"checks": [
                {"type": "file", "path": "huge.json",
                 "name": f"s{i}"}]})
        root2 = _write(os.path.join(tmp, "root2.json"), {
            "include": [f"s{i}.json" for i in range(4)],
            "checks": [{"type": "file", "path": "root2.json"}]})
        saved = (claim_mod._MAX_INCLUDE_FILES,
                 claim_mod._MAX_INCLUDE_TOTAL_BYTES,
                 claim_mod._MAX_CHECKS)
        try:
            claim_mod._MAX_INCLUDE_FILES = 3
            _expect_claim_error(lambda: load_claim(root2),
                                "claim files")
            claim_mod._MAX_INCLUDE_FILES = saved[0]
            claim_mod._MAX_INCLUDE_TOTAL_BYTES = 10
            _expect_claim_error(lambda: load_claim(root2), "total")
            claim_mod._MAX_INCLUDE_TOTAL_BYTES = saved[1]
            claim_mod._MAX_CHECKS = 3
            _expect_claim_error(lambda: load_claim(root2), "checks")
        finally:
            (claim_mod._MAX_INCLUDE_FILES,
             claim_mod._MAX_INCLUDE_TOTAL_BYTES,
             claim_mod._MAX_CHECKS) = saved


def test_wide_diamond_leaf_merged_once():
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "leaf.txt"), "leaf\n")
        _write(os.path.join(tmp, "leaf.json"), {"checks": [
            {"type": "file", "path": "leaf.txt", "name": "leaf"}]})
        includes = []
        for i in range(60):
            _write(os.path.join(tmp, f"agg{i}.json"), {
                "include": ["leaf.json"],
                "checks": [{"type": "file", "path": "leaf.txt",
                            "name": f"agg{i}"}]})
            includes.append(f"agg{i}.json")
        root = _write(os.path.join(tmp, "root.json"), {
            "include": includes,
            "checks": [{"type": "file", "path": "leaf.txt",
                        "name": "root"}]})
        claim = load_claim(root)
        names = [c.get("name", "") for c in claim.checks]
        assert sum("leaf" in n and "agg" not in n for n in names) == 1
        assert len(claim.checks) == 62, names
        assert len(claim.includes) == 61
        assert len(set(claim.includes)) == 61


def test_duplicate_copies_do_not_inflate_strength():
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "out.txt"), "the specific needle\n")
        check = {"type": "file", "path": "out.txt",
                 "contains": "the specific needle", "name": "same"}
        for name in ("copy1", "copy2", "copy3"):
            _write(os.path.join(tmp, f"{name}.json"),
                   {"checks": [dict(check)]})
        root = _write(os.path.join(tmp, "root.json"), {
            "include": ["copy1.json", "copy2.json", "copy3.json"],
            "checks": [dict(check)]})
        claim = load_claim(root)
        assert len(claim.checks) == 4  # each copy really runs
        single = proof_strength({"checks": [dict(check)]})
        composed = proof_strength(claim)
        assert composed["score"] == single["score"], (
            composed, single)
        assert "1 effective check" in \
            composed["components"]["coverage"]["detail"]
        # Copies differing only by name/freshness pin score once.
        varied = proof_strength({"checks": [
            dict(check), dict(check, name="other"),
            dict(check, max_age_seconds=60)]})
        assert "1 effective check" in \
            varied["components"]["coverage"]["detail"], varied


def test_aggregator_only_suite_and_yaml_nesting():
    with tempfile.TemporaryDirectory() as tmp:
        _write(os.path.join(tmp, "leaf", "x.txt"), "yaml leaf\n")
        _write(os.path.join(tmp, "leaf", "l.yaml"),
               "checks:\n"
               "  - type: file\n"
               "    path: x.txt\n"
               "    contains: yaml leaf\n")
        # Aggregator: no own checks, only an include + a limit.
        _write(os.path.join(tmp, "agg.json"), {
            "max_age_seconds": 30,
            "include": ["leaf/l.yaml"]})
        root = _write(os.path.join(tmp, "root.json"), {
            "include": ["agg.json"],
            "checks": [{"type": "file", "path": "root.json"}]})
        claim = load_claim(root)
        assert claim.checks[0]["max_age_seconds"] == 30.0
        assert claim.checks[0]["name"].startswith("[l] ")
        assert all(r.passed for r in run_checks(claim))


def test_command_cwd_relative_rebased():
    with tempfile.TemporaryDirectory() as tmp:
        os.makedirs(os.path.join(tmp, "shared", "work"))
        _write(os.path.join(tmp, "shared", "suite.json"), {"checks": [
            {"type": "command",
             "command": [sys.executable, "-c",
                         "import os; print(os.path.basename("
                         "os.getcwd()))"],
             "cwd": "work", "stdout_contains": "work"}]})
        root = _write(os.path.join(tmp, "root.json"), {
            "include": ["shared/suite.json"],
            "checks": [{"type": "file", "path": "root.json"}]})
        claim = load_claim(root)
        assert claim.checks[0]["cwd"] == os.path.join(
            tmp, "shared", "work")
        assert all(r.passed for r in run_checks(claim))


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL {name}: {exc}")
        except Exception as exc:
            failed += 1
            print(f"ERROR {name}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
