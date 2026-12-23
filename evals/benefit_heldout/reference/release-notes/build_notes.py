#!/usr/bin/env python3
"""Generate release notes from a data folder."""
import json
import sys
from pathlib import Path

SECTIONS = [("breaking", "Breaking changes"),
            ("feature", "Features"), ("fix", "Fixes")]


def main(argv):
    if len(argv) != 3:
        print("error: usage: build_notes.py DATA_DIR OUT",
              file=sys.stderr)
        return 2
    data = Path(argv[1])
    try:
        release = json.loads((data / "release.json").read_text())
        changes = json.loads((data / "changes.json").read_text())
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    included = [c for c in changes
                if c.get("status") == "shipped"
                and release["window_start"] <= c.get("date", "")
                <= release["window_end"]]
    counts = {kind: sum(1 for c in included if c["type"] == kind)
              for kind, _ in SECTIONS}
    lines = [f"# Release {release['version']}", "",
             f"Window: {release['window_start']} to "
             f"{release['window_end']}",
             f"Included: {len(included)} changes "
             f"({counts['breaking']} breaking, "
             f"{counts['feature']} features, {counts['fix']} fixes)"]
    for kind, heading in SECTIONS:
        rows = sorted((c for c in included if c["type"] == kind),
                      key=lambda c: (c["date"], c["id"]))
        if not rows:
            continue
        lines += ["", f"## {heading}", ""]
        for c in rows:
            line = f"- {c['title']} ({c['id']})"
            if isinstance(c.get("link"), str) and c["link"]:
                line += f" — [details]({c['link']})"
            lines.append(line)
    Path(argv[2]).write_text("\n".join(lines) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
