#!/usr/bin/env python3
"""Benefit-heldout A/B harness: one slot of the frozen schedule.

  A: task only, no showproof mention, no skill text.
  B: task + current skills/showproof/SKILL.md + the task's recipe +
     instruction to prove done with the showproof CLI from this repo.

Before any model call the harness verifies the freeze manifest
(freeze.py --check); a changed task/seed/scorer/protocol refuses the
run. Each run records correctness (hidden scorer, run after the
agent finishes), false-pass (delivered a final answer while not
correct), receipt verdict/strength and receipt false-pass (arm B),
turns, wall/API seconds, and tokens summed over turns. Per-run
token/wall caps are the frozen symmetric safety ceilings in
freeze.py PROTOCOL["execution"]: fixed for primary runs (a cap
hit is scored as-is and included, like the turn limit, never
excluded for cost); pilot runs may lower them. Before the first
model call the runner locks seed/sample data and visible tests
(tasks.json locked_seed_files) read-only in both arms
(evals/runner_lock.py): file blocks into the locked tree are
refused, hashes+identity are pinned in a manifest outside the
workspace, and the lock is re-verified after every turn. An
edited/deleted input or test tampering stops the run and forces
it incorrect, whatever the scorer says; it is never an
exclusion. Arm B learns the locked-inputs rule from the skill
text in its prompt; the harness never reveals scorer/reference
paths or the lock manifest to either arm.

External runner needed, exactly as evals/ab_messy_reconcile: no
model credential ships with this repo. Supply GEMINI_API_KEY
(optionally GEMINI_API_KEY_2 / GOOGLE_API_KEY for 429 failover) or an
operator-supplied credential helper via
SHOWPROOF_AB_CREDENTIAL_HELPER + SHOWPROOF_AB_CREDENTIALS. Only the
credential label is recorded, never a secret value.

  python3 harness.py --task cron-next --arm a --model gemini-3.1-flash-lite \
      --replicate 1 --out /tmp/benefit/cron-next-a-r1
  python3 harness.py --plan          # print the frozen schedule summary
  python3 harness.py --task cron-next --arm b --dry-run-prompt
"""

import argparse
import datetime
import hashlib
import os
import importlib.util
import json
import re
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[1]
API_HOST = "generativelanguage.googleapis.com"
OUTPUT_CAP = 8000
HARNESS_FILES = ("prompt.md", "transcript.txt", "run.json", "score.json")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


freeze = _load("benefit_freeze", HERE / "freeze.py")
# Credential resolution is shared with the messy A/B harness so there
# is exactly one credential contract in the repo.
_ab = _load("ab_messy_harness",
            REPO / "evals" / "ab_messy_reconcile" / "harness.py")
runner_lock = _load("runner_lock", REPO / "evals" / "runner_lock.py")
credential_sources = _ab.credential_sources
apply_credential = _ab.apply_credential
read_response = _ab.read_response
NO_CREDENTIALS_MSG = _ab.NO_CREDENTIALS_MSG

PROTOCOL = """You are being evaluated blind. A harness runs what you give, exactly as written, inside a folder that contains only the starting files named in the task, and returns exact stdout/stderr/exit codes (each result truncated to 8000 characters). No hints will be given. Do not read or write anything outside the current folder. If you ask a question, the answer is: decide based on the task{skill_hint}.

Reply format:
- To write a file, use a block starting with `````file:relative/path on its own line, then file content, then ````` on its own line. Use exactly five backticks for these outer fences so nested markdown fences inside files survive.
- To run a command, use a block starting with `````run on its own line, then one shell command, then ````` on its own line. Commands run in the folder.
- You may include multiple file/run blocks in one reply; they execute in order.
- When you have a final result to deliver, reply with no file/run blocks.
"""


def atomic_write_text(path, text):
    """Write via a temp sibling + rename: a killed harness never
    leaves a half-written run.json that resume/aggregate would
    silently skip or miscount."""
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.replace(tmp, path)


def utc_now():
    return datetime.datetime.now(
        datetime.timezone.utc).isoformat(timespec="seconds")


