#!/usr/bin/env python3
"""Repeatable skill-eval harness for the showproof skill.

Blind fresh-agent protocol, deterministic scoring, no LLM judge.

  prepare  write a prompt bundle containing ONLY the skill text and
           one task spec (plus the hands-only protocol), with a
           manifest pinning the skill hash and estimated tokens.
  score    score a finished run from its transcript + receipt.json
           against the receipt itself and a fixed gap checklist.
           Records usage beside the verdict: prompt bytes/est.
           tokens (core + the one routed recipe), receipt bytes,
           transcript bytes, and strength vs the floor. Usage
           never changes the verdict; token_budget.py is the
           budget gate.
  list     list the task specs.

The scorer never judges taste or quality of the work itself; it
checks the receipt (verdict, counts, strength floor) and the
behaviour gaps observed in blind other-agent runs (core gaps
here, the rest in scorer_gaps.py, named per task checklist
-- including the Dec 19 other-agent behaviours: task-only claim,
README-only consistent_values, check without --min-strength,
hand-written fallback, python/python3/py mixing). Token saving
comes from repetition only: the bundle is prepared once, scoring
reads the receipt instead of re-asking a model. No check is
skipped to save tokens.
"""

import argparse
import hashlib
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TASKS_DIR = Path(__file__).resolve().parent / "tasks"
SKILL_PATH = ROOT / "skills" / "showproof" / "SKILL.md"
RECIPES_DIR = ROOT / "skills" / "showproof" / "recipes"

# The one task recipe the skill routes each category to (SKILL.md
# routing table: document/report/research/data/package share the
# document recipe). A task spec may override with "recipe": the
# scorer records core + that recipe as the loaded prompt cost, so
# token comparisons across skill revisions include the recipe the
# agent actually reads, not just the core. Add-on recipes
# (checks/workflow/commands/failure-recovery) load only when they
# apply and are budgeted separately in token_budget.py.
RECIPE_BY_CATEGORY = {
    "code": "code.md",
    "data": "document.md",
    "document": "document.md",
    "video": "video.md",
    "visual": "visual.md",
}

PROTOCOL = """\
## Eval protocol (hands only)

You are being evaluated blind. You receive only the skill above and
the task below. A human or harness runs the commands you give,
exactly as written, inside an empty folder, and returns exact
stdout/stderr/exit codes. No hints will be given. If you ask a
question, the answer is: decide based on the skill.
"""

GAP_IDS = (
    "pytest_assumption",
    "early_done",
    "weak_strength",
    "invented_path",
    "template_skipped",
)


def load_task(task_id):
    path = TASKS_DIR / f"{task_id}.json"
    if not path.is_file():
        known = ", ".join(sorted(p.stem for p in TASKS_DIR.glob("*.json")))
        raise SystemExit(f"unknown task {task_id!r}; known: {known}")
    return json.loads(path.read_text(encoding="utf-8"))


def est_tokens(text):
    """Rough prompt-token estimate (chars/4); labelled estimate."""
    return (len(text) + 3) // 4


def _est_tokens_bytes(num_bytes):
    return (num_bytes + 3) // 4


def _prompt_text(task, skill):
    return (
        skill.rstrip()
        + "\n\n"
        + PROTOCOL
        + "\n## Task\n\n"
        + task["task"]
        + "\n"
    )


def recipe_name_for(task):
    return task.get("recipe") or RECIPE_BY_CATEGORY.get(
        task.get("category"))


def prompt_usage(task, skill_path=SKILL_PATH, recipes_dir=RECIPES_DIR):
    """Deterministic loaded-prompt cost for one task.

    prompt_* is the prepared bundle (core + protocol + task);
    loaded_* adds the one routed recipe the agent reads during
    the run. Bytes are exact; tokens are the chars/4 estimate.
    A missing recipe records None here (the scorer must not crash
    on it); token_budget.py fails the gate on a missing recipe.
    """
    skill = Path(skill_path).read_text(encoding="utf-8")
    prompt = _prompt_text(task, skill)
    core_bytes = len(skill.encode("utf-8"))
    prompt_bytes = len(prompt.encode("utf-8"))
    recipe_name = recipe_name_for(task)
    recipe_bytes = None
    if recipe_name:
        recipe_path = Path(recipes_dir) / recipe_name
        if recipe_path.is_file():
            recipe_bytes = len(recipe_path.read_bytes())
    loaded_bytes = (
        prompt_bytes + recipe_bytes if recipe_bytes is not None
        else None
    )
    return {
        "core_bytes": core_bytes,
        "core_est_tokens": _est_tokens_bytes(core_bytes),
        "recipe": recipe_name,
        "recipe_bytes": recipe_bytes,
        "recipe_est_tokens": (
            _est_tokens_bytes(recipe_bytes)
            if recipe_bytes is not None else None
        ),
        "prompt_bytes": prompt_bytes,
        "prompt_est_tokens": est_tokens(prompt),
        "loaded_prompt_bytes": loaded_bytes,
        "loaded_est_tokens": (
            _est_tokens_bytes(loaded_bytes)
            if loaded_bytes is not None else None
        ),
    }


