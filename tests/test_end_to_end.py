import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from concordia import checks, pipeline, synth
from concordia.cli import main

from helpers import RULES


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.data = Path(cls.tmp.name) / "data"
        synth.generate(cls.data, "2025-03", 7, RULES)
        cls.res = pipeline.run([cls.data / "inbox", cls.data / "late"], RULES)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_every_control_passes(self):
        failed = [c.name for c in checks.run(self.res) if not c.ok]
        self.assertEqual(failed, [])

    def test_the_planted_problems_are_found(self):
        tickets = {(i.provider, i.status) for i in self.res.exceptions if i.category == "ticket"}
        self.assertEqual(tickets, {("Cardinal Pay", "ledger_only"), ("Cardinal Pay", "amount_difference"),
                                   ("Lumen Open Banking", "provider_only"), ("Quill Wallet", "amount_difference")})
        self.assertEqual(len(self.res.fee_issues), 3)
        self.assertEqual(len(self.res.load.unknown), 1)
        self.assertEqual(len(self.res.other_adjustments), 4)

    def test_the_run_is_deterministic(self):
        again = pipeline.run([self.data / "inbox", self.data / "late"], RULES)
        self.assertEqual([j.fingerprint for j in again.journals], [j.fingerprint for j in self.res.journals])

    def test_demo_command(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()) as out:
            code = main(["demo", "--out", tmp])
            self.assertTrue((Path(tmp) / "dashboard.html").exists())
        self.assertEqual(code, 0, out.getvalue())
        self.assertNotIn("FAIL", out.getvalue())


if __name__ == "__main__":
    unittest.main()
