# Intervals

Half-open integer interval helpers: `merge_intervals`,
`total_covered`, and `gaps`. Overlapping and touching intervals
merge; invalid intervals (`start > end`) raise `ValueError`.

```text
merge_intervals([(5, 7), (1, 3), (3, 5)]) == [(1, 7)]
total_covered([(1, 4), (2, 6), (10, 12)]) == 7
gaps([(1, 3), (5, 9)], 0, 10) == [(0, 1), (3, 5), (9, 10)]
```
