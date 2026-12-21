"""Loop 6: shell completions vs the current CLI (incl. newer flags).

The older test_completions.py checks that names appear *somewhere* in
each script, which false-passes (bash had no ``-h`` at all, but the
substring "-h" matched inside "--help"; a flag under the wrong
subcommand would also pass). These tests parse each script per
subcommand and compare exact flag sets against the live parser, then
drive the generated bash function through the word forms users
actually type: ``--opt value``, ``--opt=value`` (bash splits on ``=``
by default), ``-ovalue``, abbreviations argparse accepts, filled
positionals, ``--``, and filenames with spaces / glob characters.

Run: pytest tests/test_loop6_completions.py
 OR: python3 tests/test_loop6_completions.py
"""
import argparse
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.cli import build_parser  # noqa: E402
from showproof.completions import SHELLS, generate_completion  # noqa: E402
from showproof.templates import TEMPLATE_NAMES  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _surface(parser=None):
    """{command: {options, value_options, choices, positionals,
    metavars, dests}} from the parser, with -h/--help added the way
    every shell must offer them. Tests derive exact expectations
    (template names, shell names, positional slots, value kinds)
    from this instead of hardcoding lists that drift when a
    template/flag/subcommand is added."""
    parser = parser or build_parser()
    surface = {}
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                options, value_options, choices = {"-h", "--help"}, set(), {}
                positionals, metavars, dests = [], {}, {}
                for sub_action in sub._actions:
                    if sub_action.help == argparse.SUPPRESS:
                        continue
                    options.update(sub_action.option_strings)
                    if sub_action.option_strings and sub_action.nargs != 0:
                        value_options.update(sub_action.option_strings)
                    if sub_action.choices:
                        choices[sub_action.dest] = [
                            str(c) for c in sub_action.choices]
                    if sub_action.option_strings:
                        for opt in sub_action.option_strings:
                            dests[opt] = sub_action.dest
                            if isinstance(sub_action.metavar, str):
                                metavars[opt] = sub_action.metavar
                    elif sub_action.dest != "help":
                        positionals.append(sub_action)
                surface[name] = {"options": options,
                                 "value_options": value_options,
                                 "choices": choices,
                                 "positionals": positionals,
                                 "metavars": metavars,
                                 "dests": dests}
    return surface


def _global_options(parser=None):
    parser = parser or build_parser()
    out = {"-h", "--help"}
    for action in parser._actions:
        if action.option_strings and action.help != argparse.SUPPRESS:
            out.update(action.option_strings)
    return out


def _scripts(parser=None):
    return {shell: generate_completion(shell, parser or build_parser())
            for shell in SHELLS}


# ---------------------------------------------------------------------------
# Exact per-subcommand surface, per shell
# ---------------------------------------------------------------------------

def test_bash_flag_sets_exact_per_command():
    script = _scripts()["bash"]
    surface = _surface()
    # Flag dispatch: `cmd)` followed by a compgen -W flag list.
    found = {}
    for match in re.finditer(
            r"^\s+([a-z][a-z-]*)\)\n\s+COMPREPLY=\( \$\(compgen -W "
            r"'([^']*)' -- \"\$cur\"\) \)", script, re.M):
        found[match.group(1)] = set(match.group(2).split())
    assert set(found) == set(surface), sorted(found)
    for name, spec in surface.items():
        assert found[name] == spec["options"], (name, found[name])
        assert "-h" in found[name]  # exact token, not "--help" substring
        assert "--version" not in found[name]
    # Newer flags land under their own subcommand only.
    assert "--dry-run" in found["check"]
    for name in ("check", "fix", "watch", "verify-dir", "badge"):
        assert "--no-commands" in found[name], name
    for name in ("check", "verify-dir"):
        assert "--sarif" in found[name], name
    assert "--sarif" not in found["fix"]
    assert "--fail-on-regression" in found["log"]
    assert "--claim" in found["log"]
    assert "--template" not in found["check"]
    # Top level: exactly the parser's global flags.
    top = re.search(r"compgen -W '(--version[^']*)'", script)
    assert set(top.group(1).split()) == _global_options()


