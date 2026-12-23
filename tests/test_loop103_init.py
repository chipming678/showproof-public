"""Loop-103: init/scaffold/templates round 4.

Proven before fixing:

- TODO/Lorem filler laundered through ``init --from``: a document
  whose distinctive lines were "TODO: fill in..." and a Lorem
  ipsum sentence scaffolded a lint-clean PASS (76/100) with the
  filler lines themselves pinned as needles; a TODO-cell CSV and
  a {"status": "TODO"} JSON likewise passed. The absolute gate
  only forbade the exact string REPLACE_ME, unlike the templates
  (document/web forbid Lorem ipsum + TODO). Gates now cover
  REPLACE_ME respellings, TODO, TBD, and Lorem ipsum, and filler
  lines/values are never pinned, so fixing the artifact passes
  the same claim.
- Placeholder respellings evaded the strength cap and lint:
  REPLACEME, REPLACE__ME, "REPLACE  ME", REPLACE.ME scored 79
  lint-clean on an otherwise strong claim; tab/NBSP/zero-width/
  non-breaking-hyphen separators lint-flagged but escaped the
  cap because the strength blob JSON-escaped them.
- A secret-shaped ``--task`` ("api_key = sk-live-...") was copied
  verbatim into the claim in every init mode; lint only warned
  after the shareable file existed. Init and the scaffold API
  now refuse it without echoing the value.
- Template field currency: the video template's audio check did
  not teach true-peak/clipping bounds and the code template's
  git check did not teach changed_files_max. Adding the latter
  moves the filled-code strength anchor 89 -> 91 (a real extra
  assertion); other anchors unchanged: video 100, web 98,
  api 91, document 80, data 87. Untouched templates still cap
  at 49 with placeholder-only lint errors.
- Init inside a git repo never suggested a git check unless the
  code template was chosen; it now prints a tip when the claim
  has no git check.

Attacked but sound (pinned below): scaffold from every artifact
type PASSes on the artifact and FAILs on a mutated one (blank
image / silent audio / static video FAIL their absolute gates
immediately), scaffold determinism, --force onto symlink/dir/
read-only, explicit ../ claim paths (allowed; display degrades
to the bare name), shell-metachar task text is inert, camelCase
replaceMe is not a placeholder.

Run: pytest tests/test_loop103_init.py
"""
import json
import os
import re
import shutil
import subprocess
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.checks import run_checks
from showproof.claim import parse_claim
from showproof.cli import main as cli_main
from showproof.explain import explain_claim, lint_claim
from showproof.scaffold import ScaffoldError, scaffold_from_artifact
from showproof.strength import proof_strength
from showproof.templates import TEMPLATE_NAMES, get_template

needs_ffmpeg = pytest.mark.skipif(
    not (shutil.which("ffmpeg") and shutil.which("ffprobe")),
    reason="ffmpeg/ffprobe required")

ANCHORS = {"code": 79, "video": 100, "web": 98, "api": 79,
           "document": 85, "data": 89}


def _filled(name):
    blob = re.sub(r"REPLACE_ME[A-Z_]*",
                  "a realistic filled value here",
                  json.dumps(get_template(name)))
    return json.loads(blob)


def _passed(claim_dict, base_dir):
    claim = parse_claim(claim_dict)
    claim.base_dir = str(base_dir)
    return all(r.passed for r in run_checks(claim))


def _scaffold(tmp_path, name, task="Did the claimed work"):
    return scaffold_from_artifact(
        str(tmp_path / name), claim_path=str(tmp_path / "c.json"),
        task=task)


# ------------------------------------------------------- templates --

def test_filled_template_strength_anchors_and_raw_cap():
    assert set(ANCHORS) == set(TEMPLATE_NAMES)
    for name, anchor in ANCHORS.items():
        assert proof_strength(_filled(name))["score"] == anchor, name
        raw = proof_strength(get_template(name))
        assert raw["score"] == 49, name
        assert raw["cap"]["reason"] == "REPLACE_ME placeholders", name


