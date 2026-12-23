"""The answer format: three CSV files (items, journals, fee issues).

Reading never crashes on a bad answer: every line that cannot be read is skipped and recorded as a format error,
which the grader counts. The same reader is used for every agent - the engine's own answer included - so a perfect
engine score proves the format and the grader round-trip, not that the engine is independently right.
"""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ..model import money

ITEM_FIELDS = ["status", "category", "ledger_rows", "provider_rows"]
JOURNAL_FIELDS = ["provider", "entity", "currency", "day", "status", "block", "kind", "account", "amount"]
FEE_FIELDS = ["provider_row", "note"]
FILES = {"items": ITEM_FIELDS, "journals": JOURNAL_FIELDS, "fee_issues": FEE_FIELDS}

STATUSES = ("matched", "netted", "amount_difference", "ledger_only", "provider_only", "other_adjustment")
NO_CATEGORY = ("matched", "netted", "other_adjustment")
CATEGORIES = ("in transit", "ticket", "flagged", "file missing")
JOURNAL_STATUSES = ("ready", "held")
BLOCKS = ("deposit", "withdrawal")
KINDS = ("provider", "wallet", "cit", "fee", "fee_provider")


@dataclass(frozen=True)
class ItemRow:
    status: str
    category: str
    ledger: tuple = ()             # ledger row ids
    provider: tuple = ()           # provider ids


@dataclass(frozen=True)
class JournalLine:
    provider: str
    entity: str
    currency: str
    day: date
    status: str
    block: str
    kind: str
    account: str
    amount: Decimal

    @property
    def journal(self) -> tuple:
        return (self.provider, self.entity, self.currency, self.day)


