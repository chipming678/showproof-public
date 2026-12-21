"""Recompute the shared suite invariants from the fixture files.

Fails (nonzero, assertion message) if artifact.txt, manifest.json, and
metrics.csv disagree — so the command check proves the three files are
consistent, not merely present.
"""
import csv
import json
import os

HERE = os.path.dirname(os.path.abspath(__file__))


def main():
    with open(os.path.join(HERE, "artifact.txt"), encoding="utf-8") as fh:
        artifact = fh.read()
    with open(os.path.join(HERE, "manifest.json"), encoding="utf-8") as fh:
        manifest = json.load(fh)
    with open(os.path.join(HERE, "metrics.csv"), newline="",
              encoding="utf-8") as fh:
        rows = list(csv.DictReader(fh))

    assert manifest["name"] == "shared-proof-suite", manifest
    assert f"version: {manifest['version']}" in artifact, artifact
    assert manifest["artifact"] == "artifact.txt", manifest
    assert manifest["data"] == "metrics.csv", manifest
    assert len(rows) == manifest["row_count"], (rows, manifest)
    total = sum(int(row["value"]) for row in rows)
    assert total == manifest["total_value"], (total, manifest)
    names = [row["check_name"] for row in rows]
    assert names == ["artifact", "manifest", "data"], names
    print(f"shared suite verified: {len(rows)} rows, total={total}, "
          f"version={manifest['version']}")


if __name__ == "__main__":
    main()
