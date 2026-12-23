"""ERP connectors - how journals leave Concordia.

Concordia builds one neutral journal format. A connector delivers it to an ERP and returns the ERP's reference:

    FileImport  writes a journal import file in the layout the ERP expects (columns, date format, separator and
                decimal mark come from rules/erp_file_layout.csv and settings.csv, not from code). Almost every ERP
                can import journals from a file.
    RestAPI     posts each journal as JSON to an ERP's REST endpoint, with an idempotency key. The token comes from
                an environment variable at run time; it is never written to disk or to the code.
    FakeERP     an in-memory ERP for the demo and the tests; it can be told to time out.

Supporting another ERP means mapping columns in a lookup table (file import) or writing one small connector class
(API) - the reconciliation, journals, controls and posting safety stay the same.

The outcome of every call is one of three, and the difference matters:
    accepted  -> the ERP's reference is returned                     -> journal 'imported'
    rejected  -> ERPRejected: the ERP clearly refused, nothing booked -> journal back to 'ready', with the reason
    unknown   -> ERPTimeout: no answer, dropped connection, 5xx      -> journal 'unknown': a person checks the ERP
"""
from __future__ import annotations

import csv
import json
import os
import re
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import date
from decimal import Decimal
from pathlib import Path

from .rules import RULES_DIR


class ERPTimeout(Exception):
    """The ERP may or may not have booked the journal. Never resend blindly."""


class ERPRejected(Exception):
    """The ERP clearly refused the journal (validation, permissions). Nothing was booked."""


class _Ledgered:
    """Connectors that can see what they delivered: lets the controls prove the ERP side too."""
    received: list

    def balance(self, account: str) -> dict:
        """Balance of one account per (company, currency), from everything delivered."""
        out = defaultdict(Decimal)
        for p in self.received:
            for acct, amount, _text in p["lines"]:
                if acct == account:
                    out[(p["entity"], p["currency"])] += Decimal(amount)
        return dict(out)


class FakeERP(_Ledgered):
    """Stands in for an ERP's journal API: takes a journal, returns an order number; can be told to time out."""

    name = "fake ERP"

    def __init__(self):
        self.received: list[dict] = []
        self.time_out_on: set[str] = set()
        self._next_order = 50000

    def post(self, payload: dict) -> int:
        if payload["key"] in self.time_out_on:
            self.time_out_on.discard(payload["key"])
            raise ERPTimeout("no answer from the ERP within 60 s")
        self._next_order += 1
        self.received.append({**payload, "order_no": self._next_order})
        return self._next_order


SEPARATORS = {"comma": ",", "semicolon": ";", "tab": "\t", "pipe": "|"}
SOURCES = {"key", "title", "entity", "currency", "day", "line_no", "account", "amount", "debit", "credit", "text"}


class FileImport(_Ledgered):
    """One import file per journal, in the target ERP's layout. Written atomically: a file is complete or absent."""

    name = "journal import files"

    def __init__(self, folder: Path | str, layout: Path | str | None = None, separator: str = "comma",
                 decimal_mark: str = "."):
        self.folder = Path(folder)
        self.folder.mkdir(parents=True, exist_ok=True)
        with open(layout or RULES_DIR / "erp_file_layout.csv", newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh))
        unknown = {r["source"] for r in rows} - SOURCES
        if unknown:
            raise ValueError(f"erp_file_layout.csv: unknown source field(s) {sorted(unknown)}; use {sorted(SOURCES)}")
        self.layout = [(r["column"], r["source"], r.get("format", "")) for r in rows]
        self.sep, self.decimal_mark = SEPARATORS.get(separator, separator), decimal_mark
        self.received = [self._read(p) for p in sorted(self.folder.glob("*.csv"))]

    @staticmethod
    def file_name(key: str) -> str:
        return re.sub(r"[^A-Za-z0-9._-]+", "_", key).strip("_") + ".csv"

    def _value(self, source: str, fmt: str, payload: dict, n: int, line) -> str:
        account, amount, text = line
        amount = Decimal(amount)
        value = {"key": payload["key"], "title": payload["title"], "entity": payload["entity"],
                 "currency": payload["currency"], "day": date.fromisoformat(payload["day"]), "line_no": n,
                 "account": account, "amount": amount, "debit": amount if amount > 0 else "",
                 "credit": -amount if amount < 0 else "", "text": text}[source]
        if isinstance(value, date):
            return value.strftime(fmt or "%Y-%m-%d")
        if isinstance(value, Decimal):
            return f"{value:.2f}".replace(".", self.decimal_mark)
        return str(value)

    def post(self, payload: dict) -> str:
        path = self.folder / self.file_name(payload["key"])
        if path.exists():                                 # delivered before: maybe already imported - a person checks
            raise ERPTimeout(f"{path.name} already exists - check whether the ERP imported it, then confirm or release")
        tmp = path.with_suffix(".tmp")
        with open(tmp, "w", newline="", encoding="utf-8") as fh:
            w = csv.writer(fh, delimiter=self.sep)
            w.writerow([c for c, _s, _f in self.layout])
            for n, line in enumerate(payload["lines"], 1):
                w.writerow([self._value(s, f, payload, n, line) for _c, s, f in self.layout])
        os.replace(tmp, path)
        self.received.append(self._read(path))
        return path.name

    def _read(self, path: Path) -> dict:
        """Rebuild what a file delivered (so a later run can still prove the ERP side)."""
        col = {s: c for c, s, _f in self.layout}
        with open(path, newline="", encoding="utf-8") as fh:
            rows = list(csv.DictReader(fh, delimiter=self.sep))

        def num(text: str) -> Decimal:
            return Decimal((text or "0").replace(self.decimal_mark, ".")) if text else Decimal(0)

        lines = []
        for r in rows:
            if "amount" in col:
                amount = num(r[col["amount"]])
            else:
                amount = num(r.get(col.get("debit", ""), "")) - num(r.get(col.get("credit", ""), ""))
            lines.append([r.get(col.get("account", ""), ""), str(amount), r.get(col.get("text", ""), "")])
        first = rows[0] if rows else {}
        return {"key": first.get(col.get("key", ""), path.stem), "entity": first.get(col.get("entity", ""), ""),
                "currency": first.get(col.get("currency", ""), ""), "lines": lines, "order_no": path.name}


