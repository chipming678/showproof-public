"""Loop 66: shell completions + CLI surface parity.

Parser-walk assertions so a future subcommand/flag/choice cannot
drift from completions, help examples, or --json promises, plus
regressions for the bugs this round proved:

- bash: positional after `--` completed nothing (prev word `--`
  was mistaken for a bare option), and nothing completed after a
  previous word already carrying its value (`--bundle=DIR`,
  `-oFILE`, `-n5`); flags were offered after `--version check`.
- zsh: options after `--`, already-used options suppressed
  (argparse allows repeats), global flags hardcoded instead of
  derived from the parser.
- fish: tokens before the subcommand ignored by the helpers,
  abbreviations missing from the positional value-skip list.
- CLI: unknown flag after a subcommand showed top-level usage,
  a lone unknown top-level flag was swallowed into "command
  required", and no did-you-mean anywhere; most subcommand
  --help had no examples or exit codes.

Run: pytest tests/test_loop66_completions.py
"""
import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.cli import build_parser, main  # noqa: E402
from showproof.completions import (  # noqa: E402
    SHELLS, _commands, _global_options, generate_completion)

ROOT = os.path.join(os.path.dirname(__file__), "..")

PASSING_CLAIM = {
    "task": "t", "claim": "c",
    "checks": [{"type": "file", "name": "x", "path": "out.txt",
                "min_bytes": 1, "contains": "hello"}],
}


def _subparsers(parser=None):
    parser = parser or build_parser()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return dict(action.choices)
    raise AssertionError("no subparsers")


def _option_strings(sub):
    out = set()
    for action in sub._actions:
        out.update(action.option_strings)
    return out


# ---------------------------------------------------------------------------
# bash: behavioral parity via simulated COMP_WORDS
# ---------------------------------------------------------------------------

def _bash_sim(tmp_path, cases):
    """cases: {label: [words...]} -> {label: [COMPREPLY...]}"""
    bash = shutil.which("bash")
    if not bash:
        return None
    work = tmp_path / "work"
    (work / "sub").mkdir(parents=True)
    for name in ("a.claim.json", "b.yaml", "c.txt", "my claim.json",
                 "-weird.json", "[x].json"):
        (work / name).write_text("x")
    script = tmp_path / "comp.bash"
    script.write_text(generate_completion("bash", build_parser()))
    syntax = subprocess.run([bash, "-n", str(script)],
                            capture_output=True, text=True)
    assert syntax.returncode == 0, syntax.stderr
    lines = [f"source {shlex.quote(str(script))}",
             f"cd {shlex.quote(str(work))}",
             "sim() { COMP_WORDS=(\"$@\"); "
             "COMP_CWORD=$((${#COMP_WORDS[@]}-1)); _showproof; "
             "if (( ${#COMPREPLY[@]} )); then "
             "printf '<%s>\\n' \"${COMPREPLY[@]}\"; fi; }"]
    for label, words in cases.items():
        lines.append(f"echo '=={label}=='")
        lines.append("sim " + " ".join(shlex.quote(w) for w in words))
    proc = subprocess.run([bash, "-c", "\n".join(lines)],
                          capture_output=True, text=True, timeout=60)
    assert proc.returncode == 0, proc.stderr
    out, current = {}, None
    for line in proc.stdout.splitlines():
        if line.startswith("==") and line.endswith("=="):
            current = line[2:-2]
            out[current] = []
        elif line.startswith("<") and line.endswith(">"):
            out[current].append(line[1:-1])
    return out