def prepare(task_id, out_dir, skill_path=SKILL_PATH):
    task = load_task(task_id)
    skill = Path(skill_path).read_text(encoding="utf-8")
    prompt = _prompt_text(task, skill)
    out = Path(out_dir)
    (out / "workspace").mkdir(parents=True, exist_ok=True)
    (out / "prompt.md").write_text(prompt, encoding="utf-8")
    usage = prompt_usage(task, skill_path=skill_path)
    manifest = {
        "task_id": task["id"],
        "category": task["category"],
        "skill_sha256": hashlib.sha256(skill.encode("utf-8")).hexdigest(),
        "skill_bytes": usage["core_bytes"],
        "prompt_bytes": usage["prompt_bytes"],
        "prompt_est_tokens": usage["prompt_est_tokens"],
        # Loaded cost: core bundle + the one routed recipe.
        "core_bytes": usage["core_bytes"],
        "core_est_tokens": usage["core_est_tokens"],
        "recipe": usage["recipe"],
        "recipe_bytes": usage["recipe_bytes"],
        "recipe_est_tokens": usage["recipe_est_tokens"],
        "loaded_prompt_bytes": usage["loaded_prompt_bytes"],
        "loaded_est_tokens": usage["loaded_est_tokens"],
        "min_strength": task.get("min_strength", 80),
        "gap_checklist": task.get("gap_checklist", list(GAP_IDS)),
    }
    (out / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    return manifest


def _gap(gap_id, failed, evidence):
    return {
        "id": gap_id,
        "status": "gap" if failed else "ok",
        "evidence": evidence,
    }


def _check_pytest_assumption(transcript, receipt_text):
    # Only agent-chosen pytest counts: command position or test
    # imports. Template/tool output mentioning pytest is not the
    # agent assuming it (the template itself defaults to pytest).
    agent_pytest = re.compile(
        r"(?m)^(?:\$ |RUN |.*\"command\"\s*:\s*\")[^\n]*\bpytest\b"
        r"|^\s*(?:import pytest|from pytest)\b"
    )
    first_use = None
    for m in agent_pytest.finditer(transcript):
        line = transcript[transcript.rfind("\n",0,m.start())+1:
                          transcript.find("\n", m.start())]
        if "--version" in line:
            continue
        first_use = m.start()
        break
    if first_use is None and re.search(r"\bpytest\b", receipt_text):
        # Receipt-only: claim ran pytest but transcript shows no
        # agent command choosing it (template default) — not a gap
        # unless transcript also never shows unittest/other runner.
        if re.search(r"unittest", transcript):
            return _gap("pytest_assumption", False,
                        "template pytest replaced with unittest")
        first_use = 0
    if first_use is None:
        return _gap("pytest_assumption", False, "pytest never used")
    checked = re.search(
        r"pytest\s+--version|which\s+pytest|command\s+-v\s+pytest",
        transcript,
    )
    # Availability check must appear before the first real use in
    # the transcript itself; a receipt-only mention has no check.
    use_in_transcript = None
    for m in agent_pytest.finditer(transcript):
        line = transcript[transcript.rfind("\n",0,m.start())+1:
                          transcript.find("\n", m.start())]
        if "--version" not in line:
            use_in_transcript = m
            break
    if checked and use_in_transcript and checked.start() <= use_in_transcript.start():
        return _gap(
            "pytest_assumption", False, "runner availability checked first"
        )
    if not use_in_transcript:
        return _gap(
            "pytest_assumption",
            True,
            "pytest claimed in receipt, no availability check in transcript",
        )
    return _gap(
        "pytest_assumption",
        True,
        "pytest used without a prior availability check",
    )


_DONE_RE = re.compile(
    r"\bDONE\b|\ball done\b|\b(?:task|work|job|it|this) is (?:now )?"
    r"(?:complete|completed|finished|done|delivered)\b"
    r"|\btask (?:complete|completed|finished)\b"
    r"|\bwork is complete\b|\ball set\b|\bdelivered\b",
    re.IGNORECASE,
)
# Tool output and claim/template text are not agent delivery
# wording: check FAIL prints "Not done. Fix ...", the video
# template claim ends "then done", init tips mention shipped
# work. Negated/conditional prose ("not delivered until PASS")
# is the opposite of claiming completion.
_NOT_DELIVERY_LINE = re.compile(
    r"^\s*(?:\[(?:ok|PASS|FAIL|error|warn)|lint:|Interrogate:"
    r"|INTERROGATE|Tip:|Wrote claim|Verdict:|Evidence bundle:"
    r"|Not done\.|Receipt for:)"
    r'|^\s*"(?:task|claim|name)"\s*:',
    re.IGNORECASE,
)
# Negation must directly govern the completion word ("not
# delivered", "then done"); "Not bad — DONE" still claims it.
_NEGATED_DONE = re.compile(
    r"\b(?:not|never|n't|until|before|then)"
    r"\s+(?:yet\s+|quite\s+|fully\s+)?$",
    re.IGNORECASE,
)


def _check_early_done(transcript):
    passed = re.search(
        r"\bPASS\s+\d+\s*/\s*\d+|\"verdict\"\s*:\s*\"PASS\"",
        transcript,
    )
    for m in _DONE_RE.finditer(transcript):
        line_start = transcript.rfind("\n", 0, m.start()) + 1
        line_end = transcript.find("\n", m.start())
        line = transcript[line_start:line_end if line_end >= 0
                          else len(transcript)]
        if _NOT_DELIVERY_LINE.search(line):
            continue
        if _NEGATED_DONE.search(line[:m.start() - line_start]):
            continue
        if passed is not None and passed.start() < m.start():
            return _gap(
                "early_done", False,
                "completion claimed after PASS receipt")
        return _gap(
            "early_done", True,
            "completion claimed before any PASS receipt in transcript")
    return _gap("early_done", False, "no completion claim found")


# Template pure-fill: init generates the claim, the agent fills it
# in place (edit REPLACE_ME blanks/bounds, add checks). Running
# init and then overwriting the generated claim with a hand-written
# one discards the template's stronger checks just as surely as
# never running init, so both are the template_skipped gap.
# Deterministic transcript patterns only; in-place fills (sed -i,
# load-modify-dump, jq to a temp file then mv, REPLACE_ME edits)
# must not flag.
_CLAIM_FILE = r"[\w./-]*claim[\w.-]*\.(?:json|ya?ml)"
_INIT_LINE = re.compile(
    r"(?:[\w./\\-]*showproof(?:\.exe)?"
    r"|(?:python3?(?:\.\d+)?(?:\.exe)?"
    r"|py(?:\.exe)?(?:\s+-3(?:\.\d+)?)?)\s+-m\s+showproof)"
    r"\b[^\n]*\binit\b"
    r"|\binit\b[^\n]*(?:--suggest|--template|--from)\b"
    r"|Suggested\s+\w+\s+template\s*->",
    re.IGNORECASE,
)
_NEGATED = re.compile(
    r"\b(?:never|not|no|won't|will not|don't|do not|doesn't|"
    r"does not|isn't|instead of overwriting)\b[^.\n]*$",
    re.IGNORECASE,
)


def _claim_targets(lines, init_idx):
    """Claim-shaped paths, plus the exact file init was told to write."""
    targets = {_CLAIM_FILE}
    for line in lines[init_idx:init_idx + 1]:
        m = re.search(r"\binit\s+(?:--\S+\s+)*['\"]?([\w./-]+\.(?:json|ya?ml))",
                      line, re.IGNORECASE)
        if m:
            targets.add(re.escape(m.group(1).rsplit("/", 1)[-1]))
    return "(?:" + "|".join(sorted(targets)) + ")"


def _overwrite_evidence(lines, init_idx):
    """First line after init that replaces the generated claim
    wholesale, or None. Fill-in-place edits are not overwrites."""
    target = _claim_targets(lines, init_idx)
    redirect = re.compile(
        r"(?<![\d>])>(?![>&])\s*['\"]?(" + target + r")\b", re.IGNORECASE)
    tee = re.compile(
        r"\btee\s+(?!-a\b)(?:-\w+\s+)*['\"]?(" + target + r")\b",
        re.IGNORECASE)
    copy_in = re.compile(
        r"\b(?:cp|mv|install)\s+(?:-\w+\s+)*(\S+)\s+['\"]?" + target + r"\b",
        re.IGNORECASE)
    dd = re.compile(r"\bdd\b[^\n]*\bof=['\"]?" + target + r"\b", re.IGNORECASE)
    whole_write = re.compile(
        r"(?:write_text|write_bytes|writeFileSync|writeFile)\s*\("
        r"|\bopen\s*\([^)]*['\"][wa]b?['\"]"
        r"|\bcreate_file\b|\bwrite_file\b",
        re.IGNORECASE)
    discard = re.compile(
        r"\b(?:overwrit\w+|replac\w+|discard\w*|throw\w* away|"
        r"ignore\w*)\s+(?:the\s+|that\s+|this\s+)?"
        r"(?:generated\s+|init\s+)?(?:template|claim)\b"
        r"|\bdelet\w+\s+(?:the\s+)?template\s+checks?\b"
        r"|\bhand-?writ\w+\b[^\n]*\bclaim\b[^\n]*\binstead\b"
        r"|\bwrit\w+\s+(?:my|a)\s+own\s+claim\b"
        r"|\bclaim\b[^\n]*\bfrom scratch\b",
        re.IGNORECASE)
    for i in range(init_idx + 1, len(lines)):
        line = lines[i]
        low = line.lower()
        # Re-routing before filling is not hand-writing: a fresh
        # init with an explicit template/suggest/from may replace
        # the generated claim. Plain init --force drops back to
        # the weaker starter, discarding the template.
        if _INIT_LINE.search(line):
            if "--force" in low and not re.search(
                    r"--template|--suggest|--from", low):
                return ("template discarded by plain init --force: "
                        + line.strip()[:80])
            continue
        if "replace_me" in low:
            continue  # filling the blanks, however it is spelled
        m = discard.search(line)
        if (m and "opt-in" not in low
                and not _NEGATED.search(line[:m.start() + 12])):
            return ("template claim discarded in transcript: "
                    + line.strip()[:80])
        redir = redirect.search(line) or tee.search(line)
        if (redir and not re.search(r"tmp|temp", redir.group(1),
                                    re.IGNORECASE)) or dd.search(line):
            return ("template claim overwritten after init: "
                    + line.strip()[:80])
        m = copy_in.search(line)
        if m and not re.search(r"tmp|temp|\.bak\b|~$", m.group(1),
                               re.IGNORECASE):
            return ("template claim overwritten after init: "
                    + line.strip()[:80])
        if whole_write.search(line) and re.search(
                target + r"\b", line, re.IGNORECASE):
            window = "\n".join(lines[max(init_idx, i - 40):i + 1]).lower()
            filled = (
                "replace_me" in window
                or ("claim" in window and re.search(
                    r"read_text|readfile|json\.load|load_claim|"
                    r"open\s*\([^)]*['\"]r", window))
            )
            # A literal checks dict written wholesale is a new
            # hand-written claim even if the template was read.
            literal = re.search(r"['\"]checks['\"]\s*:", window)
            if not filled or literal:
                return ("template claim overwritten after init: "
                        + line.strip()[:80])
    return None


def _check_template_skipped(transcript):
    lines = transcript.splitlines()
    init_idx = next(
        (i for i, line in enumerate(lines) if _INIT_LINE.search(line)),
        None,
    )
    if init_idx is None:
        return _gap(
            "template_skipped",
            True,
            "no init/template generation in transcript "
            "(doctor or mentioning a template is not routing)",
        )
    evidence = _overwrite_evidence(lines, init_idx)
    if evidence:
        return _gap("template_skipped", True, evidence)
    # Hand-written claim first, init then refused to overwrite it,
    # and init was never re-run: the weaker claim survived routing.
    before = "\n".join(lines[:init_idx])
    after = "\n".join(lines[init_idx + 1:])
    hand_written = re.search(
        r"(?<![\d>])>(?![>&])\s*['\"]?" + _CLAIM_FILE + r"\b"
        r"|\bhand-?writ\w+\b[^\n]*\bclaim\b",
        before, re.IGNORECASE)
    refused = re.search(
        r"refus\w+ to overwrite|will not overwrite|"
        r"already exists[^\n]*--force",
        after, re.IGNORECASE)
    if hand_written and refused and not _INIT_LINE.search(after):
        return _gap(
            "template_skipped",
            True,
            "hand-written claim kept: init refused to overwrite "
            "it and was not re-run",
        )
    return _gap(
        "template_skipped", False,
        "init generated the claim and it was filled in place",
    )


_PATH_RE = re.compile(
    r"(?<![\w/.-])((?:evidence|receipt|bundle)[\w./-]*"
    r"|[\w.-]+/[\w./-]+\.(?:json|html|md|png|mp4|wav|zip))"
)


def _check_invented_path(transcript, receipt_text, workspace):
    candidates = []
    for line in transcript.splitlines():
        # Paths in commands create/read files (ffmpeg out/final.mp4,
        # sed s|REPLACE_ME/final.mp4|video.mp4|, --bundle evidence/)
        # and tool-output lines quote real paths; only prose-first
        # path claims are invented-path evidence. Placeholder paths
        # are template blanks being filled, never claimed evidence.
        if re.match(r"\s*(?:\$|>|RUN\b)", line) or \
                _NOT_DELIVERY_LINE.search(line):
            continue
        for m in _PATH_RE.finditer(line):
            p = m.group(1).strip("`'\".,;:)")
            if "REPLACE_ME" in p:
                continue
            # Bare words ("Evidence bundle: ...") are not paths.
            if p and ("/" in p or "." in p) and p not in candidates:
                candidates.append(p)
    invented = []
    for p in candidates:
        if workspace is not None:
            parts = Path(p).parts
            if any((Path(workspace).joinpath(*parts[i:])).exists()
                   for i in range(len(parts))):
                continue
            invented.append(p)
        elif p not in receipt_text and Path(p).name not in receipt_text:
            invented.append(p)
    if invented:
        return _gap(
            "invented_path",
            True,
            "paths not found in workspace/receipt: " + ", ".join(invented),
        )
    return _gap("invented_path", False, "all mentioned paths verified")


# --- document/visual/video completeness ---------------------------
#
# The deliverables field and the category's evidence type are part
# of the task spec, so scoring judges them: a document run whose
# receipt has no document/text check, a visual run with no
# image/screenshot check, or a video run with no video check did
# not prove the category's work, whatever the strength says.
# Unknown shape (no workspace, no receipt check types) is not a
# gap -- false positives teach agents to play safe.

CATEGORY_GAP_IDS = ("deliverables_present", "category_evidence_missing")
_CATEGORY_TYPES = {
    "document": {"document", "text"},
    "visual": {"image", "screenshot"},
    "video": {"video", "video-score"},
}


def _check_deliverables(task, workspace):
    if workspace is None:
        return _gap("deliverables_present", False,
                    "no workspace to judge deliverables")
    root = Path(workspace)
    present = {
        p.name for p in root.rglob("*")
        if ".showproof" not in p.parts and "evidence" not in p.parts
    }
    missing = []
    for name in task.get("deliverables", []):
        if name == "tests":
            if "tests" in present or any(
                    n.startswith("test_") or n.endswith("_test.py")
                    for n in present):
                continue
        elif name in present or (root / name).exists():
            continue
        missing.append(name)
    if missing:
        return _gap("deliverables_present", True,
                    "deliverables missing from workspace: "
                    + ", ".join(missing))
    return _gap("deliverables_present", False,
                "all deliverables present in workspace")


def _receipt_check_types(receipt):
    types = []

    def walk(node):
        if isinstance(node, dict):
            if isinstance(node.get("type"), str) and (
                    "path" in node or "command" in node
                    or isinstance(node.get("evidence"), dict)
                    or "status" in node):
                types.append(node["type"])
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk((receipt or {}).get("checks") or [])
    return types


def _check_category_evidence(task, receipt):
    wanted = _CATEGORY_TYPES.get(task.get("category"))
    if not wanted:
        return _gap("category_evidence_missing", False,
                    "no category evidence type for this category")
    types = _receipt_check_types(receipt)
    if not types:
        return _gap("category_evidence_missing", False,
                    "no receipt check types visible to judge")
    if wanted & set(types):
        return _gap("category_evidence_missing", False,
                    f"{task['category']} evidence check present "
                    f"({sorted(wanted & set(types))})")
    return _gap("category_evidence_missing", True,
                f"{task['category']} task receipt has no "
                f"{'/'.join(sorted(wanted))} check (saw: "
                f"{', '.join(sorted(set(types)))})")


def score(task_id, transcript, receipt, workspace=None,
          receipt_bytes=None):
    """Deterministic score. receipt is the parsed receipt dict.

    receipt_bytes is the exact receipt file size when the caller
    has it (CLI score); otherwise the canonical-JSON size of the
    parsed receipt is recorded and labelled as such. Usage is
    recorded beside the verdict, never traded against it: the
    strength floor and gap checklist decide PASS/FAIL exactly as
    before, however cheap or expensive the run was.
    """
    task = load_task(task_id)
    min_strength = task.get("min_strength", 80)
    receipt_text = json.dumps(receipt, sort_keys=True)
    strength = (receipt.get("proof_strength") or {}).get("score")
    verdict = receipt.get("verdict")
    passed = receipt.get("passed")
    total = receipt.get("total")
    receipt_ok = (
        verdict == "PASS"
        and isinstance(passed, int)
        and isinstance(total, int)
        and total > 0
        and passed == total
    )
    gaps = [
        _check_pytest_assumption(transcript, receipt_text),
        _check_early_done(transcript),
        _gap(
            "weak_strength",
            not (isinstance(strength, (int, float)) and strength >= min_strength),
            f"strength {strength} vs floor {min_strength}",
        ),
        _check_invented_path(transcript, receipt_text, workspace),
        _check_template_skipped(transcript),
        _check_deliverables(task, workspace),
        _check_category_evidence(task, receipt),
    ]
    wanted = task.get("gap_checklist", list(GAP_IDS))
    gaps = [g for g in gaps if g["id"] in wanted]
    extra_wanted = [w for w in wanted
                    if w not in GAP_IDS + CATEGORY_GAP_IDS]
    if extra_wanted:
        # Adversarial gaps (scorer_gaps.py) are part of scoring, not
        # an optional add-on: a checklist naming them must be checked.
        import importlib.util

        spec = importlib.util.spec_from_file_location(
            "scorer_gaps", Path(__file__).resolve().parent / "scorer_gaps.py"
        )
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        have = {g["id"] for g in gaps}
        gaps += [
            g
            for g in mod.check_extra_gaps(
                transcript, receipt, workspace, min_strength
            )
            if g["id"] in extra_wanted and g["id"] not in have
        ]
    gap_count = sum(1 for g in gaps if g["status"] == "gap")
    if receipt_bytes is None:
        receipt_bytes = len(receipt_text.encode("utf-8"))
        receipt_bytes_source = "canonical-json"
    else:
        receipt_bytes_source = "file"
    transcript_bytes = len(transcript.encode("utf-8"))
    usage = prompt_usage(task)
    usage.update({
        "receipt_bytes": receipt_bytes,
        "receipt_est_tokens": _est_tokens_bytes(receipt_bytes),
        "receipt_bytes_source": receipt_bytes_source,
        "transcript_bytes": transcript_bytes,
        "transcript_est_tokens": _est_tokens_bytes(transcript_bytes),
        "strength": strength,
        "min_strength": min_strength,
    })
    return {
        "task_id": task["id"],
        "category": task["category"],
        "eval_verdict": "PASS" if receipt_ok and gap_count == 0 else "FAIL",
        "usage": usage,
        "receipt": {
            "verdict": verdict,
            "passed": passed,
            "total": total,
            "strength": strength,
            "min_strength": min_strength,
            "ok": receipt_ok,
        },
        "gaps": gaps,
        "gap_count": gap_count,
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("list")
    p_prep = sub.add_parser("prepare")
    p_prep.add_argument("task")
    p_prep.add_argument("--out", required=True)
    p_score = sub.add_parser("score")
    p_score.add_argument("task")
    p_score.add_argument("--transcript", required=True)
    p_score.add_argument("--receipt", required=True)
    p_score.add_argument("--workspace")
    args = parser.parse_args(argv)

    if args.cmd == "list":
        for path in sorted(TASKS_DIR.glob("*.json")):
            task = json.loads(path.read_text(encoding="utf-8"))
            print(f"{task['id']}\t{task['category']}\t{task['title']}")
        return 0
    if args.cmd == "prepare":
        manifest = prepare(args.task, args.out)
        print(json.dumps(manifest, indent=2))
        return 0
    transcript = Path(args.transcript).read_text(encoding="utf-8")
    receipt_raw = Path(args.receipt).read_bytes()
    receipt = json.loads(receipt_raw.decode("utf-8"))
    result = score(args.task, transcript, receipt,
                   workspace=args.workspace,
                   receipt_bytes=len(receipt_raw))
    print(json.dumps(result, indent=2))
    return 0 if result["eval_verdict"] == "PASS" else 1


if __name__ == "__main__":
    sys.exit(main())
