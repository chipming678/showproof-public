#!/bin/sh
# showproof installer (fallback for when pipx/pip alone isn't handy).
# Run it inside an activated venv (or conda env): on PEP 668
# systems (Debian/Ubuntu system Python) neither a bare pip install,
# nor --user, nor this script outside a venv bypasses PEP 668 —
# venv (or pipx) is the only route there.
# Usage: ./install.sh [--yaml] [--from-pypi]
#   --yaml       also install PyYAML (optional; only the MCP
#                builtin-fallback verifier uses it — claim loading
#                always uses the built-in YAML subset parser)
#   --from-pypi  REFUSED for now: showproof is not yet on PyPI, so
#                this exits without attempting any PyPI install
#                (a same-named package there would not be this
#                project). Install from this checkout instead.
set -eu

WANT_YAML=0
FROM_PYPI=0
for arg in "$@"; do
  case "$arg" in
    --yaml) WANT_YAML=1 ;;
    --from-pypi) FROM_PYPI=1 ;;
    -h|--help)
      echo "Usage: ./install.sh [--yaml] [--from-pypi]"
      echo "Run inside an activated venv (PEP 668: --user does not bypass it)."
      echo "--from-pypi currently refuses: showproof is not yet on PyPI."
      exit 0 ;;
    *)
      echo "unknown option: $arg" >&2
      echo "Usage: ./install.sh [--yaml] [--from-pypi]" >&2
      exit 2 ;;
  esac
done

# Refuse --from-pypi before touching Python/pip at all: not yet on
# PyPI means there is nothing legitimate to install from there.
if [ "$FROM_PYPI" = "1" ]; then
  echo "error: --from-pypi refused: showproof is not yet on PyPI" >&2
  echo "(not published, no name reserved), so no PyPI install was" >&2
  echo "attempted. Install from this checkout instead, inside an" >&2
  echo "activated venv: ./install.sh" >&2
  exit 1
fi

# Inside a venv (the setup the README recommends) pip refuses
# --user installs, so install into the venv itself; outside one,
# --user is only a fallback for non-PEP-668 Pythons — it does not
# bypass PEP 668, which refuses --user installs too. A VIRTUAL_ENV whose
# python is gone (venv deleted/moved after activation) must not
# drop --user: that would aim pip at the system Python instead.
# Conda envs get the same treatment as venvs: install into the env.
PYTHON=python3
PIP_USER=--user
if [ -n "${VIRTUAL_ENV:-}" ]; then
  if [ -x "$VIRTUAL_ENV/bin/python" ]; then
    PYTHON="$VIRTUAL_ENV/bin/python"
    PIP_USER=""
  elif [ -x "$VIRTUAL_ENV/Scripts/python.exe" ]; then
    # Windows venv layout (Git Bash): python3 on PATH is the venv's.
    PIP_USER=""
  else
    echo "note: VIRTUAL_ENV=$VIRTUAL_ENV has no python; ignoring it" >&2
    echo "      (stale activation?)." >&2
  fi
fi
# Conda is checked even after a stale VIRTUAL_ENV (the old elif
# skipped it and aimed --user at the system Python), and a stale
# CONDA_PREFIX gets the same honest note as a stale venv instead
# of silently falling back to --user.
if [ "$PIP_USER" = "--user" ] && [ -n "${CONDA_PREFIX:-}" ]; then
  if [ -x "$CONDA_PREFIX/bin/python" ]; then
    PYTHON="$CONDA_PREFIX/bin/python"
    PIP_USER=""
  else
    echo "note: CONDA_PREFIX=$CONDA_PREFIX has no python; ignoring it" >&2
    echo "      (stale activation?) and installing with --user." >&2
  fi
fi

# Python 3.10+
if ! command -v "$PYTHON" >/dev/null 2>&1; then
  echo "python3 not found. Install Python 3.10+: https://www.python.org/downloads/" >&2
  exit 1
fi
"$PYTHON" - "$PYTHON" <<'EOF' || exit 1
import sys
if sys.version_info < (3, 10):
    print(f"error: {sys.argv[1]} is Python "
          f"{sys.version_info[0]}.{sys.version_info[1]}."
          f"{sys.version_info[2]}; showproof needs Python 3.10+.",
          file=sys.stderr)
    print("Make the venv with a newer Python instead, e.g. "
          "python3.11 -m venv .venv, activate it, and re-run "
          "./install.sh; or install Python 3.10+: "
          "https://www.python.org/downloads/", file=sys.stderr)
    sys.exit(1)
