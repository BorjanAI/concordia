"""E-wallet: a daily CSV statement sent by e-mail the next morning.

Quirks handled: a title line above the header; the file dated D+1 holds day D; day-first dates with dots; signed
amounts; the platform's reference is embedded in the merchant reference ("M-" + reference); wallet funding by the
company is in the same file (a treasury movement, kept out of the customer reconciliation); failed rows are skipped.
"""
from __future__ import annotations

import csv
from datetime import datetime, timedelta, timezone

from ..model import Kind, ProviderTxn, money
from ._util import date_in_name

NAME = "Quill Wallet"
TITLE = "QUILL WALLET | DAILY STATEMENT"
KINDS = {"CUSTOMER_LOAD": Kind.DEPOSIT, "CUSTOMER_PAYOUT": Kind.WITHDRAWAL, "MERCHANT_FUNDING": Kind.SETTLEMENT}


def matches(path, head: str) -> bool:
    return path.suffix.lower() == ".csv" and head.startswith(TITLE)


def file_day(path):
    d = date_in_name(path)
    return d - timedelta(days=1) if d else None        # sent the next morning


def read(path, rules) -> list[ProviderTxn]:
    with open(path, newline="", encoding="utf-8-sig") as fh:
        lines = list(csv.reader(fh))
    header, rows = lines[1], []
    for values in lines[2:]:
        r = dict(zip(header, values))
        if not r.get("Entry") or r["State"] != "SETTLED":
            continue
        merchant_ref = r["Merchant Ref"].strip()
        rows.append(ProviderTxn(
            provider=NAME, account=r["Wallet"], currency=r["Ccy"],
            ts=datetime.strptime(r["Booked (UTC)"], "%d.%m.%Y %H:%M:%S").replace(tzinfo=timezone.utc),
            kind=KINDS[r["Entry Type"]], amount=money(r["Gross"]), fee=money(r["Charge"] or 0),
            ref=merchant_ref[2:] if merchant_ref.startswith("M-") else None, provider_id=r["Entry"],
            source_file=path.name))
    return rows
