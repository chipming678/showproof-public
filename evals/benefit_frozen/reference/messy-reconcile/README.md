# Reconcile

```sh
python3 reconcile.py data/orders.csv data/payments.json --out report.json --summary summary.md
```

Sample result:

```text
Active orders: 6
Cancelled orders: 2
Gross due: $1473.50
Collected: $1131.57
Outstanding: $341.93
Orphan payments: 2 ($62.00)
```