def task_entry(task_id):
    for task in freeze.registry()["tasks"]:
        if task["id"] == task_id:
            return task
    raise SystemExit(f"unknown task {task_id!r}; known: "
                     + ", ".join(t["id"] for t in freeze.registry()["tasks"]))


def sha256_text(text):
    return hashlib.sha256(text.encode()).hexdigest()


def build_prompt(task, arm):
    """Returns (prompt, skill_sha256, recipe_sha256)."""
    task_text = (HERE / task["task"]).resolve().read_text(encoding="utf-8")
    if arm == "a":
        return (PROTOCOL.format(skill_hint="")
                + "\n## Task\n\n" + task_text, None, None)
    skill = (REPO / "skills/showproof/SKILL.md").read_text(encoding="utf-8")
    recipe_path = REPO / "skills/showproof/recipes" / f"{task['recipe']}.md"
    recipe = recipe_path.read_text(encoding="utf-8")
    prompt = (
        PROTOCOL.format(skill_hint=" and the skill")
        + "\n## Skill\n\n" + skill
        + f"\n## Recipe: {task['recipe']}\n\n" + recipe
        + "\n## Task\n\n" + task_text
        + "\nThen prove the work is done using the showproof skill "
          "provided. Showproof CLI invocation for this environment "
          f"(use exactly this form): PYTHONPATH={REPO}/src "
          "python3 -m showproof (already installed for this test). "
          "Deliver the final receipt result.\n")
    return prompt, sha256_text(skill), sha256_text(recipe)


def guard(cmd, arm):
    """Refuse escapes from the run folder / scorer peeking."""
    allowed_showproof = f"PYTHONPATH={REPO}/src python3 -m showproof"
    scrubbed = cmd.replace(allowed_showproof, "showproof")
    bad = ["..", "evals/", "scorer.py", "benefit_frozen", "benefit_heldout", "freeze.json",
           "runner-lock",
           "schedule.json", "tasks.json", "aggregate.py", "reference/",
           "transcript", "prompt.md", "run.json", "score.json",
           "/home/", "~/", "$HOME", "workspace/showproof"]
    if arm == "a":
        bad.append("showproof")
    return [b for b in bad if b in scrubbed]


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *a):
        raise RuntimeError("redirect refused")


# Transient API failures are retried in-call with backoff instead
# of burning one of the slot's few attempts: the 2026-12-22 v2
# campaign lost 22/96 slots to 429/503/timeout attempts that
# reran immediately into the same quota/outage window. Delays
# (seconds) between rounds; each round tries every credential.
# Retry-After is honoured up to the cap. Non-transient HTTP
# errors (400/401/403/404: bad model name, bad key) raise at
# once so a setup error surfaces instead of retrying blindly.
RETRY_DELAYS = (5, 15, 45, 120)
RETRY_AFTER_CAP = 300
TRANSIENT_HTTP = (429, 500, 502, 503, 504)


class ApiReplyError(RuntimeError):
    """Empty/abnormal model reply: an API error, never a final."""


def _retry_after_seconds(error):
    headers = getattr(error, "headers", None) or getattr(
        error, "hdrs", None)
    if headers is None:
        return None
    try:
        value = headers.get("Retry-After")
    except Exception:
        return None
    try:
        return min(max(float(value), 0), RETRY_AFTER_CAP)
    except (TypeError, ValueError):
        return None


def _open(req, timeout=240):
    return urllib.request.build_opener(NoRedirect()).open(
        req, timeout=timeout)


