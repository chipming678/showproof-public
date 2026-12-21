# showproof — visual proof-of-done for AI agents
Promise: "Done isn't done until there's a receipt."
Agent writes a claim (what it says it did + checks), showproof verifies
each check with real evidence, outputs PASS/FAIL verdict + evidence
bundle (JSON + HTML). Exit 1 on FAIL so agents/CI cannot claim done.

Check types (15): file, command, git, image, screenshot, video,
video-score, diff, audio, url, json, text, document, data, archive.
Full field reference: docs/claim-format.md.

CLI (15 subcommands): doctor, check, fix, watch, init, verify-dir,
badge, explain, lint, interrogate, log, compare, pr-comment, completions, draft-claim. `showproof --help`
is the source of truth. `doctor --claim PATH` preflights one
claim's tools only (required vs degraded; runs nothing, exit 1
when a needed tool blocks, 2 when the claim does not load). Init templates (6): code, video, web, api,
document, data; `init --from ARTIFACT` scaffolds a claim by
measuring a real artifact instead. `--min-strength` gate on check,
verify-dir, lint, fix, badge, watch (watch reports FAIL, Ctrl-C
still exits 0). History is a tamper-evident hash chain:
`log --verify-chain` (docs/chain.md).
Skill: skills/showproof/SKILL.md forcing agents to produce a receipt
before claiming done. MCP: showproof-mcp (showproof_check, showproof_fix,
showproof_lint, showproof_explain, showproof_compare tools;
lint/explain/compare run nothing).
