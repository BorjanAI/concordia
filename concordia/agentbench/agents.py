"""The agent interface and the two offline baselines.

An agent is anything with a `name` and a `solve(task)` method. `solve` gets a Task (the folder with the files, the
lookup tables and TASK.md) and returns an Answer - or writes the three CSV files into `task.answer_dir` and returns
None. Plug in your own with `--agent package.module:ClassName` (a class with no constructor arguments, or a function
that takes the task).
"""
from __future__ import annotations

import importlib
from collections import defaultdict

from .. import pipeline
from ..adapters import load_folders
from ..ledger import read_ledger
from ..model import ZERO, Kind, LedgerType, clock
from ..rules import load_rules
from .answer import Answer, ItemRow, JournalLine, from_result


class AgentError(Exception):
    """A run that did not produce a gradable answer (no key, refusal, truncated reply...). The message is shown."""


class Agent:
    name = "agent"
    description = ""

    def solve(self, task) -> Answer | None:
        raise NotImplementedError


class EngineAgent(Agent):
    """Concordia's own engine: the reference. It scores 100% by construction - that proves the answer format and
    the grader, not that the engine is independently right."""
    name = "engine"
    description = "Concordia's own engine (the reference)"

    def solve(self, task) -> Answer:
        return from_result(pipeline.run([task.files], load_rules(task.rules_dir)))


class NaiveAgent(Agent):
    """A plausible first attempt: the repo's file readers, then the simplest possible rules.
    It matches on reference and exact amount only, calls everything else a ticket, treats every adjustment as
    non-provider money, books both sides of a journal on the platform's day and does not check fees."""
    name = "naive"
    description = "reference-only matching, no clocks, no business rules (a lower bound)"

    def solve(self, task) -> Answer:
        rules = load_rules(task.rules_dir)
        ledger = [r for p in sorted(task.files.rglob("platform_ledger_*.csv")) for r in read_ledger(p)]
        rows = [r for r in load_folders([task.files], rules).rows if r.kind is not Kind.SETTLEMENT]
        payments = [r for r in ledger if r.type is not LedgerType.ADJUSTMENT]

        by_ref, used, items = defaultdict(list), set(), []
        for p in rows:
            if p.ref:
                by_ref[(p.provider, p.ref)].append(p)
        for l in payments:
            hit = next((p for p in by_ref[(l.provider, l.ref)] if p.amount == l.amount and p.provider_id not in used),
                       None)
            if hit:
                used.add(hit.provider_id)
                items.append(ItemRow("matched", "", (l.row_id,), (hit.provider_id,)))
            else:
                items.append(ItemRow("ledger_only", "ticket", (l.row_id,)))
        items += [ItemRow("provider_only", "ticket", (), (p.provider_id,)) for p in rows if p.provider_id not in used]
        items += [ItemRow("other_adjustment", "", (r.row_id,)) for r in ledger if r.type is LedgerType.ADJUSTMENT]

        platform = clock(rules.platform_offset)
        totals = defaultdict(lambda: [ZERO, ZERO, ZERO])          # P, W, F per provider/entity/currency/day/block
        for l in payments:
            totals[(l.provider, l.entity, l.currency, l.day, l.block)][1] += l.amount
        for p in rows:
            t = totals[(p.provider, p.entity, p.currency, p.ts.astimezone(platform).date(), p.block)]
            t[0] += p.amount
            t[2] += p.fee
        fee_account = {"deposit": rules.deposit_fee_account, "withdrawal": rules.withdrawal_fee_account}
        lines = []
        for (provider, entity, currency, day, block), (p, w, f) in sorted(totals.items()):
            clearing = rules.account_for(provider, entity, currency).clearing_account
            for kind, account, amount in (("provider", clearing, p), ("wallet", rules.wallet_account, -w),
                                          ("cit", rules.cash_in_transit_account, w - p),
                                          ("fee", fee_account[block], -f), ("fee_provider", clearing, f)):
                if amount:
                    lines.append(JournalLine(provider, entity, currency, day, "ready", block, kind, account, amount))
        return Answer(items, lines, [])


class _FunctionAgent(Agent):
    def __init__(self, name, fn):
        self.name, self.fn = name, fn

    def solve(self, task):
        return self.fn(task)


def load(spec: str, **claude_options) -> Agent:
    """engine | naive | claude | package.module:Name"""
    if spec == "engine":
        return EngineAgent()
    if spec == "naive":
        return NaiveAgent()
    if spec == "claude":
        from .claude import ClaudeAgent
        return ClaudeAgent(**claude_options)
    module, sep, attr = spec.partition(":")
    if not sep or not module or not attr:
        raise SystemExit(f"Unknown agent '{spec}'. Use engine, naive, claude or package.module:ClassName.")
    try:
        obj = getattr(importlib.import_module(module), attr)
    except (ImportError, AttributeError) as exc:
        raise SystemExit(f"Cannot load agent '{spec}': {exc}")
    if isinstance(obj, type):
        obj = obj()
    if hasattr(obj, "solve"):
        if not getattr(obj, "name", ""):
            obj.name = attr
        return obj
    if callable(obj):
        return _FunctionAgent(attr, obj)
    raise SystemExit(f"Agent '{spec}' has no solve(task) method and is not a function.")
