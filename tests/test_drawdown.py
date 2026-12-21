"""Drawdown card (Feature 3). Run: python3 -m unittest discover tests"""
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
import insights  # noqa: E402
import journal  # noqa: E402
import uploads  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(ROOT, "site", "py", "sample", "sample_tradebook.csv")
SETTINGS = {"max_trades_per_day": 4, "daily_loss_limit": 1500, "revenge_window_minutes": 15, "no_expiry": False}


def days(*pnls):
    return [{"date": f"2026-12-{1 + i:02d}", "pnl": p} for i, p in enumerate(pnls)]


class Drawdown(unittest.TestCase):
    def test_no_trades(self):
        self.assertIsNone(insights.drawdown([]))

    def test_one_trade(self):
        up = insights.drawdown(days(500))
        self.assertIsNone(up["largest"])
        self.assertTrue(up["current"]["at_peak"])
        down = insights.drawdown(days(-300))                  # a loss straight away: fall from ₹0
        self.assertEqual((down["largest"]["amount"], down["largest"]["peak_date"], down["largest"]["low_date"]), (300, None, "2026-12-01"))
        self.assertEqual((down["current"]["amount"], down["current"]["days_since_peak"]), (300, 1))

    def test_largest_fall_and_recovery(self):
        d = insights.drawdown(days(1000, -400, -300, 200, 600, -100))
        L = d["largest"]
        self.assertEqual((L["amount"], L["peak_date"], L["low_date"]), (700, "2026-12-01", "2026-12-03"))
        self.assertEqual((L["recovered"], L["recovered_date"], L["days_to_recover"]), (True, "2026-12-05", 2))
        c = d["current"]
        self.assertEqual((c["amount"], c["peak_date"], c["days_since_peak"], c["at_peak"]), (100, "2026-12-05", 1, False))

    def test_getting_back_exactly_to_the_peak_counts_as_recovered(self):
        L = insights.drawdown(days(1000, -500, 500))["largest"]
        self.assertTrue(L["recovered"])
        self.assertEqual(insights.drawdown(days(1000, -500, 499))["largest"]["recovered"], False)

    def test_not_recovered_and_the_bigger_of_two_falls(self):
        L = insights.drawdown(days(500, -200, 400, -900, 100))["largest"]
        self.assertEqual((L["amount"], L["peak_date"], L["low_date"], L["recovered"]), (900, "2026-12-03", "2026-12-04", False))


class FromTrades(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.p = mock.patch.multiple(uploads, DATA_DIR=self.dir, FOLDER=os.path.join(self.dir, "uploads"),
                                     INDEX_FILE=os.path.join(self.dir, "uploads.json"))
        self.p.start()

    def tearDown(self):
        self.p.stop()
        shutil.rmtree(self.dir)

    def test_uses_net_after_charges_booked_on_the_exit_date(self):
        with open(SAMPLE, "rb") as f:
            fills, _ = journal.parse_tradebook_bytes(f.read())
        r = journal.analyze(fills, SETTINGS, date(2026, 12, 31))
        d = insights.drawdown(r["days"])
        self.assertAlmostEqual(d["current"]["total"], r["summary"]["pnl"], places=1)    # same net P&L as everywhere else
        overnight = [t for t in r["trades"] if t["in_date"] != t["out_date"]]
        for t in overnight:   # an overnight trade's P&L sits on the day it closed
            self.assertIn(t["out_date"], {x["date"] for x in r["days"]})

    def test_reuploading_the_same_file_changes_nothing(self):
        with open(SAMPLE, "rb") as f:
            data = f.read()
        uploads.add("tradebook", data, "a.csv")
        before = insights.drawdown(journal.analyze(uploads.combined_fills()[0], SETTINGS, date(2026, 12, 31))["days"])
        uploads.add("tradebook", data, "a.csv")
        uploads.add("tradebook", ("\n".join(data.decode().splitlines()[:30]) + "\n").encode(), "part.csv")
        after = insights.drawdown(journal.analyze(uploads.combined_fills()[0], SETTINGS, date(2026, 12, 31))["days"])
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
