import dataclasses
import io
import json
import os
import tempfile
import unittest
import urllib.error
from contextlib import redirect_stdout
from decimal import Decimal
from pathlib import Path
from unittest import mock

from concordia.agentbench import agents, task as tasks
from concordia.agentbench.answer import Answer, ItemRow, from_result
from concordia.agentbench.claude import ClaudeAgent
from concordia.agentbench.grade import grade
from concordia.cli import main
from concordia.model import Kind

FAKE_KEY = "sk-ant-test-0123456789abcdefTEST"


def through_csv(answer: Answer, folder: Path) -> Answer:
    answer.write(folder)
    return Answer.read(folder)


def engine_answer_for_plugin_test(task):
    """Used by the plug-in test: a custom agent given as module:function."""
    return agents.EngineAgent().solve(task)


class TaskTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.task = tasks.make(Path(cls.tmp.name) / "task", "small", 7)
        cls.truth = tasks.answer_key(cls.task)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_folder_does_not_give_the_answers_away(self):
        names = [p.relative_to(self.task.folder).as_posix() for p in self.task.folder.rglob("*")]
        self.assertFalse([n for n in names if "inbox" in n or "late" in n])
        self.assertIn("files/cardinal/cardinal_settlement_2025-03-18_v2.csv", names)     # corrected file is in
        self.assertNotIn("files/tally/TALLY_20250312.txt", names)                         # the late file is not
        self.assertTrue(self.task.brief_path.read_text(encoding="utf-8").startswith("# Reconciliation task"))

    def test_one_file_missing_and_every_category_planted(self):
        missing = [k for k, v in self.truth.coverage.items() if v == "missing"]
        self.assertEqual([(p, d.isoformat()) for p, d in missing], [("Tally Vouchers", "2025-03-12")])
        categories = {i.category or i.status for i in self.truth.items}
        self.assertEqual(categories, {"matched", "netted", "in transit", "ticket", "flagged", "file missing"})
        self.assertEqual(len(self.truth.fee_issues), 3)
        self.assertEqual(len(self.truth.other_adjustments), 4)

    def test_every_expected_file_is_there_except_the_planted_one(self):
        self.assertEqual(len(self.task.file_list()), 147)        # the same count as the full month
        for seed in (1, 2, 3):
            with tempfile.TemporaryDirectory() as tmp:
                self.assertEqual(len(tasks.make(Path(tmp) / "task", "small", seed).file_list()), 147, seed)

    def test_the_task_is_repeatable_and_edits_are_detected(self):
        self.assertEqual(tasks.changed_files(self.task), [])
        with tempfile.TemporaryDirectory() as tmp:
            copy = tasks.make(Path(tmp) / "task", "small", 7)
            path = copy.files / "tally" / "TALLY_20250303.txt"
            path.write_text(path.read_text(encoding="utf-8") + "x\n", encoding="utf-8")
            self.assertEqual(tasks.changed_files(copy), ["files/tally/TALLY_20250303.txt"])

    def test_an_unrelated_folder_is_never_replaced(self):
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / "mine.txt").write_text("keep me", encoding="utf-8")
            with self.assertRaises(SystemExit):
                tasks.make(tmp, "small", 7)
            self.assertTrue((Path(tmp) / "mine.txt").exists())


class GraderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.task = tasks.make(Path(cls.tmp.name) / "task", "small", 7)
        cls.truth = tasks.answer_key(cls.task)
        cls.engine = through_csv(agents.EngineAgent().solve(cls.task), Path(cls.tmp.name) / "engine")

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def grade(self, answer):
        return grade(answer, self.truth, "test")

    def copy(self, **changes) -> Answer:
        fields = {"items": list(self.engine.items), "journal_lines": list(self.engine.journal_lines),
                  "fee_rows": list(self.engine.fee_rows), "errors": []}
        return dataclasses.replace(self.engine, **(fields | changes))

    def test_the_engine_is_perfect_through_the_csv_round_trip(self):
        g = self.grade(self.engine)
        self.assertTrue(g.perfect, g.differences[:5])
        self.assertEqual(g.exceptions, (9, 9))
        self.assertEqual((g.controls_passed, len(g.controls)), (6, 6))

    def test_the_naive_agent_is_clearly_worse(self):
        g = self.grade(through_csv(agents.NaiveAgent().solve(self.task), Path(self.tmp.name) / "naive"))
        self.assertFalse(g.perfect)
        right, total = g.exceptions
        self.assertLess(right, total)
        self.assertLess(g.journals_right, g.journals_expected)
        self.assertEqual(g.fees_found, 0)
        self.assertLess(g.controls_passed, len(g.controls))

    def test_an_empty_answer_passes_no_control(self):
        g = self.grade(Answer())
        self.assertEqual(g.controls_passed, 0)
        self.assertEqual(g.rows["ledger rows missing"], len(self.truth.ledger_all))
        self.assertEqual(g.journals_missing, g.journals_expected)

    def test_a_wrong_category_is_counted_in_its_category(self):
        ans = self.copy()
        n = next(i for i, it in enumerate(ans.items) if it.category == "flagged")
        ans.items[n] = dataclasses.replace(ans.items[n], category="ticket")
        g = self.grade(ans)
        self.assertEqual((g.categories["flagged"].right, g.categories["flagged"].wrong), (0, 1))
        self.assertEqual(g.exceptions, (8, 9))
        self.assertEqual(g.extra_items, 0)

    def test_a_duplicated_row_cannot_hide_a_missing_one(self):
        ans = self.copy()
        matched = [i for i, it in enumerate(ans.items) if it.status == "matched" and len(it.ledger) == 1]
        a, b = matched[0], matched[1]
        ans.items[a] = dataclasses.replace(ans.items[a], ledger=ans.items[b].ledger)     # same row count overall
        g = self.grade(ans)
        self.assertEqual((g.rows["ledger rows missing"], g.rows["ledger rows duplicated"]), (1, 1))
        failed = [c.name for c in g.controls if not c.ok]
        self.assertIn("Every ledger row is accounted for", failed)

    def test_unknown_ids_and_treasury_movements_are_reported(self):
        settlement = next(r.provider_id for r in self.truth.provider_rows if r.kind is Kind.SETTLEMENT)
        ans = self.copy()
        ans.items += [ItemRow("ledger_only", "ticket", ("L9999999",)), ItemRow("provider_only", "ticket", (),
                                                                               (settlement,))]
        g = self.grade(ans)
        self.assertEqual((g.rows["ledger rows unknown"], g.rows["treasury movements included"]), (1, 1))
        self.assertEqual(g.extra_items, 2)
        self.assertFalse(g.perfect)

    def test_one_cent_moved_between_two_lines_is_found(self):
        ans = self.copy()
        where = {(l.journal, l.block, l.kind): n for n, l in enumerate(ans.journal_lines)}
        i, j = next((n, where[(l.journal, l.block, "cit")]) for n, l in enumerate(ans.journal_lines)
                    if l.kind == "provider" and (l.journal, l.block, "cit") in where)
        cent = Decimal("0.01")
        ans.journal_lines[i] = dataclasses.replace(ans.journal_lines[i], amount=ans.journal_lines[i].amount + cent)
        ans.journal_lines[j] = dataclasses.replace(ans.journal_lines[j], amount=ans.journal_lines[j].amount - cent)
        g = self.grade(ans)
        self.assertEqual(g.cents_off[ans.journal_lines[i].currency], Decimal("0.02"))
        self.assertEqual(g.journals_wrong, 1)
        failed = [c.name for c in g.controls if not c.ok]
        self.assertIn("Provider side of every journal = the provider's own file", failed)
        self.assertNotIn("Every journal balances (debits = credits)", failed)

    def test_a_wrong_account_is_caught_although_every_control_passes(self):
        ans = self.copy()
        i = next(n for n, l in enumerate(ans.journal_lines) if l.kind == "wallet")
        ans.journal_lines[i] = dataclasses.replace(ans.journal_lines[i], account="9999")
        g = self.grade(ans)
        self.assertEqual((g.controls_passed, g.journals_wrong), (6, 1))
        self.assertFalse(g.perfect)

    def test_a_held_journal_marked_ready_is_wrong(self):
        ans = self.copy(journal_lines=[dataclasses.replace(l, status="ready") for l in self.engine.journal_lines])
        g = self.grade(ans)
        self.assertEqual((g.journal_status_wrong, g.journals_wrong), (1, 1))

    def test_fee_breaks_missed_and_false_alarms(self):
        ans = self.copy(fee_rows=self.engine.fee_rows[1:] + [self.truth.provider_rows[0].provider_id])
        g = self.grade(ans)
        self.assertEqual((g.fees_expected, g.fees_found, g.fees_false), (3, 2, 1))

    def test_bad_lines_are_format_errors_not_crashes(self):
        texts = {"items": "status,category,ledger_rows,provider_rows\nmatch,,L1,\nledger_only,urgent,L2,\n"
                          "matched,ticket,L3,P3\nnetted,,,\n",
                 "journals": "provider,entity,currency,day,status,block,kind,account,amount\n"
                             "Cardinal Pay,ENT-A,EUR,2025-03-04,ready,deposit,provider,1110,NaN\n"
                             "Cardinal Pay,ENT-A,EUR,04/03/2025,ready,deposit,provider,1110,1.00\n"
                             "Cardinal Pay,ENT-A,EUR,2025-03-04,ready,deposit,provider,1110,1.005\n"
                             "Cardinal Pay,ENT-A,EUR,2025-03-04,posted,deposit,provider,1110,1.00\n",
                 "fee_issues": "wrong,header\nx,y\n"}
        ans = Answer.parse(texts)
        self.assertEqual((len(ans.items), len(ans.journal_lines), len(ans.fee_rows)), (0, 0, 0))
        self.assertEqual(len(ans.errors), 9)
        g = self.grade(ans)
        self.assertEqual(len(g.format_errors), 9)
        self.assertFalse(g.perfect)

    def test_absurd_numbers_and_broken_csv_are_format_errors_too(self):
        texts = {"journals": "provider,entity,currency,day,status,block,kind,account,amount\n"
                             "Cardinal Pay,ENT-A,EUR,2025-03-04,ready,deposit,provider,1110,1e30\n",
                 "items": 'status,category,ledger_rows,provider_rows\nmatched,,"L1' + "x" * 200_000 + "\n"}
        ans = Answer.parse(texts)
        self.assertEqual(len(ans.errors), 2)
        self.assertEqual(self.grade(ans).controls_passed, 0)

    def test_utf16_files_are_read_and_unreadable_files_are_format_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.engine.write(folder)
            items = folder / "items.csv"
            items.write_text(items.read_text(encoding="utf-8"), encoding="utf-16")      # PowerShell's default
            self.assertTrue(self.grade(Answer.read(folder)).perfect)
            items.write_bytes(b"status,category\n\x80\x81\xfe")                         # not text at all
            self.assertIn("cannot be read", " ".join(Answer.read(folder).errors))

    def test_a_reply_with_code_blocks_reads_like_the_files(self):
        texts = self.engine.csv_text()
        reply = "Here is my answer.\n\n" + "\n".join(f"```{n}.csv\n{t}```\n" for n, t in texts.items())
        self.assertTrue(self.grade(Answer.from_text(reply)).perfect)
        self.assertEqual(len(Answer.from_text("no blocks at all").errors), 3)


