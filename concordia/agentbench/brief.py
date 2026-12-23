"""The brief every agent gets (TASK.md in the task folder). It states every rule the answer key depends on, so a
perfect score is possible from the brief and the files alone. Kept in code so it ships with the package."""
from __future__ import annotations

BRIEF = """\
# Reconciliation task

You are reconciling one month (March 2025) of payments for a fictional company. All data is synthetic.

You get:
- `files/platform_ledger_2025-03.csv`: the platform ledger, the customer-wallet side.
- `files/<provider>/...`: the daily files of 4 payment providers, each in its own format.
- `rules/`: the lookup tables: `providers.csv`, `accounts.csv`, `entities.csv`, `chart_of_accounts.csv`,
  `fee_schedule.csv`, `settings.csv`.

Your job: match every ledger row against the provider files, classify everything that does not match, build the
journals and list the fees that break the fee schedule. The rules below are complete: follow them exactly.

## 1. The platform ledger

Columns: `row_id, created_at, type, provider, entity, currency, amount, ref, reason`.
- `type` is one of `Deposit`, `Payout requested`, `Payout cancelled`, `Payout rejected`, `Adjustment`.
- Amounts are in the wallet view: + credits a customer, - debits one. A payout request is negative; its
  cancellation or rejection is positive.
- `ref` is the transaction id the platform sent to the provider.
- The ledger's day is the date of `created_at` as printed (the platform clock is UTC+1).

Adjustments have no provider. An adjustment whose reason is `PAYIN:<name>` or `PAYOUT:<name>` (any case, spaces
around the colon allowed) is that provider's money when `<name>` is the provider's name or one of its aliases in
`providers.csv`, compared ignoring case and everything that is not a letter or a digit. It is reconciled like a
payment of that provider. Every other adjustment is not provider money: it is listed (status `other_adjustment`) and
takes no further part.

Block of a ledger row: `Deposit` and `PAYIN:` adjustments are `deposit`; payout rows and `PAYOUT:` adjustments are
`withdrawal`.

## 2. The provider files

In every file, a provider row becomes: provider, merchant account, currency, timestamp, kind, amount, fee, ref (the
platform's id, when the provider sends it back) and provider id (the provider's own transaction id).
- Amounts: + received for the company (deposits), - paid out (withdrawals). Fees are a cost: negative.
- Company (entity) and currency come from `accounts.csv`, by merchant account.
- A provider row's day is the date of its timestamp as printed in its file: each provider runs on its own clock
  (`clock_utc_offset` in `providers.csv`).
- Treasury movements (sweeps to the bank, wallet funding) are not customer money: leave them out of everything.
- Declined or failed attempts are not money: skip them.
- If the same provider id appears in more than one file, keep only the newest version: order files by the day they
  stand for, then by file name; the last one wins. A file whose name ends in `_v2` is a corrected re-issue.
- A file that is not one of the formats below holds no transactions: ignore it.

The formats:
- Cardinal Pay - `cardinal/cardinal_settlement_<day>.csv`, one file per UTC day. `type` SALE = deposit, PAYOUT =
  withdrawal, SETTLEMENT = treasury. `amount` and `fee` are unsigned. Only `status` APPROVED rows count.
  `order_ref` is the platform's id, `txn_id` the provider id, `created_utc` the timestamp (ends in Z: UTC).
- Quill Wallet - `quill/quill_transactions_<date>.csv`: a title line, then the header. The file named day D+1 holds
  day D. `Entry Type` CUSTOMER_LOAD = deposit, CUSTOMER_PAYOUT = withdrawal, MERCHANT_FUNDING = treasury. `Gross` and
  `Charge` are signed. Only `State` SETTLED rows count. `Merchant Ref` is "M-" followed by the platform's id.
  `Entry` is the provider id, `Wallet` the merchant account and `Booked (UTC)` the timestamp (day.month.year, UTC).
- Lumen Open Banking - `lumen/lumen_<account>_<day>.json`, one per merchant account and day. `direction` CREDIT =
  received, DEBIT = paid out; `amount` and `fee` are unsigned. `category` PAYMENT = deposit, PAYOUT = withdrawal,
  SWEEP = treasury. `id` is the provider id, `booked_at` the timestamp and `account` the merchant account.
  `end_to_end_id` is the platform's id, but payouts do not always carry it.
- Tally Vouchers - `tally/TALLY_<yyyymmdd>.txt`, semicolon separated, decimal commas, one file per local business day
  (weekdays only). Every row is a deposit. Local time with no offset in the file (the clock is in `providers.csv`).
  No merchant account column: use the one account in `accounts.csv` for this provider and currency. No platform id
  at all. `DATE` (day/month/year) plus `TIME` is the timestamp, `SERIAL` the provider id, `COMMISSION` the fee,
  unsigned.

A file stands for the date in its name (Quill: the date in the name minus one day). A provider is expected to send a
file for every day of the month, or only for weekdays if `publishes_weekends` is `no`. A provider's day is
**missing** when a file is expected and none of that provider's files for the day has arrived. Only days of the month can be
missing: a day before or after the month, or a day with no file expected, is never missing. A file with a header and
no rows has arrived.

## 3. Matching

Match separately for each provider, company and currency. Use the ledger's provider payments (every row with a
provider, plus the `PAYIN:` / `PAYOUT:` adjustments) and the provider files' customer rows.

Pass 1 - by reference. Group the ledger rows by `ref` and the provider rows by their platform id.
- A ref on both sides (check this first): if the ledger rows and the provider rows of that ref add up to the same
  amount, they are one `matched` item (all of them together); if not, they are one `amount_difference` item - even
  when the ledger rows alone add up to zero.
- A ref only on the ledger side, with two or more rows that add up to exactly zero (a payout request and its
  cancellation, or a failed payout re-credited by hand): one `netted` item.
- Any other ledger rows, and every provider row whose id matched no ledger ref or that has no id, go to the next
  passes.

Passes 2 and 3 - only for the providers that name a `fallback_match` in `providers.csv`, and each of those runs only
the test it names (pass 2 is `amount_date`, pass 3 is `amount_time`). Take the remaining ledger rows in time order,
earliest first. Each one takes the remaining provider row with exactly the same amount (sign
included) that passes the test and is closest in time (if two are equally close, the earlier one). Each pair is one
`matched` item.
- `amount_date`: the provider row's day is within one day of the ledger row's date on the provider's clock.
- `amount_time`: the two timestamps are at most `time_match_minutes` (settings.csv) minutes apart.

Every ledger row still left is one `ledger_only` item; every provider row still left is one `provider_only` item.

## 4. Classifying what does not match

Every item that is not `matched` or `netted` gets a category - the first rule that applies:
1. `flagged`: a `ledger_only` payout cancellation or rejection whose `Payout requested` row (same ref) is not in the
   ledger - the reversal of an earlier month's request.
2. `file missing`: a `ledger_only` item whose provider's file is missing for the day the provider would show it on
   (the ledger timestamp converted to the provider's clock).
3. `ticket`: every `amount_difference` item.
4. `in transit`: the item's day is one of the first or last `month_edge_days` (settings.csv) days of the month. The
   item's day is the earliest ledger day of its ledger rows or, with no ledger rows, the earliest provider day of its
   provider rows.
5. `ticket`: everything else.

## 5. Journals

One journal per provider, company, currency and day, for every combination with provider payments in the ledger
(on the ledger's day) or customer rows in a provider file (on the provider's day). For each block (`deposit`,
`withdrawal`) of the journal, with W = the ledger amounts, P = the provider amounts and F = the provider fees of that
block and day, the lines are:

| kind | account | amount |
|---|---|---|
| `provider` | the merchant account's `clearing_account` (accounts.csv) | P |
| `wallet` | `wallet_account` (settings.csv) | -W |
| `cit` | `cash_in_transit_account` (settings.csv) | W - P |
| `fee` | `deposit_fee_account` or `withdrawal_fee_account` (settings.csv) | -F |
| `fee_provider` | the merchant account's `clearing_account` | F |

Amounts are + debit, - credit, so every journal balances. Leave out lines whose amount is zero. A journal's status is
`held` when its provider's file for that day is missing (section 2), otherwise `ready`.

Only the `file missing` test and `amount_date` convert a ledger time to the provider's clock. The `in transit` test
and the journals use the ledger's own day for ledger rows and the provider's day for provider rows, so a pair that
crosses midnight leaves `cit` lines that cancel out over two days.

## 6. Fees

Check the fee of every customer provider row against `fee_schedule.csv`: use the row for the provider, kind and
currency, or failing that the provider and kind with currency `*`. The expected fee is
-(|amount| x pct / 100 + fixed), rounded half up to the cent. List every row whose fee differs from the expected fee
by more than `fee_tolerance` (settings.csv), and every row with no fee rule.

All money is exact to the cent: never round in between.
"""

