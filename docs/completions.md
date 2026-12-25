# Shell completions

[← README](../README.md) · [Install](install.md) · [Recipes](recipes.md) · [Claim format](claim-format.md) · [Reference](reference.md) · [A/B results](ab-results.md) · [Benefit results 2026-12-22](benefit-results-2026-12-22.md) · [Benefit held-out results 2026-12-25](benefit-heldout-results-2026-12-25.md) · [Benefit results template](benefit-results-template.md) · [Scaffold](scaffold.md) · [Integrations](integrations.md) · **Completions** · [Chain](chain.md) · [FAQ](faq.md) · [Architecture](architecture.md) · [Light mode](light-mode.md)

`showproof completions <shell>` prints a completion script for **bash**,
**zsh**, or **fish** to stdout. The script is generated from the
installed CLI itself, so it always matches your version's subcommands,
flags, and choice values (for example `init --template` completes
`code video web api document data`, and claim arguments complete
`.json`/`.yaml`/`.yml` files). Regenerate it after upgrading showproof.

## bash

```bash
mkdir -p ~/.local/share/bash-completion/completions
showproof completions bash > ~/.local/share/bash-completion/completions/showproof
```

Open a new shell (or `source` the file) and try `showproof <TAB>`,
`showproof check --<TAB>`, or `showproof check <TAB>` for claim files.
Requires the `bash-completion` package for the per-user completions
directory to be picked up; without it, add this to `~/.bashrc` instead:

```bash
source ~/.local/share/bash-completion/completions/showproof
```

## zsh

Put the script in a directory on your `fpath`, named `_showproof`:

```bash
mkdir -p ~/.zsh/completions
showproof completions zsh > ~/.zsh/completions/_showproof
```

Make sure that directory is on `fpath` **before** `compinit` runs in
`~/.zshrc`:

```zsh
fpath=(~/.zsh/completions $fpath)
autoload -Uz compinit && compinit
```

Open a new shell. If completions don't appear, delete the dump cache
(`rm ~/.zcompdump*`) and restart zsh; if compinit warns about
insecure directories, run `compaudit` and fix the permissions it
lists (zsh silently skips completion files in group/world-writable
directories). Subcommands and flags complete with their help text
as descriptions.

## fish

```bash
mkdir -p ~/.config/fish/completions
showproof completions fish > ~/.config/fish/completions/showproof.fish
```

Fish picks the file up automatically in new shells. Subcommands, flags,
choice values, claim files, and directories complete with descriptions.

## Notes

- The generated script is plain text: read it before installing if you
  like. It only registers completions (the fish script also defines
  four `__showproof_*` helper functions its conditions call); it runs
  nothing at load time.
- Option values complete in every form the CLI accepts:
  `--bundle DIR`, `--bundle=DIR`, `-oFILE`, and unambiguous
  abbreviations such as `--bund DIR` (bash), and completion keeps
  working for the word after any of those forms. Flags can be
  completed again after use (the CLI accepts repeats, last value
  wins). After `--`, only the positional completes, which is how a
  dash-prefixed claim file (`check -- -weird.json`) completes.
  A positional that is already filled is not offered again, and
  claim arguments (`check <TAB>`, `log --claim <TAB>`, …) complete
  `.json`/`.yaml`/`.yml` files in either case, plus directories to
  descend into.
- The same script also registers `showproof-mcp`: it serves with
  no arguments, so only its terminal `-h`/`--help`/`--version`
  flags complete (first word only; no positional or filename is
  ever offered, and nothing completes after a flag).
- The same script also registers the pre-commit entry points
  `showproof-precommit` and `showproof-precommit-lint`: claim files
  complete repeatably, plus exactly the flags each hook forwards
  (derived from the parser filtered by the hook allowlist, so
  `--dry-run`, `--history-file`, and `--light` never complete
  there — the hook refuses light mode). Both entry
  points answer `--help`/`--version` when run manually with no claim
  files; with claim files those flags stay refused, so hook `args:`
  can never exit 0 past a FAIL claim.
- Free-form option values (`--jobs`, `--interval`, `--label`, …)
  deliberately complete nothing instead of offering filenames.
- Flags the CLI rejects together stop completing once the first
  is on the line: `--json`/`--markdown` (check, verify-dir, and
  the check hook), `--light` against `--json`/`--markdown`/`--min-strength`
  on `check` and against `--template`/`--from`/`--suggest` on
  `init`, `--dry-run` against the report writers
  (`--bundle`/`--junit`/`--sarif`/`--markdown`/
  `--github-summary`), `init --template`/`--from`,
  `log --verify-chain` against `--trend`/`--fail-on-regression`/
  `--claim`, and `badge --check` against `-o`/`--bundle`/
  `--exit-zero`. The one conditional conflict stays offered:
  `--github-summary` only clashes with `--json`/`--markdown`
  when `$GITHUB_STEP_SUMMARY` is unset, which completion cannot
  know for the shell the line will run in. In bash, the
  pre-commit entry points also stop offering
  `-h`/`--help`/`--version` once a claim file is on the line
  (they answer only with no claim files) and offer nothing after
  one of them; zsh/fish make help/version mutually exclusive but
  cannot condition them on the claim positional.
- There is no PowerShell/cmd completion. `showproof completions` with
  any shell other than `bash`, `zsh`, or `fish` exits with code 2.