def test_bash_value_kinds_scoped_per_command():
    script = _scripts()["bash"]
    # Value dispatch groups: pattern list -> _showproof_reply <kind>.
    # Scope per function: the pre-commit entry points each carry
    # their own dispatch (both forward --min-strength, so the same
    # bare pattern legitimately appears in two functions); only
    # duplicates within one function shadow each other. The
    # command-scoped mapping below is the main _showproof dispatch.
    mapping = {}
    functions = re.split(r"^(_showproof\w*)\(\) \{", script,
                         flags=re.M)
    bodies = dict(zip(functions[1::2], functions[2::2]))
    assert "_showproof" in bodies
    for name, body in bodies.items():
        patterns_seen = []
        for match in re.finditer(
                r"^\s+(\S+)\)\n\s+_showproof_reply (\w+)",
                body, re.M):
            for pattern in match.group(1).split("|"):
                patterns_seen.append(pattern)
                if name == "_showproof":
                    cmd, _, opt = pattern.partition(":")
                    mapping[(cmd, opt)] = match.group(2)
        assert len(patterns_seen) == len(set(patterns_seen)), \
            f"duplicate case patterns shadow each other in {name}"
    expected = {
        ("check", "--bundle"): "directory",
        ("check", "--junit"): "file",
        ("check", "--sarif"): "file",
        ("verify-dir", "--sarif"): "file",
        ("init", "--from"): "file",
        ("init", "--task"): "none",  # metavar TEXT: free-form
        ("check", "--history-file"): "file",
        ("check", "--jobs"): "none",
        ("check", "--max-age-seconds"): "none",
        ("watch", "--interval"): "none",
        ("init", "--template"): "choices",
        ("badge", "-o"): "file",
        ("badge", "--output"): "file",
        ("badge", "--label"): "none",
        ("log", "-n"): "none",
        ("log", "--limit"): "none",
        ("log", "--claim"): "claim",
        ("completions", "--help"): None,  # flag: no value dispatch
        ("check", "--template"): None,   # init's option, not check's
        ("doctor", "--bundle"): None,
    }
    for key, kind in expected.items():
        assert mapping.get(key) == kind, (key, mapping.get(key))
    # Every value option of every command is covered, scoped, and
    # its kind agrees with the parser's own metavar/choices (the
    # source of truth a new flag declares): FILE completes files,
    # DIR directories, TEXT nothing, choices the choice list.
    by_metavar = {"FILE": "file", "DIR": "directory", "TEXT": "none"}
    for name, spec in _surface().items():
        for opt in spec["value_options"]:
            assert (name, opt) in mapping, (name, opt)
            if spec["dests"].get(opt) in spec["choices"]:
                assert mapping[(name, opt)] == "choices", (name, opt)
            elif spec["metavars"].get(opt) in by_metavar:
                assert mapping[(name, opt)] == \
                    by_metavar[spec["metavars"][opt]], (name, opt)


def _zsh_blocks(script):
    blocks = {}
    parts = re.split(r"^                ([a-z][a-z-]*)\)$", script,
                     flags=re.M)
    for name, body in zip(parts[1::2], parts[2::2]):
        blocks[name] = body
    return blocks


