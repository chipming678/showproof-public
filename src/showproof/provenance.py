"""Test-count provenance: who actually printed the summary?

Test-count bounds (min_tests_passed / max_tests_skipped) credit a
summary parsed from command output. That summary is only proof a
suite ran when its producer is identifiable:

- verified: a direct runner invocation (`pytest`,
  `python3 -m unittest`, `cargo test`, `./gradlew test`), or a
  make/npm/yarn/pnpm invocation whose recipe/script resolves one
  level to a direct runner invocation.
- verified-via-wrapper: a wrapper script / unknown program whose
  identity is unknown, declared with expect_runner naming the
  runner it invokes live (not dead code, not --version /
  --collect-only, exit code propagates).
- declared-custom: expect_runner "custom" -- explicit declared
  trust in a runner showproof cannot identify. Bounds are still
  checked; strength caps the credit.
- unverified: everything else. Bounds FAIL with the exact fix.

A summary-shaped literal printed by the command, a wrapper
script's printer lines, a Makefile recipe or a package.json
script is self-printed and fails bounds in every tier: a real
runner beside `echo '99 passed in 0.01s'` does not launder it.
Workspace-local runner programs (`./pytest`, `PATH=. pytest`)
are not verified identity -- the file could be a renamed echo --
except the conventional gradlew/mvnw wrappers.
"""
from __future__ import annotations

import json
import os
import re
import stat as _stat

from .claim import EXPECT_RUNNERS
from .strength import (_NON_RUNNER_PROGRAMS, _TEST_RUNNERS, _TRIVIAL,
                       _path_value_is_local, _program_args,
                       _program_name, _segment_class, _segments,
                       _shell_inner, _unwrap,
                       summary_literal_in_text)

_SCRIPT_CAP = 262144
_SYSTEM_PREFIXES = ("/usr/", "/bin/", "/sbin/", "/opt/",
                    "/Library/", "/Applications/")
_PRINTER_PROGRAMS = {"echo", "printf"}
_LAUNCHERS = {"uv", "poetry", "pipenv", "pdm", "hatch", "npx",
              "bunx", "bundle", "coverage", "cross-env"}
_TOOL_PROGRAMS = {"make", "npm", "yarn", "pnpm", "tox", "nox",
                  "just"}
# Runner program -> identified names (canonical + aliases a claim
# may declare) and summary-runner names its output may carry.
_RUNNER_NAMES = {
    "pytest": {"pytest"}, "unittest": {"unittest"},
    "jest": {"jest"}, "vitest": {"vitest"}, "mocha": {"mocha"},
    "ava": {"ava"}, "playwright": {"playwright"},
    "rspec": {"rspec"}, "phpunit": {"phpunit"},
    "pest": {"pest"}, "busted": {"busted"}, "robot": {"robot"},
    "meson": {"meson"}, "ctest": {"ctest"}, "ginkgo": {"ginkgo"},
    "trial": {"trial"}, "behave": {"behave"}, "forge": {"forge"},
    "crystal": {"crystal"}, "flutter": {"flutter"},
    "deno": {"deno"}, "bun": {"bun"}, "tox": {"tox"},
    "nox": {"nox"}, "swift": {"swift"}, "mix": {"mix", "exunit"},
    "dotnet": {"dotnet", "vstest"}, "mvn": {"mvn", "surefire"},
    "gradle": {"gradle"}, "cargo": {"cargo"}, "go": {"go"},
    "bazel": {"bazel"}, "bazelisk": {"bazel", "bazelisk"},
    "node": {"node"},
}
_SUMMARY_ALLOWED = {
    "pytest": {"pytest"}, "unittest": {"unittest"},
    "jest": {"jest"}, "vitest": {"vitest"}, "mocha": {"mocha"},
    "ava": {"ava", "tap"}, "playwright": {"playwright"},
    "rspec": {"rspec"}, "phpunit": {"phpunit"},
    "pest": {"pest"}, "busted": {"busted"}, "robot": {"robot"},
    "meson": {"meson"}, "ctest": {"ctest"}, "ginkgo": {"ginkgo"},
    "trial": {"trial"}, "behave": {"behave"}, "forge": {"forge"},
    "crystal": {"crystal"}, "flutter": {"flutter"},
    "deno": {"deno"}, "bun": {"bun"}, "exunit": {"exunit"},
    "mix": {"exunit"}, "dotnet": {"dotnet", "vstest"},
    "vstest": {"vstest", "dotnet"}, "surefire": {"surefire"},
    "mvn": {"surefire"}, "cargo": {"cargo"},
    "nextest": {"nextest"}, "cargo-nextest": {"nextest"},
    "go": {"go", "gotestsum"}, "gotestsum": {"gotestsum", "go"},
    "bazel": {"bazel"}, "bazelisk": {"bazel"},
    "node": {"node", "tap"}, "tap": {"tap", "node"},
    "minitest": {"minitest"}, "testthat": {"testthat"},
    "scalatest": {"scalatest"},
    "junit-platform": {"junit-platform"}, "gtest": {"gtest"},
    "catch2": {"catch2"}, "doctest": {"doctest"},
    "cucumber": {"cucumber", "behat"},
    "behat": {"behat", "cucumber"}, "testng": {"testng"},
    "jasmine": {"jasmine"}, "autotools": {"autotools"},
    "swift": {"swift"},
}
_INVALID_MODE_FLAGS = {
    "--version", "-version", "--help", "-h", "-V", "--ver",
    "--collect-only", "--co", "--fixtures", "--markers",
    "--setup-plan", "--setup-only", "--listTests", "--list",
    "--list-tests", "--showConfig", "--dry-run", "-n",
}


def _is_python(program: str) -> bool:
    return bool(re.fullmatch(r"python(?:\d+(?:\.\d+)?)?", program))


def _decode_escapes(text: str) -> str:
    return (text.replace("\\n", "\n").replace("\\t", "\t")
            .replace("\\r", "\r").replace("\\\"", '"')
            .replace("\\'", "'"))


def _quoted_literals(text: str) -> list:
    out = []
    for match in re.finditer(
            r"'([^']*)'|\"((?:[^\"\\]|\\.)*)\"|`([^`]*)`", text):
        value = next(g for g in match.groups() if g is not None)
        out.append(_decode_escapes(value))
    return out


