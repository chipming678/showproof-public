#!/bin/bash
# Generic showproof stop hook (Codex, Gemini CLI, any harness that
# runs a command before accepting "done" and treats exit 2 as
# "keep working"). Copy beside showproof_stop_hook.py, chmod +x.
# Default mode: receipt -- block unless a fresh PASS receipt
# matches the current claim hash and evidence files.
set -u
here="$(cd "$(dirname "$0")" && pwd)"
exec python3 "$here/showproof_stop_hook.py" "$@"
