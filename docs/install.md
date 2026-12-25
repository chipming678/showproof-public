# Install showproof (CLI + skill, any AI runtime)

[← README](../README.md) · **Install** · [Recipes](recipes.md) · [Claim format](claim-format.md) · [Reference](reference.md) · [A/B results](ab-results.md) · [Benefit results 2026-12-22](benefit-results-2026-12-22.md) · [Benefit held-out results 2026-12-25](benefit-heldout-results-2026-12-25.md) · [Benefit results template](benefit-results-template.md) · [Scaffold](scaffold.md) · [Integrations](integrations.md) · [Completions](completions.md) · [Chain](chain.md) · [FAQ](faq.md) · [Architecture](architecture.md) · [Light mode](light-mode.md)

showproof is two parts: the **CLI** (deterministic checker, Python
3.10+, zero core dependencies) and the **skill**
(`skills/showproof/SKILL.md`, instructions teaching an agent to claim,
check, fix, and attach the receipt). Install both: the skill alone
installs nothing, the CLI alone teaches nothing.

Status: pre-release. **Not on PyPI yet** — there is no
`pip install showproof` and no name is reserved. Install from a
checkout or a wheel file you built/received. ffmpeg/Chromium are
optional (video/screenshot checks); `showproof doctor` says what is
ready.

## If you received `showproof.zip`

`showproof.zip` is the delivery package — the main file. showproof
is the product; the zip is just how it is handed over. Inside are
`START-HERE` (read it first), the skill folder, and the CLI wheel
(`showproof-<version>-py3-none-any.whl`). Unzip it, then install
the wheel from inside the unzipped folder, in a venv. Check the
Python floor first — a venv made by Python 3.9 installs nothing,
it only fails later with a `requires-python` error:

```bash
python3 --version   # must be 3.10+; if older, use e.g. python3.11 below
python3 -m venv .venv && source .venv/bin/activate
python3 -m pip install --no-index ./showproof-<version>-py3-none-any.whl --force-reinstall
showproof --version
showproof doctor
```

Windows (PowerShell; probe `python --version`, else
`py -3 --version` — `python3` there is often a Microsoft Store
stub — and use that winner, 3.10+, in place of `python` below):

```powershell
python -m venv .venv
.venv\Scripts\python.exe -m pip install --no-index .\showproof-<version>-py3-none-any.whl --force-reinstall
.venv\Scripts\showproof.exe --version
.venv\Scripts\showproof.exe doctor
```

Name the exact wheel file present (`<version>` = the version in
its filename) on every OS: Windows cmd/PowerShell do not expand
`*.whl` at all, and a POSIX glob silently picks up a stale wheel
left beside the new one. `--no-index` keeps it offline (zero
dependencies; pip never contacts an index) and
`--force-reinstall` stops pip skipping a same-version wheel and
silently keeping older code. Then copy the skill folder per
section 2 below. Do not `pip install showproof.zip` — the zip is
the package, the `.whl` inside it is the installable CLI.

## 1. CLI

From a checkout, in a venv. This is venv-only on PEP 668 systems:
Debian/Ubuntu system Python refuses bare pip installs, and neither
`pip install --user .` nor `./install.sh` outside a venv bypasses
PEP 668. Activate a venv first (or use `pipx install .`, which
manages its own venv):

```bash
git clone https://github.com/chipming678/showproof-public.git && cd showproof-public
python3 --version   # must be 3.10+; if older, make the venv with
                    # a newer binary, e.g. python3.11 -m venv .venv
python3 -m venv .venv && source .venv/bin/activate
# Windows instead: python -m venv .venv, then activate with
#   PowerShell: .venv\Scripts\Activate.ps1
#   cmd:        .venv\Scripts\activate.bat
python3 -m pip install .   # Windows: python -m pip install .
showproof --version
showproof doctor
```

Windows (PowerShell; `python3` there is often a Microsoft Store
stub — probe `python --version`, else `py -3 --version`, and use
that winner everywhere; no `source`, and `&&` is a parse error in
PowerShell 5.1, so separate commands with `;`):

```powershell
git clone https://github.com/chipming678/showproof-public.git; Set-Location showproof-public
python -m venv .venv
.venv\Scripts\python.exe -m pip install .
.venv\Scripts\showproof.exe --version
.venv\Scripts\showproof.exe doctor
```

Activation (`.venv\Scripts\Activate.ps1`, or `activate.bat` in
cmd) is optional — calling the venv binaries directly always
works, including when PowerShell execution policy refuses
`Activate.ps1` ("running scripts is disabled").

If `python3 -m venv .venv` itself fails with "ensurepip is not
available" (common on Debian/Ubuntu), the venv support package
is missing, not showproof: `sudo apt install python3-venv` (match
your Python, e.g. `python3.12-venv`), delete the half-made
`.venv`, and retry. A venv created without pip
(`--without-pip`) cannot install anything either.

Source installs build with setuptools>=77 (the `pyproject.toml`
floor). pip's build isolation downloads setuptools>=77 on first
install, so that step needs network. `--no-build-isolation` works
offline only if setuptools>=77 is already in the venv.

Alternatives: `pipx install .` from the checkout, `./install.sh`
(fallback installer — run it inside the activated venv;
`./install.sh --from-pypi` refuses while showproof is not yet on
PyPI, it does not attempt a PyPI install), or a prebuilt wheel:

```bash
python3 -m pip wheel . --no-deps -w dist        # build the wheel
python3 -m pip install --no-index dist/showproof-<version>-py3-none-any.whl --force-reinstall
# --force-reinstall: pip skips a same-version wheel, silently
# keeping older code. PEP 668 system Python refusing? Use a venv
# (above) and its python for the install + every command after.
```