REJECTED_HTTP = {400, 401, 403, 404, 422}        # the ERP said no: nothing was booked
# anything else that is not 2xx (409, 429, 5xx...), a timeout or a dropped connection = outcome unknown


class RestAPI:
    """Posts each journal as JSON to an ERP journal endpoint.

    Body: {"reference", "date", "company", "currency", "description", "lines": [{"account", "amount", "text"}]}.
    Headers: Idempotency-Key = the journal key (an ERP that supports it will refuse a second copy), and
    Authorization: Bearer <token> when the environment variable named in token_env is set.
    The ERP's reference is read from the JSON answer ("id", "order_no" or "reference") or the Location header.
    """

    name = "ERP REST API"

    def __init__(self, url: str, token_env: str = "CONCORDIA_ERP_TOKEN", timeout: float = 60):
        self.url, self.token_env, self.timeout = url, token_env, timeout

    def post(self, payload: dict) -> str:
        body = json.dumps({"reference": payload["key"], "date": payload["day"], "company": payload["entity"],
                           "currency": payload["currency"], "description": payload["title"],
                           "lines": [{"account": a, "amount": amount, "text": t} for a, amount, t in payload["lines"]]})
        headers = {"Content-Type": "application/json", "Idempotency-Key": payload["key"]}
        token = os.environ.get(self.token_env)
        if token:
            headers["Authorization"] = f"Bearer {token}"
        request = urllib.request.Request(self.url, data=body.encode("utf-8"), headers=headers, method="POST")
        try:
            with urllib.request.urlopen(request, timeout=self.timeout) as resp:
                raw, location = resp.read(), resp.headers.get("Location")
        except urllib.error.HTTPError as exc:
            with exc:
                detail = exc.read()[:300].decode("utf-8", "replace")
            if exc.code in REJECTED_HTTP:
                raise ERPRejected(f"HTTP {exc.code}: {detail}") from None
            raise ERPTimeout(f"HTTP {exc.code} - the outcome is not known: {detail}") from None
        except (urllib.error.URLError, TimeoutError, ConnectionError, OSError) as exc:
            raise ERPTimeout(f"no answer from the ERP: {exc}") from None
        try:
            answer = json.loads(raw or b"{}")
        except ValueError:
            answer = {}
        ref = (answer.get("id") or answer.get("order_no") or answer.get("reference")) if isinstance(answer, dict) else None
        return str(ref or location or "accepted")


def connector(kind: str, out: Path, url: str | None = None, rules=None):
    """Build a connector from command-line options."""
    if kind == "file":
        settings = rules.settings if rules else {}
        return FileImport(out / "erp-import", separator=settings.get("erp_file_separator", "comma"),
                          decimal_mark=settings.get("erp_file_decimal_mark", "."))
    if kind == "rest":
        if not url:
            raise SystemExit("--erp rest needs --erp-url")
        return RestAPI(url)
    raise SystemExit(f"unknown ERP connector: {kind}")
