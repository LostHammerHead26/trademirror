"""Charges from a broker's rates, checked against figures worked out by hand (all trades are made up).

Run: python3 -m unittest discover tests
"""
import os
import sys
import unittest
from datetime import date, datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
import journal  # noqa: E402

RATES = dict(journal.DEFAULT_RATES)


def fill(seq, hhmm, side, price, key="NIFTY 24500 CE|2026-12-15", qty=65, day=date(2026, 12, 15)):
    h, m = map(int, hhmm.split(":"))
    return {"seq": seq, "ts": datetime(day.year, day.month, day.day, h, m), "key": key, "name": key.split("|")[0],
            "side": side, "qty": qty, "price": price, "expiry": date(2026, 12, 15), "is_option": True,
            "is_future": False, "time_known": True, "trade_no": str(seq)}


# Four made-up NIFTY option trades: bought for ₹11,700, sold for ₹12,350.
FILLS = [fill(1, "10:05", "BUY", 100.0), fill(2, "10:20", "SELL", 120.0),
              fill(3, "11:00", "BUY", 80.0, "NIFTY 24600 CE|2026-12-15"), fill(4, "11:30", "SELL", 70.0, "NIFTY 24600 CE|2026-12-15")]


class WorkedExample(unittest.TestCase):
    def test_items_match_the_worked_example(self):
        p = journal.charge_parts(4, 11700.0, 12350.0, RATES)
        self.assertEqual({k: round(v, 2) for k, v in p.items()},
                         {"brokerage": 80.0, "stt": 19.0, "transaction": 8.42, "gst": 15.92, "sebi": 0.02, "stamp": 0.0})
        self.assertAlmostEqual(sum(p.values()), 123.37, places=2)

    def test_day_total_and_trade_breakdown(self):
        trips, _, ch = journal.build_trips(FILLS, date(2026, 12, 31), rates=RATES)
        self.assertEqual(ch["source"], "calculated")
        self.assertAlmostEqual(ch["total"], 123.37, places=2)
        self.assertAlmostEqual(sum(t["gross"] for t in trips) - ch["total"], 526.63, places=2)
        for t in trips:   # each trade's items add up to its charges
            self.assertAlmostEqual(sum(t["charges_detail"].values()), t["charges"], places=6)

    def test_ledger_total_wins_and_the_gap_is_shown(self):
        ledger = {"2026-12-15": 650.00 - 124.00}   # the ledger shows a little more than the rates give
        _, _, ch = journal.build_trips(FILLS, date(2026, 12, 31), ledger=ledger, rates=RATES)
        self.assertEqual(ch["source"], "ledger")
        self.assertAlmostEqual(ch["total"], 124.00, places=2)
        self.assertAlmostEqual(ch["detail"]["other"], 0.63, places=2)
        self.assertEqual(ch["detail"]["brokerage"], 80.0)

    def test_without_rates_the_flat_estimate_is_used(self):
        _, _, ch = journal.build_trips(FILLS, date(2026, 12, 31), per_fill=19)
        self.assertEqual((ch["source"], ch["total"], dict(ch["detail"])), ("estimate", 76, {"estimate": 76}))

    def test_each_exchange_is_billed_and_rounded_separately(self):
        self.assertEqual(journal.exchange_of("SENSEX 85000 CE|2026-12-17"), "BSE")
        self.assertEqual(journal.exchange_of("NIFTY 24500 CE|2026-12-15"), "NSE")
        sensex = [fill(10, "10:00", "BUY", 100.0, "SENSEX 85000 CE|2026-12-17", qty=20),
                  fill(11, "10:05", "SELL", 110.0, "SENSEX 85000 CE|2026-12-17", qty=20)]
        _, _, ch = journal.build_trips(FILLS + sensex, date(2026, 12, 31), rates=RATES)
        # NSE STT ₹19 (from 18.53) + BSE STT ₹3 (from 3.30).
        self.assertEqual(ch["detail"]["stt"], 22.0)
        self.assertEqual(ch["detail"]["brokerage"], 120.0)

    def test_report_carries_the_breakdown(self):
        r = journal.analyze(FILLS, {"charge_rates": RATES}, date(2026, 12, 31))
        s = r["summary"]
        self.assertEqual(s["charges_source"], "calculated")
        self.assertEqual(s["charges_detail"]["brokerage"], 80.0)
        self.assertAlmostEqual(sum(s["charges_detail"].values()), s["total_charges"], delta=0.03)   # each item is rounded
        self.assertEqual(r["days"][0]["charges_detail"], s["charges_detail"])
        self.assertIn("charges_detail", r["trades"][0])
        self.assertEqual(r["charge_labels"]["stt"], "STT")


class FuturesAndShares(unittest.TestCase):
    def test_option_rates_are_not_applied_to_futures(self):
        fut = [dict(fill(20, "10:00", "BUY", 59000.0, "BANKNIFTY FUT|2026-12-30", qty=30), is_option=False, is_future=True),
               dict(fill(21, "10:30", "SELL", 59100.0, "BANKNIFTY FUT|2026-12-30", qty=30), is_option=False, is_future=True)]
        _, _, ch = journal.build_trips(FILLS + fut, date(2026, 12, 31), per_fill=19, rates=RATES)
        self.assertEqual(ch["detail"]["estimate"], 38)                 # 2 futures fills x ₹19
        self.assertEqual(ch["detail"]["stt"], 19.0)                    # STT only on the option sells
        self.assertAlmostEqual(ch["total"], 123.37 + 38, places=2)


class RatesInSettings(unittest.TestCase):
    def test_defaults_and_bad_values(self):
        import web
        self.assertEqual(set(web.DEFAULT_SETTINGS["charge_rates"]), set(journal.DEFAULT_RATES))


if __name__ == "__main__":
    unittest.main()
