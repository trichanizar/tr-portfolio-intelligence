"""Calculation rules, on made-up rows. Run: python -m unittest discover -s tests -t ."""
import tempfile
import unittest
from pathlib import Path

from tracker import tickers
from tracker.flows import classify, merchant
from tracker.positions import reconstruct


def row(**k):
    base = dict(datetime="2025-01-01T10:00:00Z", date="2025-01-01", category="TRADING",
                type="BUY", symbol="X", shares="", price="", amount="", fee="", tax="")
    base.update(k)
    return base


class PositionRulesTest(unittest.TestCase):
    def test_private_buy_without_amount_uses_shares_x_price(self):
        r = reconstruct([row(shares="2", price="100")])
        self.assertAlmostEqual(r.positions["X"].cost, 200)

    def test_sell_reduces_cost_pro_rata_and_realizes_gain(self):
        r = reconstruct([row(shares="10", price="10", amount="-100"),
                         row(datetime="2025-01-02T10:00:00Z", date="2025-01-02", type="SELL",
                             shares="-4", price="15", amount="60")])
        p = r.positions["X"]
        self.assertAlmostEqual(p.cost, 60)
        self.assertAlmostEqual(p.shares, 6)
        self.assertAlmostEqual(r.realized_pnl, 20)  # 60 - 40

    def test_dividend_shares_are_not_a_movement(self):
        r = reconstruct([row(type="DIVIDEND", category="CASH", shares="5", amount="1", tax="-0.2")])
        self.assertEqual(r.positions, {})
        self.assertAlmostEqual(r.passive_income, 0.8)

    def test_bonus_issue_zero_cost(self):
        r = reconstruct([row(type="BONUS_ISSUE", category="CORPORATE_ACTION", shares="3")])
        self.assertEqual(r.positions["X"].shares, 3)
        self.assertEqual(r.positions["X"].cost, 0)


class FlowRulesTest(unittest.TestCase):
    def test_card_payment_is_spending_by_mcc(self):
        c = classify(row(type="CARD_TRANSACTION", category="CASH", name="UBER *EATS PENDING", mcc_code="5812", amount="-12.5"))
        self.assertEqual(c, ("Dépenses", "Restaurants & bars", "Uber Eats", 12.5))

    def test_merchant_name_cleanup(self):
        self.assertEqual(merchant("SUMUP *CAFE DU COIN 1234"), "Cafe Du Coin")

    def test_incoming_transfer(self):
        c = classify(row(type="CUSTOMER_INBOUND", category="CASH", counterparty_name="JANE DOE", amount="500"))
        self.assertEqual(c[:2], ("Entrées", "Virements reçus"))


class TickerTableTest(unittest.TestCase):
    def test_reads_excel_semicolon_file_with_bom(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "tickers.csv"
            p.write_text("﻿isin;name;yahoo_symbol;currency;source;note;groupe\nUS0000000001;Test;TST.DE;EUR;manuel;;Tech\n",
                         encoding="utf-8")
            t = tickers.read_table(p)
            self.assertEqual(t["US0000000001"]["yahoo_symbol"], "TST.DE")
            tickers.write_table(p, t)                     # rewritten with commas
            self.assertEqual(tickers.read_table(p)["US0000000001"]["groupe"], "Tech")


if __name__ == "__main__":
    unittest.main()