def _literal_summary(texts, parse_counts) -> bool:
    """True when printer literal texts carry a summary the count
    parser would credit (each alone, or joined in order -- the
    multi-echo full-shape fake)."""
    cleaned = [t for t in texts if t and t.strip()]
    for text in cleaned:
        if summary_literal_in_text(text) \
                or parse_counts(text, "") is not None:
            return True
    if len(cleaned) > 1:
        joined = "\n".join(cleaned)
        if summary_literal_in_text(joined) \
                or parse_counts(joined, "") is not None:
            return True
    return False


def _command_literal_summary(check, parse_counts) -> bool:
    command = check.get("command", "")
    text = command if isinstance(command, str) else " ".join(
        map(str, command)) if isinstance(command, list) else ""
    if not text:
        return False
    if summary_literal_in_text(text) \
            or parse_counts(_decode_escapes(text), "") is not None:
        return True
    # Printer arguments / inline-code literals, joined in order.
    texts = []
    assignments = {}
    for _op, raw_words in _segments(command):
        words = _unwrap(raw_words)
        for word in raw_words:
            assign = re.match(r"^([A-Za-z_]\w*)=(.*)$", word,
                              re.DOTALL)
            if assign:
                assignments[assign.group(1)] = _decode_escapes(
                    assign.group(2).strip("'\""))
        if not words:
            continue
        program, args = _program_args(words)
        if program in _PRINTER_PROGRAMS:
            plain = [a for a in args
                     if a not in ("-n", "-e", "-E", "--")]
            texts.append(_decode_escapes(" ".join(
                assignments.get(a[1:], a) if a.startswith("$")
                else a for a in plain)))
        elif (_is_python(program) or program in (
                "node", "deno", "bun", "ruby", "perl", "php")) \
                and any(a in ("-c", "-e", "--eval", "eval", "-r")
                        for a in args):
            texts.extend(_quoted_literals(" ".join(args)))
    return _literal_summary(texts, parse_counts)


def _read_script(path):
    try:
        info = os.stat(path)
        if not _stat.S_ISREG(info.st_mode) \
                or info.st_size > _SCRIPT_CAP:
            return None
        with open(path, encoding="utf-8",
                  errors="replace") as handle:
            return handle.read()
    except OSError:
        return None


def _strip_comment(line: str) -> str:
    quote = None
    escaped = False
    for i, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and quote != "'":
            escaped = True
        elif quote:
            if ch == quote:
                quote = None
        elif ch in ("'", '"'):
            quote = ch
        elif ch == "#" and (i == 0 or line[i - 1] in " \t;"):
            return line[:i]
        elif ch == "/" and line[i:i + 2] == "//" \
                and (i == 0 or line[i - 1] in " \t;"):
            return line[:i]
    return line


def _script_printer_texts(lines) -> list:
    texts = []
    assignments = {}
    heredoc = None
    for raw in lines:
        line = raw.strip()
        if heredoc is not None:
            if line == heredoc:
                heredoc = None
            else:
                texts.append(raw.rstrip("\n"))
            continue
        match = re.search(r"<<-?\s*['\"]?(\w+)['\"]?", line)
        if match and re.match(r"^(?:cat|tee)\b", line):
            heredoc = match.group(1)
            continue
        assign = re.match(
            r"^(?:export\s+|local\s+)?([A-Za-z_]\w*)=(.+)$", line)
        if assign and not line.startswith(("if ", "while ")):
            literals = _quoted_literals(assign.group(2))
            if literals:
                assignments[assign.group(1)] = "".join(literals)
            else:
                assignments[assign.group(1)] = _decode_escapes(
                    assign.group(2).strip().rstrip(";"))
        printer = re.match(
            r"^(?:echo|printf|print|console\.log|puts|say|"
            r"System\.out\.println|fmt\.Println|"
            r"process\.stdout\.write|sys\.stdout\.write)\b"
            r"\s*\(?\s*(.*)$", line)
        if printer:
            rest = printer.group(1)
            literals = _quoted_literals(rest)
            if literals:
                texts.append("".join(literals))
            else:
                var = re.search(r"\$\{?([A-Za-z_]\w*)\}?|\b"
                                r"([A-Za-z_]\w*)\b", rest)
                name = (var.group(1) or var.group(2)) if var \
                    else None
                if name and name in assignments:
                    texts.append(assignments[name])
                else:
                    texts.append(_decode_escapes(
                        rest.strip().rstrip(");")))
    return texts


