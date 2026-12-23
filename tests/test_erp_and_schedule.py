import contextlib
import io
import json
import os
import random
import shutil
import socket
import tempfile
import threading
import unittest
from collections import defaultdict
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from concordia import checks, cli, synth
from concordia.erp import ERPTimeout, FileImport, RestAPI
from concordia.matching import _fallback
from concordia.posting import Poster

from helpers import RULES, UTC, D, led, psp, t


def ready(key, amount="10.00", entity="ENT-A", currency="EUR"):
    return {"status": "ready", "fingerprint": key, "entity": entity, "currency": currency, "day": "2025-03-04",
            "title": key, "note": "", "lines": [["1110", amount, "Deposits"], ["2100", f"-{amount}", "Wallet"]]}


class _ERPHandler(BaseHTTPRequestHandler):
    replies: list = []
    seen: list = []

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        type(self).seen.append((dict(self.headers), body))
        status, answer = type(self).replies.pop(0)
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(answer).encode())

    def log_message(self, *args):
        pass


class RestConnectorTests(unittest.TestCase):
    """Against a local fake ERP on 127.0.0.1 - never a real system."""

    def setUp(self):
        _ERPHandler.replies, _ERPHandler.seen = [], []
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _ERPHandler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/journals"

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()

    def test_accepted_rejected_and_no_answer_are_three_different_outcomes(self):
        poster = Poster()
        poster.state = {"j1": ready("j1"), "j2": ready("j2"), "j3": ready("j3")}
        _ERPHandler.replies = [(201, {"id": "JV-1"}), (422, {"error": "account closed"}), (503, {})]
        with mock.patch.dict(os.environ, {"CONCORDIA_ERP_TOKEN": "test-token"}):
            rep = poster.post(RestAPI(self.url, timeout=5))
        self.assertEqual((rep.sent, rep.rejected, rep.timed_out), (1, 1, 1))
        self.assertEqual(poster.state["j1"]["status"], "imported")
        self.assertEqual(poster.state["j1"]["order_no"], "JV-1")
        self.assertEqual(poster.state["j2"]["status"], "ready")            # clearly refused: nothing was booked
        self.assertIn("account closed", poster.state["j2"]["note"])
        self.assertEqual(poster.state["j3"]["status"], "unknown")          # 5xx: maybe booked - a person checks
        headers, body = _ERPHandler.seen[0]
        self.assertEqual(headers["Idempotency-Key"], "j1")
        self.assertEqual(headers["Authorization"], "Bearer test-token")
        self.assertEqual(body["lines"][0], {"account": "1110", "amount": "10.00", "text": "Deposits"})

        _ERPHandler.replies = [(201, {"id": "JV-2"})]
        again = poster.post(RestAPI(self.url, timeout=5))
        self.assertEqual(again.sent, 1)                                    # only the rejected one, never 'unknown'
        self.assertEqual(poster.state["j3"]["status"], "unknown")

    def test_no_connection_is_unknown_not_rejected(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
        s.close()
        with self.assertRaises(ERPTimeout):
            RestAPI(f"http://127.0.0.1:{port}/journals", timeout=3).post(
                {"key": "j1", "day": "2025-03-04", "entity": "ENT-A", "currency": "EUR", "title": "t", "lines": []})


class FileImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())

    def tearDown(self):
        shutil.rmtree(self.tmp, ignore_errors=True)

    def test_import_files_follow_the_layout_and_can_be_proven_later(self):
        poster = Poster()
        poster.state = {"Cardinal Pay|ENT-A|EUR|2025-03-04": ready("a", "10.00"),
                        "Cardinal Pay|ENT-B|GBP|2025-03-04": ready("b", "7.50", "ENT-B", "GBP")}
        erp = FileImport(self.tmp, separator="semicolon", decimal_mark=",")
        self.assertEqual(poster.post(erp).sent, 2)
        text = (self.tmp / "Cardinal_Pay_ENT-A_EUR_2025-03-04.csv").read_text(encoding="utf-8")
        self.assertTrue(text.startswith("JournalReference;Company;PostingDate;LineNo;Account;Currency;Debit;Credit;"))
        self.assertIn(";1110;EUR;10,00;;Deposits", text)
        self.assertIn(";2100;EUR;;10,00;Wallet", text)

        reopened = FileImport(self.tmp, separator="semicolon", decimal_mark=",")      # a later run
        self.assertEqual(len(reopened.received), 2)
        self.assertEqual(reopened.balance("1110"), {("ENT-A", "EUR"): D("10.00"), ("ENT-B", "GBP"): D("7.50")})
        with self.assertRaises(ERPTimeout):                                # already delivered: a person checks
            reopened.post({"key": "Cardinal Pay|ENT-A|EUR|2025-03-04", "day": "2025-03-04", "entity": "ENT-A",
                           "currency": "EUR", "title": "t", "lines": []})


class ScheduledRunTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = Path(tempfile.mkdtemp())
        synth.generate(cls.tmp / "data", "2025-03", 7, RULES)
        cls.folders = [cls.tmp / "data" / "inbox", cls.tmp / "data" / "late"]

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def run_quietly(self, out, **kw):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = cli.run(self.folders, out, **kw)
        return code, buf.getvalue()

    def test_scheduled_posting_is_safe_to_repeat(self):
        out = self.tmp / "scheduled"
        code, text = self.run_quietly(out, post=True, erp_kind="file")
        self.assertEqual(code, 0, text)
        files = sorted((out / "erp-import").glob("*.csv"))
        self.assertEqual(len(files), 273)
        self.assertIn("Every journal reached the ERP exactly once  (273/273)", text)

        code, text = self.run_quietly(out, post=True, erp_kind="file")   # tomorrow's run, same files
        self.assertEqual(code, 0, text)
        self.assertIn("0 sent", text)
        self.assertEqual(len(list((out / "erp-import").glob("*.csv"))), 273)

    def test_a_failed_control_posts_nothing(self):
        out = self.tmp / "failed-control"
        with mock.patch("concordia.cli.checks.run", return_value=[checks.Check("a control", 0, 1)]):
            code, text = self.run_quietly(out, post=True, erp_kind="file")
        self.assertEqual(code, 1)
        self.assertIn("nothing posted", text)
        self.assertFalse((out / "erp-import").exists())
        self.assertFalse((out / "erp_state.json").exists())

    def test_runs_never_overlap(self):
        out = self.tmp / "locked"
        out.mkdir()
        (out / ".concordia.lock").write_text("pid 1", encoding="utf-8")
        code, text = self.run_quietly(out, post=True, erp_kind="file")
        self.assertEqual(code, 3)
        self.assertFalse((out / "erp-import").exists())


def _naive_fallback(ledger, psp_rows, mode, minutes):
    """The simple version: every ledger row looks at every provider row with the same amount."""
    pool = defaultdict(list)
    for p in sorted(psp_rows, key=lambda r: r.ts):
        pool[p.amount].append(p)
    pairs, rest = [], []
    for l in sorted(ledger, key=lambda r: r.ts):
        best, best_gap = None, None
        for p in pool.get(l.amount, ()):
            gap = abs((p.ts - l.ts).total_seconds())
            ok = gap <= minutes * 60 if mode == "amount_time" else \
                abs((p.day - l.ts.astimezone(p.ts.tzinfo).date()).days) <= 1
            if ok and (best is None or gap < best_gap):
                best, best_gap = p, gap
        if best is None:
            rest.append(l)
        else:
            pool[l.amount].remove(best)
            pairs.append((l, best))
    return pairs, rest, [p for ps in pool.values() for p in ps]


class FastMatcherTests(unittest.TestCase):
    def test_windowed_matcher_gives_exactly_the_same_pairs_as_the_simple_one(self):
        rnd = random.Random(3)
        for mode in ("amount_time", "amount_date"):
            ledger, provider = [], []
            for n in range(1500):
                ts = t(1) + timedelta(seconds=rnd.uniform(0, 20 * 86400))
                amount = rnd.choice(["10", "25", "50", "100"])
                ledger.append(led(f"R{n}", amount, ts))
                if rnd.random() < 0.9:
                    provider.append(psp(None, amount, (ts + timedelta(seconds=rnd.uniform(-900, 900))).astimezone(UTC),
                                        pid=f"P{n}"))
            fast = _fallback(ledger, provider, mode, 10)
            slow = _naive_fallback(ledger, provider, mode, 10)
            self.assertEqual([(l.row_id, p.provider_id) for l, p in fast[0]],
                             [(l.row_id, p.provider_id) for l, p in slow[0]], mode)
            self.assertEqual(fast[1], slow[1])
            self.assertEqual([p.provider_id for p in fast[2]], [p.provider_id for p in slow[2]])


if __name__ == "__main__":
    unittest.main()