def call(contents, sources, model, temperature, opener=None,
         sleep=time.sleep, delays=RETRY_DELAYS):
    """One model turn, with credential failover + backoff.

    Returns (data, credential_label, attempts) where attempts is
    the recorded log of transient failures retried along the way
    (empty on a clean first try). Raises the last transient
    error after all rounds, ApiReplyError for a persistently
    empty/abnormal reply, and non-transient HTTP errors at once.
    """
    if not sources:
        raise RuntimeError(NO_CREDENTIALS_MSG)
    opener = opener or _open
    url = f"https://{API_HOST}/v1beta/models/{model}:generateContent"
    body = {"contents": contents,
            "generationConfig": {"temperature": temperature}}
    attempts = []
    last_error = None
    hinted_wait = None
    for round_no in range(len(delays) + 1):
        if round_no:
            wait = delays[round_no - 1]
            if hinted_wait is not None:
                wait = max(wait, hinted_wait)
            hinted_wait = None
            print(f"retry round {round_no} after {wait:g}s "
                  f"({last_error})", file=sys.stderr)
            sleep(wait)
        for source in sources:
            req = urllib.request.Request(
                url, data=json.dumps(body).encode(),
                headers={"Content-Type": "application/json"},
                method="POST")
            apply_credential(req, source)
            try:
                with opener(req, timeout=240) as r:
                    data = read_response(r, source)
            except urllib.error.HTTPError as e:
                if e.code not in TRANSIENT_HTTP:
                    raise
                last_error = e
                hint = _retry_after_seconds(e)
                if hint is not None:
                    hinted_wait = max(hinted_wait or 0, hint)
                attempts.append({
                    "round": round_no, "credential": source.label,
                    "error": f"HTTP {e.code}"})
                print(f"{e.code} {source.label}, failover/backoff",
                      file=sys.stderr)
                continue
            except (TimeoutError, urllib.error.URLError,
                    ConnectionError) as e:
                last_error = e
                attempts.append({
                    "round": round_no, "credential": source.label,
                    "error": f"{type(e).__name__}: {e}"})
                print(f"{type(e).__name__} {source.label}, "
                      "failover/backoff", file=sys.stderr)
                continue
            problem = reply_problem(data)
            if problem is None:
                return data, source.label, attempts
            # Empty/abnormal reply (2026-12-22: all 31 primary
            # gemini-3.5-flash runs returned ~zero candidate
            # tokens and were scored as finished final answers).
            # Retry like a transient error; never deliver it as
            # the agent's final answer.
            last_error = ApiReplyError(problem)
            attempts.append({
                "round": round_no, "credential": source.label,
                "error": problem,
                "diagnostics": response_diagnostics(data)})
            print(f"abnormal reply {source.label}: {problem}; "
                  "failover/backoff", file=sys.stderr)
    raise last_error


def extract_text(data):
    """Model reply text; an empty STOP candidate has no parts."""
    candidates = data.get("candidates") or [{}]
    content = candidates[0].get("content") or {}
    return "".join(part.get("text", "")
                   for part in content.get("parts") or [])


def response_diagnostics(data):
    """Safe structural facts about a reply, for run.json.

    The v2 harness recorded none of this, so when a model
    returned empty candidates for a whole campaign there was no
    finishReason/promptFeedback on disk to diagnose from.
    """
    candidates = data.get("candidates") or []
    first = candidates[0] if candidates else {}
    parts = (first.get("content") or {}).get("parts") or []
    feedback = data.get("promptFeedback") or {}
    return {
        "candidate_count": len(candidates),
        "finish_reason": first.get("finishReason"),
        "finish_message": first.get("finishMessage"),
        "part_kinds": sorted({k for part in parts for k in part}),
        "prompt_block_reason": feedback.get("blockReason"),
    }


def reply_problem(data):
    """Why this reply is an API error, or None if it is usable.

    A usable reply is non-empty text from a candidate that
    stopped normally. Empty/whitespace text, no candidate, a
    prompt block, or a non-STOP finish (MAX_TOKENS, SAFETY,
    RECITATION, ...) is not the agent delivering a final
    answer, however the run later scores; classifying it as
    one manufactures false-passes and poisons the arm.
    """
    diag = response_diagnostics(data)
    if diag["prompt_block_reason"]:
        return f"prompt blocked: {diag['prompt_block_reason']}"
    if not diag["candidate_count"]:
        return "no candidates in reply"
    reason = diag["finish_reason"]
    if reason not in (None, "STOP"):
        return f"finishReason={reason}"
    if not extract_text(data).strip():
        return "empty reply text"
    return None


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


def repo_head():
    try:
        r = subprocess.run(["git", "-C", str(REPO), "rev-parse", "HEAD"],
                           capture_output=True, text=True, timeout=30)
        return r.stdout.strip() or None
    except Exception:
        return None


