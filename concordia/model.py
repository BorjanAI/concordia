"""The common layout.

Every provider file, whatever its format, becomes a list of ProviderTxn. The platform's own ledger becomes a list of
LedgerTxn. Everything downstream (matching, fee checks, journals, posting) only knows these two shapes - which is why
adding a new provider means writing one small reader and nothing else.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import ROUND_HALF_UP, Decimal
from enum import Enum

ZERO = Decimal("0.00")
CENT = Decimal("0.01")


def money(value) -> Decimal:
    """Money is always an exact Decimal rounded to the cent - never a float."""
    if isinstance(value, Decimal):
        amount = value
    else:
        text = str(value).strip().replace(" ", "")
        amount = Decimal(text) if text else Decimal(0)
    return amount.quantize(CENT, rounding=ROUND_HALF_UP)


def clock(utc_offset_hours: float) -> timezone:
    """A provider's (or the platform's) clock, as a fixed offset from UTC."""
    return timezone(timedelta(hours=utc_offset_hours))


class Kind(str, Enum):
    DEPOSIT = "deposit"
    WITHDRAWAL = "withdrawal"
    SETTLEMENT = "settlement"     # treasury movement (sweep to the bank, wallet top-up) - not customer money


class LedgerType(str, Enum):
    DEPOSIT = "Deposit"
    PAYOUT_REQUESTED = "Payout requested"
    PAYOUT_CANCELLED = "Payout cancelled"
    PAYOUT_REJECTED = "Payout rejected"
    ADJUSTMENT = "Adjustment"


REVERSALS = (LedgerType.PAYOUT_CANCELLED, LedgerType.PAYOUT_REJECTED)


@dataclass(frozen=True, slots=True)
class ProviderTxn:
    """One row of a provider's file, in the common layout."""
    provider: str
    account: str              # merchant account / MID
    currency: str
    ts: datetime              # timezone-aware, on the provider's own clock (as printed in its file)
    kind: Kind
    amount: Decimal           # + received for the company, - paid out
    fee: Decimal              # taken by the provider: negative = cost
    ref: str | None           # the platform's transaction id, when the provider sends it back
    provider_id: str          # the provider's own id (unique per provider)
    source_file: str
    entity: str = ""          # filled in from the merchant-account lookup table

    @property
    def day(self) -> date:
        """The provider's own day: the date on the provider's own clock (the 'own-day rule')."""
        return self.ts.date()

    @property
    def block(self) -> str:
        return self.kind.value


@dataclass(frozen=True, slots=True)
class LedgerTxn:
    """One row of the platform ledger (the customer-wallet side). Wallet view: + credits a customer, - debits one."""
    row_id: str
    type: LedgerType
    provider: str | None      # provider label of the payment; empty on adjustments
    entity: str
    currency: str
    ts: datetime              # on the platform's clock
    amount: Decimal
    ref: str                  # the transaction id the platform sent to the provider
    reason: str = ""          # adjustments only

    @property
    def day(self) -> date:
        return self.ts.date()

    @property
    def block(self) -> str:
        if self.type is LedgerType.DEPOSIT:
            return "deposit"
        if self.type is LedgerType.ADJUSTMENT:
            return "deposit" if self.reason.strip().lower().startswith("payin") else "withdrawal"
        return "withdrawal"
