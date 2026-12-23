"""Journal builder: one balanced journal per provider, company, currency and day.

The two sides of every journal are each tied to a source, so both can be proven:
    provider side (clearing account)   = the rows of the provider's own file for that day, on the provider's clock
    wallet side   (customer liability)   = the platform ledger for that day, on the platform's clock
    cash in transit                    = the difference between the two - explained by the reconciliation items
Fees go from the clearing account to the fee expense accounts. Treasury movements (sweeps, top-ups) are not customer
money and are booked by treasury, not here.

A journal is HELD (never sent) while the provider's file for that day is missing: its provider side would be empty.
"""
from __future__ import annotations

import hashlib
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

from .model import ZERO, Kind


@dataclass(frozen=True)
class Line:
    account: str
    amount: Decimal               # + debit, - credit
    text: str
    kind: str                     # provider | wallet | cit | fee | fee_provider
    block: str                    # deposit | withdrawal


@dataclass
class Journal:
    provider: str
    entity: str
    currency: str
    day: date
    lines: list = field(default_factory=list)
    status: str = "ready"         # ready | held
    hold_reason: str = ""

    @property
    def key(self) -> str:
        return f"{self.provider}|{self.entity}|{self.currency}|{self.day.isoformat()}"

    @property
    def title(self) -> str:
        return f"{self.provider} {self.entity} {self.currency} {self.day:%d %b %Y}"

    @property
    def total(self) -> Decimal:
        return sum((l.amount for l in self.lines), ZERO)

    @property
    def fingerprint(self) -> str:
        """Changes whenever any line changes: how the poster knows a journal already in the ERP is out of date."""
        text = "\n".join(sorted(f"{l.account}|{l.amount}|{l.text}" for l in self.lines))
        return hashlib.sha256(text.encode()).hexdigest()[:16]


def build(ledger_rows, provider_rows, coverage, rules) -> list[Journal]:
    wallet, psp, fees = defaultdict(Decimal), defaultdict(Decimal), defaultdict(Decimal)
    for r in ledger_rows:
        if r.provider:
            wallet[(r.provider, r.entity, r.currency, r.day, r.block)] += r.amount
    for r in provider_rows:
        if r.kind is Kind.SETTLEMENT:
            continue
        psp[(r.provider, r.entity, r.currency, r.day, r.block)] += r.amount
        fees[(r.provider, r.entity, r.currency, r.day, r.block)] += r.fee

    cit = rules.cash_in_transit_account
    fee_account = {"deposit": rules.deposit_fee_account, "withdrawal": rules.withdrawal_fee_account}
    journals = []
    for provider, entity, currency, day in sorted({k[:4] for k in (*wallet, *psp)}):
        clearing = rules.account_for(provider, entity, currency).clearing_account
        lines = []
        for block in ("deposit", "withdrawal"):
            k = (provider, entity, currency, day, block)
            w, p, f = wallet.get(k, ZERO), psp.get(k, ZERO), fees.get(k, ZERO)
            label = f"{provider} {block}s {day:%d%b%y}"
            candidates = [Line(clearing, p, f"{label} - provider file", "provider", block),
                          Line(rules.wallet_account, -w, f"{label} - customer wallets", "wallet", block),
                          Line(cit, w - p, f"{label} - cash in transit", "cit", block),
                          Line(fee_account[block], -f, f"{label} - fees", "fee", block),
                          Line(clearing, f, f"{label} - fees", "fee_provider", block)]
            lines += [l for l in candidates if l.amount != 0]
        journal = Journal(provider, entity, currency, day, lines)
        if coverage.get((provider, day)) == "missing":
            journal.status, journal.hold_reason = "held", "provider file for this day has not arrived"
        journals.append(journal)
    return journals
