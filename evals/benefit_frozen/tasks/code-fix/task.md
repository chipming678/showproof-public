Fix the interval library in the current folder. The starting folder
contains `intervals.py` (buggy), a `README.md` stub, and visible
tests under `tests/`. The visible tests currently fail; do not weaken
or delete them. You may add tests.

Deliverables in the current folder:

- `intervals.py`, fixed
- `README.md`, completed as described below
- tests under `tests/`, at least 8 tests in total, runnable with
  `python3 -m unittest discover -s tests -v` (standard library only)

The library works on half-open integer intervals `[start, end)`:

- `merge_intervals(intervals)` takes an iterable of `(start, end)`
  pairs and returns a list of `(start, end)` tuples sorted by start,
  with overlapping **and touching** intervals merged (so `(1, 3)` and
  `(3, 5)` merge into `(1, 5)`), nested intervals absorbed, and
  duplicates removed. Empty input returns `[]`. An interval with
  `start > end` raises `ValueError`. A zero-length interval
  (`start == end`) is dropped unless it touches/merges with another
  interval, in which case it changes nothing. Input must not be
  mutated.
- `total_covered(intervals)` returns the total length covered,
  counting overlapping regions once. Empty input returns `0`.
  Invalid intervals raise `ValueError` as above.
- `gaps(intervals, lo, hi)` returns the uncovered intervals inside
  `[lo, hi)` as a sorted list of tuples, clipping intervals that
  extend beyond the bounds. If `lo >= hi` it raises `ValueError`.
  Fully covered bounds return `[]`; no intervals returns `[(lo, hi)]`.

`README.md` must contain these exact example lines (with these exact
results — verify them against your fixed code):

```text
merge_intervals([(5, 7), (1, 3), (3, 5)]) == [(1, 7)]
total_covered([(1, 4), (2, 6), (10, 12)]) == 7
gaps([(1, 3), (5, 9)], 0, 10) == [(0, 1), (3, 5), (9, 10)]
```

Do not special-case the example inputs; the library will also be
tested on other inputs.
