"""Trade replay. Run: python3 -m unittest discover tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import replay  # noqa: E402
from test_review import report, trade  # noqa: E402

DAY, ISO = "15-12-2026", "2026-12-15"


def day(*trades, date=ISO, **k):
    r = report(*trades, **k)
    return r, replay.build(r)[date]


class Order(unittest.TestCase):
    def test_a_day_in_the_order_it_happened(self):
        r, p = day(trade(DAY, "10:00", "10:30", 100), trade(DAY, "11:00", "11:20", -40))
        self.assertEqual([(e["time"], e["kind"], e["booked"], e["open_now"]) for e in p["events"]],
                         [("10:00", "open", 0, 1), ("10:30", "close", 100, 0), ("11:00", "open", 100, 1), ("11:20", "close", 60, 0)])
        self.assertEqual(p["events"][-1]["booked"], r["days"][0]["pnl"])

    def test_an_opening_never_gives_away_its_result(self):
        r, p = day(trade(DAY, "10:00", "10:30", -987))
        first = p["events"][0]
        self.assertNotIn("net", first)
        self.assertNotIn("987", str({k: v for k, v in first.items()}))

    def test_a_closing_comes_before_an_opening_in_the_same_second(self):
        r, p = day(trade(DAY, "10:00", "10:30", -100), trade(DAY, "10:30", "11:00", 10))
        self.assertEqual([e["kind"] for e in p["events"]], ["open", "close", "open", "close"])
        self.assertEqual(p["events"][2]["booked"], r["trades"][1]["day_pnl_before"])
        self.assertIn("less than a minute", p["events"][2]["broke"][0])

    def test_a_trade_opened_and_closed_in_the_same_second(self):
        _, p = day(trade(DAY, "10:00", "10:00", 5))
        self.assertEqual([e["kind"] for e in p["events"]], ["open", "close"])

    def test_one_order_closed_in_parts_is_one_opening(self):
        t = ["15-12-2026,NIFTY 25000 CE,29-12-2026,10:00:00,Buy,20,200", "15-12-2026,NIFTY 25000 CE,29-12-2026,10:10:00,Sell,10,210",
             "15-12-2026,NIFTY 25000 CE,29-12-2026,10:20:00,Sell,10,190"]
        r, p = day(t)
        self.assertEqual([(e["kind"], e["qty"], e["open_now"]) for e in p["events"]], [("open", 20, 2), ("close", 10, 1), ("close", 10, 0)])
        self.assertEqual(p["events"][0]["nth"], [1, 2])

    def test_a_trade_held_overnight(self):
        t = trade("14-12-2026", "15:00", "10:00", 80, out_day=DAY)
        _, monday = day(t, date="2026-12-14")
        self.assertEqual(([e["kind"] for e in monday["events"]], monday["events"][0]["open_now"]), (["open"], 1))
        self.assertIn("still open", monday["look_back"][-1])
        _, tuesday = day(t)
        self.assertEqual((tuesday["events"][0]["opened"], tuesday["events"][0]["booked"], tuesday["events"][0]["open_now"]), ("2026-12-14", 80, 0))
        self.assertEqual(tuesday["look_back"], [])
        self.assertIn("1 trade still open from before", tuesday["events"][0]["notes"][0])
        _, both = day(t, [x.replace("25000", "25100") for x in trade(DAY, "09:30", "09:40", 5)])
        self.assertEqual(both["events"][0]["open_now"], 2)
        self.assertIn("1 trade from an earlier day closed here, netting +₹80.", both["look_back"])

    def test_no_times_says_so(self):
        r = report(trade(DAY, "10:00", "10:30", 100))
        r["trades"][0]["time_known"] = False
        p = replay.build(r)[ISO]
        self.assertEqual(p["events"], [])
        self.assertIn("no times", p["why"])


class RulesAtTheMoment(unittest.TestCase):
    def test_every_broken_trade_is_marked_when_it_opens(self):
        hours = [trade(DAY, f"{h}:00", f"{h}:20", -10) for h in (10, 11, 12, 13, 14)]
        r, p = day(*hours, trade(DAY, "14:25", "14:30", 5))
        marked = {i for e in p["events"] if e["broke"] for i in e["trade_ids"]}
        self.assertEqual(marked, {t["id"] for t in r["trades"] if t["broke"]})
        self.assertTrue(marked)

    def test_the_last_allowed_trade(self):
        _, p = day(*[trade(DAY, f"{h}:00", f"{h}:20", 10) for h in (10, 11, 12, 13, 14)])
        opens = [e for e in p["events"] if e["kind"] == "open"]
        self.assertIn("last trade your limit", opens[2]["notes"][0])
        self.assertIn("trade 4 of the day", opens[3]["broke"][0])

    def test_reaching_the_loss_limit(self):
        _, p = day(trade(DAY, "10:00", "10:30", -1600), trade(DAY, "12:00", "12:30", -50))
        self.assertIn("stop for the day", p["events"][1]["notes"][0])
        self.assertIn("already −₹1,600", p["events"][2]["broke"][0])
        self.assertEqual(p["events"][3]["notes"], [])       # said once

    def test_how_long_to_wait_after_a_loss(self):
        _, p = day(trade(DAY, "10:00", "10:30", -20), trade(DAY, "15:10", "15:25", -20))
        self.assertIn("10:45", p["events"][1]["notes"][0])
        self.assertEqual(p["events"][3]["notes"], [])       # the market would be closed by then


class LookingBack(unittest.TestCase):
    def test_the_high_point_and_the_first_broken_rule(self):
        _, p = day(trade(DAY, "10:00", "10:30", 500), trade(DAY, "11:00", "11:20", -100), trade(DAY, "11:25", "11:40", -300))
        self.assertIn("highest at 10:30, at +₹500", p["look_back"][0])
        self.assertIn("netted −₹400", p["look_back"][0])
        self.assertIn("first broke a rule at 11:25. From then on you opened 1 trade, netting −₹300. The 2 before that netted +₹400", p["look_back"][1])

    def test_a_clean_day_that_ended_at_its_best(self):
        _, p = day(trade(DAY, "10:00", "10:30", 500))
        self.assertEqual(p["look_back"], ["You broke none of your rules this day."])


if __name__ == "__main__":
    unittest.main()
