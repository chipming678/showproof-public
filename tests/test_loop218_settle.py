"""Loop-218 settle: init/scaffold format-char verdicts + sweep.

Settled (test-wrong, code right):

- test_loop144's zero-width REPLACE_ME rode in --task. Claim
  metadata rejects bidi/invisible format controls by contract
  (docs/claim-format.md: task/name are printed in verdicts and
  must not forge verdict lines; ZWNJ/ZWJ and Arabic format
  signs stay legal), and claim/scaffold/cli enforce one set.
  Scaffold refusing the task is correct; the cap/lint half is
  now pinned through a needle, where the spelling can ride.
- test_loop103's git-tip "outside a repo" case assumed
  tmp_path is outside any repo; with the basetemp inside one
  the tip is correct. The test now hides ancestor .git.

Proven defects fixed in this round:

- Legal Arabic format signs split the placeholder past every
  guard: "REPLACE\\u0600ME" in --task scored 73 lint-clean
  (strength's fold dropped only ZWSP/ZWNJ/ZWJ/BOM/soft-hyphen),
  and in an artifact it scaffolded a PASS (checks' invisible
  set lacked every remaining Cf character, so the gate needle
  never matched). Fold and search normalization now strip all
  Cf + default-ignorable fillers; honest ZWNJ/ZWJ/Arabic text
  in a task stays legal and uncapped.
- The scaffold placeholder gate listed only exact spellings
  while strength caps and the pinning detector refuse the
  respellings: replace_me, REPLACEME, REPLACE__ME,
  REPLACE.ME, replace--me, "REPLACE  ME", todo/ToDo, tbd and
  LOREM IPSUM artifacts all scaffolded PASSes on the filler.
  The gate now lists the variants (not_contains matching is
  case-sensitive by contract; list the variants).
- An invisible-split secret ("sk-\\u200clive-...",
  "sk-\\u0600live-...") was pinned as a document needle and
  accepted in --task; scaffold's secret scan now retests with
  format/invisible characters removed.
- `init --task` over the 4096 metadata cap: scaffold mode
  refused, template/default modes wrote a claim every later
  command rejected. All modes refuse before writing.

Swept sound (pinned below): git tip for worktree .git file /
default / scaffold, no tip with a git check; template task
placeholder caps at 49; recount parity (csv/jsonl/zip
gut-and-pad FAIL); filename format chars cleaned from claim
text while the path still proves; anchors demo 98, junk 100,
templates 91/100/95/91/80/87, raw cap 49.

Run: pytest tests/test_loop218_settle.py
"""
import json
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_checks
from showproof.claim import Claim, ClaimError, parse_claim
from showproof.cli import main as cli_main
from showproof.explain import lint_claim
from showproof.scaffold import ScaffoldError, scaffold_from_artifact
from showproof.strength import proof_strength
from showproof.templates import TEMPLATE_NAMES, get_template

ANCHORS = {"code": 91, "video": 100, "web": 98, "api": 91,
           "document": 80, "data": 87}
ROOT = os.path.join(os.path.dirname(__file__), "..")


def _scaffold(tmp_path, name, task="Did the claimed work"):
    return scaffold_from_artifact(
        str(tmp_path / name), claim_path=str(tmp_path / "c.json"),
        task=task)


def _passed(claim_dict, base_dir):
    claim = parse_claim(claim_dict)
    claim.base_dir = str(base_dir)
    return all(r.passed for r in run_checks(claim))


def _only_secret_scan_fails(claim_dict, base_dir):
    # Silent secret scan: the artifact itself carries a
    # credential, so the run FAILs on that result alone --
    # every scaffolded check still passes, and the secret is
    # never pinned into the claim (asserted by callers).
    claim = parse_claim(claim_dict)
    claim.base_dir = str(base_dir)
    results = run_checks(claim)
    failed = [r for r in results if not r.passed]
    return len(failed) == 1 and failed[0].type == "secret-scan"


