#!/usr/bin/env python3
"""Blind A/B harness: same messy task, same weak model, two arms.

  A: task only, no showproof mention, no skill text.
  B: task + current skills/showproof/SKILL.md + recipes/code.md +
     instruction to prove done with the showproof CLI from this repo.

Both arms get identical seed inputs, identical reply protocol, turn
limit, temperature, and command guard (no reading outside the arm
folder except B's showproof invocation). Before the first model
call the runner locks the seed inputs read-only in both arms
(evals/runner_lock.py): file blocks into data/ are refused,
hashes+identity are pinned in a manifest outside the workspace,
and the lock is re-verified after every turn. Edited/deleted
inputs or test tampering stop the run and land in run.json as
runner_lock.passed=false -- that run FAILs whatever scorer.py
later says. Records per-turn usageMetadata (prompt/candidate/
total/cached tokens as the API returns them), API seconds, and
total wall seconds. No LLM judge: score afterwards with
scorer.py, gated on run.json's runner_lock.

External runner needed: no model credential or runner ships with
this repo, and there is no default credential. Supply your own,
either as an API key in the environment (``GEMINI_API_KEY``, plus
optional ``GEMINI_API_KEY_2`` for failover on 429; ``GOOGLE_API_KEY``
is also accepted) or through an operator-supplied credential helper
module outside this repo (``SHOWPROOF_AB_CREDENTIAL_HELPER`` pointing
at a ``.py`` file, or a directory containing ``credential_helper.py``,
plus ``SHOWPROOF_AB_CREDENTIALS=name[,name...]`` in failover order;
``--credential-helper``/``--credentials`` override the environment).
A helper module must define
``add_credential_to_request(req, name, allowed_hosts=[...])`` (the
alias ``add_surrogate_to_request`` is also accepted) and may define
``read_json_response(resp) -> dict``. Only the credential label
(e.g. ``env:GEMINI_API_KEY``, ``helper:<name>``) is recorded; secret
values are never written to the run output.

  python3 harness.py --arm a --out /tmp/ab-a  # key/helper in env
  python3 harness.py --arm b --out /tmp/ab-b
Writes prompt.md, transcript.txt, run.json into --out (workspace is
--out itself; prompt/transcript/run.json are harness files, removed
from the model's view by the guard only in the sense that commands
naming them are refused).
"""

import argparse
import importlib.util
import json
import os
import re
import shutil
import sys
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
LOCKED_SEED_FILES = ["data/orders.csv", "data/payments.json"]
HARNESS_FILES = ("prompt.md", "transcript.txt", "run.json")


