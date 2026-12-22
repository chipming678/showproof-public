"""Half-open integer interval helpers: merge, coverage, gaps."""


def _validated(intervals):
    items = []
    for start, end in intervals:
        if start > end:
            raise ValueError(f"invalid interval: ({start}, {end})")
        if start != end:
            items.append((start, end))
    return sorted(items)


def merge_intervals(intervals):
    merged = []
    for start, end in _validated(intervals):
        if merged and start <= merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def total_covered(intervals):
    return sum(end - start for start, end in merge_intervals(intervals))


def gaps(intervals, lo, hi):
    if lo >= hi:
        raise ValueError("lo must be < hi")
    result = []
    cursor = lo
    for start, end in merge_intervals(intervals):
        start, end = max(start, lo), min(end, hi)
        if end <= lo or start >= hi:
            continue
        if start > cursor:
            result.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < hi:
        result.append((cursor, hi))
    return result
