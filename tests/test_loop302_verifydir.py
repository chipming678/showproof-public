"""Loop 302: verify-dir / watch round 9 (adversarial QA).

Defects proven by probe before fixing:
- Watch anti-storm was per-path only: a check rotating its
  rewrites across two evidence files (A on odd runs, B on even)
  reset each path's streak every other run and re-executed at
  poll rate forever, no warning (26 runs / 26 polls in probe;
  same-path correctly stopped at 3). Consecutive runs with any
  unsuppressed during-change are now capped at six, with a
  warning; a poll-detected change starts a fresh episode.
- A later claim's command rewriting an earlier claim's bundle
  evidence copy left a PASS aggregate (exit 0) whose bundle
  listed the tampered copy in evidence_files: the source was
  untouched, so cross-claim identity re-verification saw
  nothing, and only an index.html mismatch note hinted at it.
  Per-claim bundle subdirs are now snapshotted after each claim
  and compared at the end; a change is an error (exit 2,
  aggregate strength 0), like a spec changed mid-run.

Pinned sound: symlinked claim in a nested layout (relative
evidence resolves beside the link, not the target; the nested
target is not run separately), duplicate identity via
include + top-level (both judged, command runs twice -- the
composition the user wrote), ordering determinism across
case/digit names, suite-level --min-strength parity with
single-claim check at the boundary, templates-only suite FAILs
(never a vacuous PASS), empty included suite errors, watch
debounce under continuous churn runs after its cap, watch
worktree branch switch re-polls HEAD + the new branch ref,
evidence-is-the-bundle-receipt refused before running.
"""
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import zlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.watch import snapshot, watch, watched_paths  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
CONTENT = [{"type": "file", "name": "c", "path": "ev.txt",
            "contains": "hello world real", "min_bytes": 5}]


def _cli(args, cwd, timeout=90):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.abspath(os.path.join(ROOT, "src"))
    env["SHOWPROOF_NO_HISTORY"] = "1"
    return subprocess.run([sys.executable, "-m", "showproof"] + args,
                          capture_output=True, text=True, cwd=cwd,
                          env=env, timeout=timeout)


def _claim(directory, name, checks=None, task="t", **extra):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    path.write_text(json.dumps(
        {"task": task, "checks": checks or CONTENT, **extra}))
    return path


def _evidence(directory):
    directory.mkdir(parents=True, exist_ok=True)
    (directory / "ev.txt").write_text("hello world real\n")


def _command(script):
    return {"type": "command",
            "command": [sys.executable, "-c", script]}


def _png(path, size=64):
    def chunk(kind, data):
        body = struct.pack(">I", len(data)) + kind + data
        return body + struct.pack(
            ">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
    def pixel(x, y):
        # Page-like picture: gradient ground, header band, a
        # filled disc and text-like bars. (The old 1px red/blue
        # checkerboard is now rightly rejected as a test
        # pattern, so it cannot stand in for real evidence.)
        if y < 10:
            return (32, 64, 128)
        if (x - 20) ** 2 + (y - 32) ** 2 < 100:
            return (232, 176, 75)
        if 38 <= x < 38 + (y % 17) and y % 6 in (0, 1):
            return (40, 40, 48)
        return (220 - x, 225 - y, 235)
    raw = b"".join(
        b"\x00" + b"".join(bytes(pixel(x, y)) for x in range(size))
        for y in range(size))
    path.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size,
                                     8, 2, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(raw))
        + chunk(b"IEND", b""))


# ------------------------------------------------------------- watch --