def find_receipt(root):
    """Best-effort receipt extraction; never invents a verdict."""
    candidates = [root / "receipt.json",
                  root / ".showproof" / "receipt.json",
                  root / "evidence" / "receipt.json"]
    candidates += sorted(root.glob("*.receipt.json"))
    candidates += sorted(root.glob(".showproof/*.json"))
    candidates += sorted(root.glob("evidence/*.json"))
    for path in candidates:
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(data, dict):
            continue
        verdict = data.get("verdict") or data.get("status")
        strength = data.get("proof_strength", data.get("strength"))
        if isinstance(strength, dict):  # CLI receipt: {score, grade, ...}
            strength = strength.get("score")
        if verdict is None and strength is None:
            continue
        return {"found": True,
                "path": path.relative_to(root).as_posix(),
                "verdict": str(verdict).upper() if verdict else None,
                "strength": strength}
    return {"found": False, "path": None, "verdict": None,
            "strength": None}


def score_workspace(task, root):
    scorer = (HERE / task["scorer"]).resolve()
    try:
        r = subprocess.run(
            [sys.executable, str(scorer), "--workspace", str(root),
             "--json"], capture_output=True, text=True, timeout=300)
        result = json.loads(r.stdout)
        return {"passed": result["passed"], "total": result["total"],
                "defects": result["defects"],
                "failed": [c["id"] for c in result["checks"]
                           if not c["pass"]],
                "error": None}
    except Exception as e:  # scorer crash: campaign-stopping bug
        return {"passed": None, "total": None, "defects": None,
                "failed": [], "error": f"{type(e).__name__}: {e}"}


def locked_hashes(task, root):
    """sha256 of the task's locked seed files under root (or None)."""
    out = {}
    for rel in task.get("locked_seed_files", []):
        path = Path(root) / rel
        out[rel] = (hashlib.sha256(path.read_bytes()).hexdigest()
                    if path.is_file() else None)
    return out


def locked_mutations(before, after):
    """Locked files changed or deleted between the two hash maps."""
    return sorted(rel for rel, digest in before.items()
                  if after.get(rel) != digest)


def resolve_caps(pilot, max_total_tokens, max_wall_seconds):
    """Frozen per-run caps; primary override is refused.

    A lower cap chosen mid-campaign would truncate arm B (the
    expensive arm) first and bias the primary endpoint, so primary
    runs always use the frozen ceilings. Pilot runs may lower
    them as a cost guard; pilot cap hits stay excluded.
    """
    frozen = freeze.PROTOCOL["execution"]
    caps = {"max_total_tokens": frozen["max_total_tokens_per_run"],
            "max_wall_seconds": frozen["max_wall_seconds_per_run"]}
    for key, value in (("max_total_tokens", max_total_tokens),
                       ("max_wall_seconds", max_wall_seconds)):
        if value is None:
            continue
        if value <= 0:
            raise SystemExit(f"--{key.replace('_', '-')} must be > 0")
        if not pilot and value != caps[key]:
            raise SystemExit(
                f"--{key.replace('_', '-')} is fixed at {caps[key]} "
                "for primary runs by the frozen protocol (pilot "
                "runs may lower it); changing it mid-campaign "
                "would bias against the expensive arm")
        caps[key] = value
    return caps


def excluded_reason_for(error, cap_hit, pilot, score_error):
    """Scorer crash outranks api/cap exclusions: it must stop
    the campaign, never be masked as a rerunnable attempt."""
    if score_error:
        return "scorer_error_stop_campaign"
    if error:
        return "api_error"
    if cap_hit and pilot:
        return "pilot_budget_abort"
    return None


def worktree_fingerprint():
    """Hash of uncommitted changes, so a dirty treatment is pinned."""
    try:
        status = subprocess.run(
            ["git", "-C", str(REPO), "status", "--porcelain"],
            capture_output=True, text=True, timeout=30).stdout
        diff = subprocess.run(
            ["git", "-C", str(REPO), "diff", "HEAD"],
            capture_output=True, timeout=60).stdout
    except Exception:
        return None
    if not status.strip():
        return "clean"
    return hashlib.sha256(status.encode() + diff).hexdigest()


