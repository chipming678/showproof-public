#!/bin/sh
# Regenerate the committed self-proof bundle safely.
#
# The claim runs the FULL test suite in 16 sequential resumable
# shards (14400s timeout in claim.json),
# so this is a quiet-machine job: preflight refuses a contended
# machine, a dirty tree, or staging/TMPDIR inside a git repo.
# The new bundle is built in a staging dir OUTSIDE the repo and
# copied over examples/self-proof/ only after the claim PASSes
# and post-checks pass. On FAIL the committed bundle is untouched.
#
# Usage:
#   sh examples/self-proof/regen.sh [--dry-run] [--force]
#       [--staging DIR] [--tmpdir DIR] [--skip-collect]
#
#   --dry-run       preflight only; print the exact regen command
#   --force         proceed despite contention / dirty tree
#   --staging DIR   bundle staging dir (default: under ~/.cache)
#   --tmpdir DIR    TMPDIR for the suite (default: under ~/.cache;
#                   must be real disk outside any git repo, never
#                   a small tmpfs /tmp)
#   --skip-collect  skip the pytest --collect-only preflight
#                   (tests of this script only; a real regen
#                   should collect first)
#
# Test hooks (used by tests/test_swarm3_selfproof_regen.py):
#   SHOWPROOF_REGEN_CHECK_CMD  shell command run instead of the
#                              real claim check; receives the
#                              staging dir as $1
#   SHOWPROOF_REGEN_DEST       copy-in destination override
#   SHOWPROOF_REGEN_LOAD1 / _MEM_KB / _NPROC / _DIRTY
#                              contention / dirty-tree inputs
set -eu

SCRIPT_DIR=$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)
REPO=$(CDPATH='' cd -- "$SCRIPT_DIR/../.." && pwd)
CLAIM="$SCRIPT_DIR/claim.json"
DEST=${SHOWPROOF_REGEN_DEST:-$SCRIPT_DIR}
DRY_RUN=0
FORCE=0
SKIP_COLLECT=0
STAGING=""
REGEN_TMPDIR=""

while [ $# -gt 0 ]; do
    case "$1" in
        --dry-run) DRY_RUN=1 ;;
        --force) FORCE=1 ;;
        --skip-collect) SKIP_COLLECT=1 ;;
        --staging) shift; STAGING=$1 ;;
        --tmpdir) shift; REGEN_TMPDIR=$1 ;;
        -h|--help)
            sed -n '2,30p' "$0" | sed 's/^# \{0,1\}//'
            exit 0 ;;
        *)
            echo "regen: unknown argument: $1" >&2
            exit 2 ;;
    esac
    shift
done

die() {
    echo "regen: REFUSED: $1" >&2
    exit 1
}

