"""A seeded, fully synthetic month.

It writes a platform ledger plus the four providers' files, each in its own format, with the problems that make
real reconciliation hard built in:

  * every provider runs on its own clock (UTC, UTC+1, UTC-5) - the platform runs on UTC+1
  * payouts are paid hours after they are requested, sometimes the next day or the next month
  * cancelled and rejected withdrawals, a partial cancellation, reversals of last month's requests
  * adjustments: provider money ("PAYIN:QuillPay") mixed with loyalty credits and fees
  * one provider never returns the platform's reference, one only sometimes does
  * a missing file, a corrected re-issue of a file, declined attempts, an unrecognised file
  * a deposit the provider never received, one the platform never credited, an amount that differs,
    a withdrawal cancelled on the platform but paid anyway, and a fee surcharge that is not in the contract

Nothing here describes a real company, provider, contract or customer.
"""
from __future__ import annotations

import calendar
import csv
import json
import random
from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path

from .fees import expected_fee
from .ledger import FIELDS
from .model import ZERO, Kind, LedgerTxn, LedgerType, ProviderTxn, clock, money
from .rules import Rules, load_rules

UTC = timezone.utc
CARD, QUILL, LUMEN, TALLY = "Cardinal Pay", "Quill Wallet", "Lumen Open Banking", "Tally Vouchers"
PROFILE = {   # per merchant account and day: deposits, withdrawals, deposit amounts, payout delay (hours)
    CARD: ((18, 30), (3, 6), "round", (0.5, 26)),
    QUILL: ((8, 14), (2, 5), "round", (1, 18)),
    LUMEN: ((25, 40), (5, 9), "cents", (0.1, 5)),
    TALLY: ((12, 20), (0, 0), "voucher", (0, 0)),
}
SCALE = {"SEK": 10, "NOK": 10}
ROUND = ([10, 20, 25, 30, 50, 75, 100, 150, 200, 250, 500], [14, 18, 12, 6, 16, 4, 14, 4, 6, 3, 3])
VOUCHERS = [10, 25, 50, 100]


@dataclass
class _Row:
    txn: ProviderTxn
    fee_type: str = ""
    only_in_corrected_file: bool = False
    declined: bool = False


