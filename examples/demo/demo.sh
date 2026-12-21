#!/bin/sh
# showproof demo: same claim, two agents. One lied, one didn't.
# Exit 0 only if the fake FAILS and the real one PASSES.
set -u
cd "$(dirname "$0")" || exit 1
SHOWPROOF="${SHOWPROOF:-showproof}"
command -v "$SHOWPROOF" >/dev/null 2>&1 || SHOWPROOF="python3 -m showproof"

echo "=== Agent says: \"Done! final.mp4 is rendered with captions burned in.\" ==="
echo "\$ showproof check fake.claim.json"
$SHOWPROOF check fake.claim.json
fake_code=$?
echo "exit code: $fake_code"
echo
echo "=== Same claim, honest agent, real evidence ==="
echo "\$ showproof check real.claim.json"
$SHOWPROOF check real.claim.json
real_code=$?
echo "exit code: $real_code"
echo
if [ "$fake_code" -eq 1 ] && [ "$real_code" -eq 0 ]; then
  echo "Demo verdict: the lie was caught, the truth passed. Done isn't done until there's a receipt."
  exit 0
fi
echo "Demo verdict: UNEXPECTED (fake=$fake_code real=$real_code)"
exit 1
