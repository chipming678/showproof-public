"""Feature round 9 (loop221): `doctor --claim PATH` preflight.

Doctor reported every tool; an agent could not tell whether the
missing Chromium mattered for its file-only claim, or whether a
video claim's FAIL was the work or a missing ffmpeg. Now doctor
can preflight one claim: load it (includes merged), report only
the tools its checks need (required = a check cannot PASS without
it, degraded = fallback proves less), exit 1 only when a needed
tool blocks. Runs no check, executes no command, probes no
claim-supplied chromium_path, writes no history. Irrelevant
missing tools neither print nor fail; --strict with --claim
fails on degraded needs, still ignoring irrelevant ones.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

import pytest

from showproof import cli
from showproof.doctor import (ToolStatus, claim_preflight,
                              claim_tool_needs)

ROOT = os.path.join(os.path.dirname(__file__), "..")
TOOLS = ("python", "ffmpeg", "ffprobe", "chromium", "slopgone",
         "git", "pdftotext", "pdfinfo")


def _results(missing=(), broken=()):
    out = []
    for name in TOOLS:
        if name in broken:
            out.append(ToolStatus(name, ok=False, core=name == "python",
                                  detail=f"broken — {name} banner bad",
                                  hint=f"install {name}"))
        elif name in missing:
            out.append(ToolStatus(name, ok=False, core=name == "python",
                                  detail="missing — needed for x",
                                  hint=f"install {name}"))
        else:
            out.append(ToolStatus(name, ok=True, core=name == "python",
                                  detail=f"{name} 1.0"))
    return out


def _claim(tmp_path, checks, name="claim.json", **extra):
    path = tmp_path / name
    path.write_text(json.dumps(
        {"task": "did the thing", "checks": checks, **extra}))
    return str(path)


def _doctor(monkeypatch, capsys, argv, results):
    import showproof.doctor as doctor_mod
    monkeypatch.setattr(doctor_mod, "run_doctor", lambda: results)
    rc = cli.main(argv)
    captured = capsys.readouterr()
    return rc, captured.out, captured.err


# ------------------------------------------------------- needs map --

@pytest.mark.parametrize("check,required,degraded", [
    ({"type": "file", "path": "a.txt"}, ["python"], []),
    ({"type": "command", "command": "pytest -q"}, ["python"], []),
    ({"type": "git", "path": "."}, ["python", "git"], []),
    ({"type": "image", "path": "a.png"}, ["python", "ffmpeg"], []),
    ({"type": "image", "path": "a.AVIF"},
     ["python", "ffmpeg", "ffprobe"], []),
    ({"type": "screenshot", "path": "a.png"}, ["python", "ffmpeg"], []),
    ({"type": "screenshot", "url": "https://example.com"},
     ["python", "ffmpeg", "chromium"], []),
    ({"type": "video", "path": "v.mp4"},
     ["python", "ffmpeg", "ffprobe"], []),
    ({"type": "video-score", "path": "v.mp4", "min_score": 80},
     ["python", "ffmpeg", "ffprobe", "slopgone"], []),
    ({"type": "diff", "before": "a.png", "after": "b.heic"},
     ["python", "ffmpeg", "ffprobe"], []),
    ({"type": "audio", "path": "a.mp3"},
     ["python", "ffmpeg", "ffprobe"], []),
    ({"type": "url", "url": "https://example.com"}, ["python"], []),
    ({"type": "json", "path": "a.json"}, ["python"], []),
    ({"type": "text", "path": "a.txt"}, ["python"], []),
    ({"type": "document", "path": "r.docx"}, ["python"], []),
    ({"type": "document", "path": "r.pdf"}, ["python"], ["pdftotext"]),
    # pdfinfo degraded since loop304: the built-in parser counts
    # pages when pdfinfo is missing/broken.
    ({"type": "document", "path": "r.PDF", "min_pages": 2},
     ["python"], ["pdftotext", "pdfinfo"]),
    ({"type": "data", "path": "a.csv"}, ["python"], []),
    ({"type": "archive", "path": "a.zip"}, ["python"], []),
])
def test_needs_per_check_type(check, required, degraded):
    needs = claim_tool_needs([check])
    assert needs["required"] == required
    assert needs["degraded"] == degraded


def test_needs_merge_and_canonical_order():
    needs = claim_tool_needs([
        {"type": "git", "path": "."},
        {"type": "document", "path": "r.pdf", "pages": 3},
        {"type": "video", "path": "v.mp4"},
    ])
    assert needs["required"] == ["python", "ffmpeg", "ffprobe",
                                  "git"]
    assert needs["degraded"] == ["pdftotext", "pdfinfo"]
    assert needs["blocking_if_broken"] == ["pdftotext"]


def test_unknown_check_type_refused_not_guessed():
    with pytest.raises(ValueError, match="unknown check type"):
        claim_tool_needs([{"type": "telepathy", "path": "x"}])


def test_command_and_claim_browser_named_not_probed():
    needs = claim_tool_needs([
        {"type": "command", "command": "pytest -q"},
        {"type": "command", "command": "make"},
        {"type": "screenshot", "url": "https://example.com",
         "chromium_path": "/opt/my-chrome"},
    ])
    # The claim-supplied browser does not make chromium required:
    # preflight must not probe/execute it to call it ready.
    assert "chromium" not in needs["required"]
    assert any("2 command check(s) not probed" in n
               for n in needs["notes"])
    assert any("chromium_path is claim-supplied" in n
               for n in needs["notes"])


# --------------------------------------------------------- verdict --

def test_irrelevant_missing_tools_do_not_block():
    needs = claim_tool_needs([{"type": "file", "path": "a.txt"}])
    verdict = claim_preflight(
        _results(missing=("ffmpeg", "chromium", "git")), needs,
        strict=True)
    assert verdict["ready"] is True
    assert verdict["blocking"] == []


def test_required_missing_blocks():
    needs = claim_tool_needs([{"type": "video", "path": "v.mp4"}])
    verdict = claim_preflight(_results(missing=("ffmpeg",)), needs)
    assert verdict["ready"] is False
    assert verdict["blocking"] == ["ffmpeg"]


def test_degraded_missing_ready_unless_strict():
    needs = claim_tool_needs([{"type": "document", "path": "r.pdf"}])
    results = _results(missing=("pdftotext",))
    verdict = claim_preflight(results, needs)
    assert verdict["ready"] is True
    assert verdict["degraded_missing"] == ["pdftotext"]
    assert claim_preflight(results, needs, strict=True)["ready"] \
        is False


def test_broken_pdftotext_blocks_missing_does_not():
    # Missing pdftotext falls back to the minimal parser; a broken
    # one rejects the PDF and that verdict is final.
    needs = claim_tool_needs([{"type": "document", "path": "r.pdf"}])
    verdict = claim_preflight(_results(broken=("pdftotext",)), needs)
    assert verdict["ready"] is False
    assert verdict["blocking"] == ["pdftotext"]


# ------------------------------------------------------------- CLI --

def test_cli_file_claim_ready_without_optional_tools(
        tmp_path, monkeypatch, capsys):
    path = _claim(tmp_path, [{"type": "file", "path": "a.txt",
                              "contains": "hello world"}])
    monkeypatch.chdir(tmp_path)
    rc, out, _ = _doctor(
        monkeypatch, capsys, ["doctor", "--claim", path],
        _results(missing=("ffmpeg", "ffprobe", "chromium", "git",
                          "pdftotext", "pdfinfo")))
    assert rc == 0
    assert "Ready: every tool this claim needs is ok." in out
    assert "chromium" not in out  # irrelevant: not even printed
    assert not (tmp_path / ".showproof").exists()  # no history


def test_cli_video_claim_not_ready_names_blocker(
        tmp_path, monkeypatch, capsys):
    path = _claim(tmp_path, [{"type": "video", "path": "v.mp4",
                              "min_duration": 1}])
    rc, out, _ = _doctor(monkeypatch, capsys,
                         ["doctor", "--claim", path],
                         _results(missing=("ffmpeg", "chromium")))
    assert rc == 1
    assert "Not ready: ffmpeg" in out
    assert "install ffmpeg" in out  # hint survives
    assert "chromium" not in out


def test_cli_json_shape_and_needed_tags(tmp_path, monkeypatch, capsys):
    path = _claim(tmp_path, [
        {"type": "document", "path": "r.pdf", "min_pages": 2},
        {"type": "command", "command": "pytest -q"}])
    rc, out, _ = _doctor(monkeypatch, capsys,
                         ["doctor", "--claim", path, "--json"],
                         _results(missing=("pdftotext", "chromium")))
    assert rc == 0  # degraded missing, not strict
    payload = json.loads(out)
    assert payload["core_ok"] is True
    assert payload["all_ok"] is False  # chromium still truthfully out
    needed = {t["name"]: t["needed"] for t in payload["tools"]}
    assert needed["pdfinfo"] == "degraded"
    assert needed["pdftotext"] == "degraded"
    assert needed["chromium"] is None
    claim = payload["claim"]
    assert claim["path"] == path and claim["checks"] == 2
    assert claim["required"] == ["python"]
    assert claim["degraded"] == ["pdftotext", "pdfinfo"]
    assert claim["ready"] is True
    assert claim["degraded_missing"] == ["pdftotext"]
    assert any("not probed" in n for n in claim["notes"])


def test_cli_strict_fails_degraded_but_ignores_irrelevant(
        tmp_path, monkeypatch, capsys):
    path = _claim(tmp_path, [{"type": "document", "path": "r.pdf"}])
    results = _results(missing=("pdftotext", "chromium", "ffmpeg"))
    rc, out, _ = _doctor(monkeypatch, capsys,
                         ["doctor", "--claim", path, "--strict"],
                         results)
    assert rc == 1
    assert "Not ready (--strict)" in out
    assert "] chromium" not in out and "] ffmpeg" not in out


def test_cli_bad_claim_exit2_before_any_probe(
        tmp_path, monkeypatch, capsys):
    import showproof.doctor as doctor_mod

    def explode():
        raise AssertionError("probed tools for an unloadable claim")

    monkeypatch.setattr(doctor_mod, "run_doctor", explode)
    path = _claim(tmp_path, [{"type": "file", "path": "a.txt"}],
                  doctor_tools=[])  # claim cannot declare its needs
    rc = cli.main(["doctor", "--claim", path])
    assert rc == 2
    assert "error:" in capsys.readouterr().err
    rc = cli.main(["doctor", "--claim", str(tmp_path / "nope.json")])
    assert rc == 2


def test_cli_never_executes_claim_command(
        tmp_path, monkeypatch, capsys):
    marker = tmp_path / "pwned"
    path = _claim(tmp_path, [{
        "type": "command",
        "command": f"touch {marker}"}])
    monkeypatch.chdir(tmp_path)
    rc, out, _ = _doctor(monkeypatch, capsys,
                         ["doctor", "--claim", path], _results())
    assert rc == 0
    assert not marker.exists()
    assert "not probed" in out
    assert not (tmp_path / ".showproof").exists()


def test_cli_include_checks_count_toward_needs(
        tmp_path, monkeypatch, capsys):
    _claim(tmp_path, [{"type": "git", "path": ".", "clean": True}],
           name="suite.claim.json")
    path = _claim(tmp_path, [{"type": "file", "path": "a.txt"}],
                  include=["suite.claim.json"])
    rc, out, _ = _doctor(monkeypatch, capsys,
                         ["doctor", "--claim", path, "--json"],
                         _results(missing=("git",)))
    assert rc == 1
    claim = json.loads(out)["claim"]
    assert claim["checks"] == 2
    assert claim["blocking"] == ["git"]


def test_plain_doctor_unchanged_shape(tmp_path, monkeypatch, capsys):
    rc, out, _ = _doctor(monkeypatch, capsys, ["doctor", "--json"],
                         _results(missing=("chromium",)))
    assert rc == 0  # core ok, not strict
    payload = json.loads(out)
    assert "claim" not in payload
    assert all("needed" not in t for t in payload["tools"])
    rc, out, _ = _doctor(monkeypatch, capsys,
                         ["doctor", "--strict"],
                         _results(missing=("chromium",)))
    assert rc == 1  # plain strict still requires every tool


def test_completions_offer_claim_flag(capsys):
    for shell in ("bash", "zsh", "fish"):
        assert cli.main(["completions", shell]) == 0
        assert "--claim" in capsys.readouterr().out


def test_docs_and_skill_teach_preflight():
    for rel in ("README.md", "CHANGELOG.md"):
        text = open(os.path.join(ROOT, rel)).read()
        assert "doctor --claim" in text, rel
    # Skill split: core + per-task recipes; pins read the bundle.
    import glob
    skill = open(os.path.join(
        ROOT, "skills", "showproof", "SKILL.md")).read()
    for path in sorted(glob.glob(os.path.join(
            ROOT, "skills", "showproof", "recipes", "*.md"))):
        skill += open(path).read()
    assert "doctor --claim" in skill


# ---------------------------------------------------------- anchors --

def test_anchors_unchanged():
    from showproof.claim import load_claim
    from showproof.strength import proof_strength
    from showproof.templates import TEMPLATE_NAMES, get_template
    demo = proof_strength(load_claim(os.path.join(
        ROOT, "examples", "demo", "real.claim.json")))
    assert demo["score"] == 98, demo
    junk_path = os.path.join(
        ROOT, "examples", "junks", "junk-01-bouncing-ball",
        "claim.json")
    if os.path.exists(junk_path):  # local-only scrap, absent in clones
        assert proof_strength(load_claim(junk_path))["score"] == 100
    exact = {"code": 91, "video": 100, "web": 98, "api": 91,
             "document": 80, "data": 87}
    assert len(TEMPLATE_NAMES) == 6
    for name in TEMPLATE_NAMES:
        assert proof_strength(get_template(name))["score"] == 49
        blob = re.sub(r"REPLACE_ME[A-Z_]*",
                      "a realistic filled value here",
                      json.dumps(get_template(name)))
        assert proof_strength(json.loads(blob))["score"] \
            == exact[name]
