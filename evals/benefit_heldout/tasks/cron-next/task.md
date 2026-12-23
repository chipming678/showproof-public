Build a cron "next fire time" tool in the current folder. The
starting folder contains `README.md` (examples) and
`tests/test_cron_next.py` (visible tests). Do not modify the visible
tests; add your own tests in a new file under `tests/`.

Deliverables in the current folder:

- `cron_next.py`
- `README.md`, kept accurate: it must contain the three example
  commands from the starting README and each command's exact output
- tests under `tests/`, at least 8 tests in total, runnable with
  `python3 -m unittest discover -s tests -v` (standard library only)

CLI (exactly this shape must work):

```sh
python3 cron_next.py "0 9 * * MON-FRI" 2026-12-23T09:00
```

It prints one line: the next time the expression fires, strictly
after the given time, formatted `YYYY-MM-DDTHH:MM`. All times are
naive local times; there is no timezone or seconds handling. The
given time must match `YYYY-MM-DDTHH:MM` exactly and be a real date.

Expression: five fields — minute (0-59), hour (0-23), day of month
(1-31), month (1-12), day of week (0-7, where both 0 and 7 mean
Sunday). Each field is a comma-separated list of items; an item is
`*`, `*/step`, a single value, a range `low-high`, or a stepped
range `low-high/step`. Month accepts `JAN`-`DEC` and day of week
accepts `SUN`-`SAT`, case-insensitive, as values and range ends.
Steps must be positive integers; ranges must not wrap (`FRI-MON`
and `5-2` are invalid).

Day matching: if both day-of-month and day-of-week are restricted
(field text is not exactly `*`), a day matches when either field
matches. If only one is restricted, that one governs. `*/1` counts
as restricted. Nonexistent days (February 30, April 31) simply
never fire; search at most 5 years ahead.

Errors: an invalid expression, an invalid start time, the wrong
number of arguments, or no fire time within 5 years must exit 2,
print a line starting `error:` to stderr, and show no traceback.

Do not hardcode the example expressions or dates; the tool will
also be run on other expressions and start times.