def test_bash_flag_and_value_parity_every_command(tmp_path):
    parser = build_parser()
    subs = _subparsers(parser)
    commands = {c.name: c for c in _commands(parser)}
    cases = {"top-names": ["showproof", ""],
             "top-long": ["showproof", "--"],
             "top-all": ["showproof", "-"]}
    for name in subs:
        cases[f"{name}-long"] = ["showproof", name, "--"]
        cases[f"{name}-all"] = ["showproof", name, "-"]
        cases[f"{name}-pos"] = ["showproof", name, ""]
        for opt in commands[name].value_options():
            long = next(s for s in opt.strings if s.startswith("--"))
            cases[f"{name}-val-{long}"] = ["showproof", name, long, ""]
    out = _bash_sim(tmp_path, cases)
    if out is None:
        return
    assert set(out["top-names"]) == set(subs)
    global_strings = {s for o in _global_options(parser)
                      for s in o.strings} | {"-h", "--help"}
    assert set(out["top-all"]) == global_strings
    assert set(out["top-long"]) == {
        s for s in global_strings if s.startswith("--")}
    for name, sub in subs.items():
        expected = _option_strings(sub)
        assert set(out[f"{name}-all"]) == expected, name
        assert set(out[f"{name}-long"]) == {
            s for s in expected if s.startswith("--")}, name
        # Positional completion by kind.
        pos = commands[name].positionals
        replies = out[f"{name}-pos"]
        if not pos:
            assert replies == [], (name, replies)
        elif pos[0].kind == "claim":
            assert "a.claim.json" in replies and "c.txt" not in replies
            assert "sub/" in replies
        elif pos[0].kind == "directory":
            assert replies == ["sub/"], (name, replies)
        elif pos[0].kind == "choices":
            assert set(replies) == set(pos[0].choices), name
        else:  # file
            assert "c.txt" in replies, name
        # Value completion by kind for every value option.
        for opt in commands[name].value_options():
            long = next(s for s in opt.strings if s.startswith("--"))
            replies = out[f"{name}-val-{long}"]
            if opt.kind == "choices":
                assert set(replies) == set(opt.choices), (name, long)
            elif opt.kind == "none":
                assert replies == [], (name, long, replies)
            elif opt.kind == "directory":
                assert replies == ["sub/"], (name, long, replies)
            elif opt.kind == "claim":
                assert "a.claim.json" in replies, (name, long)
                assert "c.txt" not in replies, (name, long)
            else:
                assert "c.txt" in replies, (name, long, replies)


def test_bash_completion_regressions(tmp_path):
    cases = {
        # Positional after `--`, incl. dash-prefixed claim file.
        "after-dd": ["showproof", "check", "--", ""],
        "after-dd-dash": ["showproof", "check", "--", "-"],
        "after-dd-flag": ["showproof", "check", "--", "a.claim.json", "--"],
        # Previous word already carries its value.
        "prev-eq": ["showproof", "check", "a.claim.json",
                    "--bundle=evidence", "--"],
        "prev-eq-pos": ["showproof", "init", "--template=code", ""],
        "prev-attached-short": ["showproof", "log", "-n5", "--"],
        "prev-attached-pos": ["showproof", "badge", "-oout.svg", "a"],
        # Invalid lines complete nothing.
        "flag-eq": ["showproof", "check", "--json=1", "a"],
        "unknown-eq": ["showproof", "check", "--bogus=1", "a"],
        "version-then-cmd": ["showproof", "--version", "check", "--"],
        "bogus-then-cmd": ["showproof", "bogus", "check", "--"],
        "unknown-flag-value": ["showproof", "check", "--bogus", ""],
        # Filenames with spaces/glob chars stay single replies.
        "space-name": ["showproof", "check", "my"],
        "glob-name": ["showproof", "check", "["],
        # Filled positional is not offered again.
        "filled": ["showproof", "check", "a.claim.json", ""],
        "abbrev-value": ["showproof", "check", "--bund", "evidence", "a"],
    }
    out = _bash_sim(tmp_path, cases)
    if out is None:
        return
    assert "a.claim.json" in out["after-dd"]
    assert "c.txt" not in out["after-dd"]
    assert out["after-dd-dash"] == ["-weird.json"]
    assert out["after-dd-flag"] == []
    assert "--json" in out["prev-eq"]
    assert "c.txt" in out["prev-eq-pos"]
    assert "--trend" in out["prev-attached-short"]
    assert out["prev-attached-pos"] == ["a.claim.json"]
    assert out["flag-eq"] == []
    assert out["unknown-eq"] == []
    assert out["version-then-cmd"] == []
    assert out["bogus-then-cmd"] == []
    assert out["unknown-flag-value"] == []
    assert out["space-name"] == ["my claim.json"]
    assert out["glob-name"] == ["[x].json"]
    assert out["filled"] == []
    assert out["abbrev-value"] == ["a.claim.json"]


