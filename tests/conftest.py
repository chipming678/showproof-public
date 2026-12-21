"""Shared test helpers (loop242 settle).

One job: a directory guaranteed to be outside any git repo.

Tests for the "not a git repository" paths used to assume
tmp_path / tempfile.mkdtemp() is outside a repo. That breaks
when TMPDIR (hence the pytest basetemp) lives inside one --
the polish loop deliberately puts TMPDIR under
~/workspace/showproof/tmp-<theme>/, so an "outside repo" claim
suddenly judged the showproof repo itself (dirty tree, or
tracked-claim discovery) instead of the outside-repo path.

GIT_CEILING_DIRECTORIES cannot fix this from the test side:
the product git runner scrubs every ambient GIT_* variable on
purpose (loop123: an inherited GIT_DIR/GIT_CEILING must not
redirect a check), so the only honest construction is a real
directory with no .git in it or any ancestor, verified with
real git when git is installed.

Usage:
- pytest: the ``non_repo_dir`` fixture (a pathlib.Path,
  removed after the test).
- plain-runner modules (test_showproof.py runs without
  pytest): ``make_non_repo_dir()`` + rmtree in a finally.
"""
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

try:
    import pytest
except ImportError:  # plain-runner modules import the helper
    # without pytest installed; the fixture is simply unused.
    class _PytestStub:
        @staticmethod
        def fixture(fn):
            return fn
    pytest = _PytestStub()


def in_git_repo(path):
    """True if path or any ancestor carries a .git entry.

    Symlinks are resolved first: a tmp dir symlinked into a
    repo is inside that repo as far as git is concerned.
    """
    here = Path(os.path.realpath(str(path)))
    return any(os.path.lexists(parent / ".git")
               for parent in (here, *here.parents))


def _git_agrees_outside(path):
    """Real git, ambient GIT_* scrubbed like the product does,
    must refuse to find a repo at path. No git: the .git walk
    in in_git_repo is the whole proof, so agree."""
    git = shutil.which("git")
    if not git:
        return True
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("GIT_")}
    try:
        proc = subprocess.run(
            [git, "-C", str(path), "rev-parse", "--show-toplevel"],
            env=env, capture_output=True, text=True, timeout=15)
    except (OSError, subprocess.SubprocessError):
        return False
    return proc.returncode != 0


def _candidate_bases(anchor):
    """Directories to try creating the non-repo dir under, in
    order: the anchor itself when it is already outside a
    repo (keeps the dir under the pytest basetemp then), then
    the nearest ancestors outside a repo (climbing past the
    repo TMPDIR sits in), then the usual temp/home spots for
    when an ancestor is not writable."""
    anchor = Path(os.path.realpath(str(anchor)))
    seen = set()
    for base in (anchor, *anchor.parents,
                 Path(tempfile.gettempdir()), Path("/tmp"),
                 Path.home()):
        base = Path(os.path.realpath(str(base)))
        if str(base) in seen or in_git_repo(base):
            continue
        seen.add(str(base))
        yield base


def make_non_repo_dir(anchor=None):
    """Create and return a fresh directory outside any git
    repo, as a pathlib.Path. The caller removes it.

    anchor defaults to the system temp dir (TMPDIR); pass
    tmp_path to stay under the basetemp when that is already
    outside a repo. Raises RuntimeError if no candidate base
    yields a verified non-repo directory -- failing loud is
    the point; silently returning an in-repo dir would make
    the outside-repo tests judge the wrong tree again.
    """
    if anchor is None:
        anchor = tempfile.gettempdir()
    errors = []
    for base in _candidate_bases(anchor):
        try:
            made = Path(tempfile.mkdtemp(
                prefix="showproof-nonrepo-", dir=str(base)))
        except OSError as exc:
            errors.append(f"{base}: {exc}")
            continue
        if not in_git_repo(made) and _git_agrees_outside(made):
            return made
        errors.append(f"{made}: git still finds a repo there")
        shutil.rmtree(made, ignore_errors=True)
    raise RuntimeError(
        "could not create a directory outside any git repo "
        f"(anchor={anchor}): " + "; ".join(errors))


@pytest.fixture
def non_repo_dir(tmp_path):
    """A fresh directory guaranteed outside any git repo,
    wherever TMPDIR/the basetemp lives. Removed afterwards
    (it may sit outside tmp_path, beside the repo TMPDIR is
    inside, so pytest would not clean it up)."""
    made = make_non_repo_dir(tmp_path)
    try:
        yield made
    finally:
        shutil.rmtree(made, ignore_errors=True)


_VFR_ARGS = None


def vfr_args():
    """Fixture args for variable-frame-rate output, spelled for the
    installed ffmpeg: -fps_mode arrived in ffmpeg 5.1 and -vsync
    was removed in ffmpeg 9 (passing it exits 8, "Unrecognized
    option 'vsync'"), so neither spelling works everywhere.
    Probed once per process from `ffmpeg -h full`; no ffmpeg ->
    modern spelling (callers skip without ffmpeg anyway)."""
    global _VFR_ARGS
    if _VFR_ARGS is None:
        _VFR_ARGS = ["-fps_mode", "vfr"]
        ffmpeg = shutil.which("ffmpeg")
        if ffmpeg:
            try:
                help_text = subprocess.run(
                    [ffmpeg, "-hide_banner", "-h", "full"],
                    capture_output=True, text=True, timeout=30).stdout
            except (OSError, subprocess.SubprocessError):
                help_text = ""
            if help_text and "-fps_mode" not in help_text:
                _VFR_ARGS = ["-vsync", "vfr"]
    return list(_VFR_ARGS)
