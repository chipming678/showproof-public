#!/usr/bin/env python3
"""Next fire time for a five-field cron expression."""
import re
import sys
from datetime import datetime, timedelta

MONTHS = {n: i + 1 for i, n in enumerate(
    "JAN FEB MAR APR MAY JUN JUL AUG SEP OCT NOV DEC".split())}
DOWS = {n: i for i, n in enumerate("SUN MON TUE WED THU FRI SAT".split())}
FIELDS = [(0, 59, {}), (0, 23, {}), (1, 31, {}),
          (1, 12, MONTHS), (0, 7, DOWS)]


def value(text, names):
    if text.upper() in names:
        return names[text.upper()]
    if not re.fullmatch(r"\d+", text):
        raise ValueError(text)
    return int(text)


def parse_field(text, lo, hi, names):
    values = set()
    for item in text.split(","):
        if not item:
            raise ValueError(text)
        base, slash, step_text = item.partition("/")
        step = 1
        if slash:
            if not re.fullmatch(r"\d+", step_text) or int(step_text) < 1:
                raise ValueError(item)
            step = int(step_text)
        if base == "*":
            start, end = lo, hi
        elif "-" in base:
            a, _, b = base.partition("-")
            start, end = value(a, names), value(b, names)
            if start > end:
                raise ValueError(item)
        else:
            start = end = value(base, names)
            if slash:
                raise ValueError(item)
        if start < lo or end > hi:
            raise ValueError(item)
        values.update(range(start, end + 1, step))
    return values


def main(argv):
    if len(argv) != 3:
        print("error: usage: cron_next.py EXPR YYYY-MM-DDTHH:MM",
              file=sys.stderr)
        return 2
    expr, start_text = argv[1], argv[2]
    try:
        parts = expr.split()
        if len(parts) != 5:
            raise ValueError(expr)
        sets = [parse_field(p, lo, hi, names)
                for p, (lo, hi, names) in zip(parts, FIELDS)]
        if not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}",
                            start_text):
            raise ValueError(start_text)
        start = datetime.strptime(start_text, "%Y-%m-%dT%H:%M")
    except ValueError as exc:
        print(f"error: invalid input {exc}", file=sys.stderr)
        return 2
    minutes, hours, dom, months, dow = sets
    dow = {0 if d == 7 else d for d in dow}
    dom_restricted = parts[2] != "*"
    dow_restricted = parts[4] != "*"
    t = start + timedelta(minutes=1)
    deadline = start.replace(year=start.year + 5) \
        if not (start.month == 2 and start.day == 29) \
        else start.replace(year=start.year + 5, day=28)
    while t <= deadline:
        cron_dow = (t.weekday() + 1) % 7
        dom_ok = t.day in dom
        dow_ok = cron_dow in dow
        if dom_restricted and dow_restricted:
            day_ok = dom_ok or dow_ok
        elif dom_restricted:
            day_ok = dom_ok
        elif dow_restricted:
            day_ok = dow_ok
        else:
            day_ok = True
        if t.month not in months or not day_ok:
            t = (t + timedelta(days=1)).replace(hour=0, minute=0)
            continue
        if t.hour not in hours:
            t = (t + timedelta(hours=1)).replace(minute=0)
            continue
        if t.minute in minutes:
            print(t.strftime("%Y-%m-%dT%H:%M"))
            return 0
        t += timedelta(minutes=1)
    print("error: no fire time within 5 years", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main(sys.argv))
