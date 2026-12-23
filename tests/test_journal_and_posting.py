import unittest
from datetime import date

from concordia.journal import build
from concordia.model import LedgerType
from concordia.posting import FakeERP, Poster

from helpers import RULES, UTC, D, led, psp, t

COVERED = {("Cardinal Pay", date(2025, 3, d)): "file" for d in range(1, 32)}


def journal_for(ledger, provider, coverage=COVERED):
    return build(ledger, provider, coverage, RULES)


class JournalTests(unittest.TestCase):
    def test_journal_balances_and_ties_both_sides_to_their_source(self):
        ledger = [led("D1", "100", t(4)), led("W1", "-40", t(4), LedgerType.PAYOUT_REQUESTED)]
        provider = [psp("D1", "100", t(4, 11, 0, UTC), fee="-1.50")]          # payout arrives tomorrow
        j = journal_for(ledger, provider)[0]
        self.assertEqual(j.total, 0)
        by_kind = {}
        for l in j.lines:
            by_kind[(l.kind, l.block)] = by_kind.get((l.kind, l.block), 0) + l.amount
        self.assertEqual(by_kind[("provider", "deposit")], D("100.00"))      # = the provider file
        self.assertEqual(by_kind[("wallet", "deposit")], D("-100.00"))       # = the platform ledger
        self.assertEqual(by_kind[("wallet", "withdrawal")], D("40.00"))
        self.assertEqual(by_kind[("cit", "withdrawal")], D("-40.00"))        # not paid yet: in transit
        self.assertEqual(by_kind[("fee", "deposit")], D("1.50"))

    def test_own_day_rule(self):
        # 00:30 on the 5th on the platform clock (UTC+1) is 23:30 on the 4th on the provider's clock (UTC)
        ledger = [led("D1", "100", t(5, 0, 30))]
        provider = [psp("D1", "100", t(4, 23, 30, UTC))]
        days = {(j.day.day, l.kind): l.amount for j in journal_for(ledger, provider) for l in j.lines}
        self.assertEqual(days[(4, "provider")], D("100.00"))
        self.assertEqual(days[(4, "cit")], D("-100.00"))
        self.assertEqual(days[(5, "wallet")], D("-100.00"))
        self.assertEqual(days[(5, "cit")], D("100.00"))                      # reverses the next day

    def test_missing_file_holds_the_journal(self):
        coverage = dict(COVERED)
        coverage[("Cardinal Pay", date(2025, 3, 4))] = "missing"
        j = journal_for([led("D1", "100", t(4))], [], coverage)[0]
        self.assertEqual(j.status, "held")


class PostingTests(unittest.TestCase):
    def setUp(self):
        self.ledger = [led("D1", "100", t(4)), led("D2", "50", t(5))]
        self.provider = [psp("D1", "100", t(4, 11, 0, UTC)), psp("D2", "50", t(5, 11, 0, UTC))]

    def test_nothing_is_ever_posted_twice(self):
        poster, erp = Poster(), FakeERP()
        poster.sync(journal_for(self.ledger, self.provider))
        self.assertEqual(poster.post(erp).sent, 2)
        poster.sync(journal_for(self.ledger, self.provider))                # same data, rebuilt
        self.assertEqual(poster.post(erp).sent, 0)
        self.assertEqual(len(erp.received), 2)

    def test_timeout_is_never_retried_blindly(self):
        poster, erp = Poster(), FakeERP()
        js = journal_for(self.ledger, self.provider)
        poster.sync(js)
        erp.time_out_on.add(js[0].key)
        rep = poster.post(erp)
        self.assertEqual((rep.sent, rep.timed_out), (1, 1))
        self.assertEqual(poster.status(js[0].key), "unknown")
        self.assertEqual(poster.post(erp).sent, 0)                          # not re-sent on its own
        poster.release(js[0].key)                                           # a person checked the ERP
        self.assertEqual(poster.post(erp).sent, 1)

    def test_changed_data_posts_only_the_difference(self):
        poster, erp = Poster(), FakeERP()
        poster.sync(journal_for(self.ledger, [self.provider[0]]))           # the 5th: provider file incomplete
        poster.post(erp)
        rep = poster.sync(journal_for(self.ledger, self.provider))          # corrected file arrives
        self.assertEqual(rep.corrections, 1)
        poster.post(erp)
        correction = erp.received[-1]
        self.assertIn("correction", correction["key"])
        self.assertEqual(sorted(D(a) for _, a, _ in correction["lines"]), [D("-50.00"), D("50.00")])
        self.assertEqual(poster.post(erp).sent, 0)
        self.assertEqual(poster.sync(journal_for(self.ledger, self.provider)).corrections, 0)

    def test_state_survives_a_restart(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as tmp:
            state = Path(tmp) / "state.json"
            first = Poster(state)
            first.sync(journal_for(self.ledger, self.provider))
            first.post(FakeERP())
            again = Poster(state)                                           # the app was closed and reopened
            again.sync(journal_for(self.ledger, self.provider))
            self.assertEqual(again.post(FakeERP()).sent, 0)


if __name__ == "__main__":
    unittest.main()
