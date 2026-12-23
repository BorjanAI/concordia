"""Fee check: every fee the provider took is compared with the contracted fee schedule (fee_schedule.csv).

A fee that does not follow the schedule is listed - an unannounced surcharge, a rate change, a missing rule -
instead of being discovered months later on the invoice.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal

from .model import Kind, money


@dataclass
class FeeIssue:
    provider: str
    entity: str
    currency: str
    day: date
    provider_id: str
    reference: str
    amount: Decimal
    fee: Decimal
    expected: Decimal | None
    note: str

    @property
    def difference(self) -> Decimal:
        return self.fee - (self.expected or 0)


def expected_fee(rules, provider: str, kind: str, currency: str, amount: Decimal) -> Decimal | None:
    rule = rules.fee_rule(provider, kind, currency)
    if rule is None:
        return None
    return -money(abs(amount) * rule.pct / Decimal(100) + rule.fixed)


def check(rows, rules) -> tuple[int, list[FeeIssue]]:
    checked, issues = 0, []
    for r in rows:
        if r.kind is Kind.SETTLEMENT:
            continue
        expected = expected_fee(rules, r.provider, r.kind.value, r.currency, r.amount)
        if expected is None:
            issues.append(FeeIssue(r.provider, r.entity, r.currency, r.day, r.provider_id, r.ref or "", r.amount,
                                   r.fee, None, "no fee rule for this provider / kind / currency"))
            continue
        checked += 1
        if abs(r.fee - expected) > rules.fee_tolerance:
            issues.append(FeeIssue(r.provider, r.entity, r.currency, r.day, r.provider_id, r.ref or "", r.amount,
                                   r.fee, expected, "fee not per the fee schedule"))
    return checked, issues
