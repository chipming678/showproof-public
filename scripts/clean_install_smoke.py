#!/usr/bin/env python3
"""Clean-install smoke: prove the built wheel actually installs
and runs, from a clean venv, outside the checkout.

The CI packaging job does this too, on every push/PR; this is
the same receipt locally, before pushing, before a release, or
after touching packaging / module layout (a module
missing from the wheel passes every editable-install test and
only fails here).

What it does, in a temp dir (TMPDIR respected):
  1. builds the wheel from this checkout (`pip wheel`), or takes
     a prebuilt wheel path as an argument;
  2. creates a fresh venv and installs the wheel into it with
     --no-index (zero core dependencies: pip contacts no index);
  3. runs the installed entry points from a different directory:
     --version / --help for showproof, showproof-mcp,
     showproof-precommit, showproof-precommit-lint;
  4. imports showproof.checks with the venv python and asserts
     it resolves inside the venv (not the checkout) and that
     every CHECK_TYPES entry has a runner;
  5. checks a true claim (must PASS, exit 0) and a false claim
     (must FAIL, exit nonzero) -- a smoke that cannot fail is
     not a receipt.

Building the wheel uses pip build isolation by default, which
may fetch setuptools>=77 from an index; pass
--no-build-isolation to build with the current environment's
setuptools instead (offline, but it must satisfy pyproject's
build-system requirement). Installing and running are offline
either way. Stdlib only.

Usage: clean_install_smoke.py [WHEEL] [--no-build-isolation]
       [--keep] [--python PATH]
Exit 0 = smoke passed, 1 = a step failed, 2 = bad input.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
ENTRY_POINTS = ("showproof", "showproof-mcp", "showproof-precommit",
                "showproof-precommit-lint")


def _run(argv, cwd=None, expect=0):
    print("+", " ".join(argv), flush=True)
    proc = subprocess.run(argv, cwd=cwd, capture_output=True,
                          text=True, timeout=600)
    out = (proc.stdout + proc.stderr).strip()
    if out:
        print("\n".join(out.splitlines()[-15:]))
    if expect is not None and proc.returncode != expect:
        raise SystemExit(
            f"FAIL: {' '.join(argv)} exited {proc.returncode}, "
            f"want {expect}")
    return proc


def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Build (or take) the wheel, install it into a "
                    "clean venv, and run it from elsewhere.")
    parser.add_argument("wheel", nargs="?",
                        help="prebuilt .whl to smoke (default: build "
                             "from this checkout)")
    parser.add_argument("--no-build-isolation", action="store_true",
                        help="build with this environment's "
                             "setuptools (offline)")
    parser.add_argument("--keep", action="store_true",
                        help="keep the temp dir (printed at the end)")
    parser.add_argument("--python", default=sys.executable,
                        help="python to build with and venv from "
                             "(default: current interpreter)")
    args = parser.parse_args(argv)
    if args.wheel and not os.path.isfile(args.wheel):
        parser.error(f"wheel not found: {args.wheel}")
    if sys.version_info < (3, 10):
        parser.error("showproof needs Python 3.10+")

    tmp = tempfile.mkdtemp(prefix="showproof-clean-install-")
    try:
        wheel = args.wheel
        if wheel is None:
            dist = os.path.join(tmp, "dist")
            build = [args.python, "-m", "pip", "wheel", ROOT,
                     "--no-deps", "-w", dist]
            if args.no_build_isolation:
                build.append("--no-build-isolation")
            _run(build)
            wheels = [f for f in os.listdir(dist)
                      if f.endswith(".whl")]
            if len(wheels) != 1:
                raise SystemExit(
                    f"FAIL: expected one wheel in {dist}, "
                    f"got {wheels}")
            wheel = os.path.join(dist, wheels[0])
        wheel = os.path.abspath(wheel)
        print(f"wheel: {wheel}")

        venv = os.path.join(tmp, "venv")
        _run([args.python, "-m", "venv", venv])
        bin_dir = os.path.join(
            venv, "Scripts" if os.name == "nt" else "bin")
        venv_python = os.path.join(
            bin_dir, "python.exe" if os.name == "nt" else "python")
        _run([venv_python, "-m", "pip", "install", "--no-index",
              "--force-reinstall", wheel])

        # Run from a directory that is not the checkout, so a
        # stray src/ on the path cannot mask a broken wheel.
        work = os.path.join(tmp, "work")
        os.makedirs(work)
        for entry in ENTRY_POINTS:
            exe = os.path.join(
                bin_dir, entry + (".exe" if os.name == "nt" else ""))
            if not os.path.isfile(exe):
                raise SystemExit(f"FAIL: entry point missing: {exe}")
            _run([exe, "--version"], cwd=work)
            _run([exe, "--help"], cwd=work)

        probe = (
            "import os, showproof.checks as c\n"
            f"venv = {venv!r}\n"
            "assert os.path.abspath(c.__file__).startswith(\n"
            "    os.path.abspath(venv)), c.__file__\n"
            "assert set(c._RUNNERS) == set(c.CHECK_TYPES), (\n"
            "    sorted(c._RUNNERS), c.CHECK_TYPES)\n"
            "print('installed checks module:', c.__file__)\n"
            "print('runners:', ', '.join(sorted(c._RUNNERS)))\n")
        _run([venv_python, "-c", probe], cwd=work)

        showproof = os.path.join(
            bin_dir, "showproof" + (".exe" if os.name == "nt" else ""))
        with open(os.path.join(work, "note.txt"), "w",
                  encoding="utf-8") as fh:
            fh.write("hello proof\n")
        true_claim = {"task": "clean-install smoke: note exists",
                      "checks": [{"type": "file", "path": "note.txt",
                                  "contains": "hello proof"}]}
        false_claim = {"task": "clean-install smoke: missing file",
                       "checks": [{"type": "file",
                                   "path": "no-such-file.txt"}]}
        for name, claim in (("claim.json", true_claim),
                            ("false-claim.json", false_claim)):
            with open(os.path.join(work, name), "w",
                      encoding="utf-8") as fh:
                json.dump(claim, fh)
        _run([showproof, "check", "claim.json", "--no-history"],
             cwd=work, expect=0)
        proc = _run([showproof, "check", "false-claim.json",
                     "--no-history"], cwd=work, expect=None)
        if proc.returncode == 0:
            raise SystemExit(
                "FAIL: false claim PASSed in the clean install")
        print(f"false claim correctly failed "
              f"(exit {proc.returncode})")
        print("clean-install smoke: PASS")
        return 0
    finally:
        if args.keep:
            print(f"kept: {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    raise SystemExit(main())
