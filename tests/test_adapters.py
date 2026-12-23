import json
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path

from concordia.adapters import detect, load_folders
from concordia.model import Kind

from helpers import RULES


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        path = self.dir / name
        path.write_text(text, encoding="utf-8")
        return path

    def test_card_acquirer_signs_fees_and_declines(self):
        path = self.write("cardinal_settlement_2025-03-04.csv",
                          "txn_id,merchant_account,created_utc,type,amount,currency,fee,order_ref,status\n"
                          "CP1,CP-EUR-001,2025-03-04T10:00:00Z,SALE,50.00,EUR,0.80,D1,APPROVED\n"
                          "CP2,CP-EUR-001,2025-03-04T11:00:00Z,PAYOUT,200.00,EUR,0.50,W1,APPROVED\n"
                          "CP3,CP-EUR-001,2025-03-04T11:30:00Z,SALE,50.00,EUR,0.80,,DECLINED\n")
        reader = detect(path)
        rows = reader.read(path, RULES)
        self.assertEqual(reader.NAME, "Cardinal Pay")
        self.assertEqual([r.amount for r in rows], [Decimal("50.00"), Decimal("-200.00")])
        self.assertEqual([r.fee for r in rows], [Decimal("-0.80"), Decimal("-0.50")])
        self.assertEqual(rows[1].kind, Kind.WITHDRAWAL)

    def test_ewallet_title_line_embedded_reference_and_file_day(self):
        path = self.write("quill_transactions_2025-03-05.csv",
                          "QUILL WALLET | DAILY STATEMENT\n"
                          "Booked (UTC),Entry,Merchant Ref,Wallet,Entry Type,Gross,Ccy,Charge,Charge Code,State\n"
                          "04.03.2025 23:59:58,abc,M-D42,QW-EUR,CUSTOMER_LOAD,25.00,EUR,-1.13,LOAD,SETTLED\n"
                          "04.03.2025 10:00:00,top,,QW-EUR,MERCHANT_FUNDING,5000.00,EUR,0.00,,SETTLED\n"
                          "04.03.2025 11:00:00,bad,M-D43,QW-EUR,CUSTOMER_LOAD,30.00,EUR,0.00,LOAD,FAILED\n")
        reader = detect(path)
        rows = reader.read(path, RULES)
        self.assertEqual(len(rows), 2)                                         # the failed row is skipped
        self.assertEqual(rows[0].ref, "D42")
        self.assertEqual(rows[0].day.isoformat(), "2025-03-04")
        self.assertEqual(rows[1].kind, Kind.SETTLEMENT)
        self.assertEqual(reader.file_day(path).isoformat(), "2025-03-04")      # file of the 5th = the 4th

    def test_open_banking_json(self):
        doc = {"provider": "Lumen Open Banking", "account": "LOB-EUR", "transactions": [
            {"id": "x1", "booked_at": "2025-03-04T00:30:00+01:00", "direction": "DEBIT", "amount": "80.00",
             "currency": "EUR", "category": "PAYOUT", "end_to_end_id": None, "fee": "0.35"}]}
        path = self.write("lumen_LOB-EUR_2025-03-04.json", json.dumps(doc, indent=2))
        rows = detect(path).read(path, RULES)
        self.assertEqual(rows[0].amount, Decimal("-80.00"))
        self.assertIsNone(rows[0].ref)
        self.assertEqual(rows[0].day.isoformat(), "2025-03-04")                # its own clock, not UTC (the 3rd)

    def test_voucher_decimal_commas_and_local_clock(self):
        path = self.write("TALLY_20250304.txt", "DATE;TIME;TERMINAL;SERIAL;AMOUNT;CUR;COMMISSION\n"
                                                "04/03/2025;19:30:00;T-0001;1111-2222-3333;25,00;CAD;2,00\n")
        row = detect(path).read(path, RULES)[0]
        self.assertEqual((row.amount, row.fee), (Decimal("25.00"), Decimal("-2.00")))
        self.assertEqual(row.ts.utcoffset().total_seconds(), -5 * 3600)

    def test_unknown_files_are_reported_not_guessed(self):
        self.write("balance.json", json.dumps({"balance": "1"}))
        self.write("notes.txt", "hello")
        res = load_folders([self.dir], RULES)
        self.assertEqual(len(res.unknown), 2)
        self.assertEqual(res.rows, [])

    def test_corrected_file_replaces_the_first_issue(self):
        header = "txn_id,merchant_account,created_utc,type,amount,currency,fee,order_ref,status\n"
        self.write("cardinal_settlement_2025-03-18.csv",
                   header + "CP1,CP-EUR-001,2025-03-18T10:00:00Z,SALE,50.00,EUR,0.80,D1,APPROVED\n")
        self.write("cardinal_settlement_2025-03-18_v2.csv",
                   header + "CP1,CP-EUR-001,2025-03-18T10:00:00Z,SALE,50.00,EUR,0.80,D1,APPROVED\n"
                            "CP2,CP-EUR-001,2025-03-18T12:00:00Z,SALE,120.00,EUR,1.78,D2,APPROVED\n")
        res = load_folders([self.dir], RULES)
        self.assertEqual(sorted(r.provider_id for r in res.rows), ["CP1", "CP2"])
        self.assertEqual(res.replaced, 1)
        self.assertTrue(all(r.source_file.endswith("_v2.csv") for r in res.rows))

    def test_a_broken_file_does_not_stop_the_run(self):
        header = "txn_id,merchant_account,created_utc,type,amount,currency,fee,order_ref,status\n"
        self.write("cardinal_settlement_2025-03-01.csv",
                   header + "CP1,CP-EUR-001,2025-03-01T10:00:00Z,SALE,50.00,EUR,0.80,D1,APPROVED\n")
        self.write("cardinal_settlement_2025-03-02.csv", header + "CP2,CP-EUR-001,not-a-date,SALE,x,EUR,0,D2,APPROVED\n")
        res = load_folders([self.dir], RULES)
        self.assertEqual(len(res.rows), 1)
        self.assertEqual(len(res.errors), 1)


if __name__ == "__main__":
    unittest.main()
