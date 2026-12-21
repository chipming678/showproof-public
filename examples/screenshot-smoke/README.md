# Screenshot smoke: blank must FAIL, real must PASS

Two deliberately tiny single-check claims that exercise only the
screenshot blank/flat gate. They are smoke fixtures, not model
claims: each is task-only (no `claim` field), has no freshness
limit, and lints weak on purpose — do not copy this shape for real
work (start from `showproof init claim.json --template web`
instead, or see `../03-web-task.claim.json`).

- `claim-pass.json` — `landing.png` (1280x800, rendered from
  `page.html`) is full-size and not blank. PASS 1/1, proof
  strength 19/100 (weak).
- `claim-blank.json` — `blank.png` claimed done. FAIL 0/1, proof
  strength 17/100 (weak): the screenshot gate catches the flat
  image even though the file exists at the claimed size.

Run from the repo root:

```bash
showproof check examples/screenshot-smoke/claim-pass.json   # PASS, exit 0
showproof check examples/screenshot-smoke/claim-blank.json  # FAIL, exit 1
```

`showproof verify-dir examples` does not run these (top-level
claims only); run them individually as above.
