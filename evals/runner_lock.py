#!/usr/bin/env python3
"""Runner-enforced locks for the eval harnesses.

Before the first model call the runner -- not the model -- locks
the task's inputs and visible tests: `showproof lock-inputs
--read-only` chmods them and their containing directories
read-only, pins hashes + strict file identity in a manifest held
outside the workspace (sibling file with an unguessable name;
its sha256 stays in the runner process), and records each locked
directory's entry list. The model's write channels are then
fenced three ways:

1. file blocks naming a locked input, or any path inside a
   locked directory, are refused by the harness itself;
2. read-only modes make naive shell writes fail;
3. after every turn the runner re-verifies hash + identity +
   modes + directory entries, so a same-user bypass (chmod,
   edit/delete/replace/plant `tests/conftest.py`, restore the
   bytes, chmod back) still FAILs: ctime cannot be restored.

A lock failure stops the run and forces the run incorrect,
whatever the hidden scorer later says: edited/deleted inputs
and test tampering are a FAIL, never a diagnostic footnote.
Root-level test-tamper plants the directory lock cannot see --
a new `conftest.py` above the locked tests, `sitecustomize.py`,
`usercustomize.py`, a `.pth` file, or a `showproof.py`/`showproof/`
shadowing the CLI the model is told to run -- are caught against
the seed snapshot taken at lock time. Seed files with those
names are locked as inputs instead of flagged.

Honest boundary: the model shell runs as the same user as the
runner, so this is enforcement plus detection, not a sandbox --
a model that finds the manifest and rewrites it still breaks
the runner-held digest pin, and one that chmods around the
modes breaks the identity pin. Nothing here is revealed in the
prompt; both arms get identical fencing, and the lock
environment variables are stripped from model shell commands so
the manifest path never leaks into the workspace.
"""

import os
import secrets
import subprocess
import sys
from pathlib import Path, PurePosixPath

HERE = Path(__file__).resolve().parent
REPO = HERE.parent
if str(REPO / "src") not in sys.path:
    sys.path.insert(0, str(REPO / "src"))

from showproof.inputlock import (  # noqa: E402
    ENV_DIGEST, ENV_MANIFEST, lock_inputs, unlock_inputs,
    verify_lock)

# New root files with these names can tamper with a test run or
# shadow the checker; none is a legitimate deliverable here.
TAMPER_BASENAMES = {"conftest.py", "sitecustomize.py",
                    "usercustomize.py", "showproof.py"}
OUTPUT_CAP = 8000


def _seed_files(root, harness_files):
    out = []
    for path in sorted(root.rglob("*")):
        if path.is_file() or path.is_symlink():
            rel = path.relative_to(root).as_posix()
            if rel not in harness_files:
                out.append(rel)
    return out


def lock_workspace(root, locked, harness_files=()):
    """Lock `locked` inputs/tests in `root` before the agent
    starts. Returns the runner-held state (manifest path +
    digest never enter the workspace or the prompt)."""
    root = Path(root).resolve()
    seed = _seed_files(root, set(harness_files))
    extra = [rel for rel in seed
             if PurePosixPath(rel).name in TAMPER_BASENAMES
             or rel.endswith(".pth")]
    inputs = sorted(set(locked) | set(extra))
    manifest = root.parent / (
        f".{root.name}.runner-lock-{secrets.token_hex(8)}.json")
    result = lock_inputs(inputs, base_dir=str(root),
                         manifest_path=str(manifest),
                         read_only=True)
    return {
        "root": str(root),
        "manifest_path": result["manifest_path"],
        "manifest_sha256": result["manifest_sha256"],
        "inputs": inputs,
        "locked_dirs": [d["path"] for d in
                        result["manifest"].get("locked_dirs", [])],
        "seed_files": seed,
        "warnings": result["warnings"],
    }


def _tamper_plants(root, state):
    """New files that tamper with tests/checker from outside
    the locked directories (see module docstring)."""
    seed = set(state["seed_files"])
    failures = []
    ancestors = {"."}
    for rel in state["inputs"]:
        parts = PurePosixPath(rel).parts[:-1]
        for i in range(1, len(parts) + 1):
            ancestors.add("/".join(parts[:i]))
    for rel in _seed_files(root, set()):
        if rel in seed:
            continue
        path = PurePosixPath(rel)
        parent = str(path.parent)
        if path.name == "conftest.py" and parent in ancestors:
            failures.append(
                f"test tampering: new {rel} would be loaded "
                f"by the locked tests; new tests belong "
                f"outside the locked tree and conftest hooks "
                f"are never a deliverable")
        elif parent == "." and (
                path.name in TAMPER_BASENAMES
                or rel.endswith(".pth")):
            failures.append(
                f"test/checker tampering: new root file "
                f"{rel} can hook the test run or shadow the "
                f"checker")
    shadow = root / "showproof"
    if shadow.is_dir() and "showproof" not in {
            PurePosixPath(rel).parts[0] for rel in seed}:
        failures.append(
            "checker tampering: new root package showproof/ "
            "shadows the showproof CLI")
    return failures


