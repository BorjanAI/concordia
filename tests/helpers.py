from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from concordia.model import Kind, LedgerTxn, LedgerType, ProviderTxn, clock, money
from concordia.rules import load_rules

RULES = load_rules()
PLATFORM = clock(1)
UTC = clock(0)


def led(ref, amount, ts, typ=LedgerType.DEPOSIT, provider="Cardinal Pay", entity="ENT-A", currency="EUR", reason=""):
    return LedgerTxn(f"L-{ref}-{typ.value}", typ, provider, entity, currency, ts, money(amount), ref, reason)


def psp(ref, amount, ts, kind=None, provider="Cardinal Pay", entity="ENT-A", currency="EUR", fee="0", pid=None,
        account="CP-EUR-001"):
    amount = money(amount)
    kind = kind or (Kind.DEPOSIT if amount > 0 else Kind.WITHDRAWAL)
    return ProviderTxn(provider, account, currency, ts, kind, amount, money(fee), ref, pid or f"P-{ref}-{amount}",
                       "test", entity)


def t(day, hh=12, mm=0, tz=PLATFORM):
    return datetime(2025, 3, day, hh, mm, tzinfo=tz)


D = Decimal