def test_zsh_specs_exact_per_command():
    script = _scripts()["zsh"]
    blocks = _zsh_blocks(script)
    surface = _surface()
    assert set(blocks) == set(surface), sorted(blocks)
    for name, spec in surface.items():
        block = blocks[name]
        assert "--version" not in block, name
        for opt in spec["options"]:
            if opt in spec["value_options"]:
                # Value options need the = (long) / + (short) marker
                # or --opt=value / -ovalue never complete in zsh.
                marker = opt + ("=" if opt.startswith("--") else "+")
                assert marker in block, (name, opt)
            else:
                assert opt in block, (name, opt)
    assert "--dry-run" in blocks["check"]
    assert "--template" not in blocks["check"]
    assert "--claim=[" in blocks["log"]
    # log --claim and claim positionals filter by claim extension,
    # including the uppercase forms verify-dir accepts.
    assert "*.{json,yaml,yml,JSON,YAML,YML}" in blocks["log"]
    assert "*.{json,yaml,yml,JSON,YAML,YML}" in blocks["check"]
    # Every choice list (shells, templates, any future one) appears
    # exactly, in parser order, under its own subcommand. The init
    # list must also match the templates module, so cli.py and
    # templates.py cannot drift apart silently.
    assert surface["init"]["choices"]["template"] == list(TEMPLATE_NAMES)
    assert surface["completions"]["choices"]["shell"] == list(SHELLS)
    for name, spec in surface.items():
        for dest, values in spec["choices"].items():
            assert f"({' '.join(values)})" in blocks[name], (name, dest)


def test_fish_entries_exact_per_command():
    script = _scripts()["fish"]
    surface = _surface()
    # The anywhere-on-the-line matcher is gone; helpers key on the
    # first non-option token and count filled positionals.
    assert "__fish_seen_subcommand_from" not in script
    assert "function __showproof_cmd" in script
    assert "function __showproof_positional" in script
    found = {}
    positional_conds = {}
    for line in script.splitlines():
        # Condition may carry a conflict guard after the command
        # helper: '__showproof_cmd check; and __showproof_no_flag
        # markdown' (loop 153).
        match = re.match(
            r"complete -c showproof -n '__showproof_cmd ([a-z-]+)"
            r"(?:; and __showproof_no_flag [^']*)?' (.*)", line)
        if match:
            flags = set()
            for kind, name in re.findall(r"-(l|s) (\S+)", match.group(2)):
                flags.add(("--" if kind == "l" else "-") + name)
            found.setdefault(match.group(1), set()).update(flags)
        match = re.match(
            r"complete -c showproof -n '__showproof_positional "
            r"([a-z-]+) (\d+) (\d+)'", line)
        if match:
            positional_conds[match.group(1)] = (
                int(match.group(2)), int(match.group(3)))
    assert set(found) == set(surface), sorted(found)
    for name, spec in surface.items():
        assert found[name] == spec["options"], (name, found[name])
        # Every choice list is offered exactly, in parser order.
        for dest, values in spec["choices"].items():
            assert f"-xa '{' '.join(values)}'" in script, (name, dest)
    # A positional completes only while unfilled, derived from the
    # parser: slot i is (i, i+1), repeatable is (i, 999), and a
    # command with no positional (doctor, log) gets no condition.
    expected_conds = {}
    for name, spec in surface.items():
        for index, pos in enumerate(spec["positionals"]):
            top = 999 if pos.nargs in ("*", "+") else index + 1
            expected_conds[name] = (index, top)
    assert positional_conds == expected_conds
    # Claim filtering incl. uppercase, for positional and --claim.
    assert "(__fish_complete_suffix .JSON)" in script
    claim_line = [ln for ln in script.splitlines()
                  if "__showproof_cmd log" in ln and "-l claim" in ln]
    assert claim_line and "__fish_complete_suffix .json" in claim_line[0]


def test_scripts_deterministic():
    for shell in SHELLS:
        first = generate_completion(shell, build_parser())
        second = generate_completion(shell, build_parser())
        assert first == second, shell
        assert first.endswith("\n") and not first.endswith("\n\n")


# ---------------------------------------------------------------------------
# Generated bash, driven like a user typing
# ---------------------------------------------------------------------------