def _rotating_watch(tmp_path, targets, named=True, recover=False):
    claim = tmp_path / "claim.json"
    claim.write_text("{}")
    names = sorted({t for group in targets for t in group})
    for name in names:
        (tmp_path / name).write_text("0")
    paths = [str(claim)] + [str(tmp_path / n) for n in names]
    state = {"runs": 0, "sleeps": 0, "recovered": False}
    emitted = []

    def run_once(_path):
        before = snapshot(paths)
        state["runs"] += 1
        for name in targets[(state["runs"] - 1) % len(targets)]:
            with open(tmp_path / name, "a") as fh:
                fh.write("x")
        out = ({"task": "t"},
               [{"type": "file", "name": "c", "status": "pass"}],
               paths, "PASS", before)
        return out + ([],) if named else out

    def sleep(_interval):
        state["sleeps"] += 1
        if recover and not state["recovered"] \
                and state["sleeps"] > 8:
            # External edit while polling, after the storm cap:
            # must re-trigger exactly one fresh-episode run.
            state["recovered"] = True
            with open(tmp_path / names[0], "a") as fh:
                fh.write("external")
        if state["sleeps"] > 30:
            raise KeyboardInterrupt

    try:
        watch(str(claim), interval=0.05, run_once=run_once,
              sleep=sleep, emit=lambda t, c, r: emitted.append(t),
              settle_polls=0)
    except KeyboardInterrupt:
        pass
    return state, emitted


def test_watch_alternating_rewrites_stop_with_warning(tmp_path):
    state, emitted = _rotating_watch(
        tmp_path, [["a.txt"], ["b.txt"]])
    assert state["runs"] == 6, state
    assert emitted.count("PASS") == 1
    assert any("changed during 6 consecutive" in t
               for t in emitted), emitted


def test_watch_rotating_three_paths_and_heuristic_mode(tmp_path):
    state, emitted = _rotating_watch(
        tmp_path, [["a.txt"], ["b.txt"], ["c.txt"]], named=False)
    assert state["runs"] == 6, state
    assert any("changed during 6 consecutive" in t
               for t in emitted), emitted


def test_watch_storm_recovery_on_poll_detected_edit(tmp_path):
    state, emitted = _rotating_watch(
        tmp_path, [["a.txt"], ["b.txt"]], recover=True)
    # 6 storm-capped runs + 1 fresh-episode run for the external
    # edit; the rotating rewrite during that run schedules its
    # verifying run again (budget reset), so runs keep going
    # until the second episode caps -- but bounded per episode.
    assert state["recovered"]
    assert 7 < state["runs"] <= 12, state
    assert sum("changed during 6 consecutive" in t
               for t in emitted) == 2, emitted


def test_watch_debounce_continuous_churn_runs_after_cap(tmp_path):
    claim = tmp_path / "claim.json"
    claim.write_text("{}")
    evidence = tmp_path / "ev.txt"
    evidence.write_text("v0")
    paths = [str(claim), str(evidence)]
    state = {"runs": 0, "sleeps": 0}

    def run_once(_path):
        state["runs"] += 1
        return ({"task": "t"},
                [{"type": "file", "name": "c", "status": "pass"}],
                paths, f"run{state['runs']}",
                snapshot(paths), [])

    def sleep(_interval):
        state["sleeps"] += 1
        if state["sleeps"] > 40:
            raise KeyboardInterrupt
        # Churn on every poll/settle check for the first stretch:
        # debounce must cap out and run anyway, not starve.
        if state["sleeps"] <= 12:
            with open(evidence, "a") as fh:
                fh.write("x")

    emitted = []
    try:
        watch(str(claim), interval=0.05, run_once=run_once,
              sleep=sleep, emit=lambda t, c, r: emitted.append(t),
              settle_polls=3)
    except KeyboardInterrupt:
        pass
    assert state["runs"] >= 2, state  # ran despite never settling
    assert emitted[0] == "run1"


