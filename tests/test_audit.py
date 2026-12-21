"""Checks for round trips, charges, rule tags, the rule audit and the discipline score.

Run from the website folder:  python3 -m unittest discover tests
"""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
import audit  # noqa: E402
import journal  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(ROOT, "site", "py", "sample", "sample_tradebook.csv")
RULES = {"max_trades": 4, "daily_loss": 1500, "cool_off": 15, "no_expiry": False}
SETTINGS = {"max_trades_per_day": 4, "daily_loss_limit": 1500, "revenge_window_minutes": 15,
            "no_expiry": False, "charges_per_fill": 19}


def trip(i, net, **tags):
    t = {"id": i, "net": net, "nth": 1, "in_date": f"2026-12-{1 + i % 20:02d}", "over_limit": False,
         "after_stop": False, "revenge": False, "expiry_day": False}
    t.update(tags)
    return t


class ZTest(unittest.TestCase):
    def test_fewer_than_ten_is_early(self):
        self.assertEqual(audit.z_test([trip(i, 100) for i in range(9)], [trip(i, -1) for i in range(50)]),
                         ("early", 0.0))

    def test_nothing_to_compare_with_is_early(self):
        self.assertEqual(audit.z_test([trip(i, 1) for i in range(20)], [])[0], "early")

    def test_matches_hand_calculation(self):
        # 3 of 10 won vs 14 of 20: pooled p = 17/30
        blocked = [trip(i, 1 if i < 3 else -1) for i in range(10)]
        rest = [trip(i, 1 if i < 14 else -1) for i in range(20)]
        p = 17 / 30
        expected = (0.3 - 0.7) / (p * (1 - p) * (1 / 10 + 1 / 20)) ** 0.5
        level, z = audit.z_test(blocked, rest)
        self.assertAlmostEqual(z, expected)
        self.assertEqual(level, "strong")   # |z| = 2.08

    def test_all_wins_has_no_spread_so_not_strong(self):
        level, z = audit.z_test([trip(i, 50) for i in range(12)], [trip(i, 10) for i in range(30)])
        self.assertEqual((level, z), ("leaning", 0.0))


class RuleAudit(unittest.TestCase):
    def test_rule_with_no_blocked_trades(self):
        a = {x["id"]: x for x in audit.rule_audit([trip(i, 10) for i in range(15)], RULES)}["stop"]
        self.assertEqual((a["n"], a["net"], a["conf"], a["verdict"]), (0, 0, "early", "neutral"))
        self.assertEqual(a["coach"], ["Only 0 trades so far. I'll judge this rule once there are 10."])
        self.assertIsNone(a["robustness"])
        self.assertIsNone(a["action"])

    def test_off_rule_that_protects_strongly(self):
        trips = [trip(i, -300, expiry_day=True) for i in range(12)] + [trip(100 + i, 200) for i in range(30)]
        a = {x["id"]: x for x in audit.rule_audit(trips, RULES)}["expiry"]
        self.assertEqual((a["on"], a["verdict"], a["conf"], a["headline"]), (False, "protects", "strong", "Would have protected you"))
        self.assertEqual(a["amount"], 3600)
        self.assertIn("This one is worth turning on.", a["coach"][0])
        self.assertIn("It still holds without the worst trade.", a["coach"][0])
        self.assertEqual(a["action"], {"label": "Turn this rule on", "settings": {"no_expiry": True}})
        self.assertEqual(a["robustness"]["which"], "worst")
        self.assertEqual(a["evidence"]["text"], "12 of 30 trades for a firm verdict, already significant on win rate")

    def test_limit_that_costs_because_of_one_trade(self):
        # 12 trades past #4: one big winner hides small net losses; a limit of 5 blocks a net loss.
        trips = [trip(0, 5000, nth=5, over_limit=True)]
        trips += [trip(i, 60 if i % 2 else -50, nth=5 if i < 6 else 6, over_limit=True) for i in range(1, 12)]
        trips += [trip(100 + i, 40 if i % 3 else -60, nth=1 + i % 4) for i in range(30)]
        a = {x["id"]: x for x in audit.rule_audit(trips, RULES)}["limit"]
        self.assertEqual((a["verdict"], a["conf"], a["headline"]), ("costs", "leaning", "Cost you"))
        self.assertTrue(a["coach"][0].startswith("Most of that is one trade (+₹5,000)."))
        # Trades #6 net +₹30, so a limit of 5 still costs; 6 is the first limit that blocks nothing.
        self.assertEqual([x["net"] for x in a["alts"] if x["limit"] == 5], [30])
        self.assertEqual((a["suggestion"]["limit"], a["suggestion"]["n"]), (6, 0))
        self.assertIn("A limit of 6 wouldn't have blocked any of your trades.", a["coach"])
        self.assertEqual(a["action"]["settings"], {"max_trades_per_day": 6})
        self.assertIn("I'll flag it again at 30 trades.", a["coach"][-1])
        self.assertEqual(a["robustness"]["which"], "best")

    def test_bars_always_include_current_limit(self):
        trips = [trip(i, 100, nth=1 + i % 9, over_limit=(1 + i % 9) > 7) for i in range(27)]
        a = {x["id"]: x for x in audit.rule_audit(trips, dict(RULES, max_trades=7))}["limit"]
        self.assertEqual([x["limit"] for x in a["bars"]], [2, 3, 4, 5, 6, 7, 8])
        self.assertEqual([x["limit"] for x in a["alts"]], [2, 3, 4, 5, 6, 8])  # what-ifs unchanged
        self.assertEqual(next(x for x in a["bars"] if x["limit"] == 7)["n"], 6)
        b = {x["id"]: x for x in audit.rule_audit(trips, RULES)}["limit"]
        self.assertEqual(b["bars"], b["alts"])

    def test_suggested_limit(self):
        alts = [{"limit": L, "n": 1, "net": v} for L, v in [(2, 50), (3, 40), (4, 30), (5, -48), (6, -10), (8, 0)]]
        self.assertEqual(audit.suggested_limit(alts, 4)["limit"], 5)
        self.assertEqual(audit.suggested_limit(alts, 6)["limit"], 8)
        self.assertIsNone(audit.suggested_limit([{"limit": 8, "n": 1, "net": 5}], 4))

    def test_sort_order_strong_then_leaning_then_early(self):
        trips = [trip(i, -300, expiry_day=True) for i in range(12)]
        trips += [trip(50 + i, 20 if i % 2 else -25, over_limit=True, nth=6) for i in range(10)]
        trips += [trip(100 + i, 200) for i in range(30)]
        order = [a["conf"] for a in audit.rule_audit(trips, RULES)]
        self.assertEqual(order, sorted(order, key=lambda c: audit.CONF_ORDER[c]))