def _bash_sim(cases):
    """cases: {label: [words...]} -> {label: [replies]} in a fixture
    directory. The last word of each case is the word being completed."""
    bash = shutil.which("bash")
    if not bash:
        return None
    script = _scripts()["bash"]
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "showproof.bash")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(script)
        work = os.path.join(tmp, "work")
        os.makedirs(os.path.join(work, "sub"))
        for name in ("a.claim.json", "b.yaml", "c.txt", "UPPER.JSON",
                     "my claim.json", "weird[1].json", "out.svg",
                     ".hidden.json"):
            open(os.path.join(work, name), "w").close()
        lines = [f"source {shlex.quote(path)}",
                 f"cd {shlex.quote(work)}",
                 "sim() { label=$1; shift; COMP_WORDS=(\"$@\"); "
                 "COMP_CWORD=$((${#COMP_WORDS[@]}-1)); _showproof; "
                 "printf '%s' \"$label\"; "
                 "for r in \"${COMPREPLY[@]}\"; do printf '\\t%s' \"$r\"; "
                 "done; printf '\\n'; }"]
        for label, words in cases.items():
            lines.append("sim " + " ".join(
                shlex.quote(w) for w in [label, *words]))
        proc = subprocess.run([bash, "-c", "\n".join(lines)],
                              capture_output=True, text=True, timeout=60)
        assert proc.returncode == 0, proc.stderr
        replies = {}
        for line in proc.stdout.splitlines():
            parts = line.split("\t")
            replies[parts[0]] = parts[1:]
        return replies


def test_bash_behavior_word_forms():
    replies = _bash_sim({
        "top-dash": ["showproof", "-"],
        "check-dash": ["showproof", "check", "-"],
        "eq-wordbreak": ["showproof", "check", "--bundle", "=", "su"],
        "eq-oneword": ["showproof", "check", "--bundle=su"],
        "eq-template": ["showproof", "init", "x.json", "--template=c"],
        "eq-template-wb": ["showproof", "init", "x.json",
                           "--template", "=", "c"],
        "eq-jobs": ["showproof", "check", "a.claim.json",
                    "--jobs", "=", ""],
        "eq-bundle-file": ["showproof", "check", "--bundle", "=", "a"],
        "second-pos": ["showproof", "check", "a.claim.json", ""],
        "shells-again": ["showproof", "completions", "bash", ""],
        "wrong-cmd-value": ["showproof", "doctor", "--bundle", ""],
        "wrong-cmd-template": ["showproof", "check", "--template", ""],
        "claim-space": ["showproof", "check", "my"],
        "claim-glob": ["showproof", "check", "weird["],
        "claim-dir": ["showproof", "check", "sub"],
        "claim-upper": ["showproof", "check", "U"],
        "claim-hidden": ["showproof", "check", ".h"],
        "after-dd": ["showproof", "check", "--", "--j"],
        "log-claim": ["showproof", "log", "--claim", ""],
        "attached-short": ["showproof", "badge", "a.claim.json", "-oou"],
        "abbrev-value": ["showproof", "check", "--bund", "su"],
        "abbrev-eq": ["showproof", "check", "--bund=su"],
        "pos-after-value": ["showproof", "check", "--bundle", "sub", ""],
        "pos-after-eq-value": ["showproof", "check", "--bundle", "=",
                               "sub", ""],
        "pos-after-flag": ["showproof", "check", "--json", ""],
        "pos-after-abbrev-flag": ["showproof", "check", "--jso", ""],
        "version-then-cmd": ["showproof", "--version", ""],
        "help-then-pos": ["showproof", "check", "--help", ""],
        "flag-value-glue": ["showproof", "check", "--json", "=", ""],
        "verify-dir-pos": ["showproof", "verify-dir", ""],
        "doctor-pos": ["showproof", "doctor", ""],
        "log-dash": ["showproof", "log", "-"],
    })
    if replies is None:
        return
    assert set(replies["top-dash"]) == _global_options()
    assert "-h" in replies["check-dash"]
    assert "--dry-run" in replies["check-dash"]
    assert replies["eq-wordbreak"] == ["sub/"]
    assert replies["eq-oneword"] == ["--bundle=sub/"]
    # Templates starting with the typed prefix, from the parser.
    templates = _surface()["init"]["choices"]["template"]
    prefixed = [t for t in templates if t.startswith("c")]
    assert replies["eq-template"] == [f"--template={t}" for t in prefixed]
    assert replies["eq-template-wb"] == prefixed
    assert replies["eq-jobs"] == []          # free-form, not filenames
    assert replies["eq-bundle-file"] == []   # directory, not a.claim.json
    assert replies["second-pos"] == []
    assert replies["shells-again"] == []
    assert replies["wrong-cmd-value"] == []
    assert replies["wrong-cmd-template"] == []
    assert replies["claim-space"] == ["my claim.json"]  # one reply
    assert replies["claim-glob"] == ["weird[1].json"]
    assert replies["claim-dir"] == ["sub/"]  # slash: can descend
    assert replies["claim-upper"] == ["UPPER.JSON"]
    assert replies["claim-hidden"] == [".hidden.json"]
    assert replies["after-dd"] == []         # --json is a filename now
    assert "a.claim.json" in replies["log-claim"]
    assert "c.txt" not in replies["log-claim"]
    assert replies["attached-short"] == ["-oout.svg"]
    assert replies["abbrev-value"] == ["sub/"]
    assert replies["abbrev-eq"] == ["--bund=sub/"]
    assert "a.claim.json" in replies["pos-after-value"]
    assert "a.claim.json" in replies["pos-after-eq-value"]
    assert "a.claim.json" in replies["pos-after-flag"]
    assert "a.claim.json" in replies["pos-after-abbrev-flag"]
    assert replies["version-then-cmd"] == []
    assert replies["help-then-pos"] == []
    assert replies["flag-value-glue"] == []
    assert replies["verify-dir-pos"] == ["sub/"]
    assert replies["doctor-pos"] == []
    assert "-n" in replies["log-dash"] and "-h" in replies["log-dash"]


