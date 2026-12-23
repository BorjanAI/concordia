# Reconciliation rules

These are the rules this demo applies, written the way a finance team would write them: in plain sentences first,
then in code. Each one is covered by a test.

## 1. Which provider a payment belongs to
- A payment belongs to the provider **named on the payment by the platform**.
- The company comes from the merchant account (lookup table `accounts.csv`).

## 2. Adjustments
- Adjustments carry no provider. Reasons of the form `PAYIN:<provider>` or `PAYOUT:<provider>` are that
  provider's money and join its reconciliation. Spelling variants are handled through aliases in `providers.csv`.
- Every other adjustment (loyalty credits, inactivity fees, goodwill) is **not provider money**. It is listed separately, so
  nothing is lost.
- `PAYOUT:X` with a positive amount is a failed payout re-credited to the customer. It nets against its request.

## 3. Cancelled and rejected withdrawals
- A request and its cancellation or rejection with the same id and the exact opposite amount **net to zero** and are
  excluded.
- A reversal whose request is not in the period (*a reversal of an earlier period's request*) is kept and **flagged**.
- A partial reversal is kept. Request + reversal are matched as a group against what the provider actually paid.
- A withdrawal cancelled on the platform **but paid by the provider** is a break, never netted.

## 4. Matching
| Pass | When | Rule |
|---|---|---|
| 1. Reference | Always first | The platform's id returned by the provider. Rows sharing an id are compared as a group. |
| 2. Amount + date | Providers that only sometimes return the id | Same amount, same company and currency, own day ±1. |
| 3. Amount + time | Providers that never return the id | Same amount, within N minutes, closest first. |

## 5. Exceptions: every leftover gets an owner
| Category | Rule | Action |
|---|---|---|
| In transit | Unmatched in the first or last N days of the month (setting `month_edge_days`) | Timing. Sits on cash in transit and clears next month. |
| Ticket | Unmatched mid-month, or amounts differ | Investigate. There is no amount threshold: a 1-cent break is a break. |
| Flagged | Reversal of an earlier period's request | Shown, no action expected. |
| File missing | The provider's file for that day has not arrived | Wait. The journal is held. |

## 6. Days and clocks: the own-day rule
- Every provider file is read on **its own clock**. The provider side of a day's journal holds exactly the rows of
  that provider's file for that day.
- The wallet side holds exactly the platform ledger for that day, on the platform's clock.
- The difference is cash in transit. It reverses when the other side arrives.
- Result: the amounts posted to the ERP always equal the amounts in the files, and both can be proven.

## 7. Fees
- Every fee is compared with the fee schedule (`fee_schedule.csv`: percentage + fixed amount, per provider, kind and
  currency). Differences beyond the tolerance are listed, and so are fees with no rule at all.
- Fees taken from the provider balance are booked from the clearing account to the fee expense accounts.

## 8. Journals and posting
- One journal per provider × company × currency × day. It always balances.
- A journal is **held** while the provider's file for that day is missing.
- Posted journals are never changed. Later changes are posted as **correction journals** with only the difference.
- A scheduled run (`run --post`) posts only when every control on the journals passes.
- A journal the ERP rejects goes back to ready with the ERP's reason. One whose result is unknown is never re-sent
  automatically.
- Treasury movements (sweeps to the bank, wallet top-ups) are not customer money. They are kept out and booked by
  treasury.