def stream(text: str, stop: str = "end_turn", error: dict | None = None):
    events = [{"type": "message_start", "message": {"model": "claude-opus-5-6",
                                                    "usage": {"input_tokens": 31000, "output_tokens": 1}}},
              {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}},
              {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "..."}},
              {"type": "content_block_stop", "index": 0},
              {"type": "content_block_start", "index": 1, "content_block": {"type": "text", "text": ""}}]
    events += [{"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": text[i:i + 700]}}
               for i in range(0, len(text), 700)]
    if error:
        events.append({"type": "error", "error": error})
    events += [{"type": "content_block_stop", "index": 1},
               {"type": "message_delta", "delta": {"stop_reason": stop}, "usage": {"output_tokens": 20000}},
               {"type": "message_stop"}]
    lines = []
    for e in events:
        lines += [f"event: {e['type']}\n".encode(), f"data: {json.dumps(e)}\n".encode(), b"\n"]
    return FakeResponse(lines)


class FakeResponse:
    def __init__(self, lines):
        self.lines = lines

    def __iter__(self):
        return iter(self.lines)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class ClaudeAgentTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        task = tasks.make(Path(cls.tmp.name) / "task", "small", 7)
        texts = from_result(tasks.answer_key(task)).csv_text()
        cls.reply = "Done.\n\n" + "\n".join(f"```{n}.csv\n{t}```\n" for n, t in texts.items())

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def setUp(self):
        self.env = mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": FAKE_KEY})
        self.env.start()
        self.requests = []
        self.out = tempfile.TemporaryDirectory()

    def tearDown(self):
        self.env.stop()
        self.out.cleanup()

    def run_claude(self, *responses):
        replies = list(responses)

        def fake_urlopen(request, timeout=None):
            self.requests.append(request)
            reply = replies.pop(0)
            if isinstance(reply, Exception):
                raise reply
            return reply

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), mock.patch("time.sleep"), \
                redirect_stdout(io.StringIO()) as printed:
            code = main(["agent-bench", "--agent", "claude", "--out", self.out.name])
        return code, printed.getvalue()

    def assert_key_never_written(self, printed: str):
        self.assertNotIn(FAKE_KEY, printed)
        for p in Path(self.out.name).rglob("*"):
            if p.is_file():
                self.assertNotIn(FAKE_KEY.encode(), p.read_bytes(), p)

    def test_a_streamed_reply_is_graded_and_the_key_never_leaks(self):
        code, printed = self.run_claude(stream(self.reply))
        self.assertEqual(code, 0, printed)
        self.assertIn("PERFECT", printed)
        request = self.requests[0]
        self.assertEqual(request.get_header("X-api-key"), FAKE_KEY)
        body = json.loads(request.data)
        self.assertEqual((body["model"], body["stream"], body["output_config"]["effort"]),
                         ("claude-opus-5-6", True, "high"))
        self.assertNotIn("fallbacks", body)
        run = json.loads((Path(self.out.name) / "claude" / "run.json").read_text(encoding="utf-8"))
        self.assertEqual((run["model"], run["usage"]["output_tokens"]), ("claude-opus-5-6", 20000))
        self.assert_key_never_written(printed)

    def test_no_key_stops_before_anything_runs(self):
        os.environ.pop("ANTHROPIC_API_KEY")
        code, printed = self.run_claude()
        self.assertEqual(code, 2)
        self.assertIn("ANTHROPIC_API_KEY is not set", printed)
        self.assertEqual(self.requests, [])

    def test_a_key_with_a_line_break_is_refused_without_showing_it(self):
        os.environ["ANTHROPIC_API_KEY"] = "sk-ant-abc\nSECRETPART"
        code, printed = self.run_claude()
        self.assertEqual(code, 2)
        self.assertNotIn("SECRETPART", printed)
        self.assertEqual(self.requests, [])

    def test_a_refusal_is_a_failed_run(self):
        code, printed = self.run_claude(stream("", stop="refusal"))
        self.assertEqual(code, 1)
        self.assertIn("FAILED: Claude declined", printed)
        self.assertFalse((Path(self.out.name) / "claude" / "report.txt").exists())

    def test_a_reply_cut_off_at_max_tokens_is_not_graded(self):
        code, printed = self.run_claude(stream(self.reply[:5000], stop="max_tokens"))
        self.assertEqual(code, 1)
        self.assertIn("cut off", printed)
        self.assertFalse((Path(self.out.name) / "claude" / "report.txt").exists())

    def test_a_stream_error_is_a_failed_run(self):
        code, printed = self.run_claude(stream(self.reply[:100], error={"type": "overloaded_error",
                                                                         "message": "Overloaded"}))
        self.assertEqual(code, 1)
        self.assertIn("overloaded_error", printed)

    def test_a_rejected_key_is_reported_without_the_key(self):
        body = io.BytesIO(b'{"type":"error","error":{"type":"authentication_error","message":"invalid x-api-key"}}')
        code, printed = self.run_claude(urllib.error.HTTPError("https://api", 401, "Unauthorized", {}, body))
        self.assertEqual(code, 1)
        self.assertIn("HTTP 401", printed)
        self.assert_key_never_written(printed)

    def test_an_overloaded_api_is_retried(self):
        busy = urllib.error.HTTPError("https://api", 529, "Overloaded", {}, io.BytesIO(b"{}"))
        code, printed = self.run_claude(busy, stream(self.reply))
        self.assertEqual((code, len(self.requests)), (0, 2), printed)

    def test_the_full_month_is_refused(self):
        with self.assertRaises(agents.AgentError):
            ClaudeAgent().solve(tasks.Task(Path(self.out.name), "full", 7))