def test_watch_worktree_branch_switch_repols_new_ref(tmp_path):
    git = shutil.which("git")
    if not git:
        return
    def run(*args, cwd):
        subprocess.run([git] + list(args), cwd=cwd, check=True,
                       capture_output=True, text=True, timeout=60)
    repo = tmp_path / "repo"
    repo.mkdir()
    run("init", "-q", "-b", "main", cwd=repo)
    run("config", "user.email", "t@example.com", cwd=repo)
    run("config", "user.name", "t", cwd=repo)
    (repo / "f.txt").write_text("x\n")
    run("add", ".", cwd=repo)
    run("commit", "-qm", "one", cwd=repo)
    run("branch", "feature", cwd=repo)
    worktree = tmp_path / "wt"
    run("worktree", "add", "-q", str(worktree), "feature", cwd=repo)

    class Claim:
        base_dir = str(tmp_path)
        checks = [{"type": "git", "path": str(worktree),
                   "clean": True}]
        includes = []

    claim_path = str(tmp_path / "claim.json")
    before = watched_paths(claim_path, Claim())
    assert any(p.endswith(os.path.join("refs", "heads", "feature"))
               for p in before), before
    assert any(p.endswith("HEAD") for p in before)
    run("switch", "-q", "-c", "other", cwd=worktree)
    after = watched_paths(claim_path, Claim())
    assert any(p.endswith(os.path.join("refs", "heads", "other"))
               for p in after), after
    # HEAD itself was watched all along, so the switch (which
    # rewrites HEAD) is what re-triggers and recomputes this set.
    assert set(before) & set(after)


# --------------------------------------------------------- verify-dir --

def _image_claims(tmp_path, script):
    d = tmp_path / "claims"
    _evidence(d)
    _png(d / "frame.png")
    _claim(d, "a-claim.json",
           [{"type": "image", "name": "img", "path": "frame.png",
             "min_width": 10, "min_height": 10}], task="a")
    _claim(d, "b-claim.json", [_command(script)] + CONTENT, task="b")
    return d


def test_later_claim_tampering_bundle_copy_errors(tmp_path):
    d = _image_claims(
        tmp_path,
        "import pathlib;"
        "[p.write_bytes(b'TAMPERED') for p in "
        "pathlib.Path('../bundle').rglob('*.png')]")
    proc = _cli(["verify-dir", ".", "--json",
                 "--bundle", "../bundle"], d)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["verdict"] != "PASS"
    assert report["proof_strength"]["score"] == 0
    assert report["proof_strength"]["aggregate"][
        "errored_claims"] == 1
    assert any("bundle evidence changed" in c["name"]
               for c in report["checks"]), report["checks"]


def test_later_claim_deleting_bundle_copy_errors(tmp_path):
    d = _image_claims(
        tmp_path,
        "import pathlib,shutil;"
        "shutil.rmtree('../bundle/0-a-claim',ignore_errors=True)")
    proc = _cli(["verify-dir", ".", "--json",
                 "--bundle", "../bundle"], d)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert "bundle evidence changed" in proc.stdout