def _artifact(tmp_path):
    (tmp_path / "out.txt").write_text(
        "Distinctive output line for the artifact.\n" + "pad " * 50)


# ------------------------------------------- format-char contract --

@pytest.mark.parametrize("task", [
    "do\u200bthing", "do \u202ePASS thing", "do\u2060thing",
    "do\u061cthing", "do\U000e0041thing", "line\u2028break",
])
def test_invisible_format_task_refused_every_mode(tmp_path, capsys,
                                                  task):
    _artifact(tmp_path)
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, "out.txt", task=task)
    for args in ([], ["--template", "code"],
                 ["--from", str(tmp_path / "out.txt")]):
        out = tmp_path / "c.json"
        assert cli_main(["init", str(out)] + args
                        + ["--task", task]) == 2
        assert not out.exists()
        capsys.readouterr()


@pytest.mark.parametrize("task", [
    "می‌خواهم کار را انجام دهم",      # ZWNJ
    "shipped 👨‍👩‍👧 family feature",  # ZWJ
    "task \u0600 done", "task \u0890 done", "task \u08e2 done",
])
def test_honest_format_chars_stay_legal(tmp_path, task):
    _artifact(tmp_path)
    claim = _scaffold(tmp_path, "out.txt", task=task)
    assert claim["task"] == task
    assert proof_strength(claim)["score"] > 49
    warnings = lint_claim(parse_claim(claim, source="x"))
    assert not any("REPLACE_ME placeholder" in w["message"]
                   for w in warnings)


@pytest.mark.parametrize("variant", [
    "REPLACE\u0600ME", "REPLACE\u0890ME", "REPLACE\u08e2ME",
    "REPLACE\u200cME", "REPLACE\u200dME", "R\u0600EPLACE_ME",
    "REPLACE\u034fME", "REPLACE\ufe0fME",
])
def test_legal_splitter_placeholder_caps_and_lints(tmp_path,
                                                   variant):
    _artifact(tmp_path)
    claim = _scaffold(tmp_path, "out.txt",
                      task=f"{variant}: state the intent")
    strength = proof_strength(claim)
    assert strength["score"] == 49, variant
    assert strength["cap"]["reason"] == "REPLACE_ME placeholders"
    warnings = lint_claim(parse_claim(claim, source="x"))
    assert any("REPLACE_ME placeholder" in w["message"]
               for w in warnings), variant


def test_zwsp_placeholder_caps_and_lints_as_needle(tmp_path):
    _artifact(tmp_path)
    claim = _scaffold(tmp_path, "out.txt")
    claim["checks"][0]["contains"] = ["R\u200bEPLACE_ME: intent"]
    assert proof_strength(claim)["score"] == 49
    # Settled (loop297): as a needle it contradicts the
    # scaffold check's own not_contains placeholder gate under
    # the search fold, so load rejects it -- stronger than
    # lint. Lint still names it on a raw Claim.
    with pytest.raises(ClaimError, match="contradicts"):
        parse_claim(claim, source="x")
    warnings = lint_claim(Claim(
        task=claim["task"], claim=claim.get("claim", ""),
        max_age_seconds=claim["max_age_seconds"],
        checks=claim["checks"]))
    assert any("REPLACE_ME placeholder" in w["message"]
               for w in warnings)


# ------------------------------------------- anti-laundering gate --

@pytest.mark.parametrize("filler", [
    "replace_me", "Replace_Me", "REPLACEME", "REPLACE__ME",
    "REPLACE.ME", "replace--me", "REPLACE  ME",
    "REPLACE\u0600ME", "REPLACE\u034fME", "REPLACE\ufe0fME",
    "T\u0600ODO", "todo", "ToDo", "tbd", "LOREM IPSUM",
    "Lorem  ipsum",
])
def test_respelled_filler_fails_until_fixed(tmp_path, filler):
    doc = tmp_path / "r.md"
    doc.write_text(
        "# Report Title Here\n\n"
        f"{filler} fill this section with real content.\n\n"
        "Another distinctive clean sentence goes here now.\n"
        + "Ordinary filler sentence to reach length. " * 10)
    claim = _scaffold(tmp_path, "r.md")
    assert "fill this section" not in json.dumps(
        claim["checks"][0].get("contains"))
    assert not _passed(claim, tmp_path), filler
    doc.write_text(
        "# Report Title Here\n\n"
        "The results section reports measured growth.\n\n"
        "Another distinctive clean sentence goes here now.\n"
        + "Ordinary filler sentence to reach length. " * 10)
    assert _passed(claim, tmp_path), filler


