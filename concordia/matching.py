"""The matching engine.

Provider by provider (and per company and currency), in three passes:
    1. by reference   - the platform's transaction id, sent back by the provider (rows sharing an id are compared as
                        a group, so a request + partial cancellation matches the amount actually paid)
    2. amount + date  - for providers that do not always return the reference (same amount, own day +-1)
    3. amount + time  - for providers that never return it (same amount, within N minutes, closest first)
Every leftover is then classified, so each one has an owner:
    in transit   - unmatched in the first / last days of the month: timing, sits on cash in transit
    ticket       - unmatched mid-month, or amounts differ: somebody must investigate
    flagged      - a reversal of an earlier period's request: kept and shown, no action expected
    file missing - the provider's file for that day has not arrived yet
"""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from .ledger import classify_reversals
from .model import ZERO, Kind, LedgerType, clock


@dataclass
class Item:
    provider: str
    entity: str
    currency: str
    status: str                     # matched | netted | amount_difference | ledger_only | provider_only
    method: str = ""                # reference | amount+date | amount+time
    ledger: list = field(default_factory=list)
    psp: list = field(default_factory=list)
    note: str = ""
    category: str = ""              # exceptions only: in transit | ticket | flagged | file missing

    @property
    def ledger_amount(self) -> Decimal:
        return sum((r.amount for r in self.ledger), ZERO)

    @property
    def provider_amount(self) -> Decimal:
        return sum((r.amount for r in self.psp), ZERO)

    @property
    def difference(self) -> Decimal:
        return self.ledger_amount - self.provider_amount

    @property
    def day(self) -> date:
        return min(r.day for r in self.ledger) if self.ledger else min(r.day for r in self.psp)

    @property
    def reference(self) -> str:
        if self.ledger:
            return self.ledger[0].ref
        return self.psp[0].ref or self.psp[0].provider_id

    @property
    def is_exception(self) -> bool:
        return self.status not in ("matched", "netted")


def reconcile(ledger_rows, provider_rows, rules, coverage, month) -> list[Item]:
    labels = classify_reversals(ledger_rows)
    ledger, psp = defaultdict(list), defaultdict(list)
    for r in ledger_rows:
        if r.provider:
            ledger[(r.provider, r.entity, r.currency)].append(r)
    for r in provider_rows:
        if r.kind is not Kind.SETTLEMENT:
            psp[(r.provider, r.entity, r.currency)].append(r)
    items = []
    for key in sorted(set(ledger) | set(psp)):
        items += match_one(key, ledger.get(key, []), psp.get(key, []), rules.providers[key[0]], labels,
                           rules.time_match_minutes)
    classify(items, rules, coverage, month)
    return items


def match_one(key, ledger, psp, provider, labels, minutes=10) -> list[Item]:
    name, entity, currency = key

    def item(status, method, ls, ps, note=""):
        return Item(name, entity, currency, status, method, list(ls), list(ps), note)

    by_ref_l, by_ref_p, no_ref_p = defaultdict(list), defaultdict(list), []
    for r in ledger:
        by_ref_l[r.ref].append(r)
    for r in psp:
        if r.ref:
            by_ref_p[r.ref].append(r)
        else:
            no_ref_p.append(r)

    items, left_l = [], []
    # Pass 1 - by reference
    for ref, ls in by_ref_l.items():
        ps = by_ref_p.pop(ref, None)
        total = sum((r.amount for r in ls), ZERO)
        label = labels.get(ref, "")
        if ps:
            if total == sum((r.amount for r in ps), ZERO):
                items.append(item("matched", "reference", ls, ps, label if label == "partial reversal" else ""))
            elif label == "netted":
                items.append(item("amount_difference", "reference", ls, ps,
                                  "cancelled on the platform but paid by the provider"))
            else:
                items.append(item("amount_difference", "reference", ls, ps, "amounts differ"))
        elif len(ls) > 1 and total == 0:
            manual = any(r.type is LedgerType.ADJUSTMENT for r in ls)
            items.append(item("netted", "", ls, [], "failed payout re-credited by hand" if manual
                              else label or "reversed on the platform"))
        else:
            left_l.extend(ls)
    left_p = no_ref_p + [r for ps in by_ref_p.values() for r in ps]

    # Pass 2 / 3 - for providers that do not (always) send the reference back
    if provider.fallback_match in ("amount_date", "amount_time"):
        pairs, left_l, left_p = _fallback(left_l, left_p, provider.fallback_match, minutes)
        method = provider.fallback_match.replace("_", "+")
        items += [item("matched", method, [l], [p]) for l, p in pairs]

    items += [item("ledger_only", "", [r], [], labels.get(r.ref, "")) for r in left_l]
    items += [item("provider_only", "", [], [r]) for r in left_p]
    return items


def _fallback(ledger, psp, mode, minutes):
    """Greedy, in time order: each ledger row takes the closest unmatched provider row with the same amount that
    passes the test (within N minutes, or own day +-1). Candidates are looked up by amount and then only inside a
    time window (binary search), so the cost grows with the number of rows, not with its square."""
    pool = defaultdict(list)                      # amount -> [(epoch seconds, order, row)], sorted by time
    for n, p in enumerate(sorted(psp, key=lambda r: r.ts)):
        pool[p.amount].append((p.ts.timestamp(), n, p))
    reach = minutes * 60 if mode == "amount_time" else 4 * 86400     # own day +-1 is always within 4 days
    pairs, rest = [], []
    for l in sorted(ledger, key=lambda r: r.ts):
        cands = pool.get(l.amount)
        best = best_gap = None
        if cands:
            t = l.ts.timestamp()
            j = bisect_left(cands, (t - reach,))
            while j < len(cands) and cands[j][0] <= t + reach:
                p = cands[j][2]
                gap = abs(cands[j][0] - t)
                if mode == "amount_time":
                    ok = gap <= minutes * 60
                else:
                    ok = abs((p.day - l.ts.astimezone(p.ts.tzinfo).date()).days) <= 1
                if ok and (best is None or gap < best_gap):
                    best, best_gap = j, gap
                j += 1
        if best is None:
            rest.append(l)
        else:
            pairs.append((l, cands.pop(best)[2]))
    return pairs, rest, [row for cands in pool.values() for _e, _n, row in cands]


def classify(items, rules, coverage, month) -> None:
    first, last = month
    edge = rules.month_edge_days
    for it in items:
        if not it.is_exception:
            continue
        if it.status == "ledger_only" and it.note.startswith("reversal of an earlier"):
            it.category = "flagged"
        elif it.status == "ledger_only" and coverage.get((it.provider, _provider_day(it, rules))) == "missing":
            it.category = "file missing"
        elif it.status == "amount_difference":
            it.category = "ticket"
        elif it.day.day <= edge or it.day > last - timedelta(days=edge):
            it.category = "in transit"
        else:
            it.category = "ticket"


def _provider_day(it: Item, rules) -> date:
    """The day the provider would show this platform row on (its own clock)."""
    return it.ledger[0].ts.astimezone(clock(rules.providers[it.provider].clock_offset)).date()
