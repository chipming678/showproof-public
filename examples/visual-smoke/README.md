# Visual smoke: captured visual-layer outputs

Fixtures and captured outputs for the visual checks: blank image,
contact sheets, frame extraction, image diff (self/other), and
PASS/FAIL stamps. These are not claims — nothing here is run by
`showproof verify-dir examples` or `showproof check` — and the
folder is pruned from the sdist (`MANIFEST.in`).

`evidence.json` is a capture-time snapshot, not a live receipt:
its source video/frames lived outside the repo (paths recorded as
`<external>/...`, not shipped), so its byte counts and hashes
describe that capture and may drift from the PNGs beside it
(e.g. `stamped-pass.png` was re-rendered after capture). Treat it
as a record of the output shape, not as proof of the current
files. The `asr-speech-short.slopgone-*.png` names keep the
capture's original filenames so the snapshot stays traceable.
