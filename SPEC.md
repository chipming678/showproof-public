# showproof — visual proof-of-done for AI agents
Promise: "Done isn't done until there's a receipt."
Agent writes a claim (what it says it did + checks), showproof verifies
each check with real evidence, outputs PASS/FAIL/PARTIAL verdict +
evidence bundle (JSON + HTML). Exit 1 on FAIL/PARTIAL so agents/CI
cannot claim done. Declared requirements (pinned manifest or inline)
must each map to check(s) or explicit not_proven; partial coverage
is PARTIAL with strength capped below 80, never a plain PASS;
undeclared requirements are labelled not_declared on the receipt.

Check types (15): file, command, git, image, screenshot, video,
video-score, diff, audio, url, json, text, document, data, archive.
Full field reference: docs/claim-format.md.

CLI (17 subcommands): doctor, check, prove, fix, watch, init, verify-dir,
badge, explain, lint, interrogate, log, compare, pr-comment, completions, draft-claim, lock-inputs. `showproof --help`
is the source of truth. `prove` is the one-command full route:
lint -> interrogate -> check in order, gate 80 by default,
compact stdout, and the tool writes the receipt itself
(`.showproof/receipt.json`; a FAIL receipt replaces any stale
PASS, exit 1; usage/claim error exit 2, no verdict). The receipt
carries a `route` record of each stage. A typed PASS/DONE is
not a verdict: the agent-hooks pack rejects it without a
matching fresh receipt. `doctor --claim PATH` preflights one
claim's tools only (required vs degraded; runs nothing, exit 1
when a needed tool blocks, 2 when the claim does not load). Init templates (6): code, video, web, api,
document, data; `init --from ARTIFACT` scaffolds a claim by
measuring a real artifact instead. `--min-strength` gate on check, prove
(default 80), verify-dir, lint, fix, badge, watch (watch reports
FAIL, Ctrl-C still exits 0). History is a tamper-evident hash chain:
`log --verify-chain` (docs/chain.md).
Skill: skills/showproof/SKILL.md forcing agents to produce a receipt
before claiming done. MCP: showproof-mcp (showproof_check, showproof_prove,
showproof_fix, showproof_lint, showproof_explain,
showproof_compare tools; prove defaults gate 80;
lint/explain/compare run nothing).