# True if $1 is inside the repo or inside any git working tree.
inside_git() {
    case "$1" in
        "$REPO"|"$REPO"/*) return 0 ;;
    esac
    _dir=$1
    while [ "$_dir" != "/" ] && [ -n "$_dir" ]; do
        [ -e "$_dir/.git" ] && return 0
        _dir=$(dirname -- "$_dir")
    done
    return 1
}

HEAD=$(git -C "$REPO" rev-parse HEAD 2>/dev/null || echo unknown)
HEAD_SHORT=$(git -C "$REPO" rev-parse --short HEAD 2>/dev/null \
    || echo unknown)
echo "regen: repo $REPO"
echo "regen: HEAD $HEAD"

# --- clean tree ---------------------------------------------------
DIRTY=${SHOWPROOF_REGEN_DIRTY-$(git -C "$REPO" status --porcelain \
    2>/dev/null || echo "?")}
if [ -n "$DIRTY" ]; then
    echo "regen: working tree is dirty:" >&2
    echo "$DIRTY" | head -20 >&2
    [ "$FORCE" -eq 1 ] \
        || die "dirty tree (the receipt must describe HEAD; commit or stash, or pass --force)"
    echo "regen: --force given, continuing on a dirty tree" >&2
fi

# --- staging + TMPDIR outside any git repo ------------------------
[ -n "$STAGING" ] \
    || STAGING="$HOME/.cache/showproof-self-proof-staging-$HEAD_SHORT"
[ -n "$REGEN_TMPDIR" ] \
    || REGEN_TMPDIR="$HOME/.cache/showproof-self-proof-tmp-$HEAD_SHORT"
case "$STAGING" in /*) ;; *) STAGING="$PWD/$STAGING" ;; esac
case "$REGEN_TMPDIR" in /*) ;; *) REGEN_TMPDIR="$PWD/$REGEN_TMPDIR" ;; esac
inside_git "$STAGING" \
    && die "staging dir is inside a git repo: $STAGING"
inside_git "$REGEN_TMPDIR" \
    && die "TMPDIR is inside a git repo (non-repo tests would judge the wrong tree): $REGEN_TMPDIR"
echo "regen: staging $STAGING"
echo "regen: TMPDIR  $REGEN_TMPDIR"

# --- contention: load + available RAM -----------------------------
LOAD1=${SHOWPROOF_REGEN_LOAD1:-$(cut -d' ' -f1 /proc/loadavg)}
NPROC=${SHOWPROOF_REGEN_NPROC:-$(nproc 2>/dev/null || echo 1)}
MEM_KB=${SHOWPROOF_REGEN_MEM_KB:-$(awk '/^MemAvailable:/ {print $2}' \
    /proc/meminfo)}
echo "regen: load1 $LOAD1 on $NPROC cpu(s), MemAvailable ${MEM_KB} kB"
CONTENDED=$(awk -v load1="$LOAD1" -v n="$NPROC" -v mem="$MEM_KB" \
    'BEGIN { print (load1 > 0.75 * n || mem < 393216) ? 1 : 0 }')
if [ "$CONTENDED" -eq 1 ]; then
    [ "$FORCE" -eq 1 ] \
        || die "machine is contended (load1 $LOAD1 / $NPROC cpu, MemAvailable ${MEM_KB} kB; want load <= 0.75/cpu and >= 384 MiB free; suite is sequential sharded/resumable). Wait for a quiet window or pass --force"
    echo "regen: --force given, continuing on a contended machine" >&2
fi

# --- tools + pytest workaround ------------------------------------
for tool in python3 ffmpeg ffprobe git; do
    command -v "$tool" >/dev/null 2>&1 \
        || die "required tool not on PATH: $tool"
done
# VM restarts wipe system pytest and PYTHONNOUSERSITE=1 hides the
# home copy; putting the user site-packages on PYTHONPATH makes
# the claim's `python3 -m pytest` run as written (verified
# 2026-12-16). src/ first so the checkout under test wins.
USER_SITE=$(python3 -c 'import site; print(site.getusersitepackages())')
REGEN_PYTHONPATH="$REPO/src"
[ -d "$USER_SITE" ] && REGEN_PYTHONPATH="$REGEN_PYTHONPATH:$USER_SITE"
echo "regen: PYTHONPATH $REGEN_PYTHONPATH"

if [ "$SKIP_COLLECT" -eq 0 ]; then
    echo "regen: preflight collect-only (proves pytest imports and the suite collects)..."
    COLLECT_LOG=$(mktemp)
    mkdir -p "$REGEN_TMPDIR"
    if ! (cd "$REPO" && TMPDIR="$REGEN_TMPDIR" \
            PYTHONPATH="$REGEN_PYTHONPATH" \
            python3 -m pytest tests/ --collect-only -q) \
            >"$COLLECT_LOG" 2>&1; then
        tail -20 "$COLLECT_LOG" >&2
        rm -f "$COLLECT_LOG"
        die "pytest --collect-only failed; fix that before a regen"
    fi
    tail -1 "$COLLECT_LOG"
    rm -f "$COLLECT_LOG"
fi

echo "regen: exact command:"
echo "  TMPDIR=$REGEN_TMPDIR PYTHONPATH=$REGEN_PYTHONPATH python3 -m showproof check $CLAIM --bundle $STAGING"
if [ "$DRY_RUN" -eq 1 ]; then
    echo "regen: dry run only; nothing run, committed bundle untouched"
    exit 0
fi

# --- run into staging; committed bundle untouched on FAIL ---------
mkdir -p "$STAGING" "$REGEN_TMPDIR"
printf '%s\n' "$HEAD" >"$STAGING/REGEN-HEAD.txt"
set +e
if [ -n "${SHOWPROOF_REGEN_CHECK_CMD:-}" ]; then
    sh -c "$SHOWPROOF_REGEN_CHECK_CMD" regen-check "$STAGING"
else
    TMPDIR="$REGEN_TMPDIR" PYTHONPATH="$REGEN_PYTHONPATH" \
        python3 -m showproof check "$CLAIM" --bundle "$STAGING"
fi
RC=$?
set -e
if [ "$RC" -ne 0 ]; then
    echo "regen: claim check exited $RC; staging kept at $STAGING" >&2
    echo "regen: committed bundle in $DEST was NOT touched" >&2
    exit "$RC"
fi

# --- post-PASS checks before any copy-in --------------------------
for f in index.html receipt.json receipt.md; do
    [ -f "$STAGING/$f" ] || die "staging bundle missing $f; not copying"
done
if grep -rIl '/home/' "$STAGING" --exclude=REGEN-HEAD.txt \
        | grep -q .; then
    grep -rIl '/home/' "$STAGING" --exclude=REGEN-HEAD.txt >&2
    die "staging bundle leaks /home/ paths (above); not copying"
fi
python3 - "$STAGING/receipt.json" "$CLAIM" "$REPO" <<'PY'
import json
import os
import re
import sys

receipt_path, claim_path, repo = sys.argv[1:4]
sys.path.insert(0, os.path.join(repo, "src"))
from showproof.claim import load_claim
from showproof.strength import proof_strength

receipt = json.load(open(receipt_path))
problems = []
if receipt.get("verdict") != "PASS":
    problems.append(f"verdict is {receipt.get('verdict')!r}, not PASS")
if receipt.get("passed") != receipt.get("total"):
    problems.append(
        f"passed {receipt.get('passed')}/{receipt.get('total')}")
claim_score = proof_strength(load_claim(claim_path))["score"]
receipt_score = receipt.get("proof_strength", {}).get("score")
if receipt_score != claim_score:
    problems.append(
        f"receipt strength {receipt_score} != claim strength "
        f"{claim_score} (stale or tampered receipt)")
stdout = ""
for check in receipt.get("checks", []):
    if "full test suite" in check.get("name", ""):
        stdout = check.get("evidence", {}).get("stdout", "")
counts = re.findall(r"(\d+) passed", stdout)
if not counts:
    problems.append("no '<N> passed' test count in suite evidence")
if problems:
    for problem in problems:
        print(f"regen: post-check: {problem}", file=sys.stderr)
    sys.exit(1)
print(f"regen: post-checks ok: PASS "
      f"{receipt['passed']}/{receipt['total']}, strength "
      f"{receipt_score}/100, suite {counts[-1]} passed")
PY

# --- copy-in (only reached on PASS + clean post-checks) -----------
mkdir -p "$DEST/evidence"
cp "$STAGING/index.html" "$STAGING/receipt.json" \
    "$STAGING/receipt.md" "$DEST/"
if [ -d "$STAGING/evidence" ]; then
    rm -rf "$DEST/evidence"
    cp -R "$STAGING/evidence" "$DEST/evidence"
fi
for f in "$STAGING"/frame-*.jpg "$STAGING"/image-*.png; do
    [ -f "$f" ] && cp "$f" "$DEST/"
done
echo "regen: bundle copied into $DEST (HEAD $HEAD_SHORT)"
echo "regen: bundle-screenshot.png is NOT regenerated by check; refresh it by hand if the bundle look changed"
echo
echo "regen: PIN-FLIP LIST - flip these in the SAME commit as the new bundle:"
echo "  1. examples/self-proof/README.md: delete the 'Known stale' paragraph"
grep -rl 'Known stale\|/home/' "$REPO/tests" --include='*.py' \
    | sed "s|^$REPO/|  2. |" \
    | sed 's|$|: stale-bundle pins (receipt score 90, home paths, Known stale) flip to fresh-bundle pins (score = claim score, no /home/, no stale note)|'
echo "  (known at prep time: tests/test_loop200_docs.py and"
echo "   tests/test_loop278_docs.py, plus loop205/213/231/243/264)"
echo "  3. CHANGELOG.md: note the regeneration + suite test count"
echo "  4. Re-run the flipped pin tests, then commit bundle + pins together"