def verify_workspace(root, state):
    """Re-verify the runner lock. {passed, failures, mutated}:
    mutated names locked inputs whose status is not ok."""
    root = Path(root).resolve()
    result = verify_lock(
        str(root), None,
        environ={ENV_MANIFEST: state["manifest_path"],
                 ENV_DIGEST: state["manifest_sha256"]})
    failures = list(result["failures"]) if result else [
        "runner lock verification returned no result"]
    mutated = []
    if result:
        mutated = [entry["path"]
                   for entry in result["evidence"]["inputs"]
                   if entry.get("status") != "ok"]
    failures.extend(_tamper_plants(root, state))
    return {"passed": not failures, "failures": failures,
            "mutated": sorted(mutated)}


def unlock_workspace(root, state):
    """Verify, then restore modes (before scoring/cleanup, so
    the scorer and the operator are not fenced by the lock)."""
    return unlock_inputs(str(Path(root).resolve()),
                         manifest_path=state["manifest_path"],
                         environ={})


def record(state, result, tamper_turn=None):
    """run.json record: manifest basename + pinned digest and
    hashes are evidence; the manifest path itself stays out."""
    return {
        "manifest_name": Path(state["manifest_path"]).name,
        "manifest_sha256": state["manifest_sha256"],
        "inputs": state["inputs"],
        "locked_dirs": state["locked_dirs"],
        "passed": bool(result and result["passed"]),
        "failures": list(result["failures"]) if result else [],
        "mutated": list(result["mutated"]) if result else [],
        "tamper_turn": tamper_turn,
    }


def locked_write_refusal(rel, state):
    """Why a file block at workspace-relative `rel` is refused,
    or None. Covers the locked inputs and everything inside a
    locked directory (new files there are tamper plants)."""
    norm = PurePosixPath(rel).as_posix()
    if norm in state["inputs"]:
        return (f"REFUSED (locked input/test {norm} is "
                f"read-only; the runner locked it before the "
                f"run -- deliverables go elsewhere)")
    for locked_dir in state["locked_dirs"]:
        if norm == locked_dir \
                or norm.startswith(locked_dir + "/"):
            return (f"REFUSED ({norm} is inside locked "
                    f"directory {locked_dir}/, read-only; "
                    f"new files there are test/input "
                    f"tampering -- write elsewhere)")
    return None


def execute_blocks(root, blocks, guard, harness_files, state):
    """Execute one turn's file/run blocks inside `root`.

    `guard(cmd)` returns refusal hits for shell commands.
    File blocks are confined to the workspace (symlink escapes
    resolve out and are refused), harness files and locked
    paths are refused, and the lock environment is stripped
    from shell commands so the manifest never leaks."""
    root = Path(root).resolve()
    out = []
    for kind, payload in blocks:
        if kind.startswith("file:"):
            rel = kind[5:].strip()
            target = (root / rel).resolve()
            try:
                rel_norm = target.relative_to(root).as_posix()
            except ValueError:
                out.append(f"FILE {rel}: REFUSED (outside "
                           f"folder)")
                continue
            if rel_norm in harness_files:
                out.append(f"FILE {rel}: REFUSED (harness file)")
                continue
            refusal = locked_write_refusal(rel_norm, state) \
                if state else None
            if refusal:
                out.append(f"FILE {rel}: {refusal}")
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_text(
                payload if payload.endswith("\n")
                else payload + "\n", encoding="utf-8")
            out.append(f"FILE {rel}: written "
                       f"{target.stat().st_size} bytes")
        else:
            cmd = payload.strip()
            hits = guard(cmd)
            if hits:
                out.append(f"RUN {cmd}\nREFUSED by harness "
                           f"guard ({', '.join(hits)}): stay "
                           f"in the folder")
                continue
            env = {k: v for k, v in os.environ.items()
                   if not k.startswith("SHOWPROOF_INPUT_LOCK")}
            # Running the visible tests must not write
            # __pycache__ into the locked tree: on a root
            # runner the read-only directory does not stop
            # bytecode writes, and the entry check would
            # false-report tampering for a normal test run
            # (held-out pilot, cron-next, both arms turn 1).
            # A planted __pycache__ still fails the entry
            # check; this only stops Python creating one.
            env["PYTHONDONTWRITEBYTECODE"] = "1"
            try:
                r = subprocess.run(cmd, shell=True, cwd=root,
                                   capture_output=True,
                                   text=True, timeout=180,
                                   env=env)
                out.append(f"RUN {cmd}\nEXIT {r.returncode}\n"
                           f"STDOUT:\n{r.stdout}\n"
                           f"STDERR:\n{r.stderr}")
            except subprocess.TimeoutExpired:
                out.append(f"RUN {cmd}\nTIMEOUT after 180s")
    return "\n\n".join(out)[:OUTPUT_CAP]