def test_template_lint_only_placeholders_and_explain_covers_checks():
    for name in TEMPLATE_NAMES:
        claim = parse_claim(get_template(name), source=name)
        warnings = lint_claim(claim)
        assert warnings and all(
            "REPLACE_ME placeholder" in w["message"]
            or "proof strength" in w["message"]
            # Sequence slots: inline requirements guidance.
            or "requirements are declared in the claim itself"
            in w["message"]
            or "not mapped to any requirement: OPT-IN"
            in w["message"] for w in warnings), \
            (name, warnings)
        explained = explain_claim(claim)
        assert len(explained["checks"]) == len(claim.checks), name
        assert all(c["will_verify"] and c["could_fail"]
                   for c in explained["checks"]), name


def test_template_field_currency():
    video_audio = next(c for c in get_template("video")["checks"]
                       if c["type"] == "audio"
                       and "OPT-IN" not in c["name"])
    assert video_audio["max_true_peak_db"] == -1
    assert video_audio["max_clipped_ratio"] == 0.01
    git = next(c for c in get_template("code")["checks"]
               if c["type"] == "git")
    assert git["changed_files_max"] == 0


@pytest.mark.parametrize("variant", [
    "REPLACE_ME", "REPLACEME", "REPLACE__ME", "REPLACE  ME",
    "REPLACE\tME", "REPLACE.ME", "REPLACE\u200bME",
    "REPLACE\u00a0ME", "REPLACE\u2011ME", "replace--me",
    "REPLACE_ME_FUNCTION",
])
def test_placeholder_respellings_cap_and_lint(variant):
    claim = _filled("document")
    claim["checks"][0]["contains"] = variant
    strength = proof_strength(claim)
    assert strength["score"] == 49, variant
    assert strength["cap"]["reason"] == "REPLACE_ME placeholders"
    warnings = lint_claim(parse_claim(claim, source="x"))
    assert any("REPLACE_ME placeholder" in w["message"]
               for w in warnings), variant


@pytest.mark.parametrize("variant", ["replaceMe", "REPLACE_MEX"])
def test_non_placeholders_do_not_cap(variant):
    claim = _filled("document")
    claim["checks"][0]["contains"] = variant
    assert proof_strength(claim)["score"] > 49, variant


# ------------------------------------------- filler anti-laundering --

def test_todo_lorem_document_fails_until_fixed(tmp_path):
    doc = tmp_path / "r.md"
    doc.write_text(
        "# Report Title Here\n\n"
        "TODO: fill in the results section later on.\n\n"
        "Lorem ipsum dolor sit amet consectetur adipiscing elit.\n"
        + "Ordinary filler sentence to reach length. " * 10)
    claim = _scaffold(tmp_path, "r.md")
    blob = json.dumps(claim)
    # Filler is gated, never pinned as a needle.
    assert "fill in the results" not in blob
    assert not _passed(claim, tmp_path)
    doc.write_text(
        "# Report Title Here\n\n"
        "The results section reports measured growth.\n\n"
        "Revenue rose in every region we measured this year.\n"
        + "Ordinary filler sentence to reach length. " * 10)
    assert _passed(claim, tmp_path)


def test_lorem_only_document_refused(tmp_path):
    (tmp_path / "l.md").write_text(
        "# Lorem Ipsum Report\n\n"
        + "Lorem ipsum dolor sit amet consectetur elit. " * 10)
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, "l.md")


def test_replace_me_respelled_document_fails(tmp_path):
    (tmp_path / "p.md").write_text(
        "# Section Heading Here\n\n"
        "REPLACE-ME with the real results of the study.\n\n"
        "Another ordinary paragraph line with content.\n"
        + "Filler ordinary sentence for length here. " * 10)
    claim = _scaffold(tmp_path, "p.md")
    assert not _passed(claim, tmp_path)


def test_todo_data_and_json_fail_until_fixed(tmp_path):
    csv_path = tmp_path / "d.csv"
    csv_path.write_text(
        "id,note\n" + "\n".join(f"{i},TODO" for i in range(20)) + "\n")
    claim = _scaffold(tmp_path, "d.csv")
    assert not _passed(claim, tmp_path)
    csv_path.write_text(
        "id,note\n"
        + "\n".join(f"{i},done{i}" for i in range(20)) + "\n")
    assert _passed(claim, tmp_path)

    json_path = tmp_path / "s.json"
    json_path.write_text(json.dumps(
        {"status": "TODO", "title": "TBD", "count": 3}))
    claim = _scaffold(tmp_path, "s.json")
    assert '"TODO"' not in json.dumps(
        [c.get("equals") for c in claim["checks"]])
    assert not _passed(claim, tmp_path)
    json_path.write_text(json.dumps(
        {"status": "ok", "title": "Widget", "count": 3}))
    assert _passed(claim, tmp_path)


