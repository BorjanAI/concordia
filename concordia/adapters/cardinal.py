"""Card acquirer: one CSV per UTC day for all merchant accounts.

Quirks handled: amounts are unsigned with a type column (SALE / PAYOUT / SETTLEMENT), fees are positive, declined
attempts are in the file too (skipped), timestamps end in "Z".
"""
from __future__ import annotations

import csv
from datetime import datetime

from ..model import Kind, ProviderTxn, money
from ._util import date_in_name

NAME = "Cardinal Pay"
HEADER = "txn_id,merchant_account,created_utc,type,amount,currency,fee,order_ref,status"
KINDS = {"SALE": Kind.DEPOSIT, "PAYOUT": Kind.WITHDRAWAL, "SETTLEMENT": Kind.SETTLEMENT}


def matches(path, head: str) -> bool:
    return path.suffix.lower() == ".csv" and head.startswith(HEADER)


def file_day(path):
    return date_in_name(path)


def read(path, rules) -> list[ProviderTxn]:
    rows = []
    with open(path, newline="", encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            if r["status"] != "APPROVED":
                continue
            kind = KINDS[r["type"]]
            amount = money(r["amount"])
            rows.append(ProviderTxn(
                provider=NAME, account=r["merchant_account"], currency=r["currency"],
                ts=datetime.fromisoformat(r["created_utc"].replace("Z", "+00:00")), kind=kind,
                amount=amount if kind is Kind.DEPOSIT else -amount, fee=-money(r["fee"] or 0),
                ref=r["order_ref"] or None, provider_id=r["txn_id"], source_file=path.name))
    return rows