@dataclass
class Answer:
    items: list = field(default_factory=list)
    journal_lines: list = field(default_factory=list)
    fee_rows: list = field(default_factory=list)
    errors: list = field(default_factory=list)       # format problems found while reading

    # ------------------------------------------------------------------ writing
    def csv_text(self) -> dict:
        out = {}
        for name, header in FILES.items():
            buf = io.StringIO()
            w = csv.writer(buf, lineterminator="\n")
            w.writerow(header)
            if name == "items":
                w.writerows([i.status, i.category, ";".join(i.ledger), ";".join(i.provider)] for i in self.items)
            elif name == "journals":
                w.writerows([l.provider, l.entity, l.currency, l.day.isoformat(), l.status, l.block, l.kind,
                             l.account, l.amount] for l in self.journal_lines)
            else:
                w.writerows([r, ""] for r in self.fee_rows)
            out[name] = buf.getvalue()
        return out

    def write(self, folder) -> None:
        folder = Path(folder)
        folder.mkdir(parents=True, exist_ok=True)
        for name, text in self.csv_text().items():
            (folder / f"{name}.csv").write_text(text, encoding="utf-8")

    # ------------------------------------------------------------------ reading
    @classmethod
    def read(cls, folder) -> "Answer":
        """An answer written as files (by an agent working in a folder)."""
        folder, texts, errors = Path(folder), {}, []
        for name in FILES:
            path = folder / f"{name}.csv"
            try:
                data = path.read_bytes()
                # UTF-8 is expected; UTF-16 with a byte-order mark is what Windows PowerShell writes by default
                texts[name] = data.decode("utf-16" if data[:2] in (b"\xff\xfe", b"\xfe\xff") else "utf-8-sig")
            except FileNotFoundError:
                errors.append(f"{name}.csv: file not found in {folder}")
            except (OSError, UnicodeDecodeError) as exc:
                errors.append(f"{name}.csv: cannot be read as UTF-8 text ({type(exc).__name__})")
        return cls.parse(texts, errors)

    @classmethod
    def from_text(cls, text: str) -> "Answer":
        """An answer given as fenced code blocks in a model's reply."""
        return cls.parse(*fenced_blocks(text))

    @classmethod
    def parse(cls, texts: dict, errors: list | None = None) -> "Answer":
        ans = cls(errors=list(errors or []))
        for name, header in FILES.items():
            if name not in texts:
                continue
            try:
                rows = list(csv.reader(io.StringIO(texts[name].lstrip("\ufeff"))))
            except csv.Error as exc:                        # e.g. an unclosed quote that swallows the file
                ans.errors.append(f"{name}.csv: not readable as CSV ({exc})")
                continue
            rows = [r for r in rows if any(c.strip() for c in r)]
            if not rows:
                ans.errors.append(f"{name}.csv: empty - not even a header")
                continue
            head = [c.strip().lower() for c in rows[0]]
            missing = [c for c in header if c not in head and c != "note"]
            if missing:
                ans.errors.append(f"{name}.csv: header is missing {', '.join(missing)}")
                continue
            for n, values in enumerate(rows[1:], start=2):
                rec = {h: (values[i].strip() if i < len(values) else "") for i, h in enumerate(head)}
                problem = getattr(ans, f"_add_{name}")(rec)
                if problem:
                    ans.errors.append(f"{name}.csv line {n}: {problem}")
        return ans

    def _add_items(self, r: dict) -> str:
        status, category = r["status"].lower(), r["category"].lower()
        if status not in STATUSES:
            return f"unknown status '{r['status']}'"
        if status in NO_CATEGORY and category:
            return f"status {status} takes no category (got '{r['category']}')"
        if status not in NO_CATEGORY and category not in CATEGORIES:
            return f"unknown category '{r['category']}' for status {status}"
        ledger = tuple(x.strip() for x in r["ledger_rows"].split(";") if x.strip())
        provider = tuple(x.strip() for x in r["provider_rows"].split(";") if x.strip())
        if not ledger and not provider:
            return "an item with no rows"
        self.items.append(ItemRow(status, category, ledger, provider))
        return ""

    def _add_journals(self, r: dict) -> str:
        try:
            day = date.fromisoformat(r["day"])
        except ValueError:
            return f"day '{r['day']}' is not YYYY-MM-DD"
        try:
            amount = Decimal(r["amount"])
            if not amount.is_finite():
                raise InvalidOperation
            cents = money(amount)                           # fails for absurd sizes such as 1e30
        except (InvalidOperation, ValueError):
            return f"amount '{r['amount'][:40]}' is not a usable number"
        if amount != cents:
            return f"amount '{r['amount']}' has more than two decimals"
        status, block, kind = r["status"].lower(), r["block"].lower(), r["kind"].lower()
        for value, allowed, what in ((status, JOURNAL_STATUSES, "status"), (block, BLOCKS, "block"),
                                     (kind, KINDS, "kind")):
            if value not in allowed:
                return f"unknown {what} '{value}'"
        if not all(r[k] for k in ("provider", "entity", "currency", "account")):
            return "provider, entity, currency and account are required"
        self.journal_lines.append(JournalLine(r["provider"], r["entity"], r["currency"], day, status, block, kind,
                                              r["account"], money(amount)))
        return ""

    def _add_fee_issues(self, r: dict) -> str:
        if not r["provider_row"]:
            return "provider_row is empty"
        self.fee_rows.append(r["provider_row"])
        return ""


def fenced_blocks(text: str) -> tuple:
    """The ```items.csv / ```journals.csv / ```fee_issues.csv blocks of a reply, and what is wrong with them."""
    texts, errors = {}, []
    for name in FILES:
        blocks = re.findall(r"```[ \t]*" + name + r"\.csv[ \t]*\r?\n(.*?)```", text, re.S)
        if not blocks:
            errors.append(f"{name}.csv: no ```{name}.csv block in the reply")
            continue
        if len(blocks) > 1:
            errors.append(f"{name}.csv: {len(blocks)} blocks in the reply - the last one is used")
        texts[name] = blocks[-1]
    return texts, errors


def from_result(res) -> Answer:
    """The engine's own result, in the answer format."""
    items = [ItemRow(i.status, i.category, tuple(r.row_id for r in i.ledger), tuple(r.provider_id for r in i.psp))
             for i in res.items]
    items += [ItemRow("other_adjustment", "", (r.row_id,)) for r in res.other_adjustments]
    lines = [JournalLine(j.provider, j.entity, j.currency, j.day, j.status, l.block, l.kind, l.account, l.amount)
             for j in res.journals for l in j.lines]
    return Answer(items, lines, [f.provider_id for f in res.fee_issues])