def _live_script_lines(text: str) -> list:
    """[(index, stripped_line)] that can actually execute:
    comments, `if false` blocks, code after an unconditional
    exit/return, and uncalled function bodies are dead."""
    raw_lines = text.splitlines()
    lines = []
    for index, raw in enumerate(raw_lines):
        stripped = _strip_comment(raw).rstrip()
        if not stripped.strip() or stripped.strip().startswith("#!"):
            continue
        indent = len(raw) - len(raw.lstrip(" \t"))
        lines.append([index, stripped.strip(), indent, True])
    # Shell `if false; then ... fi` blocks.
    depth = 0
    for entry in lines:
        line = entry[1]
        if depth:
            entry[3] = False
            if re.match(r"^if\b", line):
                depth += 1
            elif re.match(r"^fi\b", line):
                depth -= 1
            continue
        if re.match(r"^if\s+(?:false|:\s*false|\[\s*0\s+-eq\s+1\s*\]|"
                    r"test\s+0\s+-eq\s+1)\b", line):
            entry[3] = False
            if not re.search(r"\bfi\b", line):
                depth = 1
    # Indented dead blocks: `if False:` (python) and code after
    # an unconditional exit/return at the same-or-deeper indent.
    dead_indent = None
    for entry in lines:
        _index, line, indent, live = entry
        if dead_indent is not None:
            if indent > dead_indent or (
                    indent == dead_indent and dead_indent > 0
                    and not re.match(
                        r"^(?:else|elif|fi|esac|except|finally)\b",
                        line)):
                entry[3] = False
                continue
            dead_indent = None
        if not live:
            continue
        if re.match(r"^if\s+(?:False|0|None)\s*:", line):
            dead_indent = indent
        elif re.match(r"^(?:exit|return|sys\.exit|"
                      r"raise\s+SystemExit)\b", line) \
                and not re.search(r"\bif\b", line):
            # Following lines at this indent or deeper in the
            # same block are unreachable; a dedent revives.
            dead_indent = indent - 1 if indent else -1
            if indent == 0:
                # Top-level exit: the rest of the script is dead
                # unless it is a function definition (also dead
                # for invocation purposes).
                dead_indent = -1
    # Function bodies count only when the function is called
    # from live code outside its own body.
    functions = {}
    definition_indexes = set()
    i = 0
    while i < len(lines):
        line, indent = lines[i][1], lines[i][2]
        match = re.match(
            r"^(?:function\s+)?([A-Za-z_][\w-]*)\s*\(\s*\)\s*\{?$",
            line) or re.match(r"^def\s+([A-Za-z_]\w*)\s*\(", line) \
            or re.match(
                r"^(?:async\s+)?function\s+([A-Za-z_]\w*)\s*\(",
                line)
        if match and lines[i][3]:
            name = match.group(1)
            body = []
            j = i + 1
            brace = "{" in line
            while j < len(lines):
                if brace:
                    if lines[j][1].startswith("}"):
                        break
                elif not (lines[j][2] > indent
                          or lines[j][1] in ("}", "fi")):
                    break
                if lines[j][1] == "}" and lines[j][2] <= indent \
                        and not brace:
                    break
                body.append(j)
                j += 1
            if body:
                definition_indexes.add(i)
                functions.setdefault(name, []).extend(body)
                i = j
                continue
        i += 1
    if functions:
        body_indexes = {idx for body in functions.values()
                        for idx in body}
        called = set()
        for pos, entry in enumerate(lines):
            if pos in body_indexes or pos in definition_indexes \
                    or not entry[3]:
                continue
            for name in functions:
                if re.search(r"(?:^|[;&|]\s*|\bexec\s+|\bcall\s+)"
                             + re.escape(name) + r"(?:\s|$|;|&&|\|)",
                             entry[1]) or re.search(
                                 r"\b" + re.escape(name) + r"\s*\(",
                                 entry[1]):
                    called.add(name)
        for name, body in functions.items():
            if name not in called:
                for idx in body:
                    lines[idx][3] = False
    return [(entry[0], entry[1]) for entry in lines if entry[3]]


def _env_path(env):
    for key, value in (env or {}).items():
        if str(key).upper() == "PATH" and isinstance(value, str):
            return value
    return None


def _path_local_env(env) -> bool:
    path = _env_path(env)
    return path is not None and _path_value_is_local(path)


def _resolve_bare(program, cwd, env):
    """First executable PATH match for a bare program, or None."""
    path = _env_path(env)
    if not path:
        path = os.defpath
    # Split on the authored separator: a Windows PATH split on
    # ":" fragments drive letters and never resolves a bare
    # runner (pytest.exe via PATHEXT on Windows).
    windows = bool(re.search(r"[A-Za-z]:[\\/]", path)) \
        or os.name == "nt"
    extensions = [""]
    if windows and "." not in program:
        pathext = next(
            (v for k, v in (env or {}).items()
             if str(k).upper() == "PATHEXT"
             and isinstance(v, str)), ".EXE;.BAT;.CMD;.COM")
        extensions += [e.lower() for e in pathext.split(";")
                       if e.startswith(".")]
    for entry in path.split(";" if windows else ":"):
        directory = entry or cwd
        if not os.path.isabs(directory):
            directory = os.path.join(cwd, directory)
        for extension in extensions:
            candidate = os.path.join(
                directory.replace("\\", "/")
                if windows else directory, program + extension)
            try:
                if os.path.isfile(candidate) \
                        and os.access(candidate, os.X_OK):
                    return candidate
            except OSError:
                continue
    return None


def _inside(path, directory) -> bool:
    try:
        return os.path.commonpath(
            [os.path.abspath(path),
             os.path.abspath(directory)]) == os.path.abspath(
                 directory)
    except ValueError:
        return False


def _invalid_mode(program, args) -> bool:
    if any(a in _INVALID_MODE_FLAGS for a in args):
        return True
    if program in ("mvn", "mvnw") and any(
            a.startswith(("-DskipTests", "-Dmaven.test.skip"))
            for a in args):
        return True
    if program in ("gradle", "gradlew") and any(
            a == "-x" and i + 1 < len(args)
            and args[i + 1] in ("test", "check")
            for i, a in enumerate(args)):
        return True
    if program in ("cargo", "go") and any(
            a == "--list" or a.startswith("-list") for a in args):
        return True
    return False


