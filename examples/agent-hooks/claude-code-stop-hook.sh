#!/bin/bash
# showproof Stop hook for Claude Code: the agent may not say "done"
# until its claim passes. Exit 2 blocks the stop and sends one
# compact line back to the agent; exit 0 lets it finish.
#
# Install: copy this file AND showproof_stop_hook.py beside it to
# .claude/hooks/, chmod +x, register as a Stop hook (see README.md
# beside this file, or docs/integrations.md "Agents").
#
# Default mode is recheck (run showproof now) for compatibility;
# set SHOWPROOF_MODE=receipt to gate on a fresh PASS receipt
# instead. Knobs: SHOWPROOF_CLAIM, SHOWPROOF_RECEIPT,
# SHOWPROOF_MIN_STRENGTH (default 80), SHOWPROOF_MAX_AGE_SECONDS,
# SHOWPROOF_REQUIRE_CLAIM=1, SHOWPROOF_BIN, SHOWPROOF_FAIL_OPEN=1,
# SHOWPROOF_STRICT_LOOP=1. No approval is ever asked.
set -u
here="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$here/showproof_stop_hook.py" --runtime claude \
  --mode "${SHOWPROOF_MODE:-recheck}" "$@"