class CommandTests(unittest.TestCase):
    def run_main(self, *args):
        with redirect_stdout(io.StringIO()) as printed:
            code = main(["agent-bench", *args])
        return code, printed.getvalue()

    def test_the_default_run_writes_every_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, printed = self.run_main("--out", tmp)
            self.assertEqual(code, 0, printed)
            for name in ("summary.txt", "scores.csv", "engine/report.txt", "engine/differences.csv",
                         "engine/answer/items.csv", "naive/report.txt", "task/TASK.md"):
                self.assertTrue((Path(tmp) / name).exists(), name)
            self.assertIn(" engine              9/9", printed)

    def test_an_outside_agent_folder_can_be_graded(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertEqual(self.run_main("--task-only", "--out", tmp)[0], 0)
            folder = Path(tmp) / "outside-task"
            task = tasks.open_task(folder)
            agents.EngineAgent().solve(task).write(folder / "answer")
            code, printed = self.run_main("--grade", str(folder), "--out", tmp)
            self.assertEqual(code, 0)
            self.assertIn("PERFECT", printed)
            self.assertEqual(self.run_main("--task-only", "--out", tmp)[0], 2)      # never wipes an answer
            path = folder / "files" / "platform_ledger_2025-03.csv"
            path.write_text(path.read_text(encoding="utf-8").replace(",75.00,", ",76.00,", 1), encoding="utf-8")
            self.assertIn("WARNING: 1 task file(s) differ", self.run_main("--grade", str(folder), "--out", tmp)[1])

    def test_a_custom_agent_plugs_in_and_a_broken_one_fails_cleanly(self):
        with tempfile.TemporaryDirectory() as tmp:
            code, printed = self.run_main("--agent", f"{__name__}:engine_answer_for_plugin_test", "--out", tmp)
            self.assertEqual(code, 0, printed)
            self.assertIn("perfect", printed)
            code, printed = self.run_main("--agent", f"{__name__}:BrokenAgent", "--out", tmp)
            self.assertEqual(code, 1)
            self.assertIn("FAILED: ZeroDivisionError", printed)


class BrokenAgent:
    name = "broken"

    def solve(self, task):
        return 1 / 0


if __name__ == "__main__":
    unittest.main()