# ---------------------------------------------------------------------------
# zsh / fish: structural parity (zsh also syntax-checked)
# ---------------------------------------------------------------------------

def _zsh_specs_by_command(script):
    """{command: set(option strings)} from the args case blocks."""
    out, current = {}, None
    for line in script.splitlines():
        match = re.match(r"^                (\S+)\)$", line)
        if match:
            current = match.group(1)
            out[current] = set()
            continue
        if current is None:
            continue
        # Grouped '*'{...}'[' and conflict-exclusion grouped
        # '(--check)*'{-o+,--output=}'[' forms (badge -o cannot
        # combine with --check, loop 259).
        for group in re.findall(
                r"'(?:\([^)]*\))?\*'\{([^}]+)\}'\[", line):
            for form in group.split(","):
                out[current].add(form.rstrip("=+"))
        # Plain '*--json[' and conflict-exclusion
        # '(--markdown)*--json[' forms (loop 153).
        for form in re.findall(
                r"'(?:\([^)]*\))?\*(--[a-z][a-z-]*)=?\[", line):
            out[current].add(form)
        if "'(-h --help)'{-h,--help}" in line:
            out[current].update(("-h", "--help"))
    return out


def test_zsh_parity_and_regressions(tmp_path):
    parser = build_parser()
    script = generate_completion("zsh", parser)
    zsh = shutil.which("zsh")
    if zsh:
        path = tmp_path / "_showproof"
        path.write_text(script)
        proc = subprocess.run([zsh, "-n", str(path)],
                              capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
    specs = _zsh_specs_by_command(script)
    for name, sub in _subparsers(parser).items():
        assert specs[name] == _option_strings(sub), name
    # -S on every inner _arguments: after `--`, positionals only.
    # (+2 for the showproof-precommit/-lint dispatch blocks,
    # loop 107; +1 for showproof-mcp, settle 118.)
    assert script.count("_arguments -S ") == \
        len(_subparsers(parser)) + 3
    # Repeatable options (argparse allows repeats).
    assert "'*--json[" in script
    # badge -o/--output is repeatable but excluded by --check.
    assert "'(--check)*'{-o+,--output=}" in script
    assert "'*'{-n+,--limit=}" in script
    # Terminal global flags suppress further completion, and the
    # global spec is derived (exclusion + parser help text).
    assert "${_prev[(I)(-h|--help|--version)]}" in script
    assert "'(-h --help --version)--version[" in script
    # Choice values complete.
    for cmd in _commands(parser):
        for opt in cmd.options:
            if opt.choices:
                assert "(" + " ".join(opt.choices) + ")" in script
        for pos in cmd.positionals:
            if pos.choices:
                assert "(" + " ".join(pos.choices) + ")" in script


def test_fish_parity_and_regressions():
    parser = build_parser()
    script = generate_completion("fish", parser)
    fish = shutil.which("fish")
    if fish:
        proc = subprocess.run([fish, "-n", "-c", script],
                              capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
    assert "__fish_use_subcommand" not in script
    assert "function __showproof_toplevel" in script
    # Tokens before the subcommand are rejected by both helpers.
    assert "            case '-*'\n                return 1" in script
    assert "                case '-*'\n                    return 1" in script
    # Abbreviations in the positional value-skip list.
    assert re.search(r"case check\n\s+set value_opts .*--bund\b", script)
    by_command = {}
    toplevel_names, toplevel_flags = set(), set()
    for line in script.splitlines():
        match = re.match(
            r"complete -c showproof -n '__showproof_cmd ([a-z-]+)"
            r"(?:; and __showproof_no_flag [^']*)?' (.*)", line)
        if match:
            flags = by_command.setdefault(match.group(1), set())
            for name in re.findall(r"-l ([a-z][a-z-]*)", match.group(2)):
                flags.add("--" + name)
            for name in re.findall(r"-s ([a-z])\b", match.group(2)):
                flags.add("-" + name)
            continue
        match = re.match(
            r"complete -c showproof -n __showproof_toplevel (.*)", line)
        if match:
            rest = match.group(1)
            name = re.match(r"-a (\S+)", rest)
            if name:
                toplevel_names.add(name.group(1))
            for flag in re.findall(r"-l ([a-z][a-z-]*)", rest):
                toplevel_flags.add("--" + flag)
            for flag in re.findall(r"-s ([a-z])\b", rest):
                toplevel_flags.add("-" + flag)
    assert toplevel_names == set(_subparsers(parser))
    assert toplevel_flags == {s for o in _global_options(parser)
                              for s in o.strings} | {"-h", "--help"}
    for name, sub in _subparsers(parser).items():
        assert by_command[name] == _option_strings(sub), name
    # Choice values and positional conditions per command.
    for cmd in _commands(parser):
        for opt in cmd.options:
            if opt.choices:
                assert "-xa '" + " ".join(opt.choices) + "'" in script
        for index, pos in enumerate(cmd.positionals):
            cond = f"__showproof_positional {cmd.name} {index} "
            assert cond in script, (cmd.name, index)
            if pos.choices:
                assert "-xa '" + " ".join(pos.choices) + "'" in script


def test_generation_is_deterministic_and_parser_driven():
    for shell in SHELLS:
        assert generate_completion(shell, build_parser()) == \
            generate_completion(shell, build_parser())
    # A parser with a new global flag, subcommand, flag and
    # choices must show up in every shell with no generator edit:
    # completions are generated, never hand-maintained.
    parser = argparse.ArgumentParser(prog="showproof")
    parser.add_argument("--global-flag", action="store_true",
                        help="a new global")
    sub = parser.add_subparsers(dest="command")
    fake = sub.add_parser("frobnicate", help="do the thing")
    fake.add_argument("--widget", choices=["alpha", "beta"],
                      help="which widget")
    fake.add_argument("target", help="target file")
    bash = generate_completion("bash", parser)
    zsh = generate_completion("zsh", parser)
    fish = generate_completion("fish", parser)
    for script in (bash, zsh, fish):
        assert "frobnicate" in script
        assert "alpha" in script and "beta" in script
    assert "--global-flag" in bash and "--widget" in bash
    assert "--global-flag" in zsh and "'*--widget=[" in zsh
    assert "-l global-flag" in fish and "-l widget" in fish


# ---------------------------------------------------------------------------
# CLI errors: subcommand usage + did-you-mean
# ---------------------------------------------------------------------------

def _error(capsys, argv):
    try:
        main(argv)
    except SystemExit as exc:
        assert exc.code == 2, argv
    else:
        raise AssertionError(f"expected SystemExit for {argv}")
    return capsys.readouterr().err


def test_unknown_flag_shows_subcommand_usage(capsys):
    err = _error(capsys, ["check", "claim.json", "--jsoon"])
    assert "usage: showproof check" in err
    assert "did you mean '--json'?" in err
    err = _error(capsys, ["log", "--limt", "5"])
    assert "usage: showproof log" in err
    assert "did you mean '--limit'?" in err
    # Missing positional must not hide the unknown flag either.
    err = _error(capsys, ["check", "--jsoon"])
    assert "unrecognized arguments: --jsoon" in err
    assert "did you mean '--json'?" in err
    err = _error(capsys, ["badge", "--exit-zeroo"])
    assert "did you mean '--exit-zero'?" in err
    # Extra positional and empty value route to the subcommand too.
    err = _error(capsys, ["check", "claim.json", "extra"])
    assert "usage: showproof check" in err
    err = _error(capsys, ["check", "claim.json", "--bundle="])
    assert "usage: showproof check" in err
    assert "--bundle must not be empty" in err


def test_unknown_subcommand_and_top_level_flag(capsys):
    err = _error(capsys, ["chek", "claim.json"])
    assert "did you mean 'check'?" in err
    err = _error(capsys, ["verifydir", "."])
    assert "did you mean 'verify-dir'?" in err
    # Lone unknown flag: named, not swallowed into "command required".
    err = _error(capsys, ["--bogus"])
    assert "unrecognized arguments: --bogus" in err
    err = _error(capsys, ["--versoin"])
    assert "did you mean '--version'?" in err
    # Subcommand flag before the subcommand: say where it belongs.
    err = _error(capsys, ["--json", "check", "claim.json"])
    assert "showproof check --json" in err
    # --version under a subcommand: say it is top-level.
    err = _error(capsys, ["check", "claim.json", "--version"])
    assert "usage: showproof check" in err
    assert "--version is a top-level flag" in err
    # Choice typos suggest; far misses do not invent a suggestion.
    err = _error(capsys, ["init", "--template", "cod", "claim.json"])
    assert "did you mean 'code'?" in err
    err = _error(capsys, ["completions", "powershel"])
    assert "invalid choice: 'powershel'" in err
    assert "did you mean" not in err


# ---------------------------------------------------------------------------
# Help: examples + exit codes per subcommand
# ---------------------------------------------------------------------------

def _help_examples(text):
    examples = []
    for line in text.splitlines():
        match = re.match(r"\s+showproof (.+)$", line)
        if match:
            # Strip trailing description (2+ spaces) and redirects.
            command = re.split(r"\s{2,}", match.group(1))[0]
            command = command.split(">")[0].strip()
            examples.append(command)
    return examples


def test_every_subcommand_help_has_examples_and_exit_codes():
    parser = build_parser()
    texts = {"<top>": parser.format_help()}
    texts.update({name: sub.format_help()
                  for name, sub in _subparsers(parser).items()})
    for name, text in texts.items():
        assert "exit codes:" in text, name
        examples = _help_examples(text)
        assert examples, name
        for example in examples:
            # Examples must parse verbatim against the real CLI:
            # no stale subcommands or flags in help text.
            argv = shlex.split(example)
            try:
                build_parser().parse_args(argv)
            except SystemExit as exc:
                raise AssertionError(
                    f"{name} example does not parse: {example}") from exc
    # completions help carries the install paths, matching docs.
    with open(os.path.join(ROOT, "docs", "completions.md"),
              encoding="utf-8") as fh:
        docs = fh.read()
    for path in ("~/.local/share/bash-completion/completions/showproof",
                 "~/.zsh/completions/_showproof",
                 "~/.config/fish/completions/showproof.fish"):
        assert path in texts["completions"], path
        assert path in docs, path


def test_help_examples_run_verbatim(tmp_path, monkeypatch, capsys):
    # The runnable subset of the help examples, in a fixture dir.
    # (watch blocks by design; completions install lines would
    # write into $HOME — those are parse-checked above instead.)
    monkeypatch.chdir(tmp_path)
    (tmp_path / "out.txt").write_text("hello\n")
    (tmp_path / "claim.json").write_text(json.dumps(PASSING_CLAIM))
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "out.txt").write_text("hello\n")
    (claims / "a.claim.json").write_text(json.dumps(PASSING_CLAIM))
    assert main(["doctor"]) in (0, 1)  # tool readiness varies
    capsys.readouterr()
    assert main(["check", "claim.json", "--no-history"]) == 0
    assert main(["explain", "claim.json"]) == 0
    assert main(["lint", "claim.json"]) in (0, 1)
    assert main(["log"]) == 0
    assert main(["verify-dir", "claims/", "--no-history"]) == 0
    assert main(["badge", "claim.json", "-o", "badge.svg",
                 "--no-history"]) == 0
    assert (tmp_path / "badge.svg").read_text().startswith("<svg")
    assert main(["fix", "claim.json", "--no-history"]) == 0
    assert main(["completions", "bash"]) == 0
    capsys.readouterr()
    fresh = tmp_path / "fresh"
    fresh.mkdir()
    monkeypatch.chdir(fresh)
    assert main(["init", "claim.json"]) == 0
    assert main(["init", "other.json", "--template", "code"]) == 0


# ---------------------------------------------------------------------------
# --json parity and shape
# ---------------------------------------------------------------------------

def test_json_flag_parity_and_shapes(tmp_path, monkeypatch, capsys):
    subs = _subparsers()
    with_json = {name for name, sub in subs.items()
                 if "--json" in _option_strings(sub)}
    # Adding/removing --json anywhere must update this set (and
    # the shape assertions below) deliberately.
    assert with_json == {"doctor", "check", "fix", "verify-dir",
                         "explain", "lint", "interrogate", "log", "compare",
                         "badge", "prove", "lock-inputs"}
    monkeypatch.chdir(tmp_path)
    (tmp_path / "out.txt").write_text("hello\n")
    (tmp_path / "claim.json").write_text(json.dumps(PASSING_CLAIM))
    claims = tmp_path / "claims"
    claims.mkdir()
    (claims / "out.txt").write_text("hello\n")
    (claims / "a.claim.json").write_text(json.dumps(PASSING_CLAIM))

    def run_json(argv):
        code = main(argv)
        return code, json.loads(capsys.readouterr().out)

    code, payload = run_json(["doctor", "--json"])
    assert code in (0, 1)
    assert {"core_ok", "all_ok", "tools"} <= set(payload)
    assert all({"name", "ok"} <= set(t) for t in payload["tools"])

    code, payload = run_json(
        ["check", "claim.json", "--json", "--no-history"])
    assert code == 0 and payload["verdict"] == "PASS"
    assert {"task", "passed", "total", "checks"} <= set(payload)

    code, payload = run_json(
        ["verify-dir", "claims", "--json", "--no-history"])
    assert code == 0 and payload["verdict"] == "PASS"

    code, payload = run_json(["explain", "claim.json", "--json"])
    assert code == 0
    assert {"task", "claim", "checks"} <= set(payload)

    code, payload = run_json(["lint", "claim.json", "--json"])
    assert code in (0, 1)
    assert {"claim", "warnings", "proof_strength", "ok"} <= set(payload)
    assert payload["ok"] == (code == 0)

    code, payload = run_json(["log", "--json"])
    assert code == 0 and payload == []
    code, payload = run_json(["log", "--trend", "--json"])
    assert code == 0 and payload["runs"] == 0
    # Empty chain: exit 2, but stdout is still parseable JSON.
    code, payload = run_json(["log", "--verify-chain", "--json"])
    assert code == 2 and payload["status"] == "empty"

    code, payload = run_json(
        ["fix", "claim.json", "--json", "--no-history"])
    assert code == 0
    assert {"before", "after"} <= set(payload)
    assert payload["before"]["verdict"] == "PASS"

    # compare --json (loop166): diff two saved check --json
    # receipts; plain compare is a report, exit 0, not a verdict.
    code, receipt = run_json(
        ["check", "claim.json", "--json", "--no-history"])
    assert code == 0
    (tmp_path / "old.json").write_text(json.dumps(receipt))
    (tmp_path / "new.json").write_text(json.dumps(receipt))
    code, payload = run_json(
        ["compare", "old.json", "new.json", "--json"])
    assert code == 0
    assert {"old", "new", "regressions", "fixes",
            "added_checks", "removed_checks",
            "regressed"} <= set(payload)
    assert payload["regressed"] is False

    # badge --json (loop259): only with --check, a machine-
    # readable audit of the existing badge against a fresh run.
    assert main(["badge", "claim.json", "-o", "badge.svg",
                 "--no-history"]) == 0
    capsys.readouterr()
    code, payload = run_json(
        ["badge", "claim.json", "--check", "badge.svg", "--json"])
    assert code == 0

    assert payload["ok"] is True and payload["current"] is True
    assert payload["verdict"] == "PASS"
    assert payload["problems"] == []

    # lock-inputs --json: manifest path/digest + claim snippet.
    code, payload = run_json(
        ["lock-inputs", "--manifest",
         str(tmp_path / "lock.json"), "--json", "out.txt"])
    assert code == 0
    assert {"manifest_path", "manifest_sha256", "inputs",
            "claim_snippet", "env"} <= set(payload)


def test_exit_codes_spot_checks(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "out.txt").write_text("hello\n")
    failing = {"task": "t", "claim": "c", "checks": [
        {"type": "file", "name": "x", "path": "out.txt",
         "contains": "not there"}]}
    (tmp_path / "claim.json").write_text(json.dumps(failing))
    assert main(["badge", "claim.json", "-o", "b.svg",
                 "--no-history"]) == 1
    assert main(["badge", "claim.json", "--exit-zero", "-o", "b.svg",
                 "--no-history"]) == 0
    empty = tmp_path / "empty"
    empty.mkdir()
    assert main(["verify-dir", str(empty)]) == 2
    assert main(["explain", "claim.json"]) == 0
    assert main(["lint", "claim.json"]) == 1
    capsys.readouterr()