# ---------------------------------------------------------------------------
# Synthetic parser: tomorrow's flags must complete correctly too
# ---------------------------------------------------------------------------

def _synthetic_parser():
    def workers(value: str) -> int:
        return int(value)

    parser = argparse.ArgumentParser(prog="showproof")
    parser.add_argument("--version", action="version", version="x")
    sub = parser.add_subparsers(dest="command", required=True)
    alpha = sub.add_parser("alpha", help="it's a [test]: yes")
    alpha.add_argument("src")
    alpha.add_argument("dst")
    alpha.add_argument("--retries", type=int, help="retry count")
    alpha.add_argument("--ratio", type=float)
    alpha.add_argument("--workers", type=workers)
    alpha.add_argument("--out-dir", metavar="DIR")
    alpha.add_argument("--mode", choices=["fast", "it's", "a:b"])
    alpha.add_argument("--note", metavar="TEXT", help="free-form note")
    alpha.add_argument("--secret", help=argparse.SUPPRESS)
    alpha.add_argument("--hidden-flag", action="store_true",
                       help=argparse.SUPPRESS)
    beta = sub.add_parser("beta", help="many files")
    beta.add_argument("files", nargs="*")
    return parser


def test_synthetic_parser_generation():
    scripts = _scripts(_synthetic_parser())
    for shell, script in scripts.items():
        assert "secret" not in script, shell      # SUPPRESS stays hidden
        assert "hidden-flag" not in script, shell
    # Numeric values (type=int/float and validator -> int) complete
    # nothing instead of filenames, in every shell.
    assert "'*--retries=[retry count]:retries: '" in scripts["zsh"]
    assert "'*--workers=[workers]:workers: '" in scripts["zsh"]
    fish_retries = [ln for ln in scripts["fish"].splitlines()
                    if "-l retries" in ln][0]
    assert "-r -f" in fish_retries
    # Free-form TEXT values (init --task) complete nothing, not files.
    assert "'*--note=[free-form note]:text: '" in scripts["zsh"]
    fish_note = [ln for ln in scripts["fish"].splitlines()
                 if "-l note" in ln][0]
    assert "-r -f" in fish_note
    # Positional slots are numbered; repeatable gets the * slot.
    assert "'1:src:_files'" in scripts["zsh"]
    assert "'2:dst:_files'" in scripts["zsh"]
    assert "'*:files:_files'" in scripts["zsh"]
    assert "__showproof_positional alpha 0 1" in scripts["fish"]
    assert "__showproof_positional alpha 1 2" in scripts["fish"]
    assert "__showproof_positional beta 0 999" in scripts["fish"]
    # Choice values with quotes/colons are escaped, scripts parse.
    assert "it'\\''s" in scripts["zsh"]
    assert "a\\:b" in scripts["zsh"]
    bash = shutil.which("bash")
    if bash:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "c.bash")
            open(path, "w").write(scripts["bash"])
            proc = subprocess.run([bash, "-n", path],
                                  capture_output=True, text=True)
            assert proc.returncode == 0, proc.stderr
    zsh = shutil.which("zsh")
    if zsh:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "_showproof")
            open(path, "w").write(scripts["zsh"])
            proc = subprocess.run([zsh, "-n", path],
                                  capture_output=True, text=True)
            assert proc.returncode == 0, proc.stderr
    fish = shutil.which("fish")
    if fish:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "showproof.fish")
            open(path, "w").write(scripts["fish"])
            proc = subprocess.run([fish, "-n", path],
                                  capture_output=True, text=True)
            assert proc.returncode == 0, proc.stderr


