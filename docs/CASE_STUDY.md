# Case study: from monthly spreadsheets to daily, provable ERP journals

*Company details are left out on purpose: this describes the project, not the business.*

## The problem

An online business takes customer money in and pays it out through **19 payment providers**: card acquirers,
e-wallets, open banking, bank transfers and prepaid vouchers. They span **6 currencies** and several regulated legal
entities, with hundreds of thousands of transactions a month.

Every provider sends its own file, in its own format, on its own clock, at its own time. Some arrive by SFTP, some
come from an API, and some come by e-mail. The finance team had to:

1. collect all those files;
2. reconcile them against the company's own payment ledger;
3. explain every difference (timing, cancellations, adjustments, fees);
4. turn the result into journals for the ERP, per provider, company and currency;
5. post the journals, and prove they were right.

This was done monthly, by hand, in spreadsheets. Breaks surfaced weeks after they happened. Fees were checked when
there was time. Journals were assembled manually and uploaded manually.

## Constraints

- **I am not a developer.** I'm a treasury accountant and the finance team lead.
- **Live money, live books.** Lines posted to the ERP cannot be deleted. A wrong posting costs real clean-up work.
- **Messy inputs.** Title rows above headers, decimal commas, day-first dates, files named for the day *after* the
  data, weekly files repeating the dailies, references hidden inside other ids, and providers that never return a
  reference at all.
- **Audit-grade output.** Every journal line has to be explainable and traceable to a source file.

## Approach and timeline

| Weeks | What happened |
|---|---|
| 1-2 | Wrote down the world before any code: every provider account, company, currency and GL account in lookup tables, and every business rule in plain sentences. Piloted **two providers on one month** and compared the result with what had been posted by hand, treating those journals as a comparison, not as the truth. |
| 3-4 | Daily-file readers for each provider format. A fee check against the contracted rates. A colour-coded coverage dashboard. |
| 5 | Moved to the team's shared folders. Automatic daily pickup of new files. Files already loaded are skipped, so the daily run stays fast. |
| 6 | Journals in the accountancy import layout. **Posting through the ERP's API**, tested first against a fake ERP. Ticket creation for breaks. |
| 7-8 | Go-live. Before posting, each day's journals were checked against the **raw provider files**, read by separate scripts that do not use Concordia's own readers. First live postings. |

### The clock problem, and why it made the system better

An early version built every journal on the platform's calendar day. Each journal balanced, but the provider side did
not always tie to the provider's daily file. Every provider's file follows the provider's own clock, so transactions
near midnight sat on the other side of the day.

The fix was the **own-day rule**:

- each journal's provider side is exactly the provider's own file;
- its wallet side is exactly the platform ledger;
- the gap is cash in transit.

Now every day's journals can be proven against both source files. Journals already in the ERP are never edited: when
numbers change, a **correction journal** posts only the difference.

## Results

- **100+ hours** of manual work saved so far (my own estimate).
- **35-40 balanced journals a day**, generated, checked by controls, and posted in one click.
- **0 differences** between journal amounts and the providers' own files in 500+ final checks over the first two
  weeks of live use.
- **Breaks found within a day.** Every unmatched item is classified as timing, ticket or flagged. Tickets can be
  raised from the app.
- **Fees visible.** Fees in the provider files are compared with the contract every day, not once a quarter.
- **Scales by configuration.** A new provider means one small reader plus a row in a lookup table.
- **Now the finance team's daily process**, with the backing of finance leadership.

**Not automated yet:** a few journals wait for a missing file or exchange rate, three smaller providers are not
journalised yet, and some provider files are still downloaded by hand.

## Lessons

1. **Write the rules before the code.** Every rule that went into Concordia was a plain-English sentence first. Most
   bugs turned out to be rules nobody had written down.
2. **History is a comparison, not the truth.** Old hand-posted journals contain old mistakes. Reconcile to the source
   files.
3. **Every provider has its own clock.** Decide which day a transaction belongs to before arguing about amounts.
4. **Prove both sides independently.** A journal that balances can still be wrong. Tie each side to its own source.
5. **Hold, don't guess.** A missing file or an unmapped account should stop one journal, not produce a plausible
   wrong one.
6. **Make posting gated and repeatable.** A scheduled post should happen only when every control passes, and
   pressing Import twice must be harmless. Concordia supports both; production keeps the click.
