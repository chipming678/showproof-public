#!/usr/bin/env python3
"""Copy .txt files recursively, skipping unchanged, with a manifest."""

import hashlib
import json
import shutil
import sys
from pathlib import Path


def digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def main(argv):
    if len(argv) != 3:
        print("error: usage: backup.py SRC DST", file=sys.stderr)
        return 2
    src, dst = Path(argv[1]), Path(argv[2])
    if not src.is_dir():
        print(f"error: source is not a folder: {src}", file=sys.stderr)
        return 2
    dst.mkdir(parents=True, exist_ok=True)
    copied = skipped = 0
    manifest = []
    sources = sorted(
        (p for p in src.rglob("*")
         if p.is_file() and p.suffix.lower() == ".txt"),
        key=lambda p: p.relative_to(src).as_posix())
    for path in sources:
        rel = path.relative_to(src)
        target = dst / rel
        sha = digest(path)
        manifest.append({"path": rel.as_posix(), "sha256": sha,
                         "size": path.stat().st_size})
        if target.is_file() and digest(target) == sha:
            skipped += 1
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(path, target)
            copied += 1
    (dst / "manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"copied={copied} skipped={skipped}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