# -------------------------------------------------------- secret task --

@pytest.mark.parametrize("args", [
    [], ["--template", "code"], ["--from", "out.txt"],
])
def test_secret_task_refused_every_mode(tmp_path, capsys, args):
    (tmp_path / "out.txt").write_text(
        "Distinctive output line for the artifact.\n" + "pad " * 50)
    secret = "api_key = sk-" + "live-1234567890abcdef"
    rc = cli_main(["init", str(tmp_path / "c.json")] + args
                  + ["--task", secret])
    assert rc == 2
    assert not (tmp_path / "c.json").exists()
    captured = capsys.readouterr()
    assert "sk-live" not in captured.out + captured.err
    assert "secret" in captured.err


def test_secret_task_scaffold_api_and_prose_ok(tmp_path):
    (tmp_path / "out.txt").write_text(
        "Distinctive output line for the artifact.\n" + "pad " * 50)
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, "out.txt",
                  task="password=hunter2secretvalue")
    claim = _scaffold(tmp_path, "out.txt",
                      task="Rotated the team passwords")
    assert claim["task"] == "Rotated the team passwords"


# ------------------------------------------------------------- git tip --

def test_git_repo_tip_only_without_git_check(tmp_path, capsys,
                                              monkeypatch):
    # Settled round 218: the "outside a repo" case assumed
    # tmp_path itself is outside any git repo, which fails
    # when the pytest basetemp lives inside one (the tip is
    # then correct). Hide ancestor .git entries above
    # tmp_path so the outside case is outside by construction.
    real_lexists = os.path.lexists
    hidden = {str(parent / ".git")
              for parent in [tmp_path, *tmp_path.parents]}
    monkeypatch.setattr(
        os.path, "lexists",
        lambda path: False if str(path) in hidden
        else real_lexists(path))
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".git").mkdir()
    assert cli_main(["init", str(repo / "c.json"),
                     "--template", "data"]) == 0
    assert "inside a git repo" in capsys.readouterr().out
    assert cli_main(["init", str(repo / "c2.json"),
                     "--template", "code"]) == 0
    assert "inside a git repo" not in capsys.readouterr().out
    assert cli_main(["init", str(tmp_path / "c.json"),
                     "--template", "data"]) == 0
    assert "inside a git repo" not in capsys.readouterr().out


# ---------------------------------------------- scaffold every type --

def test_scaffold_passes_then_mutation_fails(tmp_path):
    cases = {
        "doc.md": ("# Quarterly Widget Report\n\n"
                   "The widget shipped to all customers.\n"
                   + "Distinct filler sentence with content. " * 20,
                   "# Other\n\nshort\n"),
        "note.txt": ("A distinctive plain text artifact line.\n"
                     + "More ordinary content follows here. " * 20,
                     "tiny\n"),
        "data.csv": ("id,name,score\n" + "\n".join(
                        f"{i},item{i},{i * 2}" for i in range(50)) + "\n",
                     "id,name,score\n1,x,2\n"),
        "rows.jsonl": ("\n".join(json.dumps({"id": i, "name": f"n{i}"})
                                 for i in range(30)),
                       json.dumps({"id": 1, "name": "x"})),
        "obj.json": (json.dumps({"status": "ok", "count": 42}),
                     json.dumps({"status": "bad", "count": 1})),
        "gen.xyz": ("Distinctive generic artifact content line.\n"
                    + "padding content for size floors here. " * 20,
                    "x\n"),
    }
    for name, (good, bad) in cases.items():
        path = tmp_path / name
        path.write_text(good)
        claim = _scaffold(tmp_path, name)
        assert _passed(claim, tmp_path), name
        assert claim == _scaffold(tmp_path, name), name  # deterministic
        path.write_text(bad)
        assert not _passed(claim, tmp_path), name
        path.write_text(good)
    blob = tmp_path / "bin.dat"
    blob.write_bytes(bytes(range(256)) * 40)
    claim = _scaffold(tmp_path, "bin.dat")
    assert _passed(claim, tmp_path)
    blob.write_bytes(b"\x00" * 100)
    assert not _passed(claim, tmp_path)
    with pytest.raises(ScaffoldError):
        _scaffold(tmp_path, ".")  # a directory is not an artifact


