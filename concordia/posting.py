"""Posting to the ERP - built so that nothing is ever posted twice and nothing is ever lost.

Every journal has a status:
    held      - not complete (a file is missing): never sent
    ready     - checked, waiting for "Import"
    sending   - written BEFORE the call to the ERP, so a crash mid-call can never lead to a blind re-send
    imported  - the ERP accepted it (order number kept); locked for good
    unknown   - the ERP did not answer: a person checks the ERP, then either confirms it (imported) or releases it
                (ready). Concordia never guesses and never retries on its own.
A journal the ERP clearly REJECTS (validation, permissions) goes back to ready with the reason: nothing was booked.

When the data behind an imported journal changes later (a provider re-issues a file), the posted journal is not
touched: a CORRECTION journal with only the difference is created and posted. The ERP ends up with exactly the
right numbers and a full trail of what changed and when.

The state is a small JSON file, so it survives restarts.
"""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .erp import ERPRejected, ERPTimeout, FakeERP  # noqa: F401  (FakeERP re-exported for convenience)

LOCKED = frozenset({"imported", "sending", "unknown"})     # never sent again automatically


@dataclass
class PostReport:
    sent: int = 0
    timed_out: int = 0
    held: int = 0
    rejected: int = 0


@dataclass
class SyncReport:
    new_or_updated: int = 0
    held: int = 0
    corrections: int = 0
    unchanged: int = 0


def _lines(journal) -> list:
    return [[l.account, str(l.amount), l.text] for l in journal.lines]


def _net(*line_lists) -> dict:
    out = defaultdict(Decimal)
    for lines in line_lists:
        for acct, amount, text in lines:
            out[(acct, text.removeprefix("Correction: "))] += Decimal(amount)
    return out


class Poster:
    def __init__(self, state_file: Path | str | None = None, fresh: bool = False):
        self.path = Path(state_file) if state_file else None
        self.state: dict = {}
        if self.path and self.path.exists() and not fresh:
            self.state = json.loads(self.path.read_text(encoding="utf-8"))

    def save(self) -> None:
        if self.path:
            self.path.write_text(json.dumps(self.state, indent=1), encoding="utf-8")

    def status(self, key: str) -> str:
        return self.state.get(key, {}).get("status", "")

    # ------------------------------------------------------------------ build results in
    def sync(self, journals) -> SyncReport:
        rep = SyncReport()
        for j in journals:
            st = self.state.get(j.key)
            if st is None or st["status"] in ("ready", "held"):
                if st and st["fingerprint"] == j.fingerprint and st["status"] == j.status:
                    rep.unchanged += 1
                    continue
                self.state[j.key] = {"status": j.status, "fingerprint": j.fingerprint, "lines": _lines(j),
                                     "entity": j.entity, "currency": j.currency, "day": j.day.isoformat(),
                                     "title": j.title, "note": j.hold_reason}
                rep.held += j.status == "held"
                rep.new_or_updated += j.status != "held"
            elif st["status"] == "imported":
                rep.corrections += self._correct(j)
                rep.unchanged += not self._pending_correction(j.key)
            # sending / unknown: a person must settle it first - nothing is touched
        self.save()
        return rep

    def _corrections_of(self, key: str) -> list[str]:
        return sorted(k for k in self.state if k.startswith(key + "|correction-"))

    def _pending_correction(self, key: str) -> str | None:
        return next((k for k in self._corrections_of(key) if self.state[k]["status"] == "ready"), None)

    def _correct(self, j) -> int:
        """The journal in the ERP no longer matches the data: post the difference, never the whole journal again."""
        posted = [self.state[j.key]["posted"]] + [self.state[k]["posted"] for k in self._corrections_of(j.key)
                                                  if self.state[k]["status"] == "imported"]
        diff = _net(_lines(j))
        for (acct, text), amount in _net(*posted).items():
            diff[(acct, text)] -= amount
        lines = [[acct, str(amount), f"Correction: {text}"] for (acct, text), amount in sorted(diff.items()) if amount]
        pending = self._pending_correction(j.key)
        if not lines:
            if pending:
                del self.state[pending]
            return 0
        key = pending or f"{j.key}|correction-{len(self._corrections_of(j.key)) + 1}"
        self.state[key] = {"status": "ready", "fingerprint": j.fingerprint, "lines": lines, "entity": j.entity,
                           "currency": j.currency, "day": j.day.isoformat(), "title": f"{j.title} - correction",
                           "note": "data changed after the journal was imported"}
        return 0 if pending else 1

    # ------------------------------------------------------------------ the "Import" button
    def post(self, erp) -> PostReport:
        """Send every 'ready' journal through a connector (see erp.py). Held, sending and unknown are never sent."""
        rep = PostReport(held=sum(1 for s in self.state.values() if s["status"] == "held"))
        for key in sorted(k for k, s in self.state.items() if s["status"] == "ready"):
            st = self.state[key]
            st["status"] = "sending"
            self.save()                                   # persisted BEFORE the call
            try:
                order = erp.post({"key": key, "entity": st["entity"], "currency": st["currency"], "day": st["day"],
                                  "title": st["title"], "lines": st["lines"]})
            except ERPTimeout as exc:
                st["status"], st["note"] = "unknown", f"{exc} - check the ERP, then confirm or release"
                rep.timed_out += 1
            except ERPRejected as exc:
                st["status"], st["note"] = "ready", f"rejected by the ERP: {exc}"
                rep.rejected += 1
            else:
                st["status"], st["order_no"], st["posted"] = "imported", order, st["lines"]
                rep.sent += 1
            self.save()
        return rep

    # ------------------------------------------------------------------ a person settles an 'unknown'
    def release(self, key: str) -> None:
        """Checked in the ERP: the journal is NOT there - it may be sent again."""
        assert self.state[key]["status"] == "unknown"
        self.state[key]["status"], self.state[key]["note"] = "ready", "released after checking the ERP"
        self.save()

    def confirm(self, key: str, order_no: int) -> None:
        """Checked in the ERP: the journal IS there."""
        assert self.state[key]["status"] == "unknown"
        st = self.state[key]
        st["status"], st["order_no"], st["posted"] = "imported", order_no, st["lines"]
        self.save()

    def counts(self) -> dict:
        out = defaultdict(int)
        for s in self.state.values():
            out[s["status"]] += 1
        return dict(out)