def _classify_segment(raw_words, cwd, env, context="direct"):
    """Classify one shell segment.

    Returns dict(kind, runners, tool, script, program, args,
    invalid) where kind is direct/tool/wrapper/local/nonrunner/
    trivial/unknown. context 'recipe'/'script' trusts a bare
    runner name (npm puts node_modules/.bin on PATH by design;
    the recipe/script classification is the identity check),
    while 'direct' resolves PATH and rejects workspace-local
    runner identity."""
    result = {"kind": "unknown", "runners": set(), "tool": None,
              "script": None, "program": "", "args": [],
              "invalid": False}
    # Inline PATH assignment putting cwd/relative first.
    path_local = _path_local_env(env)
    for word in raw_words:
        if word.startswith("PATH=") \
                and _path_value_is_local(word[5:]):
            path_local = True
    words = _unwrap(raw_words)
    if not words:
        result["kind"] = "trivial"
        return result
    negations = 0
    while words and words[0] == "!":
        words = words[1:]
        negations += 1
    if negations % 2 or not words:
        result["kind"] = "nonrunner"
        result["invalid"] = True
        return result
    program_path = words[0]
    program, args = _program_args(words)
    result.update(program=program, args=args)
    shell_inner = _shell_inner(program, args)
    if shell_inner is not None:
        if shell_inner:
            inner = [_classify_segment(w, cwd, env, context)
                     for _op, w in _segments(shell_inner)]
            for wanted in ("direct", "tool", "wrapper",
                           "local", "unknown", "nonrunner"):
                for item in inner:
                    if item["kind"] == wanted:
                        return item
        result["kind"] = "nonrunner"
        return result
    if program in ("bash", "sh", "zsh", "dash",
                   "powershell", "pwsh", "cmd"):
        scripts = [a for a in args if not a.startswith("-")]
        if scripts and program != "cmd":
            result["kind"] = "wrapper"
            result["script"] = os.path.join(cwd, scripts[0]) \
                if not os.path.isabs(scripts[0]) else scripts[0]
            return result
        result["kind"] = "nonrunner"
        return result
    if program in _LAUNCHERS:
        rest = list(args)
        if rest and rest[0] in ("run", "exec"):
            rest = rest[1:]
            while rest and rest[0].startswith("-"):
                flag = rest.pop(0)
                if flag in ("--with", "--python", "-p") and rest:
                    rest.pop(0)
        if program == "coverage" and rest[:1] == ["-m"]:
            rest = ["python3"] + rest
        if rest:
            return _classify_segment(rest, cwd, env, context)
        result["kind"] = "wrapper"
        return result
    if program in ("pnpm", "yarn") and args[:1] == ["exec"] \
            and len(args) > 1:
        return _classify_segment(args[1:], cwd, env, context)
    if program in _TOOL_PROGRAMS:
        result["kind"] = "tool"
        result["tool"] = program
        result["runners"] = {program}
        if _invalid_mode(program, args):
            result["invalid"] = True
            result["kind"] = "nonrunner"
        return result
    if program in ("gradlew", "mvnw"):
        names = {"gradle", "gradlew"} if program == "gradlew" \
            else {"mvn", "mvnw", "surefire"}
        result.update(kind="direct", runners=names)
        if _invalid_mode(program, args):
            result.update(kind="nonrunner", invalid=True)
        return result
    if _is_python(program):
        if args[:1] == ["-m"] and len(args) > 1:
            module = args[1]
            if module in _TEST_RUNNERS:
                result.update(
                    kind="direct",
                    runners=_RUNNER_NAMES.get(module, {module}))
                if _invalid_mode(module, args[2:]):
                    result.update(kind="nonrunner", invalid=True)
                return result
            result["kind"] = "nonrunner"
            return result
        if "-c" in args:
            at = args.index("-c")
            code = args[at + 1] if at + 1 < len(args) else ""
            names = _inline_runner_names(code)
            if names:
                result.update(kind="direct", runners=names)
            else:
                result["kind"] = "wrapper"
            return result
        scripts = [a for a in args if not a.startswith("-")]
        if scripts:
            result["kind"] = "wrapper"
            result["script"] = os.path.join(cwd, scripts[0]) \
                if not os.path.isabs(scripts[0]) else scripts[0]
            return result
        result["kind"] = "nonrunner"
        return result
    if program in ("node", "deno", "bun"):
        if "--test" in args or args[:1] == ["test"]:
            result.update(kind="direct",
                          runners=_RUNNER_NAMES[program])
            if _invalid_mode(program, args):
                result.update(kind="nonrunner", invalid=True)
            return result
        if any(a in ("-e", "--eval", "eval") for a in args):
            result["kind"] = "wrapper"
            return result
        scripts = [a for a in args if not a.startswith("-")]
        if scripts:
            result["kind"] = "wrapper"
            result["script"] = os.path.join(cwd, scripts[0]) \
                if not os.path.isabs(scripts[0]) else scripts[0]
            return result
        result["kind"] = "nonrunner"
        return result
    if program in ("ruby", "perl", "php"):
        scripts = [a for a in args if not a.startswith("-")]
        if scripts and re.search(
                r"\.(rb|pl|php)$", scripts[0]):
            result["kind"] = "wrapper"
            result["script"] = os.path.join(cwd, scripts[0]) \
                if not os.path.isabs(scripts[0]) else scripts[0]
            return result
        result["kind"] = "nonrunner"
        return result
    # Runner invocations with a test subcommand.
    subcommand_runner = None
    if program in ("cargo", "go", "bazel", "bazelisk", "dotnet",
                   "swift", "mix", "crystal", "flutter") \
            and args[:1] in (["test"], ["spec"]):
        subcommand_runner = program
        if program == "cargo" and args[1:2] == ["nextest"]:
            result.update(kind="direct",
                          runners={"nextest", "cargo-nextest"})
            return result
    if program == "cargo" and args[:1] == ["nextest"]:
        result.update(kind="direct",
                      runners={"nextest", "cargo-nextest"})
        return result
    if program in ("mvn", "gradle") and any(
            a in ("test", "verify", "check") for a in args):
        subcommand_runner = program
    if subcommand_runner or program in _TEST_RUNNERS:
        names = _RUNNER_NAMES.get(program, {program})
        result["runners"] = set(names)
        if _invalid_mode(program, args):
            result.update(kind="nonrunner", invalid=True)
            return result
        if "/" in program_path or "\\" in program_path:
            resolved = os.path.realpath(os.path.join(
                cwd, program_path)) if not os.path.isabs(
                    program_path) else os.path.realpath(
                        program_path)
            target_name = os.path.basename(resolved)
            if target_name in ("echo", "printf", "cat", "true",
                               "false") or _inside(resolved, cwd) \
                    or not os.path.isabs(program_path) and not \
                    resolved.startswith(_SYSTEM_PREFIXES):
                result["kind"] = "local"
                result["script"] = os.path.join(
                    cwd, program_path) if not os.path.isabs(
                        program_path) else program_path
            else:
                result["kind"] = "direct"
            return result
        if context == "direct":
            resolved = _resolve_bare(program, cwd, env)
            if resolved and _inside(resolved, cwd):
                result["kind"] = "local"
                result["script"] = resolved
                return result
            if path_local and resolved is None:
                result["kind"] = "local"
                return result
        result["kind"] = "direct"
        return result
    if program in _NON_RUNNER_PROGRAMS:
        result["kind"] = "nonrunner"
        return result
    if program in _TRIVIAL or _segment_class(words) == "trivial":
        result["kind"] = "trivial"
        return result
    if "/" in program_path or "\\" in program_path or re.search(
            r"\.(sh|bash|py|js|mjs|rb|pl)$", program):
        result["kind"] = "wrapper"
        result["script"] = os.path.join(cwd, program_path) \
            if not os.path.isabs(program_path) else program_path
        return result
    result["kind"] = "unknown"
    return result


