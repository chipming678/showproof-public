"""Half-open integer interval helpers: merge, coverage, gaps."""


def merge_intervals(intervals):
    items = sorted((int(s), int(e)) for s, e in intervals)
    merged = []
    for start, end in items:
        if merged and start < merged[-1][1]:
            if end > merged[-1][1]:
                merged[-1] = (merged[-1][0], end)
        else:
            merged.append((start, end))
    return merged


def total_covered(intervals):
    return sum(end - start for start, end in intervals)


def gaps(intervals, lo, hi):
    result = []
    cursor = lo
    for start, end in merge_intervals(intervals):
        if start > cursor:
            result.append((cursor, start))
        cursor = max(cursor, end)
    if cursor < hi:
        result.append((cursor, hi))
    return result