def test_camelcase_replace_me_still_legal(tmp_path):
    doc = tmp_path / "r.md"
    doc.write_text(
        "# Report Title Here\n\n"
        "The replaceMe helper renames the widget output.\n\n"
        "Another distinctive clean sentence goes here now.\n"
        + "Ordinary filler sentence to reach length. " * 10)
    claim = _scaffold(tmp_path, "r.md")
    assert _passed(claim, tmp_path)


# ------------------------------------------------- split secrets --

@pytest.mark.parametrize("splitter", ["\u200c", "\u200d", "\u0600",
                                      "\u034f", "\ufe0f"])
def test_invisible_split_secret_refused_and_never_pinned(
        tmp_path, splitter):
    _artifact(tmp_path)
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, "out.txt",
                  task=f"key sk-{splitter}live-1234567890abcdef")
    doc = tmp_path / "r.md"
    doc.write_text(
        "# Report Title Here\n\n"
        f"Key sk-{splitter}live-1234567890abcdef is set here.\n\n"
        "Another clean distinctive sentence for the report.\n"
        + "Ordinary filler sentence to reach length. " * 10)
    claim = _scaffold(tmp_path, "r.md")
    assert "live-1234" not in json.dumps(claim)
    assert _only_secret_scan_fails(claim, tmp_path)


# ---------------------------------------------------- task length --

def test_overlong_task_refused_every_mode(tmp_path, capsys):
    _artifact(tmp_path)
    with pytest.raises(ScaffoldError, match="4096"):
        _scaffold(tmp_path, "out.txt", task="x" * 4097)
    claim = _scaffold(tmp_path, "out.txt", task="x" * 4096)
    assert len(claim["task"]) == 4096
    for args in ([], ["--template", "code"],
                 ["--from", str(tmp_path / "out.txt")]):
        out = tmp_path / "c.json"
        assert cli_main(["init", str(out)] + args
                        + ["--task", "y" * 4097]) == 2
        assert not out.exists()
        assert "4096" in capsys.readouterr().err


# ---------------------------------------------- swept sound pins --

def test_git_tip_worktree_default_scaffold(tmp_path, capsys,
                                           monkeypatch):
    real_lexists = os.path.lexists
    hidden = {str(p / ".git") for p in [tmp_path, *tmp_path.parents]}
    monkeypatch.setattr(
        os.path, "lexists",
        lambda path: False if str(path) in hidden
        else real_lexists(path))
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").write_text("gitdir: elsewhere\n")  # worktree
    assert cli_main(["init", str(repo / "a.json")]) == 0
    assert "inside a git repo" in capsys.readouterr().out
    assert cli_main(["init", str(repo / "b.json"),
                     "--template", "code"]) == 0
    assert "inside a git repo" not in capsys.readouterr().out
    (repo / "out.txt").write_text(
        "Distinctive output line here.\n" + "pad " * 50)
    assert cli_main(["init", str(repo / "s.json"),
                     "--from", str(repo / "out.txt"),
                     "--task", "Did work"]) == 0
    assert "inside a git repo" in capsys.readouterr().out
    assert cli_main(["init", str(tmp_path / "o.json"),
                     "--template", "data"]) == 0
    assert "inside a git repo" not in capsys.readouterr().out


