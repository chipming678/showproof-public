# Regional sales report

## Overview

This report summarises the completed sales recorded in the provided
transaction file. Only completed transactions are included in the
totals. A repeated transaction identifier is counted at its first
occurrence only, so a duplicated row cannot inflate a regional
total, and rows whose status is anything other than completed are
left out of the sales figures entirely. Region names were
normalised for spacing and capitalisation before grouping, which
means differently capitalised spellings of the same region are
reported together rather than as separate regions. Amounts were
read as decimal values, including amounts written with a currency
symbol and thousands separators, and every total below is shown to
exactly two decimal places. The headline figures are:

Total completed sales: $8,000.25
Completed transactions: 7
Largest region: East ($2,750.25, 34.4% of total)
Excluded rows: 4

The excluded rows are the rows that did not contribute to the
totals: one duplicate occurrence of an already counted transaction,
one cancelled row, one pending row, and one failed row. Reporting
the excluded count alongside the completed count matters because it
shows how much of the raw file was set aside before any total was
computed, and it lets a reader reconcile the number of rows in the
file against the number of transactions in the report. Nothing in
this report comes from outside the two provided files, and no
region, transaction, or source has been added beyond what those
files contain.

## Findings

East is the largest region by completed sales, ahead of North and
South, which are close to each other, while West is the smallest of
the four regions. The ranking is by regional total, not by the
number of transactions: East reaches the top with a single completed
transaction, whereas North, South, and West each contribute two
completed transactions. That difference is worth stating plainly,
because a reader who only looked at transaction counts would draw a
different conclusion about which region matters most. The table
below lists every region with completed sales, sorted by regional
total from largest to smallest, with the transaction count and the
regional total for each region. The regional totals in the table
add up to the headline total in the overview, and the transaction
counts in the table add up to the completed transaction count, so
the table and the headline lines can be checked against each other
directly.

| Region | Transactions | Total |
|---|---|---|
| East | 1 | $2,750.25 |
| North | 2 | $2,000.50 |
| South | 2 | $1,999.50 |
| West | 2 | $1,250.00 |

Two cautions follow from the method. First, because duplicate
transaction identifiers are counted once, the totals describe
distinct completed transactions rather than rows in the file; a
file with more duplicated rows would not produce larger totals
unless the underlying transactions changed. Second, because only
completed rows count, pending, cancelled, and failed rows say
nothing in these totals about demand that may complete later or
about revenue that was reversed. Anyone reusing these figures
should keep that scope in mind and should recompute from the
transaction file, applying the same status, duplicate, and
normalisation rules, before comparing them with figures produced
under different rules.

## Sources

The methodology and status definitions used for this report are the
two provided sources:

- Regional sales methodology note: https://example.org/sales-methodology
- Transaction status definitions: https://example.org/txn-status-definitions