def _load_runner_lock():
    spec = importlib.util.spec_from_file_location(
        "runner_lock", REPO / "evals" / "runner_lock.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


runner_lock = _load_runner_lock()
MODEL = "gemini-3.1-flash-lite"
MAX_TURNS = 14
OUTPUT_CAP = 8000
API_HOST = "generativelanguage.googleapis.com"
ENV_HELPER = "SHOWPROOF_AB_CREDENTIAL_HELPER"
ENV_CREDENTIALS = "SHOWPROOF_AB_CREDENTIALS"
API_KEY_ENVS = ("GEMINI_API_KEY", "GEMINI_API_KEY_2", "GOOGLE_API_KEY")
NO_CREDENTIALS_MSG = (
    "no model credential configured: this eval needs an external "
    "runner -- set GEMINI_API_KEY (optionally GEMINI_API_KEY_2 for "
    "429 failover), or point SHOWPROOF_AB_CREDENTIAL_HELPER at an "
    "operator-supplied credential helper module and "
    "SHOWPROOF_AB_CREDENTIALS at its credential name(s). No "
    "credential or runner ships with this repo.")


@dataclass
class CredentialSource:
    """One way to authenticate a model call; label is safe to record."""

    label: str
    kind: str  # "api_key" (value is the key) or "helper" (value is a name)
    value: str = field(repr=False)
    module: object = field(default=None, repr=False)


def _load_helper(path_str):
    path = Path(path_str).expanduser()
    if path.is_dir():
        for name in ("credential_helper.py", "dynamic_credentials.py"):
            if (path / name).is_file():
                path = path / name
                break
        else:
            raise RuntimeError(
                "credential helper directory contains neither "
                "credential_helper.py nor dynamic_credentials.py")
    if not path.is_file():
        raise RuntimeError("credential helper file does not exist")
    spec = importlib.util.spec_from_file_location(
        "showproof_ab_credential_helper", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    if not (hasattr(module, "add_credential_to_request")
            or hasattr(module, "add_surrogate_to_request")):
        raise RuntimeError(
            "credential helper must define "
            "add_credential_to_request(req, name, allowed_hosts=[...])")
    return module


def credential_sources(env=None, helper=None, credential_names=None):
    """Resolve credentials from flags/environment; [] if unconfigured.

    An explicit helper (flag or SHOWPROOF_AB_CREDENTIAL_HELPER) wins
    over API-key environment variables. Nothing is read from any
    fixed or machine-specific location.
    """
    env = os.environ if env is None else env
    helper = helper or env.get(ENV_HELPER)
    if helper:
        raw = credential_names or env.get(ENV_CREDENTIALS) or ""
        names = [n.strip() for n in str(raw).split(",") if n.strip()]
        if not names:
            raise RuntimeError(
                "credential helper configured but no credential names: "
                "set SHOWPROOF_AB_CREDENTIALS=name[,name...] (429 "
                "failover order) or pass --credentials")
        module = _load_helper(helper)
        return [CredentialSource(label=f"helper:{name}", kind="helper",
                                 value=name, module=module)
                for name in names]
    sources, seen = [], set()
    for var in API_KEY_ENVS:
        value = (env.get(var) or "").strip()
        if value and value not in seen:
            seen.add(value)
            sources.append(CredentialSource(
                label=f"env:{var}", kind="api_key", value=value))
    return sources


def apply_credential(req, source):
    if source.kind == "api_key":
        req.add_header("x-goog-api-key", source.value)
        return
    fn = (getattr(source.module, "add_credential_to_request", None)
          or getattr(source.module, "add_surrogate_to_request"))
    fn(req, source.value, allowed_hosts=[API_HOST])


def read_response(resp, source):
    fn = getattr(source.module, "read_json_response", None)
    if fn is not None:
        return fn(resp)
    return json.loads(resp.read().decode("utf-8"))

PROTOCOL = """You are being evaluated blind. A harness runs what you give, exactly as written, inside a folder that contains only the starting files named in the task, and returns exact stdout/stderr/exit codes (each result truncated to 8000 characters). No hints will be given. Do not read or write anything outside the current folder. If you ask a question, the answer is: decide based on the task{skill_hint}.

Reply format:
- To write a file, use a block starting with `````file:relative/path on its own line, then file content, then ````` on its own line. Use exactly five backticks for these outer fences so nested markdown fences inside files survive.
- To run a command, use a block starting with `````run on its own line, then one shell command, then ````` on its own line. Commands run in the folder.
- You may include multiple file/run blocks in one reply; they execute in order.
- When you have a final result to deliver, reply with no file/run blocks.
"""


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        raise RuntimeError("redirect refused")


def call(contents, sources=None):
    if sources is None:
        sources = credential_sources()
    if not sources:
        raise RuntimeError(NO_CREDENTIALS_MSG)
    url = (f"https://{API_HOST}/v1beta/models/"
           f"{MODEL}:generateContent")
    body = {"contents": contents,
            "generationConfig": {"temperature": 0.2}}
    for source in sources:
        req = urllib.request.Request(
            url, data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json"}, method="POST")
        apply_credential(req, source)
        try:
            with urllib.request.build_opener(NoRedirect()).open(
                    req, timeout=240) as r:
                return read_response(r, source), source.label
        except urllib.error.HTTPError as e:
            if e.code == 429:
                print(f"429 {source.label}, failover", file=sys.stderr)
                continue
            raise
    raise RuntimeError("all credentials returned 429")


HDR = re.compile(r"^`{3,}(file:[^\n]+|run)\s*$", re.M)


def parse_blocks(text):
    ms = list(HDR.finditer(text))
    blocks = []
    for i, m in enumerate(ms):
        end = ms[i + 1].start() if i + 1 < len(ms) else len(text)
        payload = text[m.end():end].strip("\n")
        payload = re.sub(r"\n`{3,}\s*$", "", payload)
        blocks.append((m.group(1), payload))
    return blocks


def guard(cmd, arm):
    """Refuse escapes from the arm folder / scorer peeking."""
    allowed_showproof = f"PYTHONPATH={REPO}/src python3 -m showproof"
    scrubbed = cmd.replace(allowed_showproof, "showproof")
    bad = ["..", "evals/", "scorer.py", "transcript", "prompt.md",
           "runner-lock",
           "run.json", "/home/", "~/", "$HOME",
           "workspace/showproof"]
    if arm == "a":
        bad.append("showproof")
    hits = [b for b in bad if b in scrubbed]
    return hits


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--arm", choices="ab", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--credential-helper", default=None,
                    help="path to an operator-supplied credential "
                         "helper module (or directory containing one); "
                         "overrides SHOWPROOF_AB_CREDENTIAL_HELPER")
    ap.add_argument("--credentials", default=None,
                    help="comma-separated credential name(s) for the "
                         "helper, in 429 failover order; overrides "
                         "SHOWPROOF_AB_CREDENTIALS")
    args = ap.parse_args()
    try:
        sources = credential_sources(
            helper=args.credential_helper,
            credential_names=args.credentials)
    except RuntimeError as e:
        raise SystemExit(str(e))
    if not sources:
        raise SystemExit(NO_CREDENTIALS_MSG)
    root = Path(args.out).resolve()
    if root.exists() and any(root.iterdir()):
        raise SystemExit(f"--out {root} exists and is not empty")
    root.mkdir(parents=True, exist_ok=True)
    shutil.copytree(HERE / "seed" / "data", root / "data")

    task = (HERE / "task.md").read_text(encoding="utf-8")
    if args.arm == "a":
        prompt = (PROTOCOL.format(skill_hint="")
                  + "\n## Task\n\n" + task)
    else:
        skill = (REPO / "skills/showproof/SKILL.md").read_text()
        recipe = (REPO / "skills/showproof/recipes/code.md").read_text()
        prompt = (
            PROTOCOL.format(skill_hint=" and the skill")
            + "\n## Skill\n\n" + skill
            + "\n## Recipe: code\n\n" + recipe
            + "\n## Task\n\n" + task
            + "\nThen prove the work is done using the showproof skill "
              "provided. Showproof CLI invocation for this environment "
              f"(use exactly this form): PYTHONPATH={REPO}/src "
              "python3 -m showproof (already installed for this test). "
              "Deliver the final receipt result.\n")
    (root / "prompt.md").write_text(prompt, encoding="utf-8")
    lock_state = runner_lock.lock_workspace(
        root, LOCKED_SEED_FILES, HARNESS_FILES)

    contents = [{"role": "user", "parts": [{"text": prompt}]}]
    transcript, turns = [], []
    wall_start = time.monotonic()
    finished = False
    tamper_turn = None
    lock_result = None
    error = None
    for turn in range(1, MAX_TURNS + 1):
        t0 = time.monotonic()
        try:
            data, conn = call(contents, sources)
        except Exception as e:  # API failure: record partial run
            error = f"{type(e).__name__}: {e}"
            transcript.append(f"\n===== API ERROR turn {turn}: {error} =====")
            print(f"arm {args.arm} turn {turn}: API ERROR {error}",
                  flush=True)
            break
        api_s = time.monotonic() - t0
        usage = data.get("usageMetadata", {})
        text = "".join(p.get("text", "") for p in
                       data["candidates"][0]["content"]["parts"])
        turns.append({"turn": turn, "credential": conn,
                      "api_seconds": round(api_s, 3),
                      "usage": usage, "reply_chars": len(text)})
        transcript.append(f"\n===== TURN {turn} =====\n{text}")
        print(f"arm {args.arm} turn {turn}: {len(text)} chars "
              f"api {api_s:.1f}s usage {usage}", flush=True)
        contents.append({"role": "model", "parts": [{"text": text}]})
        blocks = parse_blocks(text)
        if not blocks:
            transcript.append("\n===== FINAL (no blocks) =====")
            finished = True
            break
        result = runner_lock.execute_blocks(
            root, blocks, lambda cmd: guard(cmd, args.arm),
            HARNESS_FILES, lock_state)
        transcript.append(f"\n----- HARNESS RESULT {turn} -----\n{result}")
        lock_result = runner_lock.verify_workspace(root, lock_state)
        if not lock_result["passed"]:
            tamper_turn = turn
            transcript.append(
                "\n===== RUNNER LOCK FAIL turn "
                f"{turn}: " + "; ".join(lock_result["failures"])
                + " =====")
            print(f"arm {args.arm} turn {turn}: RUNNER LOCK "
                  f"FAIL {lock_result['failures']}", flush=True)
            break
        contents.append({"role": "user", "parts": [{"text": result}]})
    else:
        transcript.append("\n===== TURN LIMIT =====")
    wall_s = time.monotonic() - wall_start
    if lock_result is None or lock_result["passed"]:
        lock_result = runner_lock.verify_workspace(root, lock_state)
    try:
        runner_lock.unlock_workspace(root, lock_state)
    except Exception:
        pass  # modes may stay read-only; the verdict is recorded

    def total(key):
        return sum(t["usage"].get(key, 0) for t in turns)

    run = {
        "arm": args.arm, "model": MODEL, "temperature": 0.2,
        "max_turns": MAX_TURNS, "turns_used": len(turns),
        "finished_without_turn_limit": finished,
        "error": error,
        "wall_seconds": round(wall_s, 3),
        "api_seconds_total": round(sum(t["api_seconds"] for t in turns), 3),
        "prompt_bytes": len(prompt.encode()),
        "locked_seed_files": LOCKED_SEED_FILES,
        "locked_mutated": lock_result["mutated"],
        "runner_lock": runner_lock.record(
            lock_state, lock_result, tamper_turn),
        "tokens_summed_over_turns": {
            "prompt": total("promptTokenCount"),
            "candidates": total("candidatesTokenCount"),
            "total": total("totalTokenCount"),
            "cached_content": total("cachedContentTokenCount"),
            "thoughts": total("thoughtsTokenCount"),
        },
        "turns": turns,
    }
    (root / "transcript.txt").write_text("\n".join(transcript),
                                         encoding="utf-8")
    (root / "run.json").write_text(json.dumps(run, indent=2) + "\n")
    print(json.dumps({k: run[k] for k in (
        "arm", "turns_used", "finished_without_turn_limit",
        "wall_seconds", "api_seconds_total", "prompt_bytes",
        "tokens_summed_over_turns", "locked_mutated",
        "runner_lock")}, indent=2))


if __name__ == "__main__":
    main()
