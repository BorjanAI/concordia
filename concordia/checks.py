"""Controls. Each one proves a property of the output against an independent total - the evidence an auditor (or a
CFO) asks for before trusting automated journals."""
from __future__ import annotations

from collections import Counter, defaultdict
from dataclasses import dataclass
from decimal import Decimal

from .model import Kind


@dataclass
class Check:
    name: str
    passed: int
    total: int
    detail: str = ""

    @property
    def ok(self) -> bool:
        return self.passed == self.total


def _equal(a: dict, b: dict) -> tuple[int, int]:
    keys = set(a) | set(b)
    return sum(1 for k in keys if a.get(k, 0) == b.get(k, 0)), len(keys)


def run(res, poster=None, erp=None) -> list[Check]:
    out, js = [], res.journals
    out.append(Check("Every journal balances (debits = credits)", sum(1 for j in js if j.total == 0), len(js)))

    files, jp = defaultdict(Decimal), defaultdict(Decimal)
    for r in res.provider_rows:
        if r.kind is not Kind.SETTLEMENT:
            files[(r.provider, r.entity, r.currency, r.day, r.block)] += r.amount
    ledger, jw = defaultdict(Decimal), defaultdict(Decimal)
    for r in res.ledger:
        if r.provider:
            ledger[(r.provider, r.entity, r.currency, r.day, r.block)] += r.amount
    cit, items = defaultdict(Decimal), defaultdict(Decimal)
    for j in js:
        for l in j.lines:
            k = (j.provider, j.entity, j.currency, j.day, l.block)
            if l.kind == "provider":
                jp[k] += l.amount
            elif l.kind == "wallet":
                jw[k] -= l.amount
            elif l.kind == "cit":
                cit[(j.provider, j.entity, j.currency)] += l.amount
    for it in res.items:
        items[(it.provider, it.entity, it.currency)] += it.difference

    out.append(Check("Provider side of every journal = the provider's own file", *_equal(jp, files),
                     "per provider, company, currency, day and block"))
    out.append(Check("Wallet side of every journal = the platform ledger", *_equal(jw, ledger),
                     "per provider, company, currency, day and block"))
    out.append(Check("Cash in transit = the open reconciliation items", *_equal(cit, items),
                     "per provider, company and currency: every cent on cash in transit is a listed item"))

    reconciled = sum(len(i.ledger) for i in res.items)
    accounted = reconciled == len(res.ledger) and len(res.ledger) + len(res.other_adjustments) == len(res.ledger_all)
    out.append(Check("Every ledger row is accounted for", int(accounted), 1,
                     f"{reconciled:,} reconciled + {len(res.other_adjustments)} non-provider adjustments listed = "
                     f"{len(res.ledger_all):,} rows"))
    customer_rows = [r for r in res.provider_rows if r.kind is not Kind.SETTLEMENT]
    seen = sum(len(i.psp) for i in res.items)
    out.append(Check("Every provider row is accounted for", int(seen == len(customer_rows)), 1,
                     f"{seen:,} reconciled + {len(res.settlements)} treasury movements kept out = "
                     f"{len(res.provider_rows):,} rows"))

    if poster is not None and erp is not None and hasattr(erp, "balance"):
        received = Counter(p["key"] for p in erp.received)
        once = sum(1 for k, s in poster.state.items() if s["status"] == "imported" and received[k] == 1)
        out.append(Check("Every journal reached the ERP exactly once", once, len(poster.state),
                         f"{len(erp.received)} postings, none duplicated" if max(received.values(), default=0) <= 1
                         else "DUPLICATE POSTING"))
        erp_cit = erp.balance(res.rules.cash_in_transit_account)
        open_items = defaultdict(Decimal)
        for it in res.items:
            open_items[(it.entity, it.currency)] += it.difference
        out.append(Check("Cash in transit in the ERP = the open reconciliation items", *_equal(erp_cit, open_items),
                         "per company and currency, after posting"))
    return out
