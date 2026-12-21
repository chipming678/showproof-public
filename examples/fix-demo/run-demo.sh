#!/usr/bin/env bash
# Before/after: bad short FAILs, showproof fix improves it, re-check PASSes.
# Needs: ffmpeg, showproof (video-score/fix engine is vendored in).
set -uo pipefail
cd "$(dirname "$0")" || exit 1
for tool in ffmpeg showproof; do
  command -v "$tool" >/dev/null || { echo "missing: $tool (install showproof: pip install . from repo root)"; exit 2; }
done
./make-bad-short.sh
# Clear this demo's own previous fix outputs first. A tracked
# bad-short.fixed.mp4 ships in the repo so the result can be viewed
# without running anything, but `showproof fix` never overwrites an
# existing .fixed file (it picks .fixed-2, .fixed-3, ... instead) --
# without this, a fresh clone writes bad-short.fixed-2.mp4 and every
# rerun increments, while the README promises bad-short.fixed.mp4.
rm -f bad-short.fixed.mp4 bad-short.fixed-[0-9]*.mp4 claim.fixed.json
echo "=== BEFORE ==="
showproof check claim.json; echo "exit=$? (1 = not done)"
echo "=== FIX ==="
showproof fix claim.json; echo "exit=$?"
echo "=== AFTER ==="
showproof check claim.fixed.json; echo "exit=$? (0 = done, with receipt)"