class _World:
    def __init__(self, rules: Rules, year: int, month: int, seed: int, scale: int = 1):
        self.rules, self.rnd, self.scale = rules, random.Random(seed), scale
        self.used_ids: set[str] = set()
        self.platform = clock(rules.platform_offset)
        self.first = date(year, month, 1)
        self.last = date(year, month, calendar.monthrange(year, month)[1])
        self.ledger: list[LedgerTxn] = []
        self.psp: list[_Row] = []
        self.seq = 0

    # ------------------------------------------------------------------ helpers
    def ref(self, prefix: str) -> str:
        self.seq += 1
        return f"{prefix}{self.seq:08d}"

    def account(self, provider: str, currency: str):
        return next(a for a in self.rules.accounts.values() if a.provider == provider and a.currency == currency)

    def at(self, day: int, hh: int = 12, mm: int = 0) -> datetime:
        return datetime(self.first.year, self.first.month, day, hh, mm, tzinfo=self.platform)

    def add_ledger(self, typ, provider, acct, ts, amount, ref, reason="") -> None:
        ts = ts.astimezone(self.platform)
        if self.first <= ts.date() <= self.last:
            self.ledger.append(LedgerTxn(f"L{len(self.ledger) + 1:07d}", typ, provider, acct.entity, acct.currency,
                                         ts.replace(microsecond=0), money(amount), ref, reason))

    def provider_id(self, provider: str) -> str:
        pid = self._new_id(provider)
        if pid in self.used_ids:                            # keep ids unique at any volume
            pid = f"{pid}-{len(self.psp)}"
        self.used_ids.add(pid)
        return pid

    def _new_id(self, provider: str) -> str:
        r = self.rnd
        if provider == CARD:
            return f"CP{r.getrandbits(36):011d}"
        if provider == QUILL:
            return f"{r.getrandbits(32):08x}-{r.getrandbits(16):04x}-{r.getrandbits(16):04x}-{r.getrandbits(48):012x}"
        if provider == LUMEN:
            return f"lob_{r.getrandbits(48):012x}"
        return f"{r.randint(1000, 9999)}-{r.randint(1000, 9999)}-{r.randint(1000, 9999)}"

    def add_psp(self, provider, acct, ts, kind, amount, ref, **meta) -> _Row:
        p = self.rules.providers[provider]
        amount = money(amount)
        fee = ZERO if kind is Kind.SETTLEMENT else (
            expected_fee(self.rules, provider, kind.value, acct.currency, amount) or ZERO)
        if provider == TALLY or kind is Kind.SETTLEMENT:
            ref = None
        elif provider == LUMEN and kind is Kind.WITHDRAWAL and self.rnd.random() < 0.35:
            ref = None                                     # this provider only sometimes returns the reference
        row = _Row(ProviderTxn(provider, acct.account_id, acct.currency,
                               ts.astimezone(clock(p.clock_offset)).replace(microsecond=0), kind, amount, fee, ref,
                               self.provider_id(provider), "", acct.entity), **meta)
        self.psp.append(row)
        return row

    def deposit_amount(self, style: str, scale: int) -> Decimal:
        r = self.rnd
        if style == "round":
            return money(r.choices(*ROUND)[0] * scale)
        if style == "voucher":
            return money(r.choice(VOUCHERS))
        return money(r.uniform(5, 400) * scale)

    # ------------------------------------------------------------------ a normal month
    def base(self) -> None:
        r = self.rnd
        for p in self.rules.providers.values():
            deposits, withdrawals, style, delay = PROFILE[p.name]
            for acct in (a for a in self.rules.accounts.values() if a.provider == p.name):
                scale = SCALE.get(acct.currency, 1)
                d = self.first - timedelta(days=1)
                while d <= self.last + timedelta(days=1):
                    if p.name == TALLY:                     # business hours, local clock, weekdays
                        start, hours = datetime.combine(d, time(8), tzinfo=clock(p.clock_offset)), 12
                        active = d.weekday() < 5
                    else:
                        start, hours, active = datetime.combine(d, time(0), tzinfo=self.platform), 24, True
                    if active:
                        self.account_day(p.name, acct, start, hours, deposits, withdrawals, style, delay, scale)
                    self.treasury(p.name, acct, d, scale)
                    d += timedelta(days=1)

    def account_day(self, provider, acct, start, hours, deposits, withdrawals, style, delay, scale) -> None:
        r = self.rnd
        for _ in range(r.randint(*deposits) * self.scale):
            ts = start + timedelta(seconds=r.uniform(0, hours * 3600))
            amount, ref = self.deposit_amount(style, scale), self.ref("D")
            if r.random() < 0.02:                           # a declined attempt: in the provider file only
                self.add_psp(provider, acct, ts - timedelta(seconds=40), Kind.DEPOSIT, amount, None, declined=True)
            self.add_ledger(LedgerType.DEPOSIT, provider, acct, ts, amount, ref)
            self.add_psp(provider, acct, ts + timedelta(seconds=r.uniform(3, 90)), Kind.DEPOSIT, amount, ref)
        for _ in range(r.randint(*withdrawals) * self.scale):
            ts = start + timedelta(seconds=r.uniform(0, hours * 3600))
            amount, ref = money(r.uniform(20, 1200) * scale), self.ref("W")
            self.add_ledger(LedgerType.PAYOUT_REQUESTED, provider, acct, ts, -amount, ref)
            fate = r.random()
            if fate < 0.065:                                # cancelled (5%) or rejected (1.5%) - never paid
                typ = LedgerType.PAYOUT_CANCELLED if fate < 0.05 else LedgerType.PAYOUT_REJECTED
                self.add_ledger(typ, provider, acct, ts + timedelta(hours=r.uniform(0.5, 36)), amount, ref)
            else:
                self.add_psp(provider, acct, ts + timedelta(hours=r.uniform(*delay)), Kind.WITHDRAWAL, -amount, ref)

    def treasury(self, provider, acct, d, scale) -> None:
        """Sweeps to the bank and wallet top-ups: in the provider files, but not customer money."""
        r = self.rnd
        if provider == CARD:
            self.add_psp(provider, acct, datetime.combine(d, time(6), tzinfo=UTC), Kind.SETTLEMENT,
                         -money(r.uniform(4000, 12000) * scale), None)
        elif provider == LUMEN:
            self.add_psp(provider, acct, datetime.combine(d, time(22), tzinfo=clock(1)), Kind.SETTLEMENT,
                         -money(r.uniform(2000, 8000) * scale), None)
        elif provider == QUILL and d.day in (3, 17):
            self.add_psp(provider, acct, datetime.combine(d, time(10), tzinfo=UTC), Kind.SETTLEMENT,
                         money(5000 * scale), None)

    # ------------------------------------------------------------------ the problems
    def anomalies(self) -> None:
        a = self.account
        # 1. a deposit the provider never received -> ticket
        self.add_ledger(LedgerType.DEPOSIT, CARD, a(CARD, "GBP"), self.at(9), 75, self.ref("D"))
        # 2. a deposit missing from the provider's first file of the 18th, present in its corrected re-issue
        ref = self.ref("D")
        self.add_ledger(LedgerType.DEPOSIT, CARD, a(CARD, "EUR"), self.at(18), 120, ref)
        self.add_psp(CARD, a(CARD, "EUR"), self.at(18, 12, 1), Kind.DEPOSIT, 120, ref, only_in_corrected_file=True)
        # 3. money the provider received but the platform never credited -> ticket
        self.add_psp(LUMEN, a(LUMEN, "EUR"), self.at(14, 15), Kind.DEPOSIT, "42.17", self.ref("D"))
        # 4. amounts differ -> ticket
        ref = self.ref("D")
        self.add_ledger(LedgerType.DEPOSIT, CARD, a(CARD, "SEK"), self.at(21), 500, ref)
        self.add_psp(CARD, a(CARD, "SEK"), self.at(21, 12, 1), Kind.DEPOSIT, 450, ref)
        # 5. a withdrawal cancelled on the platform but paid by the provider anyway -> ticket
        ref = self.ref("W")
        self.add_ledger(LedgerType.PAYOUT_REQUESTED, QUILL, a(QUILL, "EUR"), self.at(11, 10), -260, ref)
        self.add_ledger(LedgerType.PAYOUT_CANCELLED, QUILL, a(QUILL, "EUR"), self.at(11, 13), 260, ref)
        self.add_psp(QUILL, a(QUILL, "EUR"), self.at(11, 11), Kind.WITHDRAWAL, -260, ref)
        # 6. a partial cancellation: 300 requested, 120 given back, 180 paid -> matched as a group
        ref = self.ref("W")
        self.add_ledger(LedgerType.PAYOUT_REQUESTED, CARD, a(CARD, "EUR"), self.at(24, 9), -300, ref)
        self.add_ledger(LedgerType.PAYOUT_CANCELLED, CARD, a(CARD, "EUR"), self.at(24, 10), 120, ref)
        self.add_psp(CARD, a(CARD, "EUR"), self.at(24, 14), Kind.WITHDRAWAL, -180, ref)
        # 7. a deposit credited by hand after a failed transfer - the provider has the money -> matched
        ref = self.ref("D")
        self.add_ledger(LedgerType.ADJUSTMENT, None, a(QUILL, "NOK"), self.at(7, 16), 500, ref, "PAYIN:QuillPay")
        self.add_psp(QUILL, a(QUILL, "NOK"), self.at(7, 15, 58), Kind.DEPOSIT, 500, ref)
        # 8. a failed payout re-credited by hand -> nets to zero
        ref = self.ref("W")
        self.add_ledger(LedgerType.PAYOUT_REQUESTED, CARD, a(CARD, "GBP"), self.at(15, 9), -150, ref)
        self.add_ledger(LedgerType.ADJUSTMENT, None, a(CARD, "GBP"), self.at(15, 17), 150, ref,
                        "PAYOUT:Cardinal")
        # 9. adjustments that are not provider money -> listed separately
        for day, amount, reason in ((4, 10, "Loyalty credit - Spring promo"), (10, -5, "Inactivity fee"),
                                    (19, 25, "Goodwill gesture"), (27, 15, "Loyalty credit - Referral")):
            self.add_ledger(LedgerType.ADJUSTMENT, None, a(CARD, "EUR"), self.at(day, 11), amount, self.ref("A"),
                            reason)
        # 10. three payouts charged a surcharge that is not in the contract -> fee check
        payouts = [x for x in self.psp if x.txn.provider == QUILL and x.txn.kind is Kind.WITHDRAWAL
                   and x.txn.currency == "EUR" and 5 <= x.txn.ts.day <= 25 and not x.declined][:3]
        for x in payouts:
            x.txn, x.fee_type = replace(x.txn, fee=x.txn.fee - 2), "EXPRESS_CHARGE"

    # ------------------------------------------------------------------ files
    def missing_day(self) -> date:
        d = self.first.replace(day=12)
        while d.weekday() >= 5:
            d += timedelta(days=1)
        return d

    def write(self, out: Path) -> dict:
        inbox, late = out / "inbox", out / "late"
        for folder in (inbox, late):
            folder.mkdir(parents=True, exist_ok=True)
        ledger_file = inbox / f"platform_ledger_{self.first:%Y-%m}.csv"
        with open(ledger_file, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(FIELDS)
            for r in sorted(self.ledger, key=lambda x: (x.ts, x.row_id)):
                w.writerow([r.row_id, r.ts.isoformat(), r.type.value, r.provider or "", r.entity, r.currency,
                            r.amount, r.ref, r.reason])

        days = defaultdict(list)
        for x in self.psp:
            if self.first <= x.txn.day <= self.last:
                days[(x.txn.provider, x.txn.day)].append(x)
        files = 0
        for (provider, day), rows in sorted(days.items()):
            rows.sort(key=lambda x: x.txn.ts)
            if provider == CARD:
                folder = inbox / "cardinal"
                first_issue = [x for x in rows if not x.only_in_corrected_file]
                files += self._cardinal(folder / f"cardinal_settlement_{day}.csv", first_issue)
                if len(first_issue) < len(rows):
                    files += self._cardinal(late / "cardinal" / f"cardinal_settlement_{day}_v2.csv", rows)
            elif provider == QUILL:
                files += self._quill(inbox / "quill" / f"quill_transactions_{day + timedelta(days=1)}.csv", rows)
            elif provider == LUMEN:
                by_account = defaultdict(list)
                for x in rows:
                    by_account[x.txn.account].append(x)
                for account, xs in sorted(by_account.items()):
                    files += self._lumen(inbox / "lumen" / f"lumen_{account}_{day}.json", account, day, xs)
            elif provider == TALLY:
                folder = late if day == self.missing_day() else inbox
                files += self._tally(folder / "tally" / f"TALLY_{day:%Y%m%d}.txt", rows)
        junk = inbox / "quill" / f"quill_balance_{self.last + timedelta(days=1)}.json"
        junk.write_text(json.dumps({"wallet": "QW-EUR", "balance": "18250.40"}), encoding="utf-8")

        customer = [x for x in self.psp if not x.declined and x.txn.kind is not Kind.SETTLEMENT
                  and self.first <= x.txn.day <= self.last]
        return {"ledger_rows": len(self.ledger), "provider_rows": len(customer), "files": files + 2,
                "missing_file": f"Tally Vouchers {self.missing_day():%d %b}",
                "corrected_file": f"Cardinal Pay {self.first.replace(day=18):%d %b}"}

    @staticmethod
    def _cardinal(path: Path, rows) -> int:
        path.parent.mkdir(parents=True, exist_ok=True)
        types = {Kind.DEPOSIT: "SALE", Kind.WITHDRAWAL: "PAYOUT", Kind.SETTLEMENT: "SETTLEMENT"}
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["txn_id", "merchant_account", "created_utc", "type", "amount", "currency", "fee",
                        "order_ref", "status"])
            for x in rows:
                t = x.txn
                w.writerow([t.provider_id, t.account, t.ts.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            types[t.kind], abs(t.amount), t.currency, abs(t.fee), t.ref or "",
                            "DECLINED" if x.declined else "APPROVED"])
        return 1

    def _quill(self, path: Path, rows) -> int:
        path.parent.mkdir(parents=True, exist_ok=True)
        types = {Kind.DEPOSIT: "CUSTOMER_LOAD", Kind.WITHDRAWAL: "CUSTOMER_PAYOUT", Kind.SETTLEMENT: "MERCHANT_FUNDING"}
        charge_codes = {Kind.DEPOSIT: "LOAD", Kind.WITHDRAWAL: "PAYOUT", Kind.SETTLEMENT: ""}
        with open(path, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh)
            w.writerow(["QUILL WALLET | DAILY STATEMENT"])
            w.writerow(["Booked (UTC)", "Entry", "Merchant Ref", "Wallet", "Entry Type", "Gross", "Ccy", "Charge",
                        "Charge Code", "State"])
            for x in rows:
                t = x.txn
                w.writerow([t.ts.strftime("%d.%m.%Y %H:%M:%S"), t.provider_id, f"M-{t.ref}" if t.ref else "",
                            t.account, types[t.kind], t.amount, t.currency, t.fee, x.fee_type or charge_codes[t.kind],
                            "FAILED" if x.declined else "SETTLED"])
        return 1

    @staticmethod
    def _lumen(path: Path, account: str, day: date, rows) -> int:
        path.parent.mkdir(parents=True, exist_ok=True)
        cats = {Kind.DEPOSIT: "PAYMENT", Kind.WITHDRAWAL: "PAYOUT", Kind.SETTLEMENT: "SWEEP"}
        doc = {"provider": "Lumen Open Banking", "account": account, "booking_date": day.isoformat(),
               "transactions": [{"id": x.txn.provider_id, "booked_at": x.txn.ts.isoformat(),
                                 "direction": "CREDIT" if x.txn.amount > 0 else "DEBIT",
                                 "amount": str(abs(x.txn.amount)), "currency": x.txn.currency,
                                 "category": cats[x.txn.kind], "end_to_end_id": x.txn.ref,
                                 "fee": str(abs(x.txn.fee))} for x in rows if not x.declined]}
        path.write_text(json.dumps(doc, indent=2), encoding="utf-8")
        return 1

    def _tally(self, path: Path, rows) -> int:
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = ["DATE;TIME;TERMINAL;SERIAL;AMOUNT;CUR;COMMISSION"]
        for x in rows:
            if x.declined:
                continue
            t = x.txn
            lines.append(f"{t.ts:%d/%m/%Y};{t.ts:%H:%M:%S};T-{self.rnd.randint(1, 60):04d};{t.provider_id};"
                         f"{str(t.amount).replace('.', ',')};{t.currency};{str(abs(t.fee)).replace('.', ',')}")
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return 1


def generate(out, month: str = "2025-03", seed: int = 7, rules: Rules | None = None, scale: int = 1) -> dict:
    """Write a synthetic month into `out` (inbox = what arrives on time, late = what arrives later).
    scale multiplies the daily volumes (the benchmark uses it); scale 1 is the demo month."""
    year, mon = (int(x) for x in month.split("-"))
    world = _World(rules or load_rules(), year, mon, seed, scale)
    world.base()
    world.anomalies()
    return world.write(Path(out))