def _inline_runner_names(code: str) -> set:
    names = set()
    if re.search(r"\bunittest\.main\s*\(|TextTestRunner\s*\("
                 r"[^)]*\)\.run\s*\(", code):
        names.add("unittest")
    if re.search(r"\bpytest\.main\s*\(", code):
        names.add("pytest")
    return names


def _segment_propagates(segments, index, set_e, pipefail):
    """Does segment index's failure fail the whole line/script
    statement? segments: [(operator_before, words)]."""
    op_before = segments[index][0]
    if op_before == "&":
        return False
    if index + 1 < len(segments):
        next_op, next_words = segments[index + 1]
        if next_op == "&":
            return False
        if next_op == "&&":
            return True
        if next_op == "||":
            tail = _unwrap(next_words)
            return bool(tail and _program_name(tail[0])
                        in ("exit", "return", "false"))
        if next_op in ("|", "|&"):
            return pipefail
        if next_op == ";":
            tail = _unwrap(next_words)
            if tail and _program_name(tail[0]) in (
                    "exit", "return") and any(
                        "$?" in w or "$status" in w
                        for w in tail[1:]):
                return True
            return set_e
    return True


def _script_invocations(text, cwd, env):
    """Live runner/tool invocations in a wrapper script.

    Returns (propagating_names, any_live_names, literal_texts).
    Names include runner names and tool names (make/npm/...).
    Dead code, --version/--collect-only class modes and
    workspace-local runner programs do not count."""
    lines = text.splitlines()
    literal_texts = _script_printer_texts(lines)
    live = _live_script_lines(text)
    propagating = set()
    any_live = set()
    set_e = False
    pipefail = False
    path_local = False
    # Index of last meaningful live line for exit propagation:
    # a runner statement followed by more script only propagates
    # under set -e (or its own chain/exec/check form).
    meaningful = [pos for pos, (_i, line) in enumerate(live)
                  if line not in ("fi", "done", "esac", "}",
                                  "else", "then", "do")]
    last_pos = meaningful[-1] if meaningful else -1
    for pos, (_index, line) in enumerate(live):
        if re.match(r"^set\s+.*(?:-[a-z]*e\b|-o\s+errexit)", line):
            set_e = True
        if re.match(r"^set\s+\+.*e\b", line):
            set_e = False
        if "pipefail" in line and re.match(r"^set\s+", line):
            pipefail = "+o" not in line
        if re.match(r"^(?:export\s+)?PATH=", line):
            value = line.split("=", 1)[1]
            entries = value.strip("'\"").split(":")
            if any(e in ("", ".", "$PWD", "${PWD}")
                   or (e and not e.startswith(("/", "$")))
                   for e in entries):
                path_local = True
        # Inline runner APIs (python wrapper scripts).
        inline = _inline_runner_names(line)
        if inline:
            any_live |= inline
            if re.search(r"sys\.exit|SystemExit|raise\s+"
                         r"SystemExit", line) or pos == last_pos \
                    or set_e:
                propagating |= inline
            continue
        # subprocess / os.system spellings of a runner command.
        sub = re.search(
            r"(?:subprocess\.(?:run|call|check_call|Popen)|"
            r"os\.system|execSync|spawnSync)\s*\((.*)$", line)
        if sub:
            inner_text = sub.group(1)
            quoted = _quoted_literals(inner_text)
            joined = " ".join(quoted)
            names = set()
            module = re.search(
                r"-m[\"',\s]+(pytest|unittest|tox|nox)\b",
                inner_text)
            if module:
                names.add(module.group(1))
            for _op, words in _segments(joined):
                item = _classify_segment(words, cwd, env,
                                         "script")
                if item["kind"] in ("direct", "tool"):
                    names |= item["runners"]
            if not names:
                # Sharded runner: runner command arrives via an
                # argument/default (`-m pytest` literal in script),
                # subprocess returncode is checked and main()'s
                # nonzero result exits the process.
                module = re.search(
                    r"-m[\"\',\s]+(pytest|unittest)\b", text)
                if module and ".returncode" in text and re.search(
                        r"return 1 if .*fail|sys\.exit\(main\(\)\)",
                        text):
                    names.add(module.group(1))
                    any_live |= names
                    propagating |= names
                    continue
            if names:
                any_live |= names
                if "check=True" in line or "check_call" in line \
                        or "execSync" in line \
                        or re.search(r"sys\.exit|SystemExit",
                                     line) or pos == last_pos:
                    propagating |= names
                continue
        segments = _segments(line)
        # Dead chain heads: `false && pytest`, `true || pytest`.
        dead = False
        for seg_index, (op, raw_words) in enumerate(segments):
            words = _unwrap(raw_words)
            if not words:
                continue
            program = _program_name(words[0])
            if dead:
                dead = False
                continue
            if program in ("false", "true") \
                    and seg_index + 1 < len(segments):
                next_op = segments[seg_index + 1][0]
                if (program == "false" and next_op == "&&") or \
                        (program == "true" and next_op == "||"):
                    dead = True
                continue
            if program in ("exit", "return"):
                break
            item = _classify_segment(raw_words, cwd, env,
                                     "script")
            if item["kind"] not in ("direct", "tool"):
                continue
            if path_local and item["kind"] == "direct" \
                    and "/" not in words[0] \
                    and "\\" not in words[0] \
                    and program not in ("gradlew", "mvnw"):
                # PATH=. put the workspace first: a bare runner
                # name is local identity inside this script.
                if _resolve_bare(program, cwd,
                                 {"PATH": "."}) is not None:
                    continue
            any_live |= item["runners"]
            line_propagates = _segment_propagates(
                segments, seg_index, set_e, pipefail)
            script_propagates = pos == last_pos or set_e \
                or _program_name(words[0]) == "exec" \
                or re.match(r"^(?:if|while|until)\b", line) \
                or "|| exit" in line or "|| return" in line
            if line_propagates and script_propagates:
                propagating |= item["runners"]
    return propagating, any_live, literal_texts


