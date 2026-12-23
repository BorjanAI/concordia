"""Prepaid vouchers: a semicolon text file per local business day, weekdays only.

Quirks handled: decimal commas; day-first dates; local time with no offset in the file (the provider's clock comes
from providers.csv); no merchant account column (one account per currency); no platform reference at all - these
rows are matched on amount + time.
"""
from __future__ import annotations

from datetime import datetime

from ..model import Kind, ProviderTxn, clock, money
from ._util import date_in_name

NAME = "Tally Vouchers"
HEADER = "DATE;TIME;TERMINAL;SERIAL;AMOUNT;CUR;COMMISSION"


def matches(path, head: str) -> bool:
    return head.startswith(HEADER)


def file_day(path):
    return date_in_name(path)


def read(path, rules) -> list[ProviderTxn]:
    tz = clock(rules.providers[NAME].clock_offset)
    account = {a.currency: a.account_id for a in rules.accounts.values() if a.provider == NAME}
    rows = []
    for line in path.read_text(encoding="utf-8").splitlines()[1:]:
        if not line.strip():
            continue
        day, time, _terminal, serial, amount, currency, commission = line.split(";")
        rows.append(ProviderTxn(
            provider=NAME, account=account[currency], currency=currency,
            ts=datetime.strptime(f"{day} {time}", "%d/%m/%Y %H:%M:%S").replace(tzinfo=tz), kind=Kind.DEPOSIT,
            amount=money(amount.replace(",", ".")), fee=-money(commission.replace(",", ".")), ref=None,
            provider_id=serial, source_file=path.name))
    return rows