def test_untampered_bundle_still_passes(tmp_path):
    d = _image_claims(tmp_path, "pass")
    proc = _cli(["verify-dir", ".", "--json",
                 "--bundle", "../bundle"], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["verdict"] == "PASS"


def test_symlinked_claim_nested_target_evidence_beside_link(
        tmp_path):
    d = tmp_path / "claims"
    sub = d / "sub"
    _evidence(d)                      # beside the link: judged
    sub.mkdir(parents=True)
    (sub / "ev.txt").write_text("wrong\n")   # beside target: not
    _claim(sub, "real-claim.json", task="nested")
    os.symlink("sub/real-claim.json", d / "link-claim.json")
    proc = _cli(["verify-dir", ".", "--json"], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    # One claim verified once; the nested target is not a second
    # top-level claim.
    assert report["proof_strength"]["aggregate"]["claims"] == 1
    assert report["total"] == 1


def test_duplicate_identity_include_and_toplevel_both_judged(
        tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    _claim(d, "a-claim.json",
           [_command("open('count.txt','a').write('x')")] + CONTENT,
           task="a")
    (d / "b-claim.json").write_text(json.dumps(
        {"task": "b", "include": "a-claim.json",
         "checks": CONTENT}))
    proc = _cli(["verify-dir", ".", "--json"], d)
    assert proc.returncode == 0, proc.stdout + proc.stderr
    # The composition as written: a standalone and a included in
    # b, so its command runs twice and both claims are counted.
    assert (d / "count.txt").read_text() == "xx"
    report = json.loads(proc.stdout)
    assert report["proof_strength"]["aggregate"]["claims"] == 2


def test_ordering_deterministic_case_and_digits(tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    for name in ["z-claim.json", "A-claim.json", "a-claim.json",
                 "10-claim.json", "2-claim.json"]:
        _claim(d, name, task=name)
    orders = []
    for _ in range(2):
        proc = _cli(["verify-dir", ".", "--json"], d)
        assert proc.returncode == 0, proc.stdout + proc.stderr
        orders.append([c["name"] for c in
                       json.loads(proc.stdout)["checks"]])
    assert orders[0] == orders[1]
    assert orders[0] == sorted(orders[0])


def test_min_strength_parity_single_vs_verify_dir(tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    _claim(d, "only-claim.json")
    single = _cli(["check", "only-claim.json", "--json"], d)
    assert single.returncode == 0, single.stdout + single.stderr
    score = json.loads(single.stdout)["proof_strength"]["score"]
    suite = _cli(["verify-dir", ".", "--json"], d)
    assert suite.returncode == 0, suite.stdout + suite.stderr
    aggregate = json.loads(suite.stdout)["proof_strength"]
    assert aggregate["score"] == score
    assert aggregate["aggregate"]["weakest_claim"] == \
        "only-claim.json"
    for args in (["check", "only-claim.json"],
                 ["verify-dir", "."]):
        at = _cli(args + ["--min-strength", str(score)], d)
        assert at.returncode == 0, (args, at.stdout, at.stderr)
        over = _cli(args + ["--min-strength", str(score + 1)], d)
        assert over.returncode == 1, (args, over.stdout, over.stderr)


def test_templates_only_suite_fails_not_vacuous(tmp_path):
    d = tmp_path / "claims"
    d.mkdir()
    for name in ("01-code-task.claim.json",
                 "03-web-task.claim.json"):
        shutil.copy(os.path.join(ROOT, "examples", name),
                    d / name)
    proc = _cli(["verify-dir", ".", "--json"], d)
    assert proc.returncode == 1, proc.stdout + proc.stderr
    report = json.loads(proc.stdout)
    assert report["verdict"] == "FAIL"
    assert report["total"] > 0
    assert report["passed"] < report["total"]


def test_empty_included_suite_errors_not_vacuous(tmp_path):
    d = tmp_path / "claims"
    _evidence(d)
    (d / "empty.json").write_text(json.dumps(
        {"task": "empty", "checks": []}))
    (d / "a-claim.json").write_text(json.dumps(
        {"task": "a", "include": "empty.json", "checks": []}))
    proc = _cli(["verify-dir", ".", "--json"], d)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert json.loads(proc.stdout)["verdict"] != "PASS"


def test_evidence_is_bundle_receipt_refused(tmp_path):
    d = tmp_path / "claims"
    d.mkdir()
    _claim(d, "a-claim.json",
           [{"type": "file", "name": "c",
             "path": "../bundle/receipt.json",
             "contains": "PASS", "min_bytes": 5}], task="a")
    bundle = tmp_path / "bundle"
    bundle.mkdir()
    (bundle / "receipt.json").write_text('{"verdict":"PASS"}')
    proc = _cli(["verify-dir", ".", "--bundle", "../bundle"], d)
    assert proc.returncode == 2, proc.stdout + proc.stderr
    assert (bundle / "receipt.json").read_text() == \
        '{"verdict":"PASS"}'


# ------------------------------------------------------------- anchors --

def test_honest_anchors_exact():
    from showproof.claim import load_claim
    from showproof.strength import proof_strength
    from showproof.templates import TEMPLATE_NAMES, get_template

    demo = proof_strength(load_claim(os.path.join(
        ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_path):  # local-only media, clean clone skips
        junk = proof_strength(load_claim(junk_path))
        assert junk["score"] == 100, junk
    exact = {"code": 91, "video": 100, "web": 98, "api": 91,
             "document": 80, "data": 87}
    for name in TEMPLATE_NAMES:
        raw = proof_strength(get_template(name))
        assert raw["score"] == 49, (name, raw)
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        filled = proof_strength(json.loads(blob))
        assert filled["score"] == exact[name], (name, filled)
