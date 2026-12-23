# How I built it with AI: a playbook for finance people

I'm a finance team lead with no coding background. Concordia is about 10,000 lines of production Python, and I didn't
type them: [Claude Code](https://claude.com/claude-code) did. What I did is what made it work. Here it is, so you can
do the same.

## 1. Write the world down before any code

Before a single line of code, I wrote:

- **A standing-instructions file** for the AI: who the users are, what the program must do, the build order, the
  folder map, and the rules that must never be broken.
- **Mapping tables** as plain CSV files: every provider account with its company, currency and GL account; the
  entities; the chart of accounts; fee rates; each provider's quirks. When a cell was unknown it said *confirm*, and
  the AI was told to ask rather than guess.
- **The business rules, in sentences.** For example: *"A cancellation with the same id and the exact opposite amount
  as its request nets to zero. If the request is not in the month, keep it and flag it."*

The AI is very good at turning precise sentences into code. Most of my job was making the sentences precise.

## 2. Keep a decision log

Every decision went into a running log with its date: what was decided, why, and what it replaced. The AI reads the
log at the start of every session, so the context survives. It is also the best documentation the project has.

## 3. Pilot small, compare with reality

The first milestone was **two providers, one month**, compared with what had actually been posted by hand. That
comparison exposed most of the rules nobody had written down: clocks, cancellations, adjustments, file
quirks. Only then did we widen to all providers.

## 4. Guardrails I would insist on again

- **The AI never touches live data in a test.** Tests run on copies of the database, with output folders pointed away
  from the team's shared folders.
- **The AI never posts to the ERP.** Posting was tested against a fake ERP running on the laptop. Live posting is
  always a person pressing Import. Scheduled posting exists too, but it posts only when every control on the journals passes.
- **No credentials in prompts, code or files.** The ERP login lives in the operating system's credential store, and
  the program reads it at run time.
- **Independent proof.** Before go-live, the journals were checked against the raw provider files using separate
  scripts that did not use Concordia's own file readers.
- **A second opinion.** A second, stronger AI model reviewed the approach before changes to the matching rules or
  the fee logic, when the same error happened twice, and before a stage was declared done. It caught real
  problems, including a speed shortcut for reading spreadsheets that silently dropped rows from some files.

## 5. Speak plainly, demand evidence

I asked for short, plain-English answers and for evidence, not reassurance: "show me the number in the file and the
number in the journal". When something failed, I asked what failed, why, and what the fix was, in one paragraph.

## 6. What didn't work at first

- **Trusting a summary over a source.** Early checks compared the program's output with itself. Real checks compare
  it with the provider's own file.
- **One calendar for everyone.** Using the platform's day for every provider made one side of each journal impossible
  to prove. Each provider now runs on its own clock (the *own-day rule*).
- **Fast but fragile shortcuts.** A shortcut that made large spreadsheets load faster also cut off rows in some
  files. Review caught it, and every reader was re-tested on its newest real files before the fix went live.

## What this means

You don't need to become a developer to build serious finance software. You need to know your process precisely,
write it down, insist on proof, and keep the irreversible steps in human hands. The AI does the typing.
