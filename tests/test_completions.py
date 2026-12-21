"""Tests for `showproof completions bash|zsh|fish`.

Run: pytest tests/test_completions.py  OR  python3 tests/test_completions.py
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof.cli import build_parser  # noqa: E402
from showproof.completions import SHELLS, generate_completion  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")


def _cli(args):
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    return subprocess.run(
        [sys.executable, "-m", "showproof", *args],
        capture_output=True, text=True, env=env, timeout=60)


def _parser_surface():
    """(subcommand names, option strings, choice values) from the parser."""
    parser = build_parser()
    names, options, choices = [], set(), set()
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            for name, sub in action.choices.items():
                names.append(name)
                for sub_action in sub._actions:
                    options.update(sub_action.option_strings)
                    if sub_action.choices:
                        choices.update(str(c) for c in sub_action.choices)
        else:
            options.update(action.option_strings)
    return names, options, choices


def _choices_for(command, dest):
    """Ordered choice values for one argument, from the parser (the
    source of truth completions are generated from) — never hardcode
    e.g. the template list, it drifts when a template is added."""
    for action in build_parser()._actions:
        if isinstance(action, argparse._SubParsersAction):
            for sub_action in action.choices[command]._actions:
                if sub_action.dest == dest and sub_action.choices:
                    return [str(c) for c in sub_action.choices]
    raise AssertionError(f"no choices for {command} {dest}")


def test_every_shell_covers_full_cli_surface():
    names, options, choices = _parser_surface()
    assert "completions" in names
    for shell in SHELLS:
        script = generate_completion(shell, build_parser())
        for name in names:
            assert name in script, (shell, name)
        for option in options:
            # fish spells --bundle as "-l bundle", -o as "-s o"
            needle = option
            if shell == "fish":
                needle = ("-l " + option[2:]) if option.startswith("--") \
                    else ("-s " + option[1:])
            assert needle in script, (shell, option)
        for choice in choices:
            assert choice in script, (shell, choice)
        assert script.endswith("\n") and not script.endswith("\n\n")


def test_cli_prints_script_and_rejects_bad_shell():
    markers = {"bash": "complete -F _showproof showproof",
               "zsh": "#compdef showproof",
               "fish": "complete -c showproof"}
    for shell, marker in markers.items():
        proc = _cli(["completions", shell])
        assert proc.returncode == 0, proc.stderr
        assert marker in proc.stdout, shell
    bad = _cli(["completions", "powershell"])
    assert bad.returncode == 2
    missing = _cli(["completions"])
    assert missing.returncode == 2


def test_unknown_shell_raises():
    try:
        generate_completion("tcsh", build_parser())
    except ValueError as exc:
        assert "bash" in str(exc) and "fish" in str(exc)
    else:
        raise AssertionError("expected ValueError")


def test_bash_script_syntax_and_behavior():
    bash = shutil.which("bash")
    if not bash:
        return
    script = generate_completion("bash", build_parser())
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "showproof.bash")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(script)
        syntax = subprocess.run([bash, "-n", path],
                                capture_output=True, text=True)
        assert syntax.returncode == 0, syntax.stderr

        # Claim-file fixture: only .json/.yaml/.yml + dirs complete.
        work = os.path.join(tmp, "work")
        os.makedirs(os.path.join(work, "subdir"))
        for name in ("a.claim.json", "b.yaml", "c.txt"):
            open(os.path.join(work, name), "w").close()
        sim = (
            f"source {path}\n"
            "sim() { COMP_WORDS=(\"$@\"); "
            "COMP_CWORD=$((${#COMP_WORDS[@]}-1)); _showproof; "
            "printf '%s\\n' \"${COMPREPLY[*]}\"; }\n"
            "echo \"top: $(sim showproof '')\"\n"
            "echo \"flags: $(sim showproof check --)\"\n"
            "echo \"template: $(sim showproof init x.json --template '')\"\n"
            "echo \"shells: $(sim showproof completions b)\"\n"
            f"cd {work}\n"
            "echo \"claim: $(sim showproof check '')\"\n"
            "echo \"bundle: $(sim showproof check a.claim.json --bundle '')\"\n"
            "echo \"jobs: [$(sim showproof check a.claim.json --jobs '')]\"\n"
        )
        proc = subprocess.run([bash, "-c", sim],
                              capture_output=True, text=True, timeout=60)
        assert proc.returncode == 0, proc.stderr
        out = proc.stdout
        names, _, _ = _parser_surface()
        assert f"top: {' '.join(names)}" in out
        assert "--bundle" in out and "--no-commands" in out
        templates = _choices_for("init", "template")
        assert f"template: {' '.join(templates)}" in out
        assert "shells: bash" in out
        assert "claim: a.claim.json b.yaml subdir" in out, out
        assert "bundle: subdir" in out
        assert "jobs: []" in out  # free-form value: no file completion


def test_zsh_and_fish_syntax_when_available():
    zsh = shutil.which("zsh")
    if zsh:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "_showproof")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(generate_completion("zsh", build_parser()))
            proc = subprocess.run([zsh, "-n", path],
                                  capture_output=True, text=True)
            assert proc.returncode == 0, proc.stderr
    fish = shutil.which("fish")
    if fish:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "showproof.fish")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(generate_completion("fish", build_parser()))
            proc = subprocess.run([fish, "-n", path],
                                  capture_output=True, text=True)
            assert proc.returncode == 0, proc.stderr


def test_fish_command_substitutions_not_single_quoted():
    # In fish, '(__fish_complete_directories)' in single quotes is literal
    # text, not a command substitution. It must be double-quoted.
    script = generate_completion("fish", build_parser())
    assert '"(__fish_complete_directories)"' in script
    assert "'(__fish_complete" not in script


def test_mcp_entry_point_completions_parity():
    # showproof-mcp serves with no arguments; only the terminal
    # -h/--help/--version flags exist (mcp._parse_argv). The
    # generated script must register it in every shell, offer
    # exactly those flags, and never a positional/filename.
    # Tie the flag set to the real usage line so a new mcp flag
    # cannot drift from completions silently.
    env = dict(os.environ)
    env["PYTHONPATH"] = os.path.join(ROOT, "src")
    proc = subprocess.run(
        [sys.executable, "-m", "showproof.mcp", "--help"],
        capture_output=True, text=True, env=env, timeout=60)
    assert proc.returncode == 0, proc.stderr
    usage = proc.stdout.splitlines()[0]
    assert usage == "usage: showproof-mcp [-h] [--version]", usage

    bash = generate_completion("bash", build_parser())
    assert "complete -F _showproof_showproof_mcp showproof-mcp" in bash
    zsh = generate_completion("zsh", build_parser())
    assert zsh.splitlines()[0] == (
        "#compdef showproof showproof-precommit "
        "showproof-precommit-lint showproof-mcp")
    assert "elif [[ $service == showproof-mcp ]]" in zsh
    mcp_block = zsh[zsh.index("showproof-mcp ]]; then"):]
    mcp_block = mcp_block[:mcp_block.index("return")]
    assert "'(-h --help --version)'{-h,--help}'[show help]'" \
        in mcp_block
    assert "'(-h --help --version)--version[show version]'" \
        in mcp_block
    assert "_files" not in mcp_block  # no positional completion
    fish = generate_completion("fish", build_parser())
    assert "complete -c showproof-mcp -f" in fish
    assert ("complete -c showproof-mcp -n __showproof_toplevel "
            "-s h -l help") in fish
    assert ("complete -c showproof-mcp -n __showproof_toplevel "
            "-l version") in fish
    # No other showproof-mcp fish entries (no claim/file/flags).
    mcp_lines = [line for line in fish.splitlines()
                 if line.startswith("complete -c showproof-mcp")]
    assert len(mcp_lines) == 3, mcp_lines

    bash_bin = shutil.which("bash")
    if bash_bin:
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "showproof.bash")
            with open(path, "w", encoding="utf-8") as fh:
                fh.write(bash)
            sim = (
                f"source {path}\n"
                "sim() { COMP_WORDS=(\"$@\"); "
                "COMP_CWORD=$((${#COMP_WORDS[@]}-1)); "
                "_showproof_showproof_mcp; "
                "printf '%s\\n' \"${COMPREPLY[*]}\"; }\n"
                "echo \"all: $(sim showproof-mcp -)\"\n"
                "echo \"long: $(sim showproof-mcp --)\"\n"
                "echo \"abbrev: $(sim showproof-mcp --vers)\"\n"
                "echo \"empty: [$(sim showproof-mcp '')]\"\n"
                "echo \"word: [$(sim showproof-mcp che)]\"\n"
                "echo \"after: [$(sim showproof-mcp --help '')]\"\n"
                "echo \"after2: [$(sim showproof-mcp --version --)]\"\n"
            )
            proc = subprocess.run([bash_bin, "-c", sim],
                                  capture_output=True, text=True,
                                  timeout=60)
            assert proc.returncode == 0, proc.stderr
            out = proc.stdout
            assert "all: -h --help --version" in out, out
            assert "long: --help --version" in out, out
            assert "abbrev: --version" in out, out
            assert "empty: []" in out, out
            assert "word: []" in out, out
            assert "after: []" in out, out
            assert "after2: []" in out, out


def test_docs_cover_all_shells():
    with open(os.path.join(ROOT, "docs", "completions.md"),
              encoding="utf-8") as fh:
        docs = fh.read()
    for shell in SHELLS:
        assert f"showproof completions {shell}" in docs, shell
    # The docs example lists the templates; a new template must be
    # added there too (api was missing once).
    for template in _choices_for("init", "template"):
        assert re.search(rf"\b{re.escape(template)}\b", docs), template
    assert "showproof-mcp" in docs
    with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as fh:
        readme = fh.read()
        assert "showproof completions" in readme
        assert "showproof-mcp" in readme


if __name__ == "__main__":
    tests = [(n, f) for n, f in sorted(globals().items())
             if n.startswith("test_") and callable(f)]
    failed = 0
    for name, fn in tests:
        try:
            fn()
            print(f"PASS {name}")
        except AssertionError as exc:
            failed += 1
            print(f"FAIL {name}: {exc}")
        except Exception as exc:
            failed += 1
            print(f"ERROR {name}: {type(exc).__name__}: {exc}")
    print(f"\n{len(tests) - failed}/{len(tests)} passed")
    sys.exit(1 if failed else 0)