FORMAT = """\
## Your answer

Three CSV files, comma separated, with exactly these headers. Amounts use a dot as decimal mark, no thousands
separators.

`items.csv` - every ledger row and every customer provider row in exactly one item:
```
status,category,ledger_rows,provider_rows
```
- `status`: `matched`, `netted`, `amount_difference`, `ledger_only`, `provider_only` or `other_adjustment`.
- `category`: empty for `matched`, `netted` and `other_adjustment`; otherwise `in transit`, `ticket`, `flagged` or
  `file missing`.
- `ledger_rows`: the ledger `row_id`s of the item, separated by `;`. `provider_rows`: the provider ids, separated by
  `;`. Either may be empty. Treasury movements appear nowhere.

`journals.csv` - one line per journal line:
```
provider,entity,currency,day,status,block,kind,account,amount
```
- `day` as YYYY-MM-DD; `status` `ready` or `held`; `block` `deposit` or `withdrawal`; `kind` `provider`,
  `wallet`, `cit`, `fee` or `fee_provider`; `amount` + debit, - credit.

`fee_issues.csv` - one line per provider row whose fee breaks the schedule:
```
provider_row,note
```
- `provider_row`: the provider id. `note` is free text and may be empty.

Made-up example lines of `items.csv`:
```
matched,,L0000012,CP00412233671
netted,,L0000040;L0000051,
ledger_only,ticket,L0000099,
```
and of `journals.csv`:
```
Cardinal Pay,ENT-A,EUR,2025-03-04,ready,deposit,provider,1110,1250.00
Cardinal Pay,ENT-A,EUR,2025-03-04,ready,deposit,wallet,2100,-1250.00
```
"""

AS_FILES = """
Write the three files into the folder `answer` next to this file (create it if it does not exist). Do not change
anything in `files` or `rules`. Work only from this folder: do not use Concordia's code, its repository or any other
answer to this task.
"""

AS_TEXT = """
Reply with the three files as three fenced code blocks, in this order and labelled exactly like this, and nothing
after the last block:

```items.csv
status,category,ledger_rows,provider_rows
...
```

```journals.csv
provider,entity,currency,day,status,block,kind,account,amount
...
```

```fee_issues.csv
provider_row,note
...
```
"""


def task_markdown() -> str:
    """TASK.md, for an agent that works in the task folder and writes files."""
    return BRIEF + "\n" + FORMAT + AS_FILES


def system_prompt() -> str:
    """The same brief, for a model that answers in one reply."""
    return BRIEF + "\n" + FORMAT + AS_TEXT
