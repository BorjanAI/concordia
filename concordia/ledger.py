"""The platform ledger (the customer-wallet side) and the rules that prepare it for reconciliation.

Rule 1 - a payment belongs to the provider named on it.
Rule 2 - adjustments carry no provider: "PAYIN:<provider>" / "PAYOUT:<provider>" reasons are that
         provider's money and join its reconciliation; every other adjustment (loyalty credits, fees, goodwill) is not
         provider money - it is listed separately so nothing is lost, never silently dropped.
Rule 3 - a withdrawal request and its cancellation / rejection with the same id and the exact opposite amount net to
         zero; a reversal whose request is not in the period, or that does not net exactly, is kept and flagged.
"""
from __future__ import annotations

import csv
import re
from dataclasses import replace
from datetime import datetime

from .model import REVERSALS, LedgerTxn, LedgerType, money

FIELDS = ["row_id", "created_at", "type", "provider", "entity", "currency", "amount", "ref", "reason"]


def read_ledger(path) -> list[LedgerTxn]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        return [LedgerTxn(row_id=r["row_id"], type=LedgerType(r["type"]), provider=r["provider"] or None,
                          entity=r["entity"], currency=r["currency"], ts=datetime.fromisoformat(r["created_at"]),
                          amount=money(r["amount"]), ref=r["ref"], reason=r["reason"])
                for r in csv.DictReader(fh)]


def _norm(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text.lower())


def attribute_adjustments(rows, rules) -> tuple[list[LedgerTxn], list[LedgerTxn]]:
    """Rule 2. Returns (rows to reconcile, adjustments that are not provider money)."""
    names = {_norm(alias): p.name for p in rules.providers.values() for alias in (p.name, *p.aliases)}
    kept, other = [], []
    for r in rows:
        if r.type is not LedgerType.ADJUSTMENT:
            kept.append(r)
            continue
        m = re.match(r"^\s*(payin|payout)\s*:\s*(.+?)\s*$", r.reason, re.I)
        provider = names.get(_norm(m.group(2))) if m else None
        if provider:
            kept.append(replace(r, provider=provider))
        else:
            other.append(r)
    return kept, other


def classify_reversals(rows) -> dict[str, str]:
    """Rule 3. {reference: 'netted' | 'partial reversal' | 'reversal of an earlier period's request'}."""
    requests = {r.ref: r for r in rows if r.type is LedgerType.PAYOUT_REQUESTED}
    labels = {}
    for r in rows:
        if r.type in REVERSALS:
            request = requests.get(r.ref)
            if request is None:
                labels[r.ref] = "reversal of an earlier period's request"
            elif request.amount + r.amount == 0:
                labels[r.ref] = "netted"
            else:
                labels[r.ref] = "partial reversal"
    return labels
