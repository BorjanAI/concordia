# Architecture

Concordia is a pipeline with one rule: **every number it produces can be traced back to a source file.**

```mermaid
flowchart TB
    subgraph Inputs
        F[Provider files<br/>CSV, e-mailed reports, API JSON, text]
        L[(Platform ledger)]
        T[[Lookup tables<br/>providers, accounts, fees, settings]]
    end
    F --> A[Readers - adapters/]
    A --> CL[Common layout - model.py]
    L --> LR[Ledger rules - ledger.py]
    T -.-> A & LR & MT & FE & JB
    CL & LR --> MT[Matching - matching.py]
    CL --> FE[Fee check - fees.py]
    CL & LR --> JB[Journals - journal.py]
    MT --> EX[Exceptions]
    JB --> CH{Controls - checks.py}
    MT --> CH
    CH --> PO[Posting - posting.py]
    PO --> EC[ERP connectors - erp.py<br/>import file or REST API]
    EC --> ERP[(ERP)]
    SC([Scheduler<br/>run --post]) -.-> A
```

## Components

| Module | Responsibility | Key idea |
|---|---|---|
| `adapters/` | One reader per provider file format | A reader recognises its files by their **header**, never by guessing. Unknown files are reported. One broken file never stops the run. A re-issued file replaces the older version row by row. |
| `model.py` | The common layout: `ProviderTxn` and `LedgerTxn` | Money is `Decimal`, never float. Timestamps keep their own clock. |
| `rules.py` + `rules/*.csv` | Lookup tables | Business rules are data. Finance edits a CSV; nobody edits code. |
| `ledger.py` | Prepares the platform ledger | Adjustments are attributed to a provider, or listed apart. Request/cancellation pairs are netted. |
| `matching.py` | Three-pass matching, exception classification | Rows sharing a reference are matched **as a group**, so a partial cancellation ties to the amount actually paid. |
| `fees.py` | Fee check | Every fee against the contracted rate. |
| `journal.py` | One balanced journal per provider × company × currency × day | Each side is tied to a source. The difference is cash in transit. |
| `posting.py` | ERP posting | A status machine, fingerprints and correction journals: safe to press twice. |
| `erp.py` | ERP connectors | A journal import file whose layout is a lookup table, or a REST API with idempotency keys. A clear rejection goes back to `ready` with the reason; silence becomes `unknown`. |
| `checks.py` | Controls | Proves the output against independent totals. |
| `cli.py` | Demo, scheduled run, benchmark | `run --post` posts only when every control on the journals passes. A lock file stops two runs from overlapping. |
| `report.py` | Dashboard, coverage map, CSV exports | Excel is an export, not the engine. |

## The data model

```mermaid
classDiagram
    class ProviderTxn {
        provider
        account
        currency
        ts : provider clock
        kind : deposit | withdrawal | settlement
        amount : + in, - out
        fee : - cost
        ref : platform id, optional
        provider_id
        entity
        day() own day
    }
    class LedgerTxn {
        row_id
        type : Deposit | Payout requested | Payout cancelled | Payout rejected | Adjustment
        provider
        entity
        currency
        ts : platform clock
        amount : wallet view
        ref
        reason
    }
    class Item {
        status : matched | netted | amount_difference | ledger_only | provider_only
        method : reference | amount+date | amount+time
        category : in transit | ticket | flagged | file missing
        difference()
    }
    class Journal {
        provider
        entity
        currency
        day
        lines
        status : ready | held
        fingerprint()
    }
    LedgerTxn "0..*" --> Item
    ProviderTxn "0..*" --> Item
    LedgerTxn --> Journal : wallet side
    ProviderTxn --> Journal : provider side
```

## Journal lines

For each provider, company, currency and day, and for each block (deposits, withdrawals):

| Line | Account | Amount | Source |
|---|---|---|---|
| Provider side | provider clearing account | Σ provider file rows of the day (provider's clock) | the provider's file |
| Wallet side | customer wallet liability | − Σ ledger rows of the day (platform clock) | the platform ledger |
| Cash in transit | cash in transit | wallet − provider | the reconciliation items |
| Fees | fee expense / clearing | Σ fees in the provider file | the provider's file |

Debits = credits by construction, and a control checks it anyway.

## Posting state machine

```mermaid
stateDiagram-v2
    [*] --> held: provider file missing
    [*] --> ready: complete
    held --> ready: file arrives
    ready --> sending: Import (state saved first)
    sending --> imported: ERP returns an order number
    sending --> unknown: ERP does not answer
    sending --> ready: ERP rejects it (reason kept)
    unknown --> ready: a person checks, it is not in the ERP (release)
    unknown --> imported: a person checks, it is there (confirm)
    imported --> imported: data changes, a correction journal posts the difference
```

Why `sending` is saved before the call: if the program crashes during the call, nobody can tell whether the ERP
received the journal. A journal left in `sending` or `unknown` is **never re-sent automatically**. A person checks the
ERP and then decides. That one rule is what makes the Import button safe to press twice.

## Design principles

1. **Two sources, two sides.** Never derive one side of a journal from the other.
2. **Rules are data.** Accounts, rates, clocks and tolerances live in lookup tables.
3. **Never guess.** An unknown file, an unmapped account or a missing rule is reported, not filled in.
4. **Nothing is lost.** Every row ends up matched, netted, explained, or listed apart, and a control counts them.
5. **Repeatable.** The same files always give the same journals, with the same fingerprints.
6. **Posting is gated, and people choose how.** The software prepares and proves. A scheduled run posts only when
   every control on the journals passes; otherwise a person presses Import. Production keeps the click.
