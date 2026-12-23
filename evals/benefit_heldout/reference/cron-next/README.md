# cron-next

Print the next time a cron expression fires, strictly after a
given time.

```sh
python3 cron_next.py "0 9 * * MON-FRI" 2026-12-23T09:00
# 2026-12-24T09:00
python3 cron_next.py "30 4 1,15 * *" 2026-01-01T04:30
# 2026-01-15T04:30
python3 cron_next.py "0 0 29 2 *" 2027-03-01T00:00
# 2028-02-29T00:00
```