def test_template_task_placeholder_caps(tmp_path, capsys):
    out = tmp_path / "t.json"
    assert cli_main(["init", str(out), "--template", "data",
                     "--task", "REPLACE_ME: intent"]) == 0
    capsys.readouterr()
    claim = json.loads(out.read_text())
    assert proof_strength(claim)["score"] == 49


def test_recount_parity_gut_and_pad_fails(tmp_path):
    import zipfile
    csv_path = tmp_path / "d.csv"
    csv_path.write_text(
        "id,name\n"
        + "\n".join(f"{i},item{i}" for i in range(50)) + "\n")
    claim = _scaffold(tmp_path, "d.csv")
    assert _passed(claim, tmp_path)
    csv_path.write_text(
        "id,name\n" + "\n".join("01,ITEM1 " for _ in range(50))
        + "\n")
    assert not _passed(claim, tmp_path)

    jsonl = tmp_path / "r.jsonl"
    jsonl.write_text("\n".join(
        json.dumps({"id": i, "v": f"v{i}"}) for i in range(30)))
    claim = _scaffold(tmp_path, "r.jsonl")
    assert _passed(claim, tmp_path)
    jsonl.write_text("\n".join(
        json.dumps({"id": 1, "v": "v1"}) for _ in range(30)))
    assert not _passed(claim, tmp_path)

    pkg = tmp_path / "p.zip"
    with zipfile.ZipFile(pkg, "w") as archive:
        archive.writestr("a.txt", "alpha content here " * 20)
        archive.writestr("b.txt", "beta content here " * 20)
    claim = _scaffold(tmp_path, "p.zip")
    assert _passed(claim, tmp_path)
    with zipfile.ZipFile(pkg, "w") as archive:
        archive.writestr("a.txt", "x")
        archive.writestr("b.txt", "y")
        archive.comment = b"p" * 2000
    assert not _passed(claim, tmp_path)


def test_filename_format_chars_cleaned_path_proves(tmp_path):
    name = "evil\u202egnp.txt"
    (tmp_path / name).write_text(
        "Distinctive output line here.\n" + "pad " * 50)
    claim = scaffold_from_artifact(
        str(tmp_path / name), claim_path=str(tmp_path / "c.json"))
    assert "\u202e" not in claim["task"]
    assert "\u202e" not in claim["claim"]
    assert _passed(claim, tmp_path)


# ---------------------------------------------------------- anchors --

def _filled(name):
    blob = re.sub(r"REPLACE_ME[A-Z_]*",
                  "a realistic filled value here",
                  json.dumps(get_template(name)))
    return json.loads(blob)


def test_anchors_preserved():
    assert set(ANCHORS) == set(TEMPLATE_NAMES)
    for name, anchor in ANCHORS.items():
        assert proof_strength(_filled(name))["score"] == anchor, name
        raw = proof_strength(get_template(name))
        assert raw["score"] == 49, name
        assert raw["cap"]["reason"] == "REPLACE_ME placeholders"
    with open(os.path.join(
            ROOT, "examples/demo/real.claim.json")) as fh:
        assert proof_strength(json.load(fh))["score"] == 98
    # Junk anchor lives in its own test below so its absence in a
    # clean clone skips only that anchor, not these template/demo
    # anchors.


def test_junk_anchor_when_present():
    # Local-only scrap (gitignored, tens of MB of renders): absent
    # in a clean clone, where this anchor skips with a clear reason
    # rather than failing the suite. When present it must still
    # score exactly 100. The loop170/200/205/213/231/243/252/268/
    # 278 anchor tests guard the same fixture inline.
    junk = os.path.join(
        ROOT, "examples/junks/junk-01-bouncing-ball/claim.json")
    if not os.path.exists(junk):
        pytest.skip(
            "examples/junks/junk-01-bouncing-ball/claim.json "
            "absent (local-only scrap, not in clean clones); "
            "junk anchor 100 not checked")
    with open(junk) as fh:
        assert proof_strength(json.load(fh))["score"] == 100
