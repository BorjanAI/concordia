# Return on investment

## What is measured so far

| Measure | Value | Source |
|---|---|---|
| Manual work saved | **100+ hours** so far | Finance lead's estimate |
| Journals produced | 35-40 balanced journals per day, posted in one click | Concordia's daily journal list |
| Accuracy | 0 differences between journal amounts and provider files in 500+ final checks, first two weeks of live use | Independent raw-file checks |
| Build time | About 8 weeks from the first line of code to the first live postings | Project log |
| Build cost | An AI coding tool plus the finance lead's own time | |

## The ROI model

The time saving repeats every month, while the build cost was paid once:

```
annual value   = hours saved per month x 12 x loaded cost per hour
               + fee overcharges recovered per year
               + cost of errors avoided per year          (late breaks, wrong postings, audit adjustments)

ROI            = (annual value - annual running cost) / one-off build cost
payback period = one-off build cost / monthly value
```

Fill in with your own numbers:

| Input | Value |
|---|---|
| Hours saved per month | _fill in_ |
| Loaded cost per finance hour | _fill in_ |
| Fee overcharges identified per year | _fill in_ |
| One-off build cost (subscription + hours spent building) | _fill in_ |
| Annual running cost | _fill in_ |

## Value that is harder to price, but real

- **Earlier detection.** A break found the same day costs minutes. The same break found at month-end costs hours,
  because the trail has gone cold.
- **Audit evidence.** Each journal is proven against its source files by controls, with an audit log of who did what
  and when.
- **Scalability.** A new provider adds one small reader, not another person-day per month.
- **Key-person risk.** The rules live in documented lookup tables and tests, not in one person's spreadsheet.
- **Fee control.** Every transaction's fee is compared with the contract, not a sample once a quarter.