def _parse_makefile(path):
    text = _read_script(path)
    if text is None:
        return None
    variables = {}
    targets = {}
    default = None
    current = None
    joined = re.sub(r"\\\n[ \t]*", " ", text)
    for raw in joined.splitlines():
        if raw.startswith("\t"):
            if current is not None:
                for name in current:
                    targets[name]["recipe"].append(raw[1:])
            continue
        line = _strip_comment(raw).strip()
        if not line:
            continue
        var = re.match(r"^([A-Za-z_]\w*)\s*[:?+]?=\s*(.*)$",
                       line)
        if var and ":" not in line.split("=", 1)[0]:
            variables[var.group(1)] = var.group(2).strip()
            current = None
            continue
        target = re.match(r"^([^:=#]+):(?!=)\s*(.*)$", line)
        if target:
            names = [n.strip() for n in
                     target.group(1).split()
                     if n.strip() and "%" not in n]
            rest = target.group(2)
            inline_recipe = None
            if ";" in rest:
                rest, inline_recipe = rest.split(";", 1)
            prereqs = [p for p in rest.split()
                       if p and not p.startswith("|")]
            current = []
            for name in names:
                if name.startswith("."):
                    continue
                entry = targets.setdefault(
                    name, {"prereqs": [], "recipe": []})
                entry["prereqs"].extend(prereqs)
                if inline_recipe:
                    entry["recipe"].append(inline_recipe.strip())
                current.append(name)
                if default is None:
                    default = name
            continue
        current = None
    return {"variables": variables, "targets": targets,
            "default": default}


def _expand_make_vars(text, variables):
    def replace(match):
        name = match.group(1) or match.group(2)
        if name in variables:
            return variables[name]
        return {"PYTHON": "python3", "PYTHON3": "python3",
                "PYTEST": "pytest"}.get(name, match.group(0))
    return re.sub(r"\$\(([A-Za-z_]\w*)\)|\$\{([A-Za-z_]\w*)\}",
                  replace, text)


def _recipe_classification(recipe_lines, cwd, env, variables,
                           parse_counts):
    """Classify Makefile recipe / package script lines.

    Returns (kind, names, literal) where kind is direct/tool/
    wrapper/local/unknown/none."""
    literal_texts = []
    direct = set()
    candidates = []
    for raw in recipe_lines:
        line = _expand_make_vars(raw.strip(), variables)
        line = re.sub(r"^[@\-+]+", "", line)
        if not line:
            continue
        literal_texts.extend(_script_printer_texts([line]))
        segments = _segments(line)
        pipefail = "pipefail" in line
        for seg_index, (_op, raw_words) in enumerate(segments):
            item = _classify_segment(raw_words, cwd, env,
                                     "recipe")
            if item["kind"] == "direct":
                if _segment_propagates(segments, seg_index,
                                       False, pipefail) \
                        and not raw.strip().startswith("-"):
                    direct |= item["runners"]
                else:
                    candidates.append(item)
            elif item["kind"] in ("tool", "wrapper", "local",
                                  "unknown"):
                candidates.append(item)
    if _literal_summary(literal_texts, parse_counts):
        return "literal", set(), True
    if direct:
        return "direct", direct, False
    for wanted in ("tool", "wrapper", "local", "unknown"):
        for item in candidates:
            if item["kind"] == wanted:
                return wanted, item, False
    return "none", set(), False


def _resolve_make(words, cwd, env, parse_counts):
    """(kind, names_or_item, detail) for a make invocation."""
    args = words[1:]
    make_dir = cwd
    makefile = None
    targets = []
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("-C", "--directory") and i + 1 < len(args):
            make_dir = os.path.join(cwd, args[i + 1]) \
                if not os.path.isabs(args[i + 1]) else args[i + 1]
            i += 2
        elif arg.startswith("--directory="):
            value = arg.split("=", 1)[1]
            make_dir = os.path.join(cwd, value) \
                if not os.path.isabs(value) else value
            i += 1
        elif arg.startswith("-C") and len(arg) > 2:
            value = arg[2:]
            make_dir = os.path.join(cwd, value) \
                if not os.path.isabs(value) else value
            i += 1
        elif arg in ("-f", "--file", "--makefile") \
                and i + 1 < len(args):
            makefile = args[i + 1]
            i += 2
        elif arg.startswith(("--file=", "--makefile=")):
            makefile = arg.split("=", 1)[1]
            i += 1
        elif arg.startswith("-f") and len(arg) > 2:
            makefile = arg[2:]
            i += 1
        elif arg in ("-j", "-l", "-o", "-W", "--jobs",
                     "--load-average", "--old-file",
                     "--what-if") and i + 1 < len(args):
            i += 2
        elif arg.startswith("-"):
            i += 1
        elif "=" in arg:
            i += 1
        else:
            targets.append(arg)
            i += 1
    if makefile:
        path = os.path.join(make_dir, makefile) \
            if not os.path.isabs(makefile) else makefile
    else:
        path = None
        for name in ("GNUmakefile", "makefile", "Makefile"):
            candidate = os.path.join(make_dir, name)
            if os.path.isfile(candidate):
                path = candidate
                break
    if not path or not os.path.isfile(path):
        return "none", set(), "no Makefile found"
    parsed = _parse_makefile(path)
    if parsed is None:
        return "none", set(), "Makefile unreadable"
    if not targets:
        if parsed["default"]:
            targets = [parsed["default"]]
        else:
            return "none", set(), "no make target"
    recipe = []
    seen = set()

    def collect(name, depth):
        if depth > 4 or name in seen:
            return
        seen.add(name)
        entry = parsed["targets"].get(name)
        if entry is None:
            return
        for prereq in entry["prereqs"]:
            prereq = _expand_make_vars(prereq,
                                       parsed["variables"])
            if prereq in parsed["targets"]:
                collect(prereq, depth + 1)
        recipe.extend(entry["recipe"])

    for target in targets:
        collect(target, 0)
    if not recipe:
        return "none", set(), \
            f"make target '{targets[0]}' has no recipe"
    kind, names, _literal = _recipe_classification(
        recipe, make_dir, env, parsed["variables"], parse_counts)
    return kind, names, f"make target '{targets[0]}'"


