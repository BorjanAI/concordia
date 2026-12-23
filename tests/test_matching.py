import unittest
from datetime import date, timedelta

from concordia.ledger import attribute_adjustments, classify_reversals
from concordia.matching import match_one, reconcile
from concordia.model import LedgerType, clock

from helpers import PLATFORM, RULES, UTC, D, led, psp, t

MONTH = (date(2025, 3, 1), date(2025, 3, 31))
CARD = RULES.providers["Cardinal Pay"]
KEY = ("Cardinal Pay", "ENT-A", "EUR")


class MatchingTests(unittest.TestCase):
    def test_pass1_reference_matches_across_days_and_clocks(self):
        ledger = [led("W1", "-100", t(10, 23, 50), LedgerType.PAYOUT_REQUESTED)]
        provider = [psp("W1", "-100", t(11, 9, 0, UTC))]                 # paid the next morning
        items = match_one(KEY, ledger, provider, CARD, {})
        self.assertEqual([(i.status, i.method) for i in items], [("matched", "reference")])

    def test_partial_cancellation_matches_the_amount_actually_paid(self):
        ledger = [led("W2", "-300", t(24, 9), LedgerType.PAYOUT_REQUESTED), led("W2", "120", t(24, 10), LedgerType.PAYOUT_CANCELLED)]
        items = match_one(KEY, ledger, [psp("W2", "-180", t(24, 14))], CARD, classify_reversals(ledger))
        self.assertEqual(items[0].status, "matched")
        self.assertEqual(items[0].note, "partial reversal")

    def test_request_and_cancellation_net_to_zero(self):
        ledger = [led("W3", "-80", t(5), LedgerType.PAYOUT_REQUESTED), led("W3", "80", t(6), LedgerType.PAYOUT_CANCELLED)]
        items = match_one(KEY, ledger, [], CARD, classify_reversals(ledger))
        self.assertEqual([(i.status, i.note) for i in items], [("netted", "netted")])

    def test_cancelled_on_the_platform_but_paid_anyway_is_an_exception(self):
        ledger = [led("W4", "-260", t(11, 10), LedgerType.PAYOUT_REQUESTED), led("W4", "260", t(11, 13), LedgerType.PAYOUT_CANCELLED)]
        items = match_one(KEY, ledger, [psp("W4", "-260", t(11, 11))], CARD, classify_reversals(ledger))
        self.assertEqual(items[0].status, "amount_difference")
        self.assertIn("paid by the provider", items[0].note)

    def test_reversal_of_an_earlier_period_is_flagged_not_netted(self):
        ledger = [led("W5", "90", t(3), LedgerType.PAYOUT_CANCELLED)]
        self.assertEqual(classify_reversals(ledger)["W5"], "reversal of an earlier period's request")

    def test_pass2_amount_and_date_when_the_reference_is_missing(self):
        lumen = RULES.providers["Lumen Open Banking"]
        ledger = [led("W6", "-433.17", t(8, 20), LedgerType.PAYOUT_REQUESTED, provider=lumen.name)]
        provider = [psp(None, "-433.17", t(9, 1, 0, clock(1)), provider=lumen.name, pid="x")]
        items = match_one((lumen.name, "ENT-A", "EUR"), ledger, provider, lumen, {})
        self.assertEqual([(i.status, i.method) for i in items], [("matched", "amount+date")])

    def test_pass3_amount_and_time_picks_the_closest(self):
        tally = RULES.providers["Tally Vouchers"]
        local = clock(-5)
        ledger = [led("D1", "25", t(4, 15, 0), provider=tally.name, entity="ENT-D", currency="CAD"),
                  led("D2", "25", t(4, 15, 6), provider=tally.name, entity="ENT-D", currency="CAD")]
        provider = [psp(None, "25", t(4, 9, 6, local) + timedelta(seconds=20), provider=tally.name, pid="b",
                        entity="ENT-D", currency="CAD"),
                    psp(None, "25", t(4, 9, 0, local) + timedelta(seconds=20), provider=tally.name, pid="a",
                        entity="ENT-D", currency="CAD")]
        items = match_one((tally.name, "ENT-D", "CAD"), ledger, provider, tally, {})
        pairs = sorted((i.ledger[0].ref, i.psp[0].provider_id) for i in items)
        self.assertEqual(pairs, [("D1", "a"), ("D2", "b")])

    def test_exceptions_are_classified(self):
        ledger = [led("D10", "50", t(1, 0, 30)),          # first days of the month -> in transit
                  led("D11", "75", t(9)),                 # mid-month -> ticket
                  led("D12", "60", t(31, 22))]            # last days -> in transit
        coverage = {("Cardinal Pay", date(2025, 3, d)): "file" for d in range(1, 32)}
        items = reconcile(ledger, [], RULES, coverage, MONTH)
        self.assertEqual({i.reference: i.category for i in items},
                         {"D10": "in transit", "D11": "ticket", "D12": "in transit"})

    def test_missing_file_is_not_a_ticket(self):
        ledger = [led("D20", "50", t(12), provider="Tally Vouchers", entity="ENT-D", currency="CAD")]
        coverage = {("Tally Vouchers", date(2025, 3, 12)): "missing"}
        items = reconcile(ledger, [], RULES, coverage, MONTH)
        self.assertEqual(items[0].category, "file missing")

    def test_manual_adjustments_are_attributed_or_listed(self):
        rows = [led("R1", "500", t(7), LedgerType.ADJUSTMENT, provider=None, reason="PAYIN:QuillPay"),
                led("A1", "10", t(4), LedgerType.ADJUSTMENT, provider=None, reason="Loyalty credit - Spring promo")]
        kept, other = attribute_adjustments(rows, RULES)
        self.assertEqual([r.provider for r in kept], ["Quill Wallet"])
        self.assertEqual([r.reason for r in other], ["Loyalty credit - Spring promo"])


if __name__ == "__main__":
    unittest.main()
