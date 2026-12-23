<p align="center">
  <img src="assets/banner.svg" alt="Concordia - payment reconciliation to ERP journals, end to end" width="100%">
</p>

<p align="center">
  <b>Built for millions of payment transactions a month: from provider files to balanced, posted ERP journals.<br>
  Every day. On a schedule or in one click. Every cent explained.</b>
</p>

<p align="center">
  <img alt="Python 3.10+" src="https://img.shields.io/badge/python-3.10%2B-3776AB">
  <img alt="Zero dependencies" src="https://img.shields.io/badge/dependencies-0-2ea44f">
  <img alt="66 tests" src="https://img.shields.io/badge/tests-66%20passing-2ea44f">
  <img alt="MIT licence" src="https://img.shields.io/badge/licence-MIT-blue">
  <img alt="Built with Claude Code" src="https://img.shields.io/badge/built%20with-Claude%20Code-d97757">
</p>

---

I'm a treasury accountant and finance team lead, not a software engineer.

In about eight weeks I designed and shipped **Concordia**, a desktop application for my finance team. It has readers
for **19 payment providers**. Every day it picks up their new files, reconciles every transaction against the
company's own payment ledger, checks the fees in those files against the contract, and posts balanced journals
**straight into our ERP**. I wrote every
rule and made every accounting decision. I built the software with [Claude Code](https://claude.com/claude-code) as
my engineering partner.

This repository is a small, open-source version of Concordia's architecture, **written from scratch for this
showcase**. It runs on a fully synthetic month of data, so you can watch the whole flow work in 30 seconds. The
production system, its code and its data belong to my employer and are not published here.

<p align="center"><img src="assets/flow.svg" alt="A day in Concordia: fetch, load, reconcile, check fees, journal and prove, post" width="100%"></p>

---

## Concordia in production

### The app

<p align="center"><img src="assets/app/dashboard.png" alt="Concordia daily dashboard" width="100%"></p>
<p align="center"><sub>The daily dashboard: every provider and account for the day, with matched items, cash in transit,
tickets and the fee check. Fees marked Mismatch were charged differently from the contract.</sub></p>

| Coverage map | Every item, with its reason |
|---|---|
| <img src="assets/app/coverage.png" alt="Coverage map"> | <img src="assets/app/items.png" alt="Reconciliation items"> |
| Which provider, account and day has data: from both sides (OK), only the platform (E) or only the provider (P). | Each break shows why it is open: missing in the provider file, missing in the ledger, or amounts that differ. |

<sub>Screenshots of the real production app, running on a made-up month: the companies, accounts, references and
amounts are all fictional. "EDW" is the platform's payment ledger.</sub>

### Payment providers it reads

19 providers across cards, wallets, open banking, bank transfers and vouchers, in 6 currencies and several legal
entities. Eleven of them are **fetched automatically every morning** by SFTP and API download scripts:

| Cards and acquiring | Wallets and vouchers | Open banking and bank payments |
|---|---|---|
| Worldpay · Shift4 (Credorax) · AIB Merchant Services | PayPal · Paysafecard · MiFinity | Trustly · TrueLayer · Brite · Euteller · Envoy (Worldpay) |

The others, such as Skrill, Neteller, local bank-transfer schemes and vouchers, are read from files saved by hand,
and the same daily run picks them up. Each provider has its own small reader in the production system. Those
readers and the download scripts are not in this repository, which shows the same design with four fictional file
formats.

### How much it handles: today vs. what it can do

| | Production today | Tested capacity of the engine* |
|---|---:|---:|
| Platform payments a month | about 500,000 - 600,000 | about **3,000,000** |
| Provider file rows a month | about 500,000 | about **2,900,000** |
| Rows reconciled a month, both sides | about 1 million | **5.9 million, in about 3 minutes** |

<sub>* This repository's engine on an ordinary office PC, one synthetic month:
`python -m concordia benchmark --rows 3000000`. Reading, matching, fee checks and journals took 186 seconds; posting 274
journals to the repository's in-memory test ERP and running all 8 controls took 30 seconds; peak memory was 5.2 GB; 8 of 8 controls passed. At 1 million payments it handles
2 million rows in 47 seconds. The production app is a separate, database-backed build, so these numbers show what the
design handles, not a production measurement.</sub>

Today's volume is about a sixth of what the engine was tested with, and Concordia can do more than the production setup asks
of it today (see [Built for any business](#built-for-any-business-that-takes-payments)).

### Results

| | |
|---:|---|
| **100+ hours** | of manual reconciliation and journal work saved so far (my own estimate) |
| **40 → 1-3 days** | time to catch a missing deposit: from up to 40 days to 1-3 days |
| **1 vendor contract** | cancelled: Concordia now does that work in-house |
| **19** | payment providers, each with its own file format, read by one small reader each |
| **35-40** | balanced journals prepared every day, posted to the ERP in one click (650+ through its API so far) |
| **0** | differences between journal amounts and the providers' own files in 500+ final checks over the first two weeks of live use |
| **~8 weeks** | from the first line of code to the first live ERP postings |
| **~10,000** | lines of production Python, written with AI and specified and tested by finance |

Not everything is automatic yet. A few journals wait for a missing file or exchange rate, three smaller providers
are not journalised yet, and some provider files are still downloaded by hand.

### Before and after

| | Before | With Concordia |
|---|---|---|
| **Reconciliation** | Monthly, after the close, in spreadsheets | Daily and automatic, per provider, company and currency |
| **Provider files** | Downloaded and opened by hand | Most fetched by scripts; every file recognised by its header and loaded once |
| **Breaks** | Missing deposits found up to 40 days later | Found in 1-3 days: each one is timing, a ticket or flagged |
| **Journals** | Typed up per provider and month | 35-40 balanced journals a day, generated from the data |
| **Posting** | Manual ERP upload | One click, through the ERP's API, built so that nothing posts twice |
| **Fees** | Checked invoice by invoice, when there was time | Fees in the provider files compared with the contract, transaction by transaction |
| **Evidence** | Spreadsheets and e-mails | Controls that prove each journal against its source files, plus an audit log |

---

## Works with almost any ERP

Concordia builds and proves the journals itself; the ERP only has to accept them. This repository ships two
connectors:

- **Journal import file.** Column names, order, date format, separator and decimal mark all come from a lookup table
  ([`erp_file_layout.csv`](concordia/rules/erp_file_layout.csv)). Most ERPs, SAP, Oracle, Microsoft Dynamics, NetSuite,
  Sage and Xero among them, can import journals from a file like this.
- **REST API.** Each journal is sent as JSON. Concordia never re-sends a journal that was sent or whose result is
  unknown, and each journal carries an idempotency key, so an ERP that honours the key ignores a retry as well. The
  token comes from an environment variable, never from a file. A clear rejection sends the journal back to `ready` with the
  ERP's reason. A timeout marks it `unknown`, and it is never re-sent blindly.

Production posts through one ERP's journal API. Other ERPs have not been tested; connecting one means mapping its
file layout or endpoint, not changing the engine.

## Runs on its own: scheduled posting

```bash
python -m concordia run ./inbox --post                                   # journal import files
python -m concordia run ./inbox --post --erp rest --erp-url https://erp.example.com/api/journals
```

Put either line in Windows Task Scheduler or cron. Each run reads the folder, reconciles, builds the journals and runs
the 6 controls that prove the journals against their source files. It **posts only if all 6 pass**, and only
journals not posted before; a changed one gets a correction journal with the difference. Where the connector can read
the ERP back, 2 more controls then check what arrived. Held and unknown journals are never sent, a rerun posts
nothing new, and a lock file stops two runs from overlapping.

In production, loading, reconciling and building the journals can run unattended. The final post is still one click
by a person, by choice.

## Built for any business that takes payments

Nothing in the engine is specific to one company. Providers, accounts, companies, currencies, fee rates, the ERP layout
and the schedule all live in [lookup tables](concordia/rules). Any business that collects money through several payment
providers, such as e-commerce, marketplaces, subscriptions, travel, gaming or fintech, can run the same flow by adding
one reader per provider format and filling in the tables.

| | Production today | In this repository | Can be added |
|---|---|---|---|
| **Providers** | 19 readers, eleven providers fetched automatically | 4 fictional file formats | Any provider with a file or an API: one ~40-line reader each |
| **ERP** | One ERP, through its journal API | Journal import file (any layout) or REST API | Any ERP that accepts a journal file or an API call |
| **Posting** | One click, never twice | One click or scheduled; a scheduled run posts only when the 6 journal controls pass | Approval steps, e-mail sign-off |
| **Volume** | About 1 million rows a month | 5.9 million rows a month in about 3 minutes | More, on a database backend |
| **Interface** | Desktop app (screens above) | Command line and HTML dashboard | Web dashboard |
| **Breaks** | Tickets in the team's ticket system | Ticket list in the exports | Your ticket system |
| **Fees** | Contract check per provider | Contract check from [`fee_schedule.csv`](concordia/rules/fee_schedule.csv) | Invoice matching |

Want to adapt this open-source version to your business? Get in touch (see [About me](#about-me)).

---

## See it run (30 seconds, no installs)

```bash
git clone https://github.com/BorjanAI/concordia.git
cd concordia
python -m concordia demo
```

The demo generates a month of synthetic data: 4 fictional providers, 4 different file formats, and over 7,000
transactions with realistic problems planted in them. It then runs the full daily flow, from files to reconciliation,
journals, ERP posting and controls:

```text
[2] Morning run - read, reconcile, check fees, build journals
      Files       144 read by 4 readers | 1 not recognised (reported, left alone) | 0 errors
      Ledger      7,325 rows | 7,321 provider payments | 4 other adjustments (listed - not provider money)
      Matching    7,098 matched: by reference 6,619 | amount+date 151 | amount+time 328 | 84 reversals netted
      Exceptions  52 in transit (month edges) | 5 tickets | 4 flagged | 20 waiting for a file
      Fees        7,128 fees checked against the contract | 3 not per the schedule
      Journals    273 built | 272 ready | 1 held

[3] Import to the ERP: 271 journals posted | 1 held (provider file missing) | 1 timed out
      'Lumen Open Banking ENT-A EUR 13 Mar 2025': the ERP did not answer -> status 'unknown'.
      Concordia never re-sends it on its own: a person checks the ERP first.

[4] Import pressed again: 0 journals posted - nothing is ever posted twice

[6] Late files arrive: Tally Vouchers 12 Mar (was missing) and a corrected Cardinal Pay 18 Mar file
      1 held journal(s) now complete -> ready
      1 journal(s) already in the ERP changed -> correction journal(s) with the difference only

[7] Controls
      PASS  Every journal balances (debits = credits)  (273/273)
      PASS  Provider side of every journal = the provider's own file  (514/514)
      PASS  Wallet side of every journal = the platform ledger  (521/521)
      PASS  Cash in transit = the open reconciliation items  (9/9)
      PASS  Every ledger row is accounted for  (1/1)
      PASS  Every provider row is accounted for  (1/1)
      PASS  Every journal reached the ERP exactly once  (274/274)
      PASS  Cash in transit in the ERP = the open reconciliation items  (5/5)
```

It also writes an HTML dashboard (`demo-output/dashboard.html`) and CSV exports of the journals, exceptions and fee
breaks. This is the coverage map right after the first import (step 3). Red is the missing file, purple the journal
the ERP did not answer, and the dots are tickets:

<p align="center"><img src="assets/coverage.svg" alt="Coverage and posting status for a synthetic month" width="100%"></p>

Want to see the scale for yourself?

```bash
python -m concordia benchmark --rows 1000000      # about 2 million rows: reconciled in under a minute, plus ~40 s to generate them
```

## Test an AI agent on it

Concordia doubles as a benchmark for AI agents. It hands an agent a month of messy, synthetic payment files with
problems planted in them, and grades the agent's reconciliation automatically: every item, every journal line to the
cent, every fee break, and the controls Concordia runs on its own output. No AI judges another AI.

```bash
python -m concordia agent-bench                   # two offline baselines - no key, no internet
python -m concordia agent-bench --agent claude    # Claude, with your own ANTHROPIC_API_KEY
```

The task, the answer format and the grading are explained in [AI-agent benchmark](docs/AGENT_BENCHMARK.md).

---

## How it works

```mermaid
flowchart LR
    subgraph Sources
        A1[Card acquirer<br/>CSV per day]
        A2[E-wallet<br/>e-mailed report]
        A3[Open banking<br/>JSON from an API]
        A4[Vouchers<br/>text file]
        L[(Platform<br/>ledger)]
    end
    S([Scheduler<br/>cron / Task Scheduler]) -.-> R
    A1 & A2 & A3 & A4 --> R[Readers<br/>one per format]
    R --> C[Common<br/>transaction layout]
    L --> P[Ledger rules<br/>attribution, netting]
    C & P --> M[Matching engine<br/>3 passes]
    M --> E[Exceptions<br/>in transit, ticket, flagged]
    C --> F[Fee check<br/>vs the contract]
    C & P --> J[Journal builder<br/>provider x company x currency x day]
    J --> K{6 controls<br/>on the journals}
    K --> X[Posting<br/>never twice]
    X --> Y1[ERP<br/>import file]
    X --> Y2[ERP<br/>REST API]
    E --> T[Tickets]
```

One common layout, one small reader per provider format, and one matching engine. Adding a provider means writing
one ~40-line reader and adding a row to a lookup table. All business rules (accounts, fee rates, clocks, tolerances,
ERP file layout) live in [CSV lookup tables](concordia/rules), not in the code, so finance can change them without a
developer.

## The hard parts, and how Concordia handles them

**1. Every provider runs on its own clock.**
A deposit at 00:30 on the platform's clock is 23:30 *the previous day* in a provider's file. Whichever date you pick,
one side never ties. Concordia uses an **own-day rule**: the provider side of each day's journal holds exactly the
rows of that provider's own file, and the wallet side holds exactly the platform ledger for that day. The gap goes
to cash in transit and reverses the next day. Both sides can then be proven against their source files to the cent.

**2. Not every provider sends your reference back.**
Matching runs in three passes. First by reference. Then by amount and date (±1 day) for providers that only
sometimes return it. Then by amount and time (closest within minutes) for providers that never do.

**3. A cancelled withdrawal appears twice.**
A request and its cancellation with the same id and the exact opposite amount are netted out. A reversal of last
month's request, or one that does not net exactly, is kept and flagged. A withdrawal cancelled on the platform but
paid by the provider anyway is caught as a break.

**4. Posting must be safe to repeat.**
Every journal moves through `held → ready → sending → imported`, and its status is saved *before* the ERP is called.
If the ERP does not answer, the journal becomes `unknown` and is never retried blindly: a person checks the ERP first.
If a provider re-issues a file after its journal was posted, the posted journal is never touched. Concordia posts a
**correction journal with only the difference**.

**5. Cash in transit must be explained to the cent.**
The closing cash-in-transit balance per provider, company and currency must equal the sum of the open reconciliation
items. This is a control, checked on every run.

**6. Fees quietly drift from the contract.**
Every fee in a provider file is compared with the contracted rate. An unannounced surcharge shows up the day it is
charged, not months later on an invoice.

**7. Files arrive late, twice, broken, or not at all.**
A coverage map shows which provider, company and day has data. A missing file holds that day's journal. In a
re-issued file the newest version wins. An unknown file is reported and never guessed at, and one broken file never
stops the run.

More detail: [Architecture](docs/ARCHITECTURE.md) · [Reconciliation rules](docs/RECONCILIATION_RULES.md) ·
[Case study](docs/CASE_STUDY.md) · [ROI](docs/ROI.md) · [AI-agent benchmark](docs/AGENT_BENCHMARK.md)

---

## How I built it with AI

I don't write code. I wrote **rules**:

- plain-English instructions for the AI;
- mapping tables (providers, accounts, entities, fee rates);
- a running decision log;
- a list of what must never happen, such as posting twice, guessing a mapping, or touching live data in a test.

Claude Code wrote the software. I tested each stage against real files and against what had actually been posted
before. A second AI model reviewed changes to the matching rules and the fee logic, and each stage before it was
declared done.

When a number is wrong, I don't guess. I put the journal line next to the provider's own file and the ledger, find
the exact rows that differ, work out which rule caused it, and have the AI fix that rule. Then I re-run the check
against the files until it ties to the cent. That's how the own-day rule was found: one day's journal didn't match
one provider's file, and the gap turned out to be time zones.

The full playbook, including what worked, what didn't, and the guardrails I'd insist on, is in
[How I built it with AI](docs/BUILT_WITH_AI.md).

## Repository layout

```text
concordia/
  adapters/        one reader per provider file format (card CSV, e-wallet report, open-banking JSON, voucher text)
  rules/           the lookup tables: providers, accounts, entities, chart of accounts, fee schedule, ERP layout, settings
  agentbench/      the AI-agent benchmark: task, agents (engine, naive, Claude), grader, report
  model.py         the common transaction layout
  ledger.py        platform-ledger rules: adjustment attribution, reversal netting
  matching.py      the three-pass matching engine and exception classification
  fees.py          fee check against the contract
  journal.py       balanced journals, one per provider, company, currency and day
  posting.py       idempotent ERP posting: statuses, fingerprints, corrections
  erp.py           ERP connectors: journal import file, REST API, and a fake ERP for the demo
  checks.py        the controls
  cli.py           demo, run (with --post for scheduled posting), benchmark and agent-bench
  report.py        dashboard, coverage map, CSV exports
  synth.py         the synthetic month generator
tests/             66 tests: readers, matching, journals, posting, ERP connectors, scheduled runs, end to end, agent benchmark
docs/              architecture, rules, case study, ROI, how it was built, AI-agent benchmark
assets/            banner, daily flow, coverage map and app screenshots
```

## Run the tests

```bash
python -m unittest discover -s tests       # or: pytest
```

## About me

**Borjan Kiselovski**, Treasury Accountant and Finance Team Lead.
I like turning month-end pain into systems that run themselves.
[LinkedIn](https://www.linkedin.com/in/borjan-k-a41215395/) · [GitHub](https://github.com/BorjanAI)

---

<sub>The demo data, companies, accounts, amounts and transactions in this repository are fictional and generated by
code. Payment provider and ERP names belong to their owners. They are used only to describe what the production
system reads and which ERPs accept journal files; there is no affiliation or endorsement. No proprietary code or data
of any employer is included. MIT licence.</sub>
