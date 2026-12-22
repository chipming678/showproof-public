# Agent stop-hook pack: no "done" without a fresh PASS receipt

A skill is guidance; a hook is enforcement. This pack blocks an
agent from finishing until proof exists and is current. It never
asks for approval: it allows the stop, or blocks it with one
compact line naming the fix (token-cheap on purpose).

## The rule it enforces

Default mode (`receipt`): the stop is allowed only when **all**
of these hold right now:

- a PASS receipt exists (`receipt.json`, `evidence/receipt.json`,
  or `.showproof/receipt.json` beside the claim;
  `SHOWPROOF_RECEIPT` overrides);
- the receipt is a clean PASS, recomputed from its check list —
  a hand-edited `verdict` does not count;
- proof strength and the receipt's own strength gate are
  at/above the hook gate (`SHOWPROOF_MIN_STRENGTH`, default
  80, the full-route bar), the receipt's checks match the
  claim's checks exactly (count, names, types), a prove
  `route` record clears the same gate with every attack
  survived, and light/warn-cap receipts are rejected unless
  explicitly allowed (`SHOWPROOF_ALLOW_LIGHT` /
  `SHOWPROOF_ALLOW_WARN_CAP`);
- the receipt is fresh: `checked_at` within
  `SHOWPROOF_MAX_AGE_SECONDS` (default 3600) and not in the
  future;
- `claim_hash` in the receipt matches the claim file as it
  stands now (edit the claim, the old receipt stops counting);
- no evidence file named in the claim changed after the receipt
  was written — by mtime, and by content where the claim or
  receipt pins a sha256, so resetting mtime does not hide an
  edit (edit the work, the old receipt stops counting).

Produce the receipt the hook wants with the one-command full
route (lint -> interrogate -> check; the tool writes the
receipt, a FAIL receipt replaces any stale PASS):

```bash
showproof prove claim.json
```

Other modes: `recheck` runs `showproof prove` at stop time and
gates on the exit code (stronger, pays full-route cost every
stop); `auto` uses the receipt when one exists, else rechecks.
Set with `SHOWPROOF_MODE` or `--mode`. When several receipt
candidates exist, the newest verdict by `checked_at` wins
(FAIL wins ties, mtime never decides), so neither a stale
`receipt.json` nor a touched old PASS can shadow prove's
fresh receipt or FAIL. Prove invalidates every candidate
before anything else runs, even when it then exits 2.

## Typed PASS is not a verdict

When the hook payload carries the agent's final message
(`last_assistant_message` and friends; `--message` /
`SHOWPROOF_MESSAGE` for harnesses that pass it explicitly) and
that text claims PASS/done, the claim is rejected unless a
matching fresh receipt backs it: every typed count
(`PASS 4/4` and variants), strength, and `claim_hash` must
match the receipt exactly — one true quote does not launder
a second invented one. Message text is read from plain,
nested, content-block, and transcript payload shapes. An
invented PASS, a PASS over a stale/mismatched/missing receipt,
and a PASS with no claim file at all all block. Negated wording
("not done", a FAIL report) is not a typed PASS.
`SHOWPROOF_REQUIRE_PROVE=1`/`true`/`yes`/`on` (or
`--require-prove`; an unrecognised boolean value blocks
instead of silently disabling the knob) goes further:
the receipt must carry prove's `route` record with
lint/interrogate/check all pass, so a plain `check` receipt no
longer counts.

## Install per runtime

Copy `showproof_stop_hook.py` plus the wrapper into the runtime's
hooks folder, `chmod +x` both, then register. Registration
formats move between runtime versions — the examples here are
starting points; check your runtime's hook docs if one is
rejected. The core script is runtime-agnostic: exit 2 + one
stderr line blocks, exit 0 allows, except Cursor which reads a
JSON `followup_message` (`--runtime cursor` handles that).

