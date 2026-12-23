"""The grader: an agent's answer against the answer key.

Two kinds of evidence, kept apart:
  * item by item - every reconciliation item, journal line and fee break compared with the engine's own answer;
  * the controls - the six controls in checks.py, run on the agent's items and journals against totals taken from
    the source files (read by the engine's file readers). These prove the answer is internally consistent and ties
    to the files, whoever produced it.

checks.py compares counts and totals, which an answer can satisfy by accident (an empty answer "balances", a
duplicated row can hide a missing one). So the grader cleans the answer first - unknown, duplicated and treasury
rows are taken out and reported - and a control with nothing to check counts as failed.
"""
from __future__ import annotations

import dataclasses
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from decimal import Decimal

from .. import checks
from ..journal import Journal, Line
from ..matching import Item
from ..model import ZERO, Kind
from .answer import Answer

CATEGORY_ORDER = ["matched", "netted", "other adjustment", "in transit", "ticket", "flagged", "file missing"]
EXCEPTIONS = ("in transit", "ticket", "flagged", "file missing")


def label(status: str, category: str) -> str:
    """The category an item is scored under."""
    return category or {"other_adjustment": "other adjustment"}.get(status, status)


def describe(status: str, category: str) -> str:
    return f"{status} / {category}" if category else status


@dataclass
class CategoryScore:
    name: str
    expected: int = 0
    right: int = 0
    wrong: int = 0                  # same rows, different status or category
    missed: int = 0                 # these rows were not grouped like this in the answer


@dataclass
class Control:
    name: str
    passed: int
    total: int

    @property
    def ok(self) -> bool:
        return self.total > 0 and self.passed == self.total


@dataclass
class Grade:
    agent: str
    categories: dict = field(default_factory=dict)      # name -> CategoryScore
    extra_items: int = 0                                # groupings that are not in the answer key
    journals_expected: int = 0
    journals_right: int = 0
    journals_wrong: int = 0
    journals_missing: int = 0
    journals_extra: int = 0
    journal_status_wrong: int = 0
    cents_off: dict = field(default_factory=dict)       # currency -> total absolute difference over journal lines
    fees_expected: int = 0
    fees_found: int = 0
    fees_false: int = 0
    rows: dict = field(default_factory=dict)            # row problems: missing / duplicated / unknown / treasury
    format_errors: list = field(default_factory=list)
    controls: list = field(default_factory=list)
    differences: list = field(default_factory=list)     # one dict per disagreement, for differences.csv

    def total(self, names=None) -> tuple:
        cats = [c for n, c in self.categories.items() if names is None or n in names]
        return sum(c.right for c in cats), sum(c.expected for c in cats)

    @property
    def exceptions(self) -> tuple:
        return self.total(EXCEPTIONS)

    @property
    def items(self) -> tuple:
        return self.total()

    @property
    def controls_passed(self) -> int:
        return sum(c.ok for c in self.controls)

    @property
    def row_problems(self) -> int:
        return sum(self.rows.values())

    @property
    def perfect(self) -> bool:
        right, expected = self.items
        return (right == expected and self.extra_items == 0 and self.journals_right == self.journals_expected
                and self.journals_extra == 0 and not any(self.cents_off.values())
                and self.fees_found == self.fees_expected and self.fees_false == 0 and self.row_problems == 0
                and not self.format_errors and self.controls_passed == len(self.controls))


def _key(ledger_ids, provider_ids) -> tuple:
    return frozenset(ledger_ids), frozenset(provider_ids)


def grade(answer: Answer, truth, agent: str = "") -> Grade:
    g = Grade(agent, format_errors=list(answer.errors))
    _grade_items(g, answer, truth)
    graded = _graded_result(g, answer, truth)
    _grade_journals(g, answer, truth)
    _grade_fees(g, answer, truth)
    g.controls = [Control(c.name, c.passed, c.total) for c in checks.run(graded)]
    return g


# ---------------------------------------------------------------------- items
def _grade_items(g: Grade, answer: Answer, truth) -> None:
    expected = {}
    for it in truth.items:
        expected[_key((r.row_id for r in it.ledger), (r.provider_id for r in it.psp))] = (it.status, it.category)
    for r in truth.other_adjustments:
        expected[_key([r.row_id], [])] = ("other_adjustment", "")
    given = {}
    for row in answer.items:
        key = _key(row.ledger, row.provider)
        if key in given:
            g.format_errors.append(f"items.csv: the same rows are listed twice ({'; '.join(sorted(key[0] | key[1]))})")
            continue
        given[key] = (row.status, row.category)

    g.categories = {name: CategoryScore(name) for name in CATEGORY_ORDER}
    for key, (status, category) in expected.items():
        score = g.categories[label(status, category)]
        score.expected += 1
        got = given.get(key)
        if got == (status, category):
            score.right += 1
            continue
        if got is None:
            score.missed += 1
        else:
            score.wrong += 1
        g.differences.append({"what": "item", "category": label(status, category),
                              "expected": describe(status, category),
                              "agent": describe(*got) if got else "not grouped like this",
                              "ledger_rows": ";".join(sorted(key[0])), "provider_rows": ";".join(sorted(key[1]))})
    for key, got in given.items():
        if key not in expected:
            g.extra_items += 1
            g.differences.append({"what": "item", "category": "extra", "expected": "not in the answer key",
                                  "agent": describe(*got), "ledger_rows": ";".join(sorted(key[0])),
                                  "provider_rows": ";".join(sorted(key[1]))})
    g.categories = {n: c for n, c in g.categories.items() if c.expected or n in EXCEPTIONS or n == "matched"}