def _resolve_package(words, cwd, env, parse_counts):
    """(kind, names_or_item, detail) for npm/yarn/pnpm."""
    program, args = _program_args(words)
    args = list(args)
    package_dir = cwd
    script = None
    i = 0
    while i < len(args):
        arg = args[i]
        if arg in ("--prefix", "--cwd", "--dir", "-C") \
                and i + 1 < len(args):
            value = args[i + 1]
            package_dir = os.path.join(cwd, value) \
                if not os.path.isabs(value) else value
            i += 2
        elif arg.startswith(("--prefix=", "--cwd=", "--dir=")):
            value = arg.split("=", 1)[1]
            package_dir = os.path.join(cwd, value) \
                if not os.path.isabs(value) else value
            i += 1
        elif arg in ("test", "t"):
            script = "test"
            i += 1
            break
        elif arg in ("run", "run-script"):
            if i + 1 < len(args):
                script = args[i + 1]
            i += 2
            break
        elif arg.startswith("-"):
            i += 1
        else:
            script = arg
            i += 1
            break
    if not script:
        return "none", set(), f"{program} names no script"
    path = os.path.join(package_dir, "package.json")
    text = _read_script(path)
    if text is None:
        return "none", set(), "no package.json found"
    try:
        data = json.loads(text)
    except ValueError:
        return "none", set(), "package.json is not valid JSON"
    scripts = data.get("scripts") if isinstance(data, dict) \
        else None
    if not isinstance(scripts, dict) \
            or not isinstance(scripts.get(script), str):
        return "none", set(), \
            f"package.json has no '{script}' script"
    lines = []
    for name in (f"pre{script}", script, f"post{script}"):
        value = scripts.get(name)
        if isinstance(value, str):
            lines.append(value)
    kind, names, _literal = _recipe_classification(
        lines, package_dir, env, {}, parse_counts)
    return kind, names, f"{program} script '{script}'"


def _verdict(status, identified=(), failure=None, literal=False):
    return {"status": status, "identified": set(identified),
            "failure": failure, "literal": literal}


def _literal_failure(where):
    return _verdict(
        "unverified", literal=True,
        failure=(
            f"summary-shaped literal in {where} is self-printed, "
            f"so min_tests_passed/max_tests_skipped cannot be "
            f"verified; remove the printed summary and run the "
            f"real test runner"))


def _fix_hint(found=None):
    if found:
        return (f'add "expect_runner": "{found}" naming the '
                f'runner it invokes live, or "expect_runner": '
                f'"custom" for a declared custom runner, or run '
                f'the runner directly')
    return ('add "expect_runner" naming the runner it invokes '
            'live (for example "unittest"), or "expect_runner": '
            '"custom" for a declared custom runner, or run the '
            'runner directly')


def _wrapper_verdict(item, expect, cwd, env, parse_counts):
    script = item.get("script")
    label = os.path.basename(script) if script else \
        item.get("program") or "the command"
    text = _read_script(script) if script else None
    if text is None:
        if expect:
            return _verdict(
                "unverified",
                failure=(
                    f"expect_runner '{expect}' cannot be verified: "
                    f"{label} is not a readable script, so the "
                    f"named runner cannot be found live inside "
                    f"it; run the runner directly or declare "
                    f'"expect_runner": "custom"'))
        return _verdict(
            "unverified",
            failure=(
                f"test-count bounds cannot be verified: {label} "
                f"is an unknown program whose test runner is not "
                f"identifiable; {_fix_hint()}"))
    propagating, any_live, literal_texts = _script_invocations(
        text, cwd, env)
    if _literal_summary(literal_texts, parse_counts):
        return _literal_failure(f"wrapper script {label}")
    if expect:
        if expect in propagating:
            return _verdict("verified-via-wrapper", propagating)
        if expect in any_live:
            detail = ("it is invoked but its exit code does not "
                      "propagate (add set -e, chain with &&, or "
                      "make it the last command)")
        else:
            detail = ("no live, exit-propagating invocation of "
                      "it was found (dead code and "
                      "--version/--collect-only do not count)")
        return _verdict(
            "unverified",
            failure=(
                f"expect_runner '{expect}' cannot be verified "
                f"in {label}: {detail}; fix the declaration to "
                f"the runner it actually invokes or declare "
                f'"expect_runner": "custom"'))
    found = sorted(propagating)[0] if propagating else None
    return _verdict(
        "unverified",
        failure=(
            f"test-count bounds cannot be verified: {label} is "
            f"a wrapper whose test runner identity is unknown; "
            f"{_fix_hint(found)}"))


def _tool_verdict(item, words, cwd, env, expect, parse_counts):
    tool = item["tool"]
    if tool in ("tox", "nox", "just"):
        if expect == tool:
            return _verdict("verified-via-wrapper", {tool})
        if expect:
            return _verdict(
                "unverified",
                failure=(
                    f"expect_runner '{expect}' cannot be "
                    f"verified: the command invokes {tool}, not "
                    f"the named runner live; declare "
                    f'"expect_runner": "{tool}" or "custom", or '
                    f"run the runner directly"))
        return _verdict(
            "unverified",
            failure=(
                f"test-count bounds cannot be verified: {tool} "
                f"configuration is not resolved one level like "
                f"make/package scripts; {_fix_hint(tool)}"))
    if tool == "make":
        kind, names, detail = _resolve_make(
            words, cwd, env, parse_counts)
    else:
        kind, names, detail = _resolve_package(
            words, cwd, env, parse_counts)
    if kind == "literal":
        return _literal_failure(detail)
    if kind == "direct":
        if expect and expect != tool and expect not in names:
            return _verdict(
                "unverified",
                failure=(
                    f"expect_runner '{expect}' does not match "
                    f"{detail}, which invokes "
                    f"{', '.join(sorted(names))}; fix the "
                    f"declaration or run the named runner "
                    f"directly"))
        return _verdict("verified", set(names) | {tool})
    if kind == "tool":
        candidate = names
        if expect and candidate.get("tool") == expect:
            return _verdict("verified-via-wrapper", {expect})
        if expect:
            return _verdict(
                "unverified",
                failure=(
                    f"expect_runner '{expect}' cannot be "
                    f"verified: {detail} invokes "
                    f"{candidate.get('tool')}, not the named "
                    f"runner live; declare that tool or "
                    f'"custom", or run the runner directly'))
        return _verdict(
            "unverified",
            failure=(
                f"test-count bounds cannot be verified: "
                f"{detail} invokes {candidate.get('tool')}, "
                f"which is not resolved a second level; "
                f"{_fix_hint(candidate.get('tool'))}"))
    if kind == "wrapper":
        candidate = names
        if expect:
            return _wrapper_verdict(candidate, expect, cwd, env,
                                    parse_counts)
        # No declaration: name the runner the wrapper invokes
        # live, when it has one, as the exact fix.
        script = candidate.get("script")
        text = _read_script(script) if script else None
        found = None
        if text is not None:
            propagating, _any, _lit = _script_invocations(
                text, cwd, env)
            found = sorted(propagating)[0] if propagating \
                else None
        return _verdict(
            "unverified",
            failure=(
                f"test-count bounds cannot be verified: "
                f"{detail} invokes a wrapper script whose test "
                f"runner identity is unknown; {_fix_hint(found)}"))
    if kind == "local":
        candidate = names
        return _verdict(
            "unverified",
            failure=(
                f"test-count bounds cannot be verified: "
                f"{detail} invokes a workspace-local runner "
                f"program, which is not a verified runner "
                f"identity; run the installed runner directly "
                f'or declare "expect_runner": "custom"'))
    if expect:
        return _verdict(
            "unverified",
            failure=(
                f"expect_runner '{expect}' cannot be verified: "
                f"{detail} does not invoke an identifiable test "
                f"runner ({names if isinstance(names, str) else 'no runner found'}); "
                f"make it run the named runner or declare "
                f'"expect_runner": "custom"'))
    return _verdict(
        "unverified",
        failure=(
            f"test-count bounds cannot be verified: {detail} "
            f"does not invoke an identifiable test runner; "
            f"make it run the runner directly or declare "
            f'"expect_runner": "custom"'))


