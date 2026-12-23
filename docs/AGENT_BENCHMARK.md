# AI-agent benchmark

Concordia doubles as a test for AI agents. It generates a month of messy, synthetic payment files with problems
planted in them, hands them to an agent, and grades the agent's reconciliation automatically: every item, every
journal line to the cent, every fee break, and the same controls Concordia uses on its own output.

The grading is deterministic. No AI judges another AI, and there is no human scoring.

```bash
python -m concordia agent-bench
```

That runs the two offline agents (no key, no internet, no installs) and prints the scores. Everything is written to
`concordia-output/agent-bench/`.

## The task

The agent gets one folder:

```text
task/
  TASK.md                         the rules and the answer format - everything needed for a perfect score
  files/platform_ledger_2025-03.csv
  files/cardinal/  files/quill/  files/lumen/  files/tally/     provider files, 4 formats
  rules/                          the lookup tables: providers, accounts, fee schedule, settings...
```

It must:

1. match every ledger row against the provider files;
2. classify everything that doesn't match (in transit, ticket, flagged, file missing);
3. build one balanced journal per provider, company, currency and day;
4. list the fees that break the fee schedule.

The folder is a snapshot of a working day: a corrected re-issue of one file has arrived, and one provider's file for
one day has not. Nothing in the folder says which problems were planted. These are the traps an agent has to handle:

- Each provider runs on its own clock (UTC, UTC+1, UTC−5). The platform runs on UTC+1.
- One provider never sends the platform's reference back, and another only sometimes does.
- Cancelled and rejected payouts, a partial cancellation, and a reversal of last month's request.
- Adjustments that are provider money (`PAYIN:` / `PAYOUT:`), mixed with loyalty credits and fees that are not.
- A corrected re-issue of a file (the newest file wins), a missing file, declined attempts, treasury movements and
  a file that holds no transactions.
- A deposit the provider never received, money the platform never credited, an amount that differs, a payout
  cancelled on the platform but paid anyway, and a fee surcharge that is not in the contract.

| Option | What it does |
|---|---|
| `--size small` (default) | About 260 ledger rows: small enough for a model to read the whole task in one request. Same planted problems as the full month. |
| `--size full` | The demo month: over 7,000 ledger rows. Meant for agents with their own tools. |
| `--seed N` | A different month with the same kinds of problems. Use several seeds: one run is one sample. |

## The answer format

An answer is three CSV files. The exact rules are in `TASK.md`, which is written from
[`concordia/agentbench/brief.py`](../concordia/agentbench/brief.py).

| File | One line per | Columns |
|---|---|---|
| `items.csv` | reconciliation item | `status, category, ledger_rows, provider_rows` |
| `journals.csv` | journal line | `provider, entity, currency, day, status, block, kind, account, amount` |
| `fee_issues.csv` | fee break | `provider_row, note` |

Every ledger row and every customer provider row must appear in exactly one item. Treasury movements appear nowhere.
Journal amounts are + debit, − credit.

## How it is graded

**The answer key** is Concordia's own result, computed on a fresh copy of the task. An agent that edits the task
files cannot change it, and `--grade` warns if any task file was changed.

**Item by item.** An item is right when it has the same rows *and* the same status and category as the key. The
report shows, per category, how many items were expected, right, wrong (same rows, wrong label) and missed (rows not
grouped like this), plus the groupings that are not in the key at all.

**The headline is the exceptions, not an overall percentage.** Most items are straightforward matches, so an
overall percentage would flatter a weak agent. The exceptions are where reconciliation is hard.

**Journals** are compared line by line: journal, block, kind, account and amount. A journal is right only if every
line and its status (ready / held) match. "Amounts off" adds up the line differences per currency, so SEK and EUR
are never added together.

**Fee breaks**: found, missed, and false alarms.

**Rows**: missing, duplicated, unknown and treasury rows are counted. Lines that cannot be read (an unknown status,
a date that is not a date, `NaN`, more than two decimals) are skipped and counted as format errors. A bad answer
never crashes the grader.

**The six controls** from [`checks.py`](../concordia/checks.py) run on the agent's items and journals against totals
taken from the source files:

1. Every journal balances (debits = credits).
2. The provider side of every journal = the provider's own file.
3. The wallet side of every journal = the platform ledger.
4. Cash in transit = the open reconciliation items.
5. Every ledger row is accounted for.
6. Every provider row is accounted for.

The demo runs two more controls about posting to the ERP. They test Concordia's poster, not the agent, so the
benchmark leaves them out.

The controls compare counts and totals, which an answer can satisfy by accident. So the grader adds its own guards:

- A control with nothing to check counts as failed, so an empty answer passes none.
- Duplicated, unknown and treasury rows are taken out before the controls run, so a duplicate cannot hide a missing
  row.
- Journal lines are also compared on their GL account, which no control checks.

**What a perfect engine score means.** The engine scores 100% by construction. It goes through exactly the same
path as every other agent: write the CSV files, read them back, grade them. Its perfect score proves that the format
and the grader agree with each other. It does not prove that the engine is independently right: that is what
Concordia's other 35 tests and the controls are for.

## The agents