@needs_ffmpeg
def test_scaffold_media_gates(tmp_path):
    def ffmpeg(*args):
        subprocess.run(["ffmpeg", "-y", "-v", "error", *args],
                       check=True, capture_output=True)

    ffmpeg("-f", "lavfi",
           "-i", "gradients=s=320x240:c0=red:c1=blue:c2=green:c3=yellow"
           ":seed=42",  # unseeded gradients is random per run and
           # sometimes concentrates content under the span gate
           "-frames:v", "1", str(tmp_path / "img.png"))
    claim = _scaffold(tmp_path, "img.png")
    assert _passed(claim, tmp_path)
    ffmpeg("-f", "lavfi", "-i", "color=black:s=320x240",
           "-frames:v", "1", str(tmp_path / "img.png"))
    assert not _passed(claim, tmp_path)  # blank mutation
    claim = _scaffold(tmp_path, "img.png")
    assert not _passed(claim, tmp_path)  # blank scaffold itself

    ffmpeg("-f", "lavfi", "-i", "sine=frequency=440:duration=3",
           "-c:a", "pcm_s16le", str(tmp_path / "tone.wav"))
    claim = _scaffold(tmp_path, "tone.wav")
    assert _passed(claim, tmp_path)
    ffmpeg("-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono", "-t", "3",
           "-c:a", "pcm_s16le", str(tmp_path / "tone.wav"))
    assert not _passed(claim, tmp_path)  # silent mutation

    ffmpeg("-f", "lavfi", "-i", "testsrc2=s=320x240:r=30:d=3",
           "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
           "-shortest", str(tmp_path / "vid.mp4"))
    claim = _scaffold(tmp_path, "vid.mp4")
    assert _passed(claim, tmp_path)
    ffmpeg("-f", "lavfi", "-i", "color=red:s=320x240:r=30:d=3",
           "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
           "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac",
           "-shortest", str(tmp_path / "vid.mp4"))
    assert not _passed(claim, tmp_path)  # static mutation


# ------------------------------------------------------ init path safety --

def test_force_symlink_dir_readonly_and_traversal(tmp_path, capsys,
                                                    monkeypatch):
    target = tmp_path / "target.json"
    target.write_text("old")
    link = tmp_path / "link.json"
    link.symlink_to(target)
    assert cli_main(["init", str(link), "--force"]) == 2
    assert target.read_text() == "old"
    (tmp_path / "adir").mkdir()
    assert cli_main(["init", str(tmp_path / "adir"), "--force"]) == 2
    ro = tmp_path / "ro.json"
    ro.write_text("old")
    ro.chmod(0o444)
    assert cli_main(["init", str(ro), "--force"]) == 0
    assert ro.stat().st_mode & 0o200  # editable again
    # Explicit traversal is the operator's choice; the printed
    # path degrades to the bare name (display_path privacy rule).
    monkeypatch.chdir(tmp_path)
    (tmp_path / "sub").mkdir()
    assert cli_main(["init", "sub/../claim.json"]) == 0
    assert (tmp_path / "claim.json").exists()
    assert "Wrote claim.json" in capsys.readouterr().out


def test_task_injection_inert_and_controls_refused(tmp_path):
    out = tmp_path / "c.json"
    assert cli_main(["init", str(out), "--task",
                     "$(touch pwned); rm -rf /"]) == 0
    assert not (tmp_path / "pwned").exists()
    assert json.loads(out.read_text())["task"].startswith("$(touch")
    for bad in ("line\nbreak", "bidi\u202eevil", "  "):
        assert cli_main(["init", str(tmp_path / "x.json"),
                         "--task", bad]) == 2
