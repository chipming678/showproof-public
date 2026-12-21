#!/usr/bin/env python3
"""Fail if showproof version strings disagree across packaging surfaces.

Surfaces: pyproject.toml, src/showproof/__init__.py, skill.yaml,
.claude-plugin/plugin.json, and the latest released CHANGELOG heading.
Stdlib only. Exit 0 = consistent, 1 = mismatch/missing, 2 = bad root.
"""
import json
import re
import sys
from pathlib import Path


def collect(root: Path) -> dict:
    found = {}
    def grab(name, path, pattern):
        try:
            text = (root / path).read_text(encoding="utf-8")
        except OSError:
            found[name] = None
            return
        m = re.search(pattern, text, re.M)
        found[name] = m.group(1) if m else None
    grab("pyproject.toml", "pyproject.toml", r'^version\s*=\s*"([^"]+)"')
    grab("__init__.py", "src/showproof/__init__.py", r'^__version__\s*=\s*"([^"]+)"')
    grab("skill.yaml", "skills/showproof/skill.yaml", r'^version:\s*(\S+)\s*$')
    grab("CHANGELOG.md", "CHANGELOG.md", r'^## \[(\d+\.\d+\.\d+)\]')
    try:
        plugin = json.loads((root / ".claude-plugin/plugin.json").read_text(encoding="utf-8"))
        found["plugin.json"] = plugin.get("version")
    except (OSError, ValueError):
        found["plugin.json"] = None
    return found


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    root = Path(argv[0]) if argv else Path(__file__).resolve().parent.parent
    if not (root / "pyproject.toml").exists():
        print(f"error: no pyproject.toml under {root}", file=sys.stderr)
        return 2
    found = collect(root)
    versions = {v for v in found.values() if v}
    for name, version in found.items():
        print(f"{name}: {version or 'MISSING'}")
    if len(versions) == 1 and all(found.values()):
        print(f"OK: all surfaces at {versions.pop()}")
        return 0
    print("MISMATCH: version surfaces disagree or are missing", file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
