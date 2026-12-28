"""The monthly report card. Run: python3 -m unittest discover tests"""
import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import monthly  # noqa: E402
import review  # noqa: E402
from test_review import report, trade  # noqa: E402

LATER = date(2027, 1, 15)
FAR = "30-03-2027"      # an expiry well after these trades


def cards(*trades, today=LATER, **k):
    r = report(*trades, **k)
    r["reviews"] = review.build(r)
    return r, monthly.build(r, today)


def d(day, month="12"):
    return f"{day:02d}-{month}-2026"


class Months(unittest.TestCase):
    def test_every_month_adds_up_to_the_report(self):
        r, m = cards(*[trade(d(x, mo), "10:00", "10:30", v, expiry=FAR) for x, mo, v in
                       ((5, "10", 100), (6, "10", -40), (9, "11", 250), (1, "12", -75), (2, "12", 30))])
        self.assertEqual([x["month"] for x in m], ["2026-10", "2026-11", "2026-12"])
        self.assertAlmostEqual(sum(x["pnl"] for x in m), r["summary"]["pnl"], 2)
        self.assertEqual(sum(x["trades"] for x in m), 5)
        self.assertEqual((m[0]["pnl"], m[0]["wins"], m[0]["win_rate"], m[0]["avg"]), (60, 1, 50.0, 30))

    def test_a_trade_across_two_months(self):
        _, m = cards(trade(d(30, "11"), "10:00", "10:30", 200, expiry=FAR, out_day=d(1)))
        self.assertEqual([(x["pnl"], x["trades"], x["taken"]) for x in m], [(0, 0, 1), (200, 1, 0)])
        self.assertIsNone(m[0]["win_rate"])
        self.assertEqual((m[1]["score"], m[1]["one_thing"]), (None, None))   # its rules belong to November
        self.assertIsNone(m[1]["before"]["rows"][1]["change"])               # no average to compare with

    def test_charges(self):
        _, m = cards(trade(d(1), "10:00", "10:30", 200), trade(d(2), "10:00", "10:30", 200), ledger={"2026-12-01": 150.0})
        self.assertEqual((m[0]["charges"], m[0]["exact_days"], m[0]["closed_days"], m[0]["charges_per_trade"]), (50, 1, 2, 25))

    def test_no_trades(self):
        self.assertEqual(monthly.build({"days": [], "reviews": [], "trades": [], "patterns": []}, LATER), [])


class RulesOverAMonth(unittest.TestCase):
    def soon(self, day, second):
        return [trade(d(day), "10:00", "10:30", -100), trade(d(day), "10:40", "11:00", second)]

    def test_days_are_counted_per_rule(self):
        _, m = cards(*self.soon(1, -50), *self.soon(2, -60), trade(d(3), "10:00", "10:30", -10), trade(d(4), "10:00", "10:30", 10))
        cool = next(x for x in m[0]["rules"] if x["id"] == "cool")
        self.assertEqual((cool["broken"], cool["kept"], cool["not_tested"], cool["trades"], cool["net"]), (2, 1, 1, 2, -110))
        self.assertEqual((m[0]["clean_days"], m[0]["trading_days"], m[0]["broke"]), (2, 4, {"count": 2, "net": -110}))
        self.assertIn("2 of 4 trading days", m[0]["one_thing"]["why"])

    def test_of_two_repeated_slips_the_costlier_comes_first(self):
        often = [t for x in (1, 2) for t in [trade(d(x), f"{h}:00", f"{h}:20", -200 if h == 13 else 10) for h in (10, 11, 12, 13)]]
        _, m = cards(*often, *[t for x in (3, 4, 7) for t in self.soon(x, -20)])
        broken = {x["id"]: x["broken"] for x in m[0]["rules"] if x["status"] == "broken"}
        self.assertEqual((broken["limit"], broken["cool"]), (2, 3))
        self.assertEqual(m[0]["one_thing"]["rule"], "limit")

    def test_a_repeated_slip_comes_before_one_costly_day(self):
        often = [t for x in (1, 2) for t in [trade(d(x), f"{h}:00", f"{h}:20", 10) for h in (10, 11, 12, 13)]]
        _, m = cards(*often, *self.soon(3, -900))
        self.assertEqual([x["id"] for x in m[0]["rules"] if x["status"] == "broken"], ["limit", "cool"])
        self.assertEqual(m[0]["one_thing"]["rule"], "limit")
        self.assertIn("change it on purpose", m[0]["one_thing"]["why"])

    def test_a_month_that_broke_nothing(self):
        _, m = cards(trade(d(1), "10:00", "10:30", 10))
        self.assertEqual((m[0]["one_thing"]["kind"], m[0]["score"], m[0]["broke_pct"]), ("keep", 100, 0))

    def test_habits_that_no_rule_covers(self):
        t = trade(d(1), "10:00", "10:30", -20, expiry=d(1))
        self.assertEqual([(h["key"], h["count"], h["net"]) for h in cards(t)[1][0]["habits"]], [("expiry_day", 1, -20)])
        self.assertEqual(cards(t, no_expiry=True)[1][0]["habits"], [])      # now it's in the rules instead


class HonestComparisons(unittest.TestCase):
    def test_a_month_that_is_not_over(self):
        t = [trade(d(3, "11"), "10:00", "10:30", 10), trade(d(1), "10:00", "10:30", 10)]
        m = cards(*t, today=date(2026, 12, 20))[1]
        self.assertEqual([x["so_far"] for x in m], [False, True])
        self.assertIn("December isn't over yet", m[1]["before"]["note"])
        self.assertNotIn("isn't over", cards(*t)[1][1]["before"]["note"])

    def test_small_months_are_flagged(self):
        many = [trade(d(x, "11"), f"{h}:00", f"{h}:20", 10) for x in (3, 4, 5, 6) for h in (10, 11, 12)]
        m = cards(*many, trade(d(1), "10:00", "10:30", 10))[1]
        self.assertEqual(m[1]["before"]["note"], "December had 1 trade: too few to read much into the differences.")
        self.assertIsNone(m[0]["before"])

    def test_one_trade_behind_the_whole_month(self):
        t = [trade(d(1), "10:00", "10:30", 1000), trade(d(2), "10:00", "10:30", -50), trade(d(3), "10:00", "10:30", -30)]
        self.assertEqual(cards(*t)[1][0]["one_trade"], {"net": 1000, "without": -80})
        self.assertIsNone(cards(*[trade(d(x), "10:00", "10:30", 100) for x in (1, 2, 3)])[1][0]["one_trade"])


if __name__ == "__main__":
    unittest.main()