def _graded_result(g: Grade, answer: Answer, truth):
    """The answer key's own rows, grouped the way the agent grouped them - the input for checks.py."""
    ledger = {r.row_id: r for r in (*truth.ledger, *truth.other_adjustments)}
    provider = {r.provider_id: r for r in truth.provider_rows}
    problems = Counter()
    seen_l, seen_p, items, other = set(), set(), [], []
    for row in answer.items:
        ls, ps = [], []
        for rid in row.ledger:
            if rid not in ledger:
                problems["ledger rows unknown"] += 1
            elif rid in seen_l:
                problems["ledger rows duplicated"] += 1
            else:
                seen_l.add(rid)
                ls.append(ledger[rid])
        for pid in row.provider:
            if pid not in provider:
                problems["provider rows unknown"] += 1
            elif provider[pid].kind is Kind.SETTLEMENT:
                problems["treasury movements included"] += 1
            elif pid in seen_p:
                problems["provider rows duplicated"] += 1
            elif row.status == "other_adjustment":
                problems["provider rows in an other adjustment"] += 1
            else:
                seen_p.add(pid)
                ps.append(provider[pid])
        if row.status == "other_adjustment":
            other += ls
        elif ls or ps:
            first = (ls or ps)[0]
            items.append(Item(first.provider, first.entity, first.currency, row.status, "", ls, ps, "", row.category))
    problems["ledger rows missing"] = len(set(ledger) - seen_l)
    problems["provider rows missing"] = sum(1 for r in truth.provider_rows
                                            if r.kind is not Kind.SETTLEMENT and r.provider_id not in seen_p)
    g.rows = {k: problems[k] for k in ("ledger rows missing", "ledger rows duplicated", "ledger rows unknown",
                                       "provider rows missing", "provider rows duplicated", "provider rows unknown",
                                       "treasury movements included", "provider rows in an other adjustment")}
    return dataclasses.replace(truth, items=items, other_adjustments=other, journals=_journals(answer))


# ---------------------------------------------------------------------- journals
def _journals(answer: Answer) -> list:
    journals = {}
    for l in answer.journal_lines:
        j = journals.setdefault(l.journal, Journal(*l.journal))
        j.lines.append(Line(l.account, l.amount, f"{l.provider} {l.block}s {l.day:%d%b%y} - {l.kind}", l.kind, l.block))
        if l.status == "held":
            j.status = "held"
    return list(journals.values())


def _lines(journals) -> dict:
    out = defaultdict(Decimal)
    for jkey, block, kind, account, amount in journals:
        out[(jkey, block, kind, account)] += amount
    return {k: v for k, v in out.items() if v != 0}


def _grade_journals(g: Grade, answer: Answer, truth) -> None:
    want = _lines((j.key, l.block, l.kind, l.account, l.amount) for j in truth.journals for l in j.lines)
    got = _lines(("|".join([l.provider, l.entity, l.currency, l.day.isoformat()]), l.block, l.kind, l.account,
                  l.amount) for l in answer.journal_lines)
    want_status = {j.key: j.status for j in truth.journals if j.lines}
    got_status = defaultdict(set)
    for l in answer.journal_lines:
        got_status["|".join([l.provider, l.entity, l.currency, l.day.isoformat()])].add(l.status)
    for jkey, statuses in got_status.items():
        if len(statuses) > 1:
            g.format_errors.append(f"journals.csv: journal {jkey} has lines marked both ready and held")

    by_journal = defaultdict(set)
    for k in (*want, *got):
        by_journal[k[0]].add(k)
    cents = defaultdict(Decimal)
    g.journals_expected = len(want_status)
    for jkey in sorted(set(want_status) | set(got_status)):
        keys = by_journal.get(jkey, set())
        diffs = [(k, want.get(k, ZERO), got.get(k, ZERO)) for k in sorted(keys) if want.get(k, ZERO) != got.get(k, ZERO)]
        currency = jkey.split("|")[2]
        for k, w, a in diffs:
            cents[currency] += abs(a - w)
            g.differences.append({"what": "journal line", "journal": jkey, "block": k[1], "kind": k[2],
                                  "account": k[3], "expected_amount": w, "agent_amount": a, "difference": a - w})
        if jkey not in want_status:
            g.journals_extra += 1
            continue
        if jkey not in got_status:
            g.journals_missing += 1
            continue
        status_ok = got_status[jkey] == {want_status[jkey]}
        g.journal_status_wrong += not status_ok
        if diffs or not status_ok:
            g.journals_wrong += 1
            if not status_ok:
                g.differences.append({"what": "journal status", "journal": jkey, "expected": want_status[jkey],
                                      "agent": "/".join(sorted(got_status[jkey]))})
        else:
            g.journals_right += 1
    currencies = sorted({j.currency for j in truth.journals})
    g.cents_off = {c: cents.get(c, ZERO) for c in currencies} | {c: v for c, v in cents.items() if c not in currencies}


# ---------------------------------------------------------------------- fees
def _grade_fees(g: Grade, answer: Answer, truth) -> None:
    want = {f.provider_id for f in truth.fee_issues}
    got = set(answer.fee_rows)
    g.fees_expected, g.fees_found, g.fees_false = len(want), len(want & got), len(got - want)
    for pid in sorted(want - got):
        g.differences.append({"what": "fee break", "category": "missed", "provider_rows": pid})
    for pid in sorted(got - want):
        g.differences.append({"what": "fee break", "category": "false alarm", "provider_rows": pid})


DIFFERENCE_HEADER = ["what", "category", "expected", "agent", "ledger_rows", "provider_rows", "journal", "block",
                     "kind", "account", "expected_amount", "agent_amount", "difference"]