EOF

# A python without pip (minimal Debian/Ubuntu, some conda envs)
# used to fail at the install step and get blamed on PEP 668.
if ! "$PYTHON" -c "import pip" 2>/dev/null; then
  echo "error: $PYTHON has no pip module." >&2
  echo "Use a venv (python3 -m venv .venv, which bundles pip)," >&2
  echo "or install pip for this Python (e.g. apt install python3-pip)." >&2
  exit 1
fi

# ffmpeg/ffprobe: only needed for video checks, warn but don't block.
for tool in ffmpeg ffprobe; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    echo "note: $tool not found — video checks will fail until FFmpeg is installed."
    echo "      macOS: brew install ffmpeg | Debian/Ubuntu: sudo apt install ffmpeg"
    echo "      Windows: choco install ffmpeg | https://ffmpeg.org/download.html"
  fi
done

EXTRA=""
[ "$WANT_YAML" = "1" ] && EXTRA="[yaml]"

# Resolve symlinks: `ln -s checkout/install.sh ~/bin/` must still
# install the checkout, not the symlink's directory. Portable
# readlink loop (macOS readlink has no -f).
SCRIPT_PATH=$0
while [ -L "$SCRIPT_PATH" ]; do
  LINK_DIR=$(CDPATH='' cd -- "$(dirname -- "$SCRIPT_PATH")" && pwd)
  SCRIPT_PATH=$(readlink "$SCRIPT_PATH")
  case "$SCRIPT_PATH" in
    /*) ;;
    *) SCRIPT_PATH="$LINK_DIR/$SCRIPT_PATH" ;;
  esac
done
SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$SCRIPT_PATH")" && pwd)
if [ ! -f "$SCRIPT_DIR/pyproject.toml" ]; then
  echo "error: no pyproject.toml next to install.sh ($SCRIPT_DIR);" >&2
  echo "run ./install.sh from a showproof checkout" >&2
  echo "(--from-pypi refuses until showproof is published)." >&2
  exit 1
fi
TARGET="$SCRIPT_DIR$EXTRA"

if [ "$PIP_USER" = "--user" ]; then
  echo "note: not in a venv/conda env; trying a --user install." >&2
  echo "      On PEP 668 systems (Debian/Ubuntu) this will be" >&2
  echo "      refused — --user does not bypass PEP 668. The" >&2
  echo "      supported route there is venv-only (or pipx):" >&2
  echo "        python3 -m venv .venv && source .venv/bin/activate" >&2
  echo "        ./install.sh" >&2
fi
echo "Installing $TARGET ..."
# $PIP_USER is intentionally unquoted: empty inside a venv.
# shellcheck disable=SC2086
if ! "$PYTHON" -m pip install $PIP_USER "$TARGET"; then
  echo "" >&2
  if [ "$PIP_USER" = "--user" ]; then
    echo "Install failed. Outside a venv, the usual cause on" >&2
    echo "Debian/Ubuntu is PEP 668: the system Python is externally" >&2
    echo "managed and refuses pip installs, including --user;" >&2
    echo "venv-only (or pipx) there:" >&2
    echo "  python3 -m venv .venv && source .venv/bin/activate && ./install.sh" >&2
    echo "  pipx install .    # from this checkout" >&2
    echo "If pip's error above says something else (network, build)," >&2
    echo "that error is the one to fix; the venv route is still the" >&2
    echo "supported one." >&2
  else
    # Inside a venv/conda env PEP 668 is not the cause; blaming it
    # sent users to recreate the venv they were already in. The
    # common in-venv failure is build isolation fetching
    # setuptools>=77 with no network.
    echo "Install failed inside the venv/conda env, so PEP 668 is" >&2
    echo "not the cause; read pip's error above. The common one is" >&2
    echo "build isolation downloading setuptools>=77 with no" >&2
    echo "network. Offline routes: install a prebuilt wheel" >&2
    echo "(python -m pip install --no-index --force-reinstall" >&2
    echo "<exact-wheel-filename>), or, only if setuptools>=77 is" >&2
    echo "already in this venv, python -m pip install" >&2
    echo "--no-build-isolation ." >&2
  fi
  exit 1
fi

# pip exiting 0 is not the install working (a stale same-version
# package, a broken entry point, user-site disabled). Prove the
# installed package answers before printing Done; -m form because
# the bare command may not be on PATH yet (handled below).
if ! VERSION_OUT=$("$PYTHON" -m showproof --version 2>&1); then
  echo "" >&2
  echo "error: pip reported success but '$PYTHON -m showproof" >&2
  echo "--version' failed:" >&2
  echo "  $VERSION_OUT" >&2
  echo "The install is not usable yet; do not trust a later" >&2
  echo "'showproof doctor' from another Python. Re-run inside a" >&2
  echo "fresh venv (python3 -m venv .venv, activate, ./install.sh)" >&2
  echo "and keep pip's full output if it still fails." >&2
  exit 1
fi

# pip succeeding is not the command working: a --user install
# lands in ~/.local/bin (or the platform user-scripts dir),
# which is often not on PATH yet -- especially when pip just
# created it. Printing "showproof doctor" as the next step and
# letting the shell answer "command not found" is a broken
# install wearing a Done banner, so say where it went.
SHOWPROOF_CMD=showproof
SCRIPTS_DIR=$("$PYTHON" -c '
import os, sys, sysconfig
scheme = os.name + "_user" if sys.argv[1] == "--user" else None
print(sysconfig.get_path("scripts", scheme))' "$PIP_USER" \
  2>/dev/null || true)
RESOLVED=$(command -v showproof 2>/dev/null || true)
if [ -n "$SCRIPTS_DIR" ] && [ -x "$SCRIPTS_DIR/showproof" ] \
    && [ -n "$RESOLVED" ] && [ "$RESOLVED" != "$SCRIPTS_DIR/showproof" ]; then
  # Bare `showproof` resolves, but to a different install than the
  # one just made (stale PATH entry shadowing this venv/user
  # install): next steps must run the new one, not the old.
  SHOWPROOF_CMD="$SCRIPTS_DIR/showproof"
  echo "" >&2
  echo "note: 'showproof' on PATH is $RESOLVED, not the install" >&2
  echo "      just made in $SCRIPTS_DIR. Next steps below use the" >&2
  echo "      new one by full path; fix PATH order (or activate" >&2
  echo "      the venv) to make bare 'showproof' mean this install." >&2
elif [ -z "$RESOLVED" ]; then
  echo "" >&2
  echo "note: 'showproof' is not on PATH in this shell yet." >&2
  if [ -n "$SCRIPTS_DIR" ]; then
    # Next steps below must name a command that runs in THIS
    # shell, not the bare name that just failed to resolve.
    SHOWPROOF_CMD="$SCRIPTS_DIR/showproof"
    echo "      pip installed it into: $SCRIPTS_DIR" >&2
    echo "      Add that directory to PATH (then open a new" >&2
    echo "      shell), or run it by full path meanwhile:" >&2
    echo "        $SCRIPTS_DIR/showproof doctor" >&2
  else
    SHOWPROOF_CMD="$PYTHON -m showproof"
    echo "      Add pip's scripts directory for $PYTHON to" >&2
    echo "      PATH, then open a new shell. Until then use:" >&2
    echo "        $PYTHON -m showproof doctor" >&2
  fi
fi

echo ""
echo "Done ($VERSION_OUT). Next steps:"
echo "  $SHOWPROOF_CMD doctor           # what's ready, what's missing"
echo "  $SHOWPROOF_CMD init claim.json  # starter claim (FAILs until real)"
echo "  $SHOWPROOF_CMD check claim.json # verify it: PASS or FAIL, with reasons"
echo "  $SHOWPROOF_CMD fix claim.json   # repair measurable video failures, then re-prove"
echo ""
echo "Note: 'showproof fix' and video-score checks use a vendored"
echo "video engine built into showproof. A real slopgone install is"
echo "optional and preferred when present; nothing extra to install."
echo "Run '$SHOWPROOF_CMD doctor' to see what's ready. Optional"
echo "tools reading missing there do not mean this install failed;"
echo "only the core row (Python) blocks every check."
echo ""
echo "Security: claim files can run commands. Only run claims you trust."
echo "See SECURITY.md."