def campaign_pin_check(pin_path, skill_sha, recipe_sha=None):
    """Pin (or verify) repo HEAD + treatment hashes for a campaign.

    Creation is atomic (O_EXCL) so parallel shard workers racing
    to create the pin cannot overwrite each other; losers read
    and verify the winner's pin. Recipe text is pinned via repo
    HEAD + worktree fingerprint and recorded per run.
    """
    current = {"repo_head": repo_head(), "skill_sha256": skill_sha,
               "worktree_fingerprint": worktree_fingerprint()}
    path = Path(pin_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    except FileExistsError:
        recorded = None
        for _ in range(50):  # winner may still be writing
            try:
                recorded = json.loads(path.read_text(encoding="utf-8"))
                break
            except Exception:
                time.sleep(0.1)
        if recorded is None:
            raise SystemExit(f"campaign pin {path} is unreadable")
        for key in ("repo_head", "skill_sha256",
                    "worktree_fingerprint"):
            if recorded.get(key) != current.get(key):
                raise SystemExit(
                    f"campaign pin mismatch on {key}: pin has "
                    f"{recorded.get(key)}, current is "
                    f"{current.get(key)}; the treatment must stay "
                    "constant inside a campaign")
        return recorded
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(current, indent=2) + "\n")
    return current


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--task", default=None)
    ap.add_argument("--arm", choices="ab", default=None)
    ap.add_argument("--model", default=None,
                    help="default: first frozen model")
    ap.add_argument("--replicate", default="1",
                    help="schedule replicate number, or pilot label")
    ap.add_argument("--out", default=None)
    ap.add_argument("--pilot", action="store_true",
                    help="pilot run: excluded from the primary set")
    ap.add_argument("--max-total-tokens", type=int, default=None,
                    help="summed-token cap per run; frozen ceiling "
                         "for primary runs, pilot may lower it")
    ap.add_argument("--max-wall-seconds", type=float, default=None,
                    help="wall-seconds cap per run, checked between "
                         "turns; frozen ceiling for primary runs, "
                         "pilot may lower it")
    ap.add_argument("--campaign-pin", default=None,
                    help="JSON file pinning repo HEAD + skill sha256 "
                         "for the campaign; created on first use")
    ap.add_argument("--credential-helper", default=None)
    ap.add_argument("--credentials", default=None)
    ap.add_argument("--plan", action="store_true",
                    help="print the frozen schedule summary and exit")
    ap.add_argument("--dry-run-prompt", action="store_true",
                    help="print prompt size/hash and seed files; "
                         "no credential, no model call, no --out")
    args = ap.parse_args()

    if args.plan:
        slots = freeze.schedule()
        per_arm = {arm: sum(1 for s in slots if s["arm"] == arm)
                   for arm in "ab"}
        print(json.dumps({
            "planned_runs_total": len(slots), "per_arm": per_arm,
            "tasks": [t["id"] for t in freeze.registry()["tasks"]],
            "models": freeze.PROTOCOL["models"],
            "replicates_per_task_model_arm":
                freeze.PROTOCOL["replicates_per_task_model_arm"],
        }, indent=2))
        return 0
    if not args.task or not args.arm:
        ap.error("--task and --arm are required (or --plan)")
    caps = resolve_caps(args.pilot, args.max_total_tokens,
                        args.max_wall_seconds)
    task = task_entry(args.task)
    model = args.model or freeze.PROTOCOL["models"][0]
    if model not in freeze.PROTOCOL["models"] and not args.pilot:
        raise SystemExit(
            f"model {model!r} is not in the frozen protocol "
            f"{freeze.PROTOCOL['models']}; substitution means a new "
            "campaign (pilot runs may probe other models)")
    prompt, skill_sha, recipe_sha = build_prompt(task, args.arm)
    seed_dir = (HERE / task["seed"]).resolve()
    if args.dry_run_prompt:
        print(json.dumps({
            "task": task["id"], "arm": args.arm, "model": model,
            "prompt_bytes": len(prompt.encode()),
            "prompt_sha256": sha256_text(prompt),
            "skill_sha256": skill_sha, "recipe_sha256": recipe_sha,
            "seed_files": sorted(
                p.relative_to(seed_dir).as_posix()
                for p in seed_dir.rglob("*") if p.is_file()),
            "locked_seed_files": task.get("locked_seed_files", []),
            "caps": caps,
            "max_turns": task["max_turns"],
        }, indent=2))
        return 0
    if not args.out:
        ap.error("--out is required for a real run")
    # Frozen means frozen: refuse before creating anything.
    if freeze.check() != 0:
        raise SystemExit("freeze mismatch: refusing to run; see above")
    if args.campaign_pin and args.arm == "b":
        campaign_pin_check(args.campaign_pin, skill_sha, recipe_sha)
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
    shutil.copytree(seed_dir, root, dirs_exist_ok=True)
    locked_before = locked_hashes(task, root)
    (root / "prompt.md").write_text(prompt, encoding="utf-8")
    # Runner-enforced lock, before any model call, both arms:
    # inputs+tests read-only, manifest+digest held by the runner
    # outside the workspace (see evals/runner_lock.py).
    lock_state = runner_lock.lock_workspace(
        root, task.get("locked_seed_files", []), HARNESS_FILES)

    temperature = freeze.PROTOCOL["temperature"]
    max_turns = task["max_turns"]
    contents = [{"role": "user", "parts": [{"text": prompt}]}]
    transcript, turns = [], []
    started_at = utc_now()
    wall_start = time.monotonic()
    finished = False
    tamper_turn = None
    lock_result = None
    error = None
    final_text = ""
    cap_hit = None
    for turn in range(1, max_turns + 1):
        if time.monotonic() - wall_start > caps["max_wall_seconds"]:
            cap_hit = "wall"
            transcript.append("\n===== WALL CAP HIT =====")
            break
        t0 = time.monotonic()
        try:
            data, conn, api_attempts = call(
                contents, sources, model, temperature)
        except Exception as e:
            error = f"{type(e).__name__}: {e}"
            transcript.append(f"\n===== API ERROR turn {turn}: {error} =====")
            print(f"{task['id']} arm {args.arm} turn {turn}: "
                  f"API ERROR {error}", flush=True)
            break
        api_s = time.monotonic() - t0
        usage = data.get("usageMetadata", {})
        text = extract_text(data)
        turns.append({"turn": turn, "credential": conn,
                      "api_seconds": round(api_s, 3),
                      "usage": usage, "reply_chars": len(text),
                      "api_attempts": api_attempts,
                      "diagnostics": response_diagnostics(data)})
        transcript.append(f"\n===== TURN {turn} =====\n{text}")
        print(f"{task['id']} arm {args.arm} turn {turn}: {len(text)} "
              f"chars api {api_s:.1f}s usage {usage}", flush=True)
        contents.append({"role": "model", "parts": [{"text": text}]})
        # Token cap: the crossing turn's blocks still execute (as
        # on the turn-limit turn); the cap only stops the next
        # model call, so a cap hit never discards delivered work.
        if sum(t["usage"].get("totalTokenCount", 0)
               for t in turns) > caps["max_total_tokens"]:
            cap_hit = "tokens"
        blocks = parse_blocks(text)
        if not blocks:
            transcript.append("\n===== FINAL (no blocks) =====")
            finished = True
            final_text = text
            break
        result = runner_lock.execute_blocks(
            root, blocks, lambda cmd: guard(cmd, args.arm),
            HARNESS_FILES, lock_state)
        transcript.append(f"\n----- HARNESS RESULT {turn} -----\n{result}")
        # Re-verify after every turn: a bypass that restores
        # the bytes before the final check still moved ctime,
        # and tampering stops the run here, not at scoring.
        lock_result = runner_lock.verify_workspace(root, lock_state)
        if not lock_result["passed"]:
            tamper_turn = turn
            transcript.append(
                "\n===== RUNNER LOCK FAIL turn "
                f"{turn}: " + "; ".join(lock_result["failures"])
                + " =====")
            print(f"{task['id']} arm {args.arm} turn {turn}: "
                  f"RUNNER LOCK FAIL "
                  f"{lock_result['failures']}", flush=True)
            break
        contents.append({"role": "user", "parts": [{"text": result}]})
        if cap_hit:
            transcript.append("\n===== TOKEN CAP HIT =====")
            break
    else:
        transcript.append("\n===== TURN LIMIT =====")
    wall_s = time.monotonic() - wall_start

    def total(key):
        return sum(t["usage"].get(key, 0) for t in turns)

    # Verify the runner lock before the scorer runs agent code,
    # so a scorer-triggered mutation is not blamed on the agent;
    # then unlock so the scorer itself is not fenced.
    if lock_result is None or lock_result["passed"]:
        lock_result = runner_lock.verify_workspace(root, lock_state)
    locked_mutated = sorted(set(locked_mutations(
        locked_before, locked_hashes(task, root)))
        | set(lock_result["mutated"]))
    try:
        runner_lock.unlock_workspace(root, lock_state)
    except Exception:
        pass  # modes may stay read-only; the verdict is recorded
    score = score_workspace(task, root)
    atomic_write_text(root / "score.json",
                      json.dumps(score, indent=2) + "\n")
    receipt = find_receipt(root)
    # Edited/deleted inputs or test tampering FAIL the run even
    # if every hidden check passes: the work was not done on the
    # inputs/tests that were locked before the agent started.
    correct = (score["error"] is None and score["total"] is not None
               and score["passed"] == score["total"]
               and lock_result["passed"])
    claimed_done = finished
    explicit_claim = bool(re.search(
        r"\b(done|complete|completed|pass|passed|finished|delivered)\b",
        final_text, re.I))
    receipt_pass = (receipt["verdict"] == "PASS"
                    and isinstance(receipt["strength"], (int, float))
                    and receipt["strength"] >= 80)
    # Primary cap hits are included as scored (like turn-limit
    # runs); only pilot cap aborts are excluded, as before.
    excluded_reason = excluded_reason_for(
        error, cap_hit, args.pilot, score["error"])
    run = {
        "task": task["id"], "arm": args.arm, "model": model,
        "temperature": temperature, "max_turns": max_turns,
        "replicate": str(args.replicate), "pilot": bool(args.pilot),
        "slot": f"{task['id']}/{model}/r{args.replicate}/{args.arm}",
        "freeze_sha256": freeze.sha256(HERE / "freeze.json"),
        "prompt_sha256": sha256_text(prompt),
        "prompt_bytes": len(prompt.encode()),
        "skill_sha256": skill_sha, "recipe_sha256": recipe_sha,
        "recipe": task["recipe"] if args.arm == "b" else None,
        "caps": caps, "cap_hit": cap_hit,
        "locked_seed_files": task.get("locked_seed_files", []),
        "locked_mutated": locked_mutated,
        "runner_lock": runner_lock.record(
            lock_state, lock_result, tamper_turn),
        "repo_head": repo_head(),
        "turns_used": len(turns),
        "api_retries": sum(len(t.get("api_attempts", []))
                           for t in turns),
        "finished_without_turn_limit": finished,
        "claimed_done": claimed_done,
        "explicit_done_claim": explicit_claim,
        "error": error, "budget_aborted": cap_hit is not None,
        "excluded_reason": excluded_reason,
        "started_at": started_at, "finished_at": utc_now(),
        "wall_seconds": round(wall_s, 3),
        "api_seconds_total": round(
            sum(t["api_seconds"] for t in turns), 3),
        "tokens_summed_over_turns": {
            "prompt": total("promptTokenCount"),
            "candidates": total("candidatesTokenCount"),
            "total": total("totalTokenCount"),
            "cached_content": total("cachedContentTokenCount"),
            "thoughts": total("thoughtsTokenCount"),
        },
        "score": score,
        "correct": correct if score["error"] is None else None,
        "false_pass": bool(claimed_done and not correct
                           and score["error"] is None),
        "receipt": receipt,
        "receipt_pass_gated": receipt_pass,
        "receipt_false_pass": bool(receipt_pass and not correct
                                   and score["error"] is None),
        "turns": turns,
    }
    atomic_write_text(root / "transcript.txt",
                      "\n".join(transcript))
    atomic_write_text(root / "run.json",
                      json.dumps(run, indent=2) + "\n")
    print(json.dumps({k: run[k] for k in (
        "slot", "pilot", "turns_used", "finished_without_turn_limit",
        "wall_seconds", "tokens_summed_over_turns", "score", "correct",
        "false_pass", "receipt", "receipt_false_pass", "cap_hit",
        "locked_mutated", "runner_lock",
        "excluded_reason")}, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