Building the wheel has the same build-isolation network note as
above. Installing a wheel you already have is fully offline with
`--no-index` (zero dependencies; pip never contacts an index).
Name the exact wheel file present on every OS (replace
`<version>` with the version in the actual filename; Windows:
`python -m pip install --no-index .\dist\showproof-<version>-py3-none-any.whl --force-reinstall`).
Do not use a `showproof-*.whl` glob: Windows cmd/PowerShell do
not expand `*.whl`, and on POSIX the glob also matches a stale
wheel left in `dist/` from an earlier build, so pip can install
the old code you meant to replace.

Verify the install end to end (installed binary, not the source tree):

```bash
showproof doctor                                # exit 0, tools listed
showproof check examples/01-code-task.claim.json  # PASS, exit 0
```

Reading doctor: `[missing]`/`[broken]` on an *optional* row
(ffmpeg, Chromium, git, Poppler) does not mean the install
failed — it only limits the check types named in that row, and
the `hint:` line under it is the fix if you need them. Doctor
exits 0 while the core row (Python) is ok; a nonzero exit means
fix the core row first (`--strict` also fails on optional rows,
for CI that wants every tool present).

## 2. Skill, per runtime

The skill folder is `skills/showproof/` (`SKILL.md` + `skill.yaml`
+ `recipes/`). Copy the whole folder including `recipes/`; do not
rename it. The copy commands below create the destination folder
first and copy the *contents* (`skills/showproof/.`), so re-running
one to update refreshes files in place instead of nesting a second
`showproof/showproof/` inside the first.

### Claude Code

Plugin (this repo carries `.claude-plugin/` manifests):

```text
/plugin marketplace add chipming678/showproof-public
/plugin install showproof@showproof
```

Or manual copy:

```bash
mkdir -p ~/.claude/skills/showproof
cp -r skills/showproof/. ~/.claude/skills/showproof/   # user-level
# or project-level:
mkdir -p .claude/skills/showproof
cp -r skills/showproof/. .claude/skills/showproof/
```

### Codex

```bash
mkdir -p "${CODEX_HOME:-$HOME/.codex}/skills/showproof"
cp -r skills/showproof/. "${CODEX_HOME:-$HOME/.codex}/skills/showproof/"
# or project-level:
mkdir -p .agents/skills/showproof
cp -r skills/showproof/. .agents/skills/showproof/
```

### Gemini CLI

```bash
mkdir -p ~/.gemini/skills/showproof
cp -r skills/showproof/. ~/.gemini/skills/showproof/
# or project-level:
mkdir -p .gemini/skills/showproof
cp -r skills/showproof/. .gemini/skills/showproof/
```

If your Gemini setup does not load skills from that path, point
`GEMINI.md` at the copied `SKILL.md` ("read
~/.gemini/skills/showproof/SKILL.md before claiming work done").

### Any other agent / manual

No skill system needed: give the agent the whole
`skills/showproof/` folder (`SKILL.md`, `skill.yaml`, and
`recipes/` — `SKILL.md` points into `recipes/`, so `SKILL.md`
alone is incomplete) as instructions (system prompt, rules file,
or pasted context) and make sure `showproof` is on its PATH.
The skill is plain Markdown; nothing in it is runtime-specific.

The copy commands above are POSIX. Windows PowerShell equivalent
(Claude Code shown; swap `.claude` for `.codex`/`.gemini`). Like
the POSIX form it creates the destination `showproof` folder and
copies the *contents* with `-Force`, so re-running it to update
overwrites in place instead of nesting `showproof\showproof\` or
stopping on files that already exist:

```powershell
New-Item -ItemType Directory -Force "$HOME\.claude\skills\showproof"
Copy-Item -Recurse -Force skills\showproof\* "$HOME\.claude\skills\showproof\"
# project-level:
New-Item -ItemType Directory -Force .claude\skills\showproof
Copy-Item -Recurse -Force skills\showproof\* .claude\skills\showproof\
```

Skill installers that read the Agent Skills format also work once the
repo is public, e.g. `npx skills add chipming678/showproof-public`.

## 3. Confirm the agent actually uses it

Ask the agent to do a small task and prove it. A working setup ends
with a receipt it quotes exactly — `PASS n/n`, strength score,
non-claims — produced by running `showproof check`, not by the agent
asserting success. If it says "done" with no receipt, the skill is
not loaded or the CLI is not on PATH; `showproof doctor` separates
the two.

## Update / uninstall

Update: pull the new checkout, reinstall the CLI
(`python3 -m pip install --upgrade .` — a directory install
always replaces the installed copy, unlike a same-version wheel,
which needs `--force-reinstall`), and re-run your runtime's
skill copy commands above — the contents copy refreshes
`SKILL.md`, `skill.yaml`, and `recipes/` in place without
nesting. It does not delete files the new version removed; for a
clean update, delete the copied `showproof` skill folder first,
then copy.
Check version agreement across packaging surfaces any time:

```bash
python3 scripts/check_versions.py   # pyproject, package, skill, plugin, changelog
```

(Windows: the same commands with the probed `python`/`py -3` —
or `.venv\Scripts\python.exe` — in place of `python3`; forward
slashes in script paths work there too.)

Uninstall: `python3 -m pip uninstall showproof` (same Windows
substitution) and delete the copied
`showproof` skill folder from your runtime's skills directory.

Security: claim files can run commands. Only run claims you trust.
See [SECURITY.md](../SECURITY.md).