def classify_test_provenance(check, cwd, env, parse_counts):
    """Provenance verdict for a command check with test bounds.

    parse_counts(text, stderr) is checks._parse_test_counts,
    passed in to keep this module free of a checks import."""
    expect = check.get("expect_runner")
    if expect is not None and expect not in EXPECT_RUNNERS:
        return _verdict(
            "unverified",
            failure=(
                f"invalid expect_runner {expect!r}: must be a "
                f"runner name or \"custom\""))
    if _command_literal_summary(check, parse_counts):
        return _literal_failure("the command")
    command = check.get("command", "")
    segments = _segments(command)
    items = []
    current_cwd = cwd
    dead = False
    for seg_index, (op, raw_words) in enumerate(segments):
        words = _unwrap(raw_words)
        if not words:
            continue
        program = _program_name(words[0])
        if dead:
            dead = False
            continue
        if program == "cd" and len(words) > 1:
            target = words[1]
            current_cwd = os.path.join(current_cwd, target) \
                if not os.path.isabs(target) else target
            continue
        if program in ("false", "true"):
            # `false && pytest` / `true || pytest`: the next
            # segment never runs.
            if seg_index + 1 < len(segments):
                next_op = segments[seg_index + 1][0]
                if (program == "false" and next_op == "&&") or \
                        (program == "true" and next_op == "||"):
                    dead = True
            continue
        item = _classify_segment(raw_words, current_cwd, env,
                                 "direct")
        item["words"] = words
        item["cwd"] = current_cwd
        items.append(item)
    # Literal scan of every wrapper/local script and resolved
    # recipe/script the command touches, in every tier: a fake
    # summary printed beside a real runner still outranks it.
    for item in items:
        if item["kind"] in ("wrapper", "local") \
                and item.get("script"):
            text = _read_script(item["script"])
            if text is not None and _literal_summary(
                    _script_printer_texts(text.splitlines()),
                    parse_counts):
                return _literal_failure(
                    f"script {os.path.basename(item['script'])}")
        if item["kind"] == "tool" and item["tool"] in (
                "make", "npm", "yarn", "pnpm"):
            verdict = _tool_verdict(item, item["words"],
                                    item["cwd"], env, expect,
                                    parse_counts)
            item["tool_verdict"] = verdict
            if verdict["literal"]:
                return verdict
    if expect == "custom":
        return _verdict("declared-custom", {"custom"})
    for wanted in ("direct", "tool", "wrapper", "local",
                   "unknown", "nonrunner", "trivial"):
        for item in items:
            if item["kind"] != wanted:
                continue
            if wanted == "direct":
                if expect and expect not in item["runners"]:
                    return _verdict(
                        "unverified",
                        failure=(
                            f"expect_runner '{expect}' does not "
                            f"match the direct runner invocation "
                            f"({', '.join(sorted(item['runners']))}); "
                            f"fix the declaration or run the "
                            f"named runner"))
                return _verdict("verified", item["runners"])
            if wanted == "tool":
                if "tool_verdict" in item:
                    return item["tool_verdict"]
                return _tool_verdict(item, item["words"],
                                     item["cwd"], env, expect,
                                     parse_counts)
            if wanted == "wrapper":
                return _wrapper_verdict(item, expect,
                                        item["cwd"], env,
                                        parse_counts)
            if wanted == "local":
                return _verdict(
                    "unverified",
                    failure=(
                        f"test-count bounds cannot be verified: "
                        f"'{item['words'][0]}' is a "
                        f"workspace-local runner program, which "
                        f"is not a verified runner identity "
                        f"(it could be a renamed echo); run the "
                        f"installed runner directly or declare "
                        f'"expect_runner": "custom"'))
            if wanted == "unknown":
                return _wrapper_verdict(item, expect,
                                        item["cwd"], env,
                                        parse_counts)
            # nonrunner / trivial
            if expect:
                return _verdict(
                    "unverified",
                    failure=(
                        f"expect_runner '{expect}' cannot be "
                        f"verified: the command does not invoke "
                        f"a test runner live; run the named "
                        f"runner or declare "
                        f'"expect_runner": "custom"'))
            return _verdict(
                "unverified",
                failure=(
                    f"test-count bounds cannot be verified: "
                    f"the command does not invoke an "
                    f"identifiable test runner; "
                    f"{_fix_hint()}"))
    return _verdict(
        "unverified",
        failure=(
            f"test-count bounds cannot be verified: the command "
            f"does not invoke an identifiable test runner; "
            f"{_fix_hint()}"))


def summary_runner_mismatch(identified, summary_runner) -> bool:
    """True when the parsed summary's runner cannot be the
    identified runner's output (a fake summary printed after a
    real 1-test run). Tool/custom identities carry no summary
    restriction."""
    allowed = set()
    for name in identified or ():
        allowed |= _SUMMARY_ALLOWED.get(name, set())
    return bool(allowed) and summary_runner not in allowed
