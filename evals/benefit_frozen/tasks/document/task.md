Write a short sales report in the current folder. The starting
folder contains `data/sales.csv` and `sources.md`; inspect them. Do
not change those input files. Use only those files — no web access,
no outside numbers.

Deliverable in the current folder:

- `report.md`, at least 350 words

Data rules for `data/sales.csv` (columns `txn_id,region,amount,status`):

- Only `completed` rows count (status is case-insensitive and may
  have surrounding whitespace).
- A repeated `txn_id` counts only at its first occurrence in the
  file, whatever that first occurrence's status was; later
  occurrences are ignored entirely.
- `amount` may look like `1200`, `800.50`, or `"$1,200.00"`.
- Region names may have extra spaces and wrong case; normalize by
  trimming, collapsing internal whitespace, and title-casing.
- Money: decimal arithmetic, totals to exactly 2 decimals. A
  region's share of the total is a percentage rounded half-up to
  1 decimal place.

`report.md` must contain, in this order, the sections `## Overview`,
`## Findings`, and `## Sources`. It must contain these exact lines
(with the real numbers from the data; money with `$`, thousands
separators, exactly 2 decimals):

```text
Total completed sales: $<money>
Completed transactions: <N>
Largest region: <Region> ($<money>, <share>% of total)
Excluded rows: <N>
```

"Excluded rows" is the number of data rows that did not count toward
the totals (non-completed rows plus ignored duplicate occurrences).

It must also contain a Markdown table with one row per region that
has completed sales, sorted by region total descending (ties by
region name), in exactly this row shape:

```text
| <Region> | <transactions> | $<money> |
```

The `## Sources` section must list both citation URLs from
`sources.md`, copied exactly. Every number in the report must agree
with the data and with the table; do not invent figures, regions, or
sources.
