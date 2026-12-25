# Tamper-evident history chain

[← README](../README.md) · [Install](install.md) · [Recipes](recipes.md) · [Claim format](claim-format.md) · [Reference](reference.md) · [A/B results](ab-results.md) · [Benefit results 2026-12-22](benefit-results-2026-12-22.md) · [Benefit held-out results 2026-12-25](benefit-heldout-results-2026-12-25.md) · [Benefit results template](benefit-results-template.md) · [Scaffold](scaffold.md) · [Integrations](integrations.md) · [Completions](completions.md) · **Chain** · [FAQ](faq.md) · [Architecture](architecture.md) · [Light mode](light-mode.md)

`showproof log` answers "what passed, when". The hash chain answers
the harder question: "is this history the one that was actually
recorded?" Every verdict appended to `.showproof/history.jsonl` is
sealed into a chain, so editing a recorded FAIL into a PASS, deleting
the embarrassing run, inserting a verdict that never happened, or
reordering runs breaks verification.

```bash
showproof check claim.json        # appends a sealed verdict
showproof log --verify-chain      # VALID / BROKEN / nothing to verify
showproof log --verify-chain --json   # machine report incl. head_hash
```

Exit codes follow the CLI contract: `0` chain valid, `1` chain
broken (a recorded verdict was tampered with), `2` nothing sealed to
verify — no history yet, or only pre-chain legacy entries. A gate
with nothing to check never passes vacuously, so
`log --verify-chain` is safe to put in CI as-is.

## How an entry is sealed

Each appended entry gains three fields (plus a fourth when signing):

| Field | Meaning |
|---|---|
| `chain_v` | Chain format version (`1`). |
| `prev_hash` | `entry_hash` of the previous entry; 64 zeroes (genesis) for the first. |
| `entry_hash` | SHA-256 over a domain separator, `prev_hash`, and the canonical JSON of the entry. |
| `sig` | HMAC-SHA256 of `entry_hash`; only when `SHOWPROOF_CHAIN_KEY` is set. |

Sealing happens inside `append_history`, under a file lock, so
concurrent `check` runs cannot fork the chain by both sealing onto
the same head. Caller-supplied chain fields are stripped and
re-sealed — copying an old entry and re-appending it does not let it
impersonate its original position. Entries that are not strict JSON
(NaN, circular, huge ints) are refused with a warning instead of
being written unsealed.

