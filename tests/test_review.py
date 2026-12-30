"""The after-market review: one day, its rules, one thing to work on. Run: python3 -m unittest discover tests"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import home  # noqa: E402
import insights  # noqa: E402
import journal  # noqa: E402
import review  # noqa: E402
import tagging  # noqa: E402

SETTINGS = {"max_trades_per_day": 3, "daily_loss_limit": 1000, "revenge_window_minutes": 15, "no_expiry": False,
            "charges_per_fill": 0}
MON, TUE, WED = "07-12-2026", "08-12-2026", "09-12-2026"      # one Monday to Wednesday
HEAD = "Trade Date,Symbol,Expiry,Trade Time,Side,Quantity,Price"


def trade(day, start, end, result, expiry="29-12-2026", out_day=None):
    """One trade of 10 units bought at 200 that makes or loses `result`."""
    return [f"{day},NIFTY 25000 CE,{expiry},{start}:00,Buy,10,200",
            f"{out_day or day},NIFTY 25000 CE,{expiry},{end}:00,Sell,10,{200 + result / 10}"]


def report(*trades, ledger=None, **settings):
    fills, _ = journal.parse_tradebook_bytes("\n".join([HEAD] + sum(trades, [])).encode())
    r = journal.analyze(fills, {**SETTINGS, **settings}, date(2026, 12, 29), None, ledger)
    insights.attach_notes(r["trades"], {})
    insights.rate_habits(r["patterns"], r["trades"])
    r["habit"] = (insights.main_habit(r["patterns"]) or {}).get("key")
    r["tagging"], r["source"], r["commitments"] = tagging.queue(r["trades"]), "sample", None
    return r


def rule(day, rid):
    return next(x for x in day["rules"] if x["id"] == rid)


class Rules(unittest.TestCase):
    def test_a_day_that_kept_its_rules(self):
        d = review.build(report(trade(MON, "10:00", "10:30", -200), trade(MON, "11:00", "11:30", 500)))[0]
        self.assertEqual([(x["id"], x["status"]) for x in d["rules"]], [("limit", "kept"), ("stop", "not_tested"), ("cool", "kept")])
        self.assertEqual((d["one_thing"]["kind"], d["one_thing"]["history"]), ("keep", None))
        self.assertEqual(d["broke"], {"count": 0, "net": 0, "others": 2, "others_net": 300, "open": 0})

    def test_no_loss_means_the_cool_off_was_not_tested(self):
        d = review.build(report(trade(MON, "10:00", "10:30", 200)))[0]
        self.assertEqual(rule(d, "cool")["status"], "not_tested")

    def test_trading_too_soon_after_a_loss(self):
        d = review.build(report(trade(MON, "10:00", "10:30", -200), trade(MON, "10:40", "11:00", -300)))[0]
        x = rule(d, "cool")
        self.assertEqual((x["status"], x["net"], len(x["trade_ids"])), ("broken", -300, 1))
        self.assertEqual((d["one_thing"]["rule"], d["one_thing"]["title"]), ("cool", "Wait 15 minutes after a loss"))
        self.assertEqual(d["one_thing"]["commitment"], {"kind": "cool_off", "params": {"minutes": 15}})
        self.assertIn("first day", d["one_thing"]["history"]["text"])

    def test_stopping_at_the_loss_limit_counts_as_kept(self):
        d = review.build(report(trade(MON, "10:00", "10:30", -1200)))[0]
        self.assertEqual(rule(d, "stop")["status"], "kept")

    def test_going_past_the_loss_limit(self):
        d = review.build(report(trade(MON, "10:00", "10:30", -1200), trade(MON, "12:00", "12:30", -100)))[0]
        self.assertEqual((rule(d, "stop")["status"], rule(d, "stop")["net"]), ("broken", -100))

    def test_a_broken_rule_that_made_money_is_still_broken(self):
        d = review.build(report(trade(MON, "10:00", "10:30", -200), trade(MON, "10:40", "11:00", 900)))[0]
        self.assertEqual(rule(d, "cool")["status"], "broken")
        self.assertIn("still broke your rule", d["one_thing"]["why"])

    def test_one_trade_breaking_two_rules_is_counted_once(self):
        d = review.build(report(trade(MON, "09:20", "09:30", 10), trade(MON, "09:40", "09:50", 10), trade(MON, "10:00", "10:30", -200),
                                trade(MON, "10:35", "10:50", -300)))[0]
        self.assertEqual([x["id"] for x in d["rules"] if x["status"] == "broken"], ["limit", "cool"])
        self.assertEqual((d["broke"]["count"], d["broke"]["net"], d["broke"]["others_net"]), (1, -300, -180))

    def test_the_costliest_broken_rule_is_picked(self):
        d = review.build(report(trade(MON, "09:20", "09:30", -50), trade(MON, "09:35", "09:50", 400), trade(MON, "11:00", "11:30", 100),
                                trade(MON, "13:00", "13:30", -600)))[0]
        self.assertEqual(d["one_thing"]["rule"], "limit")

    def test_rules_you_turned_off_are_not_judged(self):
        d = review.build(report(trade(MON, "10:00", "10:30", -200), max_trades_per_day=0, daily_loss_limit=0))[0]
        self.assertEqual([x["id"] for x in d["rules"]], ["cool"])

    def test_the_expiry_rule_only_when_it_is_on(self):
        t = trade(MON, "10:00", "10:30", -200, expiry=MON)
        self.assertNotIn("expiry", [x["id"] for x in review.build(report(t))[0]["rules"]])
        self.assertEqual(rule(review.build(report(t, no_expiry=True))[0], "expiry")["status"], "broken")

    def test_a_day_that_only_closed_an_older_trade(self):
        a, b = review.build(report(trade(MON, "10:00", "10:30", -200, out_day=TUE)))
        self.assertEqual((a["date"], b["date"]), ("2026-12-07", "2026-12-08"))
        self.assertIsNone(b["one_thing"])
        self.assertEqual(rule(b, "limit")["status"], "not_tested")

    def test_trades_without_times_are_not_judged_on_time(self):
        r = report(trade(MON, "10:00", "10:30", -200))
        r["trades"][0]["time_known"] = False
        d = review.build(r)[0]
        self.assertEqual((rule(d, "cool")["status"], rule(d, "stop")["status"]), ("unknown", "unknown"))
        self.assertIn("could be checked", d["one_thing"]["why"])


class DayToDay(unittest.TestCase):
    def test_the_rule_from_the_day_before_is_followed_up(self):
        broke = [trade(MON, "10:00", "10:30", -200), trade(MON, "10:40", "11:00", -300)]
        kept = [trade(TUE, "10:00", "10:30", -200), trade(TUE, "12:00", "12:30", 100)]
        days = review.build(report(*broke, *kept, trade(WED, "10:00", "10:30", 5)))
        self.assertIsNone(days[0]["before"])
        self.assertEqual(days[1]["before"], {"date": "2026-12-07", "title": "Wait 15 minutes after a loss", "status": "kept"})
        self.assertIsNone(days[2]["before"])      # Tuesday broke nothing, so there was nothing to follow up

    def test_a_run_of_days_that_kept_the_rules(self):
        days = review.build(report(*[trade(d, "10:00", "10:30", 50) for d in (MON, TUE, WED)]))
        self.assertNotIn("in a row", days[0]["one_thing"]["why"])
        self.assertIn("3 trading days in a row", days[2]["one_thing"]["why"])

    def test_history_uses_the_reports_own_numbers(self):
        r = report(*[t for d in (MON, TUE) for t in (trade(d, "10:00", "10:30", -200), trade(d, "10:40", "11:00", -300))])
        self.assertEqual(review.build(r)[1]["one_thing"]["history"]["text"],
                         f"Across all your trades, 2 like this netted {journal.inr(-600)}.")

    def test_a_habit_without_a_rule_is_pointed_out(self):
        r = report(trade(MON, "10:00", "10:30", -200, expiry=MON), trade(TUE, "10:00", "10:30", -200, expiry=TUE))
        r["habit"] = "expiry_day"
        t = review.build(r)[1]["one_thing"]
        self.assertEqual((t["kind"], t["title"], t["commitment"]), ("habit", "Watch one habit: trading on expiry day", None))

    def test_every_day_adds_up_to_the_report(self):
        r = report(*[t for d in (MON, TUE, WED) for t in (trade(d, "10:00", "10:30", -200), trade(d, "10:40", "11:00", 350))])
        days = review.build(r)
        self.assertAlmostEqual(sum(d["broke"]["net"] + d["broke"]["others_net"] for d in days), r["summary"]["pnl"], 2)
        self.assertEqual(sum(d["broke"]["count"] for d in days), sum(t["broke"] for t in r["trades"]))

    def test_charges_are_marked_exact_only_with_a_ledger(self):
        t = [trade(MON, "10:00", "10:30", 200), trade(TUE, "10:00", "10:30", 200)]
        r = report(*t, ledger={"2026-12-07": 150.0})
        self.assertEqual([d["charges_exact"] for d in r["days"]], [True, False])

    def test_no_trades(self):
        self.assertEqual(review.build({"trades": [], "days": [], "patterns": [], "rules": {}}), [])


class Finishing(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.path = os.path.join(self.dir, "reviews.json")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def test_a_finished_day_stays_finished_until_trades_are_added(self):
        one = trade(MON, "10:00", "10:30", 200)
        r = report(one)
        self.assertFalse(review.build(r)[0]["reviewed"])
        review.finish(r, "2026-12-07", self.path, datetime(2026, 12, 7, 16))
        self.assertTrue(review.build(r, review.load(self.path))[0]["reviewed"])
        more = report(one, trade(MON, "12:00", "12:30", 100))
        self.assertFalse(review.build(more, review.load(self.path))[0]["reviewed"])
        self.assertEqual(oct(os.stat(self.path).st_mode & 0o777), "0o600")

    def test_an_unknown_day_or_damaged_file(self):
        with self.assertRaises(review.ReviewError):
            review.finish(report(trade(MON, "10:00", "10:30", 200)), None, self.path)
        for bad in ("{oops", "[]", json.dumps({"2026-12-07": "yes"})):
            with open(self.path, "w") as f:
                f.write(bad)
            self.assertFalse(review.build(report(trade(MON, "10:00", "10:30", 200)), review.load(self.path))[0]["reviewed"])

    def test_the_overview_asks_for_the_review_first_then_the_other_trades(self):
        r = report(trade(MON, "10:00", "10:30", 200), trade(TUE, "10:00", "10:30", 200))
        r["reviews"] = review.build(r)
        self.assertEqual([(s["id"], s["title"]) for s in home.steps(r)], [("day", "Review Tue 8 Dec"), ("tag", "Tag 1 recent trade")])
        r["reviews"][-1]["reviewed"] = True
        self.assertEqual([(s["id"], s["title"]) for s in home.steps(r)], [("tag", "Tag 2 recent trades")])


if __name__ == "__main__":
    unittest.main()
