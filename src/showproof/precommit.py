"""pre-commit entry point: verify every claim file pre-commit hands us.

pre-commit passes all matched filenames in one invocation; `showproof
check` takes exactly one claim, so this loops and fails if any claim
fails (exit 1) or errors (exit 2 wins over 1: a broken claim is worse
than a failing one).

Consumer `args:` are validated against an allowlist BEFORE any claim
runs. Forwarding flags blindly let `--dry-run` / `--help` (and their
argparse abbreviations `--dry`, `--hel`) exit 0 without a verdict, so
a FAIL claim passed the hook; `--history-file` was silently ignored
(the hook always passes --no-history: recording history mid-commit
would dirty the tree). Those are named config errors now, as are
unknown/ambiguous flags and single-output report flags combined with
several claims (each claim overwrote the previous claim's bundle /
JUnit / SARIF, and --json concatenated invalid JSON documents).

The lint hook has its own entry point (`showproof-precommit-lint`,
`main_lint`): when the mode was a `--lint` token in argv, consumer
`args: [--lint]` on the *check* hook silently downgraded it to lint,
which exits 0 on a strong-but-FAILING claim -- the same
verdict-neutralising hole as --dry-run. `--lint` in args is now a
named config error on both hooks; the mode comes from the entry
point the manifest names, never from consumer args.

With no filenames at all the hook discovers claim files from the
git index (`git ls-files`): that is what `always_run: true`
actually delivers on an evidence-only commit -- pre-commit runs
the hook with an EMPTY filename list when no claim file is staged,
so the documented always_run recipe previously exited 2 ("no
claim files given") and never judged the claim it exists to
re-check. Discovery is index-only (tracked/staged names, never a
filesystem walk), so a bare manual run outside a git repo, or in
a repo with no tracked claims, still exits 2 as before.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys

from . import __version__
from .cli import main as cli_main
from .toolpath import safe_env, safe_which

# Mirrors the `files:` pattern in .pre-commit-hooks.yaml: a token
# shaped like a claim filename IS a claim filename, even when it
# starts with "-" ("-dash.claim.json" matched the hook, then was
# forwarded as a flag and the claim was never checked) and even
# directly after a value flag (a value-less consumer `--bundle`
# used to eat the first claim filename as its value, silently
# skipping that claim; now the flag reaches validation value-less
# and errors loudly instead).
# Both separators: pre-commit hands over forward-slash paths, but
# a Windows invocation can carry dir\claim.json, which the old
# pattern did not recognise -- after a value flag the claim was
# eaten as the flag's value and never checked.
_CLAIM_NAME_RE = re.compile(
    r"(^|[/\\])(claim|[^/\\]*\.claim)\.(json|ya?ml)$", re.IGNORECASE)

# `check` flags the hook forwards. Keep in sync with the `check`
# subparser: tests/test_loop70_precommit.py cross-checks this table
# against the real parser so a new check flag cannot silently become
# forwardable (or unforwardable) without a decision here.
_CHECK_BOOL_FLAGS = {"--json", "--markdown", "--github-summary",
                     "--no-commands", "--no-history"}
_CHECK_VALUE_FLAGS = {"--max-age-seconds", "--bundle", "--junit",
                      "--sarif", "--jobs", "--min-strength"}
# Real `check` flags that must never reach it from a hook, with why.
_FORBIDDEN_FLAGS = {
    "--dry-run": "it exits 0 without a verdict, so a FAIL claim "
                 "would pass the hook",
    "--help": "it exits 0 without a verdict, so a FAIL claim "
              "would pass the hook",
    "-h": "it exits 0 without a verdict, so a FAIL claim "
          "would pass the hook",
    "--history-file": "the hook never records history (--no-history "
                      "always: writing .showproof/history.jsonl "
                      "mid-commit would dirty the tree), so this "
                      "would be silently ignored",
    "--compact": "the hook prints the full receipt so a blocked "
                 "commit shows every check, not the token-cheap "
                 "one-line summary",
    "--since": "a delta receipt needs a prior-receipt baseline; "
               "the hook has none and must judge the claim as it "
               "stands, not against a stale receipt",
    "--token-saver": "the hook prints the full receipt so a "
                     "blocked commit shows every check, and its "
                     "cache/receipt writes would dirty the tree "
                     "mid-commit",
    "--light": "light mode is a small-fix check, not full "
               "proof; the hook must judge the claim in full",
    "--receipt-out": "the hook writes no receipt file mid-commit "
                     "(it would dirty the tree, and several "
                     "claims would overwrite one path)",
}
# Flags `lint` understands; anything else in lint mode is a config
# error worth naming, not an argparse dump per claim file.
_LINT_FLAGS = {"--json", "--min-strength"}
# Report flags with exactly one output: with several claims each run
# overwrites the previous claim's artifact (a later PASS bundle/JUnit
# replaced the FAIL one) or, for --json, concatenates documents.
_SINGLE_OUTPUT_FLAGS = {"--bundle", "--junit", "--sarif", "--json"}

# Every long flag _split recognises, for argparse-style abbreviation
# expansion: `--max-age 3600` used to split as flag `--max-age` plus
# a bogus claim file `3600`. Unambiguous prefixes canonicalise to
# the full flag (so `--dry` is recognised and rejected by name);
# ambiguous/unknown tokens stay as-is for validation to reject.
_KNOWN_LONG_FLAGS = (_CHECK_BOOL_FLAGS | _CHECK_VALUE_FLAGS
                     | _LINT_FLAGS | {"--lint"}
                     | {f for f in _FORBIDDEN_FLAGS
                        if f.startswith("--")})


def _canonical(flag):
    """Full flag name for an exact or unambiguous-prefix long flag,
    else None."""
    if flag in _KNOWN_LONG_FLAGS:
        return flag
    matches = [known for known in _KNOWN_LONG_FLAGS
               if known.startswith(flag)]
    return matches[0] if len(matches) == 1 else None


def _safe(text):
    """One-line rendering for our own error messages: a flag token
    carrying a newline/ESC must not forge log lines, and a
    labelled/shaped secret in a flag, claim name or exception
    must not ride into the hook log."""
    text = str(text)
    try:
        from .strength import redact_secrets
        text = redact_secrets(text)
    except Exception:
        pass
    # log_safe, not a C0-only escape: bidi/format controls and
    # C1/NEL in a claim filename reordered or split the hook's
    # error line in the CI log exactly like a raw newline.
    try:
        from .report import log_safe
        return log_safe(text)
    except Exception:
        return "".join(
            ch if 0x20 <= ord(ch) != 0x7F else f"\\x{ord(ch):02x}"
            for ch in text)


def _split(argv):
    """(flags, claims): our flags vs claim filenames.

    Anything starting with - is a consumer flag (from `args:` in
    .pre-commit-config.yaml), except a token shaped like a claim
    filename; `--` ends flag parsing so any claim file can still be
    passed explicitly. Value flags consume the next token unless it
    is claim-shaped. Long-flag abbreviations canonicalise (see
    _KNOWN_LONG_FLAGS).
    """
    flags, claims, i = [], [], 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--":
            claims.extend(argv[i + 1:])
            break
        if arg.startswith("-") and arg != "-" \
                and not _CLAIM_NAME_RE.search(arg):
            name, eq, value = arg.partition("=")
            canonical = _canonical(name) if name.startswith("--") \
                else None
            if canonical is not None:
                name = canonical
            if eq:
                flags.append(f"{name}={value}")
                i += 1
            elif name in _CHECK_VALUE_FLAGS \
                    or name == "--history-file":
                if i + 1 < len(argv) \
                        and not _CLAIM_NAME_RE.search(argv[i + 1]):
                    flags += [name, argv[i + 1]]
                    i += 2
                else:
                    # Value-less: validation errors loudly instead
                    # of eating the claim filename as the value.
                    flags.append(name)
                    i += 1
            else:
                flags.append(name)
                i += 1
        else:
            claims.append(arg)
            i += 1
    return flags, claims


def _flag_names(flags):
    """Flag names present, ignoring values (a value token follows
    its value flag and is not itself a flag)."""
    names, i = [], 0
    while i < len(flags):
        name, eq, _ = flags[i].partition("=")
        names.append(name)
        i += 2 if (not eq and name in _CHECK_VALUE_FLAGS
                   and i + 1 < len(flags)) else 1
    return names


def _validate(flags, claims, lint):
    """Config error message, or None. Runs before any claim, so a
    bad `args:` never executes a command check first."""
    names = _flag_names(flags)
    # --help/--version (abbreviations included) answer only with
    # no claim files; with claims they are refused by name on
    # both hooks, not buried in a generic unsupported-flag list.
    hook = "showproof-lint" if lint else "showproof-check"
    for name in names:
        if name in ("-h", "--help") or (
                len(name) >= 5 and "--help".startswith(name)):
            return (f"{hook}: --help is not allowed in the hook "
                    "with claim files: it exits 0 without a "
                    "verdict, so a FAIL claim would pass the hook "
                    "(run the entry point with no claim files "
                    "for help)")
        if len(name) >= 5 and "--version".startswith(name):
            return (f"{hook}: --version is not allowed in the "
                    "hook with claim files: it exits 0 without "
                    "a verdict, so a FAIL claim would pass the "
                    "hook (run the entry point with no claim "
                    "files for the version)")
    if "--lint" in names:
        return ("showproof-check: --lint is unsupported in hook "
                "args: it would downgrade the check hook to lint, "
                "which exits 0 without a verdict on a "
                "strong-but-failing claim; use the showproof-lint "
                "hook id for linting")
    if lint:
        unsupported = [n for n in names if n not in _LINT_FLAGS]
        if unsupported:
            return ("showproof-lint: unsupported flag(s) "
                    f"{', '.join(_safe(n) for n in unsupported)}; "
                    "lint takes only --json and --min-strength N "
                    "(check flags like --max-age-seconds belong "
                    "on the showproof-check hook)")
        if any(flag.partition("=")[0] == "--json" and "=" in flag
               for flag in flags):
            return ("showproof-lint: --json takes no value; "
                    "write args: [--json]")
        for i, flag in enumerate(flags):
            if flag == "--min-strength" and i + 1 >= len(flags):
                return ("showproof-lint: --min-strength needs a "
                        "value (args: [--min-strength, VALUE]); "
                        "a claim filename is never taken as "
                        "the value")
        if len(claims) > 1 and "--json" in names:
            # Same single-output hole the check hook guards: one
            # JSON document per claim concatenated on stdout is
            # not JSON at all for whoever parses the hook output.
            return ("showproof-lint: --json writes one report, "
                    f"but {len(claims)} claim files were given and "
                    "the documents would concatenate into invalid "
                    "JSON; drop --json, or lint one claim per hook "
                    "invocation")
        return None
    for name in names:
        if name in _FORBIDDEN_FLAGS:
            return (f"showproof-check: {name} is not allowed in "
                    f"the hook: {_FORBIDDEN_FLAGS[name]}")
    allowed = _CHECK_BOOL_FLAGS | _CHECK_VALUE_FLAGS
    unsupported = [n for n in names if n not in allowed]
    if unsupported:
        return ("showproof-check: unsupported flag(s) "
                f"{', '.join(_safe(n) for n in unsupported)}; "
                "supported args: "
                + ", ".join(sorted(allowed)))
    # Boolean flags given a value (--json=true) and value flags
    # missing theirs are config errors, named here instead of an
    # argparse dump repeated per claim.
    i = 0
    while i < len(flags):
        name, eq, _ = flags[i].partition("=")
        if eq and name in _CHECK_BOOL_FLAGS:
            return (f"showproof-check: {name} takes no value; "
                    f"write args: [{name}]")
        if not eq and name in _CHECK_VALUE_FLAGS:
            if i + 1 >= len(flags):
                return (f"showproof-check: {name} needs a value "
                        f"(args: [{name}, VALUE]); a claim filename "
                        "is never taken as the value")
            i += 1
        i += 1
    if len(claims) > 1:
        single = [n for n in names if n in _SINGLE_OUTPUT_FLAGS]
        if single:
            return ("showproof-check: "
                    f"{', '.join(single)} writes one report, but "
                    f"{len(claims)} claim files were given and each "
                    "would overwrite the previous claim's report; "
                    "drop the flag, or verify one claim per hook "
                    "invocation (showproof verify-dir aggregates)")
    return None


def main(argv=None) -> int:
    """showproof-check hook entry: verify, verdict decides."""
    return _run(argv, lint=False)


def main_lint(argv=None) -> int:
    """showproof-lint hook entry: warn only, runs nothing."""
    return _run(argv, lint=True)


def _help_text(lint) -> str:
    if lint:
        return (
            "usage: showproof-precommit-lint [--json] "
            "[--min-strength N] CLAIM...\n"
            "\npre-commit entry point (hook id showproof-lint): "
            "warn on weak\nproof in each claim without running "
            "checks. Normally invoked by\npre-commit with the "
            "matched claim files; run `showproof lint\n"
            "claim.json` directly for one claim. With no claim "
            "files\n(always_run), tracked claims are discovered "
            "from the git index.\n"
            "\noptions:\n"
            "  --json     machine-readable warnings\n"
            "  --min-strength N\n"
            "             exit 1 if proof strength scores below "
            "N (0-100),\n"
            "             even with no warnings\n"
            "  -h, --help show this help (only with no claim "
            "files)\n"
            "  --version  show version (only with no claim "
            "files)\n"
            "\nexit codes: 0 no warnings (gate passed, if "
            "set), 1 warnings\nfound or below --min-strength, "
            "2 usage/claim error.")
    return (
        "usage: showproof-precommit [FLAGS] CLAIM...\n"
        "\npre-commit entry point (hook id showproof-check): "
        "verify each\nclaim file; history is never recorded. "
        "Normally invoked by\npre-commit with the matched claim "
        "files; run `showproof check\nclaim.json` directly for "
        "one claim. With no claim files\n(always_run), tracked "
        "claims are discovered from the git index.\n"
        "\nforwarded check flags: "
        + ", ".join(sorted(_CHECK_BOOL_FLAGS | _CHECK_VALUE_FLAGS))
        + "\n(value flags take a value; --dry-run, --help and "
        "--history-file\nare refused in hook args: they would "
        "exit without a verdict or\nbe silently ignored)\n"
        "\noptions:\n"
        "  -h, --help show this help (only with no claim files)\n"
        "  --version  show version (only with no claim files)\n"
        "\nexit codes: 0 every claim PASS, 1 any claim FAIL, "
        "2 usage/claim error.")


def _discover_claims():
    """Claim files in the git index, for `always_run: true`.

    pre-commit passes an empty filename list when no claim file is
    staged, so without this the always_run recipe (re-judge the
    claim on an evidence-only commit) exited 2 without checking
    anything. Index names only: a staged deletion is already gone
    from the index, a staged rename appears under its new name,
    and untracked claims (not part of any commit) are not judged.
    Outside a git repo, or with no tracked claims, returns [] and
    the caller keeps the old exit-2 "no claim files" error.
    """
    # Resolve git safely and run the resolved path under a
    # sanitized PATH (toolpath): a bare "git" re-searches PATH in
    # execvp, where an empty entry means the cwd and a planted
    # ./git in the checkout would run instead -- and could list
    # whatever claim files it likes (or none, skipping the hook's
    # checks entirely).
    git = safe_which("git")
    if not git:
        return []
    try:
        proc = subprocess.run(
            [git, "--no-optional-locks", "ls-files", "-z"],
            capture_output=True, timeout=30, env=safe_env())
    except (OSError, subprocess.SubprocessError):
        return []
    if proc.returncode != 0:
        return []
    names = proc.stdout.decode("utf-8", "surrogateescape")
    return [name for name in names.split("\0")
            if name and _CLAIM_NAME_RE.search(name)]


def _run(argv, lint) -> int:
    files = list(sys.argv[1:] if argv is None else argv)
    flags, claims = _split(files)
    # The same claim twice (duplicate staged entry, manual run)
    # must not execute its command checks twice.
    claims = list(dict.fromkeys(claims))
    if not claims:
        # Manual `--help` / `--version` (abbreviations included,
        # like argparse): with no claim files there is no verdict
        # to neutralise, so answering is safe. With claim files
        # they stay named config errors in _validate below --
        # consumer args must never exit 0 past a FAIL claim.
        # Empty filenames alone do not prove a manual run, though:
        # an always_run hook on an evidence-only commit also
        # arrives empty, with tracked claims still to judge, so
        # args: [--help] exited 0 and the FAIL claim was never
        # checked. The pre-commit framework sets PRE_COMMIT=1 in
        # the hook environment; under it, fall through to
        # discovery + validation like any other args. A manual
        # run (no PRE_COMMIT) still answers help/version.
        names = [flag.partition("=")[0] for flag in flags]
        in_hook = os.environ.get("PRE_COMMIT") not in (None, "", "0")
        if not in_hook and any(
                name in ("-h", "--help")
                or (len(name) >= 5 and "--help".startswith(name))
                for name in names):
            print(_help_text(lint))
            return 0
        if not in_hook and any(
                len(name) >= 5 and "--version".startswith(name)
                for name in names):
            print(f"showproof {__version__}")
            return 0
        # always_run on an evidence-only commit arrives here with
        # no filenames: discover the tracked claims from the git
        # index and judge those (flags still validated below,
        # before any claim runs). No tracked claims -> the old
        # named error, never a vacuous pass.
        claims = _discover_claims()
        if not claims:
            print("showproof-precommit: no claim files given",
                  file=sys.stderr)
            return 2
    if "" in claims:
        print("showproof-precommit: empty claim filename given",
              file=sys.stderr)
        return 2
    error = _validate(flags, claims, lint)
    if error:
        print(error, file=sys.stderr)
        return 2
    worst = 0
    for claim in claims:
        try:
            # "--" before the claim: a dash-prefixed claim filename
            # is a positional, not an option, to argparse too.
            if lint:
                code = cli_main(["lint", *flags, "--", claim])
            else:
                code = cli_main(
                    ["check", "--no-history", *flags, "--", claim])
        except SystemExit as exc:
            # argparse errors (unknown flag, bad value) raise instead
            # of returning; one bad flag must not abort the loop with
            # a traceback-shaped exit or skip the remaining claims.
            # A SystemExit is never a verdict: code 0 (help/version)
            # must not read as PASS either.
            code = exc.code if isinstance(exc.code, int) \
                and exc.code != 0 else 2
        except Exception as exc:  # noqa: BLE001 - hook must not crash
            # One claim blowing up inside check/lint is an error
            # (2), never a traceback that skips the remaining claims
            # or reads as a plain FAIL.
            print(f"showproof-check: {_safe(claim)}: "
                  f"{_safe(type(exc).__name__)}: {_safe(exc)}",
                  file=sys.stderr)
            code = 2
        if code == 2 or worst == 2:
            worst = 2
        elif code != 0:
            worst = 1
    return worst


if __name__ == "__main__":
    raise SystemExit(main())
