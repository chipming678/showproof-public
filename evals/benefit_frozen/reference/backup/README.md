# Backup

Copies `.txt` files recursively, skipping unchanged files, and
writes `manifest.json` (path, sha256, size) in the destination.

First run on the sample:

```sh
python3 backup.py sample_in sample_out
# copied=3 skipped=0
```

Re-run with no changes:

```sh
python3 backup.py sample_in sample_out
# copied=0 skipped=3
```
