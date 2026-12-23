"""Open banking: one JSON document per merchant account and day, pulled from an API.

Quirks handled: credit / debit direction instead of signs; local time with its offset; payouts do not always carry
the platform's reference (those are matched on amount + date); the daily sweep to the bank is a treasury movement.
"""
from __future__ import annotations

import json
from datetime import datetime

from ..model import Kind, ProviderTxn, money
from ._util import date_in_name

NAME = "Lumen Open Banking"
KINDS = {"PAYMENT": Kind.DEPOSIT, "PAYOUT": Kind.WITHDRAWAL, "SWEEP": Kind.SETTLEMENT}


def matches(path, head: str) -> bool:
    return path.suffix.lower() == ".json" and f'"provider": "{NAME}"' in head


def file_day(path):
    return date_in_name(path)


def read(path, rules) -> list[ProviderTxn]:
    doc = json.loads(path.read_text(encoding="utf-8"))
    rows = []
    for t in doc["transactions"]:
        amount = money(t["amount"])
        rows.append(ProviderTxn(
            provider=NAME, account=doc["account"], currency=t["currency"], ts=datetime.fromisoformat(t["booked_at"]),
            kind=KINDS[t["category"]], amount=amount if t["direction"] == "CREDIT" else -amount,
            fee=-money(t.get("fee") or 0), ref=t.get("end_to_end_id") or None, provider_id=t["id"],
            source_file=path.name))
    return rows
