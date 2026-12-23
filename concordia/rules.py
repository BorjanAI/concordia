"""Lookup tables.

Every business rule a finance person may need to change lives in a CSV file in `concordia/rules/`, not in the code:
providers and their clocks, merchant accounts and their GL accounts, the fee schedule and the global settings.
A new merchant account or a new fee rate is a one-line edit, not a release.
"""
from __future__ import annotations

import csv
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

RULES_DIR = Path(__file__).parent / "rules"


def _rows(path: Path) -> list[dict]:
    with open(path, newline="", encoding="utf-8") as fh:
        return [{k: (v or "").strip() for k, v in r.items()} for r in csv.DictReader(fh)]


@dataclass(frozen=True)
class Provider:
    name: str
    archetype: str
    file_format: str
    clock_offset: float           # the provider's clock: hours from UTC
    fallback_match: str           # "", "amount_date" or "amount_time" - used when the reference is not sent back
    publishes_weekends: bool
    aliases: tuple                # other spellings used in adjustment reasons


@dataclass(frozen=True)
class Account:
    provider: str
    account_id: str
    entity: str
    currency: str
    clearing_account: str         # the GL account that mirrors this merchant account's balance


@dataclass(frozen=True)
class FeeRule:
    provider: str
    kind: str
    currency: str                 # "*" = any currency
    channel: str
    pct: Decimal
    fixed: Decimal


@dataclass
class Rules:
    providers: dict
    accounts: dict
    entities: dict
    chart: dict
    fee_rules: list
    settings: dict

    @property
    def platform_offset(self) -> float:
        return float(self.settings["platform_clock_utc_offset"])

    @property
    def wallet_account(self) -> str:
        return self.settings["wallet_account"]

    @property
    def cash_in_transit_account(self) -> str:
        return self.settings["cash_in_transit_account"]

    @property
    def deposit_fee_account(self) -> str:
        return self.settings["deposit_fee_account"]

    @property
    def withdrawal_fee_account(self) -> str:
        return self.settings["withdrawal_fee_account"]

    @property
    def month_edge_days(self) -> int:
        return int(self.settings["month_edge_days"])

    @property
    def fee_tolerance(self) -> Decimal:
        return Decimal(self.settings["fee_tolerance"])

    @property
    def time_match_minutes(self) -> int:
        return int(self.settings["time_match_minutes"])

    def account_for(self, provider: str, entity: str, currency: str) -> Account | None:
        return next((a for a in self.accounts.values()
                     if a.provider == provider and a.entity == entity and a.currency == currency), None)

    def fee_rule(self, provider: str, kind: str, currency: str) -> FeeRule | None:
        exact = [r for r in self.fee_rules if (r.provider, r.kind, r.currency) == (provider, kind, currency)]
        generic = [r for r in self.fee_rules if (r.provider, r.kind, r.currency) == (provider, kind, "*")]
        return (exact or generic or [None])[0]


def load_rules(folder: Path | str = RULES_DIR) -> Rules:
    folder = Path(folder)
    providers = {
        r["provider"]: Provider(r["provider"], r["archetype"], r["file_format"], float(r["clock_utc_offset"]),
                                r["fallback_match"], r["publishes_weekends"].lower() == "yes",
                                tuple(a for a in r["aliases"].split(";") if a))
        for r in _rows(folder / "providers.csv")}
    accounts = {r["account_id"]: Account(r["provider"], r["account_id"], r["entity"], r["currency"],
                                         r["clearing_account"])
                for r in _rows(folder / "accounts.csv")}
    entities = {r["entity"]: r["name"] for r in _rows(folder / "entities.csv")}
    chart = {r["account"]: r["name"] for r in _rows(folder / "chart_of_accounts.csv")}
    fee_rules = [FeeRule(r["provider"], r["kind"], r["currency"], r["channel"], Decimal(r["pct"]),
                         Decimal(r["fixed"])) for r in _rows(folder / "fee_schedule.csv")]
    settings = {r["setting"]: r["value"] for r in _rows(folder / "settings.csv")}
    return Rules(providers, accounts, entities, chart, fee_rules, settings)