| Agent | Needs | What it is |
|---|---|---|
| `engine` | nothing | Concordia's own engine: the reference. |
| `naive` | nothing | A plausible first attempt: the repo's file readers, then the simplest rules. It matches on reference and exact amount only, calls everything else a ticket, treats every adjustment as non-provider money, books both journal sides on the platform's day and checks no fees. It is a lower bound that shows the grader catches mistakes. |
| `claude` | your API key | Claude, through the Messages API (details below). |
| `package.module:Name` | your code | Your own agent (below). |

### Your own agent

An agent is a class with a `name` and a `solve(task)` method:

```python
from concordia.agentbench.answer import Answer, ItemRow, JournalLine

class MyAgent:
    name = "my-agent"

    def solve(self, task):
        # task.files, task.rules_dir and task.brief_path are the folder the agent works on
        ...
        return Answer(items=[...], journal_lines=[...], fee_rows=[...])
        # or: write items.csv, journals.csv and fee_issues.csv into task.answer_dir and return None
```

```bash
python -m concordia agent-bench --agent mypackage.myagent:MyAgent
```

An agent that raises an error is reported as a failed run. It never stops the other agents.

### Any outside agent (Claude Code, other tools)

An agent with its own tools can write code and handle the full month. Write the task to a folder **outside this
repository**, open the agent in that folder only, then grade what it wrote:

```bash
python -m concordia agent-bench --task-only --size full --out ~/bench     # writes ~/bench/outside-task
# open the agent in ~/bench/outside-task: it reads TASK.md and writes its answer into answer/
python -m concordia agent-bench --grade ~/bench/outside-task
```

On Windows, use a folder such as `--out "$env:USERPROFILE\bench"`. `--grade` writes its report to `graded/` inside
the `--out` folder. Its `differences.csv` shows the expected answers, so give every new attempt a new task folder
and keep the agent away from earlier reports.

A result only counts if the agent had no access to this repository or to another answer. The engine itself and every
earlier answer (`concordia-output/agent-bench/engine/answer/` for the same size and seed) would give it away.
`TASK.md` says so too. `--task-only` refuses to overwrite a folder that already holds an answer.

### The Claude agent

`--agent claude` sends the brief, the lookup tables and every file in **one streaming request**, and reads the three
CSV files back from the reply. It uses only the Python standard library (`urllib`), so the repository still has no
dependencies.

- **Model:** `claude-opus-5-6` by default (`--model` to change it). **Effort:** `high` by default (`--effort low`
  to `max`). The reply is capped at 128,000 tokens.
- **The score belongs to the model you named.** Server-side fallbacks are deliberately left off, because a fallback
  would let another model answer.
- **No partial answers are graded.** A refusal, a reply cut off at the token cap, a stream error or an HTTP error
  is a failed run, and its reason is shown. The reply is still saved in `claude/reply.txt`.
- **Small month only.** The full month does not fit in one reply. Use an outside agent with its own tools for that.
- `claude/run.json` records the model that answered, the effort, the tokens the API reported and the time taken.
- **Data retention:** Claude Opus 5.6 needs your organisation's 30-day data retention. If your organisation uses
  zero data retention, run with `--model claude-opus-5-5`.

**The API key** is read only from the `ANTHROPIC_API_KEY` environment variable, in the window where you run the
command. It is used only in the request header. It is never printed, logged or saved to a file, and error messages
never contain it. The tests check this with a fake key.

Windows (PowerShell). Use a normal PowerShell window, not a terminal that an AI assistant can read:

```powershell
$env:ANTHROPIC_API_KEY = Read-Host "Paste your Anthropic API key"
python -m concordia agent-bench --agent claude
```

macOS / Linux:

```bash
read -rs ANTHROPIC_API_KEY && export ANTHROPIC_API_KEY
python -m concordia agent-bench --agent claude
```

The key lasts only as long as that window is open. Each run is billed to your Anthropic account by tokens, and the
report prints the tokens used. To compare Claude with the baselines in one table:

```bash
python -m concordia agent-bench --agent engine --agent naive --agent claude
```

## What you get

```text
concordia-output/agent-bench/
  summary.txt          everything printed on screen
  scores.csv           every score of every agent, one row per measure - opens in Excel
  task/                the folder the agents worked on
  <agent>/answer/      the agent's three CSV files, exactly as graded
  <agent>/report.txt   the agent's full report
  <agent>/differences.csv   every disagreement with the answer key: item, journal line or fee break
  claude/reply.txt, claude/run.json   (Claude only) the raw reply and the run details
```

Exit codes:

- `0`: every agent was graded, whatever its score.
- `1`: at least one agent failed to produce an answer.
- `2`: nothing ran, for example because the key is missing.

## Results

Only results from runs I did myself are published here, each with its date, model, effort, size and seed.

| Date | Agent / model | Effort | Size, seed | Exceptions | Items | Journals | Fee breaks | Controls |
|---|---|---|---|---|---|---|---|---|
| | | | | | | | | |

## Limits, stated plainly

- The answer key is the engine's reading of the rules in `TASK.md`. The brief is written to state every rule
  completely, but where an agent reads a rule differently, the engine's reading is what is scored. `differences.csv`
  shows exactly where.
- The data is synthetic: four fictional providers in one fictional month. That keeps the benchmark open and
  repeatable, and it is also its limit.
- One run is one sample. Compare agents on several seeds before drawing conclusions.
