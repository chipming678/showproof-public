"""Loop 153: completions / CLI parity round 5.

Prior rounds made completions parser-generated (bash/zsh/fish flag
sets, value kinds, abbreviations, precommit + MCP entry points).
This round audits the surfaces generation cannot derive:

- Mutually exclusive flags were offered together in every shell
  even though the CLI exits 2 on the pair (--json/--markdown,
  --dry-run vs report writers, init --template/--from,
  log --verify-chain vs --trend/--fail-on-regression/--claim,
  and the check hook's forwarded --json/--markdown). Help text
  never stated the conflicts either. Now completions suppress
  the second flag (bash scan, zsh exclusion lists, fish
  __showproof_no_flag conditions) and --help states them. The
  conditional conflict (--github-summary vs --json/--markdown
  only when $GITHUB_STEP_SUMMARY is unset) stays offered, since
  completion cannot know the run-time environment.
- Bash precommit completion offered -h/--help/--version after a
  claim file (refused there) and kept completing after them;
  --version with claims got a generic unsupported-flag error
  instead of the named refusal --help had, on both hooks.
- SKILL.md said completions registers the precommit hooks but
  not showproof-mcp, and omitted the MCP `jobs`/`outdir` mirror
  names; docs/completions.md counted three fish helpers.

The exact inventory below is deliberate: a future subcommand,
flag, choice, or value kind fails here until it is classified
(file vs directory vs claim vs enum vs free-form), documented,
and given conflict rules if it has any.

Run: pytest tests/test_loop153_completions.py
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))

from showproof import mcp, precommit  # noqa: E402
from showproof.cli import build_parser, main  # noqa: E402
from showproof.completions import (  # noqa: E402
    _CONFLICTS, _commands, _conflict_map, _global_options,
    generate_completion)

ROOT = os.path.join(os.path.dirname(__file__), "..")

PASSING_CLAIM = {
    "task": "t", "claim": "c",
    "checks": [{"type": "file", "name": "x", "path": "out.txt",
                "min_bytes": 1, "contains": "hello"}],
}

# command -> ({flag spellings: (value kind, choices)},
#             [(positional dest, kind, choices, nargs)])
INVENTORY = {
    'doctor': ({'--json': ('flag', ()), '--strict': ('flag', ()),
                '--claim': ('claim', ())}, []),
    'check': ({'--json': ('flag', ()), '--bundle': ('directory', ()),
               '--max-age-seconds': ('none', ()),
               '--min-strength': ('none', ()),
               '--light': ('flag', ()),
               '--junit': ('file', ()), '--sarif': ('file', ()),
               '--markdown': ('flag', ()),
               '--github-summary': ('flag', ()),
               '--compact': ('flag', ()), '--since': ('file', ()),
               '--token-saver': ('flag', ()),
               '--light': ('flag', ()),
               '--receipt-out': ('file', ()),
               '--no-commands': ('flag', ()),
               '--dry-run': ('flag', ()), '--jobs': ('none', ()),
               '--no-history': ('flag', ()),
               '--history-file': ('file', ())},
              [('claim', 'claim', (), None)]),
    'fix': ({'--json': ('flag', ()), '--bundle': ('directory', ()),
             '--no-commands': ('flag', ()),
             '--min-strength': ('none', ()), '--jobs': ('none', ()),
             '--no-history': ('flag', ()),
             '--history-file': ('file', ())},
            [('claim', 'claim', (), None)]),
    'watch': ({'--interval': ('none', ()),
               '--max-age-seconds': ('none', ()),
               '--no-commands': ('flag', ()),
               '--min-strength': ('none', ()), '--jobs': ('none', ()),
               '--no-history': ('flag', ()),
               '--history-file': ('file', ())},
              [('claim', 'claim', (), None)]),
    'init': ({'--template': ('choices', ('code', 'video', 'web',
                                         'api', 'document', 'data')),
              '--from': ('file', ()), '--task': ('none', ()),
              '--suggest': ('flag', ()), '--light': ('flag', ()),
              '--force': ('flag', ())},
             [('path', 'file', (), '?')]),
    'verify-dir': ({'--json': ('flag', ()),
                    '--bundle': ('directory', ()),
                    '--max-age-seconds': ('none', ()),
                    '--min-strength': ('none', ()),
                    '--junit': ('file', ()), '--sarif': ('file', ()),
                    '--markdown': ('flag', ()),
                    '--github-summary': ('flag', ()),
                    '--no-commands': ('flag', ()),
                    '--jobs': ('none', ()), '--no-history': ('flag', ()),
                    '--history-file': ('file', ())},
                   [('directory', 'directory', (), None)]),
    'badge': ({'-o/--output': ('file', ()),
               '--check': ('file', ()),
               '--badge-max-age-seconds': ('none', ()),
               '--json': ('flag', ()), '--label': ('none', ()),
               '--bundle': ('directory', ()),
               '--max-age-seconds': ('none', ()),
               '--exit-zero': ('flag', ()),
               '--no-commands': ('flag', ()),
               '--min-strength': ('none', ()), '--jobs': ('none', ()),
               '--no-history': ('flag', ()),
               '--history-file': ('file', ())},
              [('claim', 'claim', (), None)]),
    'explain': ({'--json': ('flag', ())},
                [('claim', 'claim', (), None)]),
    'lint': ({'--json': ('flag', ()),
              '--min-strength': ('none', ())},
             [('claim', 'claim', (), None)]),
    'interrogate': ({'--json': ('flag', ()),
                     '--max-attacks': ('none', ()),
                     '--no-commands': ('flag', ()),
                     '--receipt': ('file', ())},
                    [('claim', 'claim', (), None)]),
    'log': ({'-n/--limit': ('none', ()), '--trend': ('flag', ()),
             '--claim': ('claim', ()),
             '--fail-on-regression': ('flag', ()),
             '--verify-chain': ('flag', ()), '--json': ('flag', ()),
             '--history-file': ('file', ())}, []),
    'compare': ({'--json': ('flag', ()),
                 '--fail-on-regression': ('flag', ())},
                [('old', 'file', (), None),
                 ('new', 'file', (), None)]),
    'pr-comment': ({'--repo': ('none', ()), '--pr': ('none', ()),
                    '--dry-run': ('flag', ()),
                    '--api-url': ('none', ())},
                   [('receipt', 'file', (), None)]),
    'completions': ({}, [('shell', 'choices',
                          ('bash', 'zsh', 'fish'), None)]),
    'prove': ({'--json': ('flag', ()), '--full': ('flag', ()),
               '--bundle': ('directory', ()),
               '--receipt-out': ('file', ()),
               '--max-age-seconds': ('none', ()),
               '--max-attacks': ('none', ()),
               '--min-strength': ('none', ()),
               '--no-commands': ('flag', ()), '--jobs': ('none', ()),
               '--no-history': ('flag', ()),
               '--history-file': ('file', ()),
               '--junit': ('file', ()), '--sarif': ('file', ()),
               '--github-summary': ('flag', ())},
              [('claim', 'claim', (), None)]),
    'lock-inputs': ({'--manifest': ('file', ()),
                     '--base': ('directory', ()),
                     '--verify': ('flag', ()), '--force': ('flag', ()),
                     '--strict-identity': ('flag', ()),
                     '--read-only': ('flag', ()),
                     '--unlock': ('flag', ()),
                     '--json': ('flag', ())},
                    [('inputs', 'file', (), '*')]),
    'draft-claim': ({'--repo': ('directory', ()),
                     '--base': ('none', ()),
                     '--out': ('file', ()), '--task': ('none', ()),
                     '--force': ('flag', ())}, []),
}


def _fixture(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    (tmp_path / "out.txt").write_text("hello\n")
    (tmp_path / "claim.json").write_text(json.dumps(PASSING_CLAIM))
    return tmp_path


def test_exact_cli_inventory_and_value_kinds():
    parser = build_parser()
    assert [("/".join(o.strings), o.kind)
            for o in _global_options(parser)] == \
        [("--version", "flag")]
    actual = {}
    for cmd in _commands(parser):
        actual[cmd.name] = (
            {"/".join(o.strings): (o.kind, tuple(o.choices))
             for o in cmd.options},
            [(p.dest, p.kind, tuple(p.choices), p.nargs)
             for p in cmd.positionals])
    assert actual == INVENTORY


def test_conflict_table_is_live_on_the_parser():
    parser = build_parser()
    commands = {c.name: c for c in _commands(parser)}
    for name, pairs in _CONFLICTS.items():
        if name == "showproof-precommit":
            from showproof.completions import _precommit_options
            options = _precommit_options(parser, lint=False)
        else:
            options = commands[name].options
        # Every pair survives _conflict_map: no renamed dest is
        # silently dropped from completion suppression.
        mapped = _conflict_map(name, options)
        for left, right in pairs:
            assert right in mapped[left], (name, left, right)
            assert left in mapped[right], (name, left, right)


def test_conflicting_pairs_really_exit_2(tmp_path, monkeypatch,
                                         capsys):
    _fixture(tmp_path, monkeypatch)
    cases = [
        ["check", "claim.json", "--json", "--markdown"],
        ["check", "claim.json", "--dry-run", "--bundle", "ev"],
        ["check", "claim.json", "--dry-run", "--junit", "r.xml"],
        ["check", "claim.json", "--dry-run", "--sarif", "r.sarif"],
        ["check", "claim.json", "--dry-run", "--markdown"],
        ["check", "claim.json", "--dry-run", "--github-summary"],
        ["verify-dir", ".", "--json", "--markdown"],
        ["init", "new.json", "--template", "code",
         "--from", "out.txt"],
        ["log", "--verify-chain", "--trend"],
        ["log", "--verify-chain", "--fail-on-regression"],
        ["log", "--verify-chain", "--claim", "claim.json"],
    ]
    for argv in cases:
        assert main(argv) == 2, argv
    capsys.readouterr()
    assert precommit.main(
        ["--json", "--markdown", "claim.json"]) == 2
    capsys.readouterr()
    # The conditional conflict is real only with the env unset,
    # and --dry-run still combines with --json: completion must
    # keep offering those.
    assert main(["check", "claim.json", "--json",
                 "--github-summary", "--no-history"]) == 2
    monkeypatch.setenv("GITHUB_STEP_SUMMARY",
                       str(tmp_path / "summary.md"))
    assert main(["check", "claim.json", "--json",
                 "--github-summary", "--no-history"]) == 0
    assert main(["check", "claim.json", "--dry-run",
                 "--json"]) == 0
    capsys.readouterr()


def _bash_sim(tmp_path, cases):
    bash = shutil.which("bash")
    if not bash:
        return None
    work = tmp_path / "work"
    work.mkdir()
    (work / "a.claim.json").write_text("x")
    script = tmp_path / "comp.bash"
    script.write_text(generate_completion("bash", build_parser()))
    syntax = subprocess.run([bash, "-n", str(script)],
                            capture_output=True, text=True)
    assert syntax.returncode == 0, syntax.stderr
    lines = [f"source {shlex.quote(str(script))}",
             f"cd {shlex.quote(str(work))}",
             "sim() { fn=$1; shift; COMP_WORDS=(\"$@\"); "
             "COMP_CWORD=$((${#COMP_WORDS[@]}-1)); \"$fn\"; "
             "if (( ${#COMPREPLY[@]} )); then "
             "printf '<%s>\\n' \"${COMPREPLY[@]}\"; fi; }"]
    for label, (fn, words) in cases.items():
        lines.append(f"echo '=={label}=='")
        lines.append("sim " + fn + " "
                     + " ".join(shlex.quote(w) for w in words))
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


def test_bash_suppresses_conflicts_and_terminal_after_claim(tmp_path):
    out = _bash_sim(tmp_path, {
        "json": ("_showproof", ["showproof", "check", "--json", "--"]),
        "markdown": ("_showproof",
                     ["showproof", "check", "--markdown", "--"]),
        "abbrev": ("_showproof", ["showproof", "check", "--jso", "--"]),
        "dry": ("_showproof",
                ["showproof", "check", "--dry-run", "--"]),
        "bundle": ("_showproof",
                   ["showproof", "check", "--bundle", "ev", "--"]),
        "github": ("_showproof",
                   ["showproof", "check", "--github-summary", "--"]),
        "template": ("_showproof",
                     ["showproof", "init", "--template", "code", "--"]),
        "from": ("_showproof",
                 ["showproof", "init", "--from", "out.txt", "--"]),
        "chain": ("_showproof",
                  ["showproof", "log", "--verify-chain", "--"]),
        "trend": ("_showproof", ["showproof", "log", "--trend", "--"]),
        "hook-fresh": ("_showproof_showproof_precommit",
                       ["showproof-precommit", "--"]),
        "hook-claim": ("_showproof_showproof_precommit",
                       ["showproof-precommit", "a.claim.json", "--"]),
        "hook-json": ("_showproof_showproof_precommit",
                      ["showproof-precommit", "--json", "--"]),
        "hook-help": ("_showproof_showproof_precommit",
                      ["showproof-precommit", "--help", ""]),
        "hook-version": ("_showproof_showproof_precommit",
                         ["showproof-precommit", "--version", "--"]),
        "lint-claim": ("_showproof_showproof_precommit_lint",
                       ["showproof-precommit-lint", "a.claim.json",
                        "--"]),
    })
    if out is None:
        return
    assert "--markdown" not in out["json"]
    assert "--json" in out["json"]  # repeats still complete
    assert "--json" not in out["markdown"]
    assert "--dry-run" not in out["markdown"]
    assert "--markdown" not in out["abbrev"]
    for writer in ("--bundle", "--junit", "--sarif", "--markdown",
                   "--github-summary"):
        assert writer not in out["dry"], writer
    assert "--json" in out["dry"]
    assert "--dry-run" not in out["bundle"]
    # Conditional conflict stays offered (env decides at run time).
    assert "--json" in out["github"]
    assert "--markdown" in out["github"]
    assert "--from" not in out["template"]
    assert "--template" not in out["from"]
    for flag in ("--trend", "--fail-on-regression", "--claim"):
        assert flag not in out["chain"], flag
    assert "--verify-chain" not in out["trend"]
    assert "--help" in out["hook-fresh"]
    assert "--version" in out["hook-fresh"]
    for flag in ("-h", "--help", "--version"):
        assert flag not in out["hook-claim"], flag
        assert flag not in out["lint-claim"], flag
    assert "--json" in out["hook-claim"]  # forwarded flags remain
    assert "--markdown" not in out["hook-json"]
    assert out["hook-help"] == []
    assert out["hook-version"] == []


def test_zsh_exclusion_lists_and_fish_conditions(tmp_path):
    parser = build_parser()
    zsh = generate_completion("zsh", parser)
    zsh_bin = shutil.which("zsh")
    if zsh_bin:
        path = tmp_path / "_showproof"
        path.write_text(zsh)
        proc = subprocess.run([zsh_bin, "-n", str(path)],
                              capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
    for spec in (
            "'(--compact --light --markdown --since --token-saver)*--json[",
            "'(--compact --dry-run --json --light --since --token-saver)*--markdown[",
            "'(--bundle --compact --github-summary --junit "
            "--markdown --receipt-out --sarif --since "
            "--token-saver)*--dry-run[",
            "'(--from --light --suggest)*--template=[",
            "'(--light --suggest --template)*--from=[",
            "'(--from --light --template)*--suggest[",
            "'(--claim --fail-on-regression --trend)"
            "*--verify-chain[",
            "'(--verify-chain)*--trend[",
            # Precommit help/version mutually exclusive, like MCP.
            "'(-h --help --version)'{-h,--help}'[show help]'",
            "'(-h --help --version)--version[show version]'",
    ):
        assert spec in zsh, spec
    fish = generate_completion("fish", parser)
    fish_bin = shutil.which("fish")
    if fish_bin:
        proc = subprocess.run([fish_bin, "-n", "-c", fish],
                              capture_output=True, text=True)
        assert proc.returncode == 0, proc.stderr
    assert "function __showproof_no_flag" in fish
    for cond in (
            "'__showproof_cmd check; and __showproof_no_flag "
            "compact light markdown since token-saver' -l json",
            "'__showproof_cmd check; and __showproof_no_flag "
            "bundle compact github-summary junit markdown "
            "receipt-out sarif since token-saver' -l dry-run",
            "'__showproof_cmd init; and __showproof_no_flag "
            "from light suggest' -l template",
            "'__showproof_cmd init; and __showproof_no_flag "
            "from light template' -l suggest",
            "'__showproof_cmd log; and __showproof_no_flag "
            "verify-chain' -l trend",
            "complete -c showproof-precommit "
            "-n '__showproof_no_flag markdown' -l json",
            "complete -c showproof-precommit "
            "-n '__showproof_no_flag version' -s h -l help",
            "complete -c showproof-precommit-lint "
            "-n '__showproof_no_flag help -h' -l version",
    ):
        assert cond in fish, cond


def test_help_states_conflicts():
    parser = build_parser()
    helps = {}
    for action in parser._actions:
        if hasattr(action, "choices") and isinstance(
                action.choices, dict):
            helps = {name: " ".join(sub.format_help().split())
                     for name, sub in action.choices.items()}
    assert "cannot combine with --markdown" in helps["check"]
    assert "cannot combine with --bundle" in helps["check"]
    assert "cannot combine with --markdown" in helps["verify-dir"]
    assert "cannot combine with --from" in helps["init"]
    assert "cannot combine with --template" in helps["init"]
    assert "Cannot combine with --trend" in helps["log"]


def test_entry_points_help_and_version(tmp_path, monkeypatch,
                                       capsys):
    _fixture(tmp_path, monkeypatch)
    entry_points = [("showproof", main), ("showproof-mcp", mcp.main),
                    ("showproof-precommit", precommit.main),
                    ("showproof-precommit-lint", precommit.main_lint)]
    for name, fn in entry_points:
        for argv in (["-h"], ["--help"], ["--hel"], ["--version"],
                     ["--vers"]):
            try:
                code = fn(argv)
            except SystemExit as exc:
                code = exc.code
            assert code == 0, (name, argv)
            capsys.readouterr()
    # With claim files, help/version are named refusals (exit 2)
    # on both hooks, abbreviations included -- never exit 0 past
    # a claim, never a generic unsupported-flag list.
    for fn, hook in ((precommit.main, "showproof-check"),
                     (precommit.main_lint, "showproof-lint")):
        for flag in ("-h", "--help", "--hel", "--version", "--vers"):
            assert fn([flag, "claim.json"]) == 2, (hook, flag)
            err = capsys.readouterr().err
            assert "not allowed in the hook" in err, (hook, flag, err)
            assert hook in err
    # MCP takes no other argument; subcommand --version points
    # at the top level.
    assert mcp.main(["--bogus"]) == 2
    capsys.readouterr()
    try:
        main(["check", "claim.json", "--version"])
        raise AssertionError("check --version must exit 2")
    except SystemExit as exc:
        assert exc.code == 2
    assert "top-level flag" in capsys.readouterr().err


def test_exit_codes_match_help(tmp_path, monkeypatch, capsys):
    _fixture(tmp_path, monkeypatch)
    failing = dict(PASSING_CLAIM, checks=[
        dict(PASSING_CLAIM["checks"][0], contains="nope")])
    (tmp_path / "fail.json").write_text(json.dumps(failing))
    (tmp_path / "empty").mkdir()
    cases = [
        (["doctor"], (0, 1)),
        (["doctor", "--strict"], (0, 1)),
        (["check", "claim.json", "--no-history"], (0,)),
        (["check", "fail.json", "--no-history"], (1,)),
        (["check", "missing.json"], (2,)),
        (["fix", "claim.json", "--no-history"], (0,)),
        (["watch", "missing.json"], (2,)),
        (["init", "claim.json"], (2,)),  # exists, no --force
        (["init", "new.json"], (0,)),
        (["verify-dir", "empty"], (2,)),
        (["badge", "fail.json", "--no-history", "-o", "b.svg"], (1,)),
        (["badge", "fail.json", "--exit-zero", "--no-history",
          "-o", "b.svg"], (0,)),
        (["explain", "claim.json"], (0,)),
        (["explain", "missing.json"], (2,)),
        (["lint", "claim.json"], (0, 1)),
        (["log"], (0,)),
        (["log", "--fail-on-regression"], (2,)),  # no baseline
        (["completions", "bash"], (0,)),
    ]
    for argv, codes in cases:
        assert main(argv) in codes, argv
        capsys.readouterr()
    try:
        main(["completions", "powershell"])
        raise AssertionError("bad shell must exit 2")
    except SystemExit as exc:
        assert exc.code == 2
    capsys.readouterr()


def test_docs_and_skill_flag_parity():
    parser = build_parser()
    all_flags = {"-h", "--help", "--version"}
    for cmd in _commands(parser):
        for opt in cmd.options:
            all_flags.update(opt.strings)
    docs = {}
    for rel in ("README.md", "docs/completions.md",
                "docs/claim-format.md", "docs/faq.md",
                "docs/integrations.md", "docs/scaffold.md",
                "docs/reference.md", "docs/light-mode.md",
                "docs/architecture.md", "docs/ab-results.md",
                "skills/showproof/SKILL.md"):
        with open(os.path.join(ROOT, rel), encoding="utf-8") as fh:
            docs[rel] = fh.read()
        if rel == "skills/showproof/SKILL.md":
            import glob as _g
            for _f in sorted(_g.glob(os.path.join(
                    ROOT, "skills/showproof/recipes/*.md"))):
                docs[rel] += open(_f, encoding="utf-8").read()
    union = "\n".join(docs.values())
    for flag in sorted(all_flags):
        assert flag in union, f"{flag} documented nowhere"
    # docs/completions.md names only real flags (plus the --bund
    # abbreviation example): a renamed flag fails here.
    mentioned = set(re.findall(r"(?<![\w-])--[a-z][a-z0-9-]*",
                               docs["docs/completions.md"]))
    assert mentioned <= all_flags | {"--bund"}, mentioned
    assert "four `__showproof_*` helper" in docs["docs/completions.md"]
    assert "stop completing" in docs["docs/completions.md"]
    skill = docs["skills/showproof/SKILL.md"]
    assert "showproof-mcp" in skill.split("completions bash")[1] \
        .split("\n- ")[0]
    assert "`jobs`" in skill and "`outdir` is `--bundle`" in skill


def test_mcp_mirrors_cli_flags():
    tools = {tool["name"]: tool for tool in mcp.TOOLS}
    check = tools["showproof_check"]["inputSchema"]["properties"]
    fix = tools["showproof_fix"]["inputSchema"]["properties"]
    # CLI flag -> MCP property, where mirrored. Unmirrored check
    # flags are presentation/history (--json/--markdown/
    # --github-summary/--dry-run/--no-history/--history-file):
    # MCP returns JSON natively and never appends history, which
    # the tool description must keep saying.
    assert {"outdir", "jobs", "sarif", "junit", "max_age_seconds",
            "no_commands"} <= set(check)
    assert {"outdir", "jobs", "no_commands"} <= set(fix)
    assert check["jobs"]["minimum"] == 1
    assert check["jobs"]["maximum"] == 64
    assert check["max_age_seconds"]["minimum"] == 0
    assert "do not" in tools["showproof_check"]["description"]
    assert "history.jsonl" in \
        tools["showproof_check"]["description"]
    for tool in tools.values():
        assert tool["inputSchema"]["additionalProperties"] is False