def test_synthetic_bash_positional_counting():
    bash = shutil.which("bash")
    if not bash:
        return
    script = generate_completion("bash", _synthetic_parser())
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "c.bash")
        open(path, "w").write(script)
        open(os.path.join(tmp, "one.txt"), "w").close()
        os.makedirs(os.path.join(tmp, "outdir"))
        sim = (
            f"source {shlex.quote(path)}\ncd {shlex.quote(tmp)}\n"
            "sim() { label=$1; shift; COMP_WORDS=(\"$@\"); "
            "COMP_CWORD=$((${#COMP_WORDS[@]}-1)); _showproof; "
            "printf '%s' \"$label\"; "
            "for r in \"${COMPREPLY[@]}\"; do printf '\\t%s' \"$r\"; "
            "done; printf '\\n'; }\n"
            "sim first showproof alpha ''\n"
            "sim second showproof alpha one.txt ''\n"
            "sim third showproof alpha one.txt one.txt ''\n"
            "sim beta-again showproof beta one.txt ''\n"
            "sim retries showproof alpha --retries ''\n"
            "sim out-dir showproof alpha --out-dir ''\n"
            "sim mode showproof alpha --mode f\n")
        proc = subprocess.run([bash, "-c", sim],
                              capture_output=True, text=True, timeout=60)
        assert proc.returncode == 0, proc.stderr
        replies = {}
        for line in proc.stdout.splitlines():
            parts = line.split("\t")
            replies[parts[0]] = parts[1:]
        assert "one.txt" in replies["first"]
        assert "one.txt" in replies["second"]   # dst still unfilled
        assert replies["third"] == []            # both filled
        assert "one.txt" in replies["beta-again"]  # nargs=* repeats
        assert replies["retries"] == []
        assert replies["out-dir"] == ["outdir/"]
        assert replies["mode"] == ["fast"]


if __name__ == "__main__":
    failures = 0
    for name, fn in sorted(globals().items()):
        if name.startswith("test_") and callable(fn):
            try:
                fn()
                print(f"PASS {name}")
            except Exception as exc:  # noqa: BLE001
                failures += 1
                print(f"FAIL {name}: {exc!r}")
    total = sum(1 for n in globals() if n.startswith("test_"))
    print(f"\n{total - failures}/{total} passed")
    raise SystemExit(1 if failures else 0)
