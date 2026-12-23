"""One run: read everything, reconcile, check fees, build journals.

Folders in, a Result out. The run is repeatable: running it again on the same files gives the same journals (same
fingerprints), which is what makes posting safe to repeat.
"""
from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path

from . import fees, journal, matching
from .adapters import LoadResult, load_folders
from .ledger import attribute_adjustments, read_ledger
from .model import Kind
from .rules import Rules, load_rules


@dataclass
class Result:
    rules: Rules
    first: date
    last: date
    ledger_all: list
    ledger: list                  # provider payments (incl. attributed adjustments)
    other_adjustments: list       # not provider money: listed, not reconciled
    load: LoadResult
    coverage: dict                # (provider, day) -> file | missing | not expected
    items: list
    fees_checked: int
    fee_issues: list
    journals: list

    @property
    def provider_rows(self) -> list:
        return self.load.rows

    @property
    def days(self) -> list[date]:
        return [self.first + timedelta(days=i) for i in range((self.last - self.first).days + 1)]

    @property
    def exceptions(self) -> list:
        return [i for i in self.items if i.is_exception]

    @property
    def settlements(self) -> list:
        return [r for r in self.load.rows if r.kind is Kind.SETTLEMENT]


def build_coverage(files, rules, first: date, last: date) -> dict:
    present = {(f.provider, f.day) for f in files if f.day}
    coverage = {}
    for provider in rules.providers.values():
        d = first
        while d <= last:
            expected = provider.publishes_weekends or d.weekday() < 5
            coverage[(provider.name, d)] = ("file" if (provider.name, d) in present
                                            else "missing" if expected else "not expected")
            d += timedelta(days=1)
    return coverage


def run(folders, rules: Rules | None = None) -> Result:
    rules = rules or load_rules()
    folders = [Path(f) for f in folders]
    ledger_files = sorted(p for f in folders for p in f.rglob("platform_ledger_*.csv"))
    if not ledger_files:
        raise SystemExit("No platform ledger (platform_ledger_*.csv) found in " + ", ".join(map(str, folders)))
    ledger_all = [r for p in ledger_files for r in read_ledger(p)]
    ledger, other = attribute_adjustments(ledger_all, rules)
    load = load_folders(folders, rules)

    first = min(r.day for r in ledger_all).replace(day=1)
    last = first.replace(day=calendar.monthrange(first.year, first.month)[1])
    coverage = build_coverage(load.files, rules, first, last)

    items = matching.reconcile(ledger, load.rows, rules, coverage, (first, last))
    checked, issues = fees.check(load.rows, rules)
    journals = journal.build(ledger, load.rows, coverage, rules)
    return Result(rules, first, last, ledger_all, ledger, other, load, coverage, items, checked, issues, journals)