class TripsAndCharges(unittest.TestCase):
    def setUp(self):
        self.fills, _ = journal.parse_tradebook(open(SAMPLE).read())

    def test_partial_exits_make_separate_trips_and_charges_add_up(self):
        trips, _, ch = journal.build_trips(self.fills, date(2026, 12, 12))
        self.assertEqual(ch["total"], 19 * len(self.fills))
        self.assertAlmostEqual(sum(t["charges"] for t in trips), ch["total"], places=6)
        self.assertEqual(len(trips), 96)   # 95 matched pieces + 1 option that expired unsold

    def test_unsold_option_past_expiry_is_booked_at_zero(self):
        trips, open_pos, _ = journal.build_trips(self.fills, date(2026, 12, 12))
        expired = [t for t in trips if t["expired"]]
        self.assertEqual(len(expired), 1)
        self.assertEqual(expired[0]["exit"], 0.0)
        self.assertEqual(open_pos, [])

    def test_exact_daily_charges_replace_the_estimate(self):
        day = self.fills[0]["ts"].date().isoformat()
        trips, _, ch = journal.build_trips(self.fills, date(2026, 12, 12), 19, {day: 1.0})
        self.assertEqual(ch["source"], "mixed")
        self.assertAlmostEqual(sum(t["charges"] for t in trips if t["in_date"].isoformat() == day
                                   and t["out_date"].isoformat() == day), 1.0)

    def test_excel_upload_reads_the_same_as_csv(self):
        rows = [["Trade Date", "Trade Time", "Symbol", "Buy/Sell", "Quantity", "Rate"],
                ["46000", "0.4", "SBIN", "B", "10", "800"], ["46000", "0.5", "SBIN", "S", "10", "810"]]
        fills, _ = journal.parse_rows(rows)
        self.assertEqual(str(fills[0]["ts"]), "2025-12-09 09:36:00")
        self.assertEqual(fills[1]["side"], "SELL")


class LevelsAndMilestones(unittest.TestCase):
    def test_levels(self):
        self.assertEqual([audit.level(s)["name"] for s in (0, 49, 50, 69, 70, 84, 85, 100)],
                         ["Rookie", "Rookie", "Steady", "Steady", "Disciplined", "Disciplined", "Elite", "Elite"])
        self.assertEqual((audit.level(84)["next"], audit.level(84)["points_to_next"]), ("Elite", 1))
        self.assertIsNone(audit.level(95)["next"])

    def test_milestones(self):
        def t(i, d, broke=False, expiry=False):
            return {"id": i, "in_date": d, "out_date": d, "broke": broke, "expiry_day": expiry, "net": 1}
        # Week of 7 Dec: 5 clean days, no expiry trades. Week of 14 Dec: one break.
        trips = [t(i, f"2026-12-{7 + i:02d}") for i in range(5)] + [t(9, "2026-12-14", broke=True)]
        disc = audit.discipline(trips)
        m = {x["id"]: x for x in audit.milestones(trips, disc)}
        self.assertTrue(m["streak5"]["got"])
        self.assertTrue(m["clean_week"]["got"])
        self.assertTrue(m["expiry_free"]["got"])
        self.assertFalse(m["clean_month"]["got"])      # December has a break
        self.assertFalse(m["streak30"]["got"])
        self.assertEqual(m["streak30"]["note"], "25 more than your best run")


class ExpiryHabit(unittest.TestCase):
    def test_expiry_trades_are_a_habit_and_in_weekly_notes(self):
        with open(SAMPLE, "rb") as f:
            fills, _ = journal.parse_tradebook_bytes(f.read())
        r = journal.analyze(fills, SETTINGS, date(2026, 12, 31))
        exp = {p["key"]: p for p in r["patterns"]}["expiry_day"]
        self.assertTrue(exp["enabled"])                       # measured even with the no-expiry rule off
        self.assertEqual(exp["count"], sum(1 for t in r["trades"] if t["expiry_day"]))
        weeks = [w for w in r["weekly"] if w["patterns"]["expiry_day"]["count"]]
        self.assertTrue(weeks)
        for w in weeks:
            self.assertTrue(any("in contracts expiring that day" in n for n in w["notes"]))
            self.assertFalse(any("No rule breaks or flagged habits" in n for n in w["notes"]))


if __name__ == "__main__":
    unittest.main()