| Runtime | Copy to | Register |
|---|---|---|
| Claude Code | `.claude/hooks/` (`claude-code-stop-hook.sh` + core) | merge `claude-code-settings.json` into `.claude/settings.json` |
| Codex | `.codex/hooks/` (`showproof-stop-hook.sh` + core) | `codex-hooks.json` as `.codex/hooks.json` |
| Cursor | `.cursor/hooks/` (wrapper + core) | `cursor-hooks.json` as `.cursor/hooks.json` |
| Gemini CLI | `.gemini/hooks/` (wrapper + core) | merge `gemini-settings.json` into `.gemini/settings.json` |
| Anything else | anywhere | run `showproof-stop-hook.sh` before accepting "done"; non-zero means keep working |

The Claude wrapper defaults to `recheck` mode (its original
behaviour); the shipped settings example sets
`SHOWPROOF_MODE=receipt`. The generic wrapper defaults to
`receipt`.

## Knobs (environment, each also a flag)

| Knob | Default | Meaning |
|---|---|---|
| `SHOWPROOF_CLAIM` | `claim.json` in project dir | claim file |
| `SHOWPROOF_RECEIPT` | first found candidate | receipt file |
| `SHOWPROOF_MODE` | `receipt` (Claude wrapper: `recheck`) | `receipt` / `recheck` / `auto` |
| `SHOWPROOF_MIN_STRENGTH` | `80` | proof-strength gate (full-route bar) |
| `SHOWPROOF_ALLOW_LIGHT` | unset | `1`/`true` accepts a light-mode receipt (not full proof) |
| `SHOWPROOF_ALLOW_WARN_CAP` | unset | `1`/`true` accepts a warn-cap prove receipt |
| `SHOWPROOF_MAX_AGE_SECONDS` | `3600` | receipt freshness limit |
| `SHOWPROOF_REQUIRE_CLAIM` | unset | `1` blocks when no claim exists |
| `SHOWPROOF_REQUIRE_PROVE` | unset | `1` requires prove's `route` record in the receipt |
| `SHOWPROOF_MESSAGE` | unset | agent final-message text for typed-PASS checking |
| `SHOWPROOF_BIN` | `showproof` | binary for `recheck` mode |
| `SHOWPROOF_FAIL_OPEN` | unset | `1` allows on infrastructure errors |
| `SHOWPROOF_STRICT_LOOP` | unset | `1` ignores `stop_hook_active` |

## Fail-open vs fail-closed, honestly

Fail-closed (block): missing/stale/weak/mismatched/FAIL receipt,
claim changed, evidence changed or missing, unknown receipt
version, `include` claims in receipt mode, missing `showproof`
binary in recheck mode, a typed PASS/done no matching receipt
backs (including with no claim file or `stop_hook_active`), and
-- with `SHOWPROOF_REQUIRE_PROVE=1` -- a receipt with no prove
route.

Deliberate fail-open (allow), each closable:

- **No claim file** — chat-only sessions have nothing to prove.
  Close with `SHOWPROOF_REQUIRE_CLAIM=1`. A typed PASS/done
  closes it by itself: no claim, no receipt, no verdict.
- **`stop_hook_active`** — the hook already blocked once;
  allowing the stop surfaces the failure to the human instead of
  looping forever. Close with `SHOWPROOF_STRICT_LOOP=1` if your
  runtime caps consecutive blocks itself. A typed PASS/done is
  still checked against the receipt on this path.
- **Infrastructure errors** only when `SHOWPROOF_FAIL_OPEN=1` is
  set explicitly. Proof failures still block.

## Limits

A receipt is not signed. This stops an agent claiming done
without current proof; it is not a security boundary against a
hostile agent forging a receipt — use `recheck` mode or CI for
that. Typed-PASS checking only sees message text the harness
puts in the payload (or `--message`); a harness that sends
neither leaves typed claims unchecked, though the receipt rule
still gates the stop. Files not named in the claim are not
covered. Command and URL checks leave no evidence file, so
their freshness is receipt age plus claim hash. Evidence ageing
uses file mtimes with a 2-second grace for whole-second
`checked_at` stamps.