Verification recomputes every link over the whole file. It is a
whole-file property, so `--verify-chain` refuses to combine with
`--trend`, `--fail-on-regression`, or `--claim` (a filtered window
would cut links and call the cut tampering). Unlike plain `log`
reading — which skips corrupt lines to stay readable — verification
treats a non-empty unparseable line (bad JSON, duplicate keys, NaN,
a non-object, nesting past the history reader's cap) as a break:
that is what a torn or hand-forged entry looks like, and skipping
it would let a deleted verdict hide as "corruption". Both readers
apply the same line/nesting caps, so an entry cannot verify here
while being invisible to `log`. Verification streams line by line;
memory does not grow with history size.

## Signing with a key

A hash chain alone is tamper-*evident*, not tamper-proof: whoever
can rewrite the whole file can recompute the whole chain. Setting a
key closes that hole — entries carry an HMAC that a file-rewriter
without the key cannot forge:

```bash
export SHOWPROOF_CHAIN_KEY="$(cat ~/.config/showproof/chain-key)"
showproof check claim.json        # entries now carry sig
showproof log --verify-chain      # verifies signatures too
```

Windows PowerShell (no `export`/`$(cat ...)`):
`$env:SHOWPROOF_CHAIN_KEY = (Get-Content -Raw
"$HOME\.config\showproof\chain-key").Trim()` — the trim matters:
a trailing newline left in the value is a different key. cmd:
`set /p SHOWPROOF_CHAIN_KEY=<%USERPROFILE%\.config\showproof\chain-key`.

Rules that keep signing from being theatre:

- The key comes from the environment only — never a CLI flag (argv
  is visible in `ps`), never written to disk or into the history by
  showproof. An empty value means unset.
- Signed entries verified *without* the key are **broken**, not
  skipped. "Signed, trust me" is what the signature exists to stop.
- Unsigned chained entries verified *with* a key set are **broken**
  (downgrade): once history is signed, an unsigned entry is a
  forgery until proven otherwise. So turn the key on before the
  first entry you care about, or start a fresh history file —
  mixing signed and unsigned chained entries never verifies.
- Keep the key outside the repo (CI secret, password manager). A key
  committed next to the history signs nothing. An entry that quotes
  the key itself has it scrubbed before sealing, so the signature
  never sits next to its own secret in plaintext.
- **No key rotation in place.** Entries carry no key id, so rotating
  `SHOWPROOF_CHAIN_KEY` makes every previously signed entry report
  "signature mismatch (forged entry or wrong key)" — verification
  cannot tell a rotation from a forgery, and says so. To rotate:
  verify with the old key, anchor the head hash, then start a fresh
  history file under the new key.

## Legacy entries

History written before the chain existed has no chain fields. Those
entries are allowed as a prefix: the report counts them
(`legacy_prefix`), and the first sealed entry anchors to a hash of
the last legacy entry, so that entry cannot be edited afterwards
without detection. Earlier legacy entries are **not** protected —
verification says so in its output instead of hiding it. A file with
only legacy entries reports `UNCHAINED` and exits `2`; the next
`check` starts the chain. An entry carrying `sig`/`chain_v` but no
hashes is not legacy — pre-chain entries never had those fields —
it is a sealed entry someone unsealed, and verification reports it
broken; so is a `sig: null` on a chained entry (nulling the
signature is a downgrade, not an unsigned entry). The regression gate (`log --fail-on-regression`) also
verifies the chain: a broken chain exits `1` there too, so editing
a FAIL into a PASS cannot flip the gate green, and it exits `1`
whenever the latest recorded verdict is FAIL; unchained legacy
history still gates on the diff alone unless `SHOWPROOF_CHAIN_KEY`
is set, in which case unsealed history is a downgrade (exit `2`).

## Honest limits

- **Tail truncation.** Deleting the newest entries leaves a shorter
  chain that still verifies. Defence: anchor the head hash outside
  the repo — the `--json` report's `head_hash`, committed, printed
  in a CI log, or pasted in a PR — and compare it later. The same
  anchor also catches a whole-file rewrite of an unsigned chain
  (the head moves even though the forged chain verifies).
- **Whole-file rewrite, unsigned.** Without a key or an anchored
  head, a fully re-sealed forgery verifies. Use one of the two.
- **Forked histories do not merge.** Two branches that each append
  onto the same head (the classic git merge of `history.jsonl`)
  verify **BROKEN** at the second branch's first entry — there is
  no merge/re-seal tool, because re-sealing someone else's entries
  is exactly the forgery the chain exists to catch. Keep one
  branch's file, or start fresh and anchor both heads.
- **Plain `log` is the forgiving reader.** It skips corrupt lines
  to stay readable, so a torn newest entry can leave an older PASS
  as the latest shown. `--verify-chain` (and the regression gate,
  which verifies too) is the fail-closed reader: any corrupt line
  is a break. A directory/FIFO at the history path is an error in
  every `log` mode, never "no history yet".
- **Durability is best-effort.** Appends are a single locked write
  (the lock wait is bounded: a holder that never releases skips
  the record with a warning rather than parking the run or
  appending unlocked into a fork; a hardlinked history path is
  refused outright, since appending would write through the
  alias into whatever else names the inode, and a writer that
  ignores the lock and truncates/appends mid-append -- rotation
  copytruncate is the honest shape -- skips the record rather
  than sealing onto a vanished head) followed by `fsync` on regular
  files, but a crash can still tear
  or lose the newest entry on filesystems that refuse or lie about
  fsync; verification then reports the torn line as a break rather
  than trusting it.
- **The chain proves the record, not the run.** It shows the
  verdicts were not altered after recording; whether the checks
  themselves were strong is what proof strength and `lint` judge.

## Python API

```python
from showproof import verify_history_file, verify_entries, seal_entry

report = verify_history_file(".showproof/history.jsonl", key=None)
report["ok"], report["status"]        # True, "valid"
report["head_hash"]                   # anchor this externally
report["first_bad_index"], report["reason"]   # when broken
```

`verify_entries(entries, key=None)` is the pure form over already
parsed entries; `seal_entry(entry, prev_hash, key=None)` seals one
entry without mutating it.
