"""What-if simulator (Feature 5). Run: python3 -m unittest discover tests"""
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
import journal  # noqa: E402
import simulator as sm  # noqa: E402
import uploads  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(ROOT, "site", "py", "sample", "sample_tradebook.csv")
SETTINGS = {"max_trades_per_day": 4, "daily_loss_limit": 1500, "revenge_window_minutes": 15, "no_expiry": False}


def t(i, entry, net=100, exit_=None, expiry_day=False, setup=None, minutes=5):
    if exit_ is None:
        h, m = int(entry[11:13]), int(entry[14:16]) + minutes
        exit_ = f"{entry[:11]}{h + m // 60:02d}:{m % 60:02d}:00"
    return {"id": i, "entry": entry, "exit": exit_, "in_date": entry[:10], "out_date": exit_[:10], "net": net,
            "expiry_day": expiry_day, "setup": setup, "time_known": True, "name": f"T{i}"}


class Replay(unittest.TestCase):
    def test_no_rules_matches_actual_exactly(self):
        trades = [t(1, "2026-12-01 09:20:00", 300), t(2, "2026-12-01 10:00:00", -200), t(3, "2026-12-02 11:00:00", 50)]
        r = sm.simulate(trades, {})
        self.assertEqual(r["all"]["actual"], r["all"]["simulated"])
        self.assertEqual((r["all"]["blocked"], r["all"]["change"]), (0, 0))

    def test_no_trades_and_one_trade(self):
        self.assertTrue(sm.simulate([], {"trade_limit": 2})["empty"])
        one = sm.simulate([t(1, "2026-12-01 10:00:00", -100)], {"no_expiry": True})
        self.assertEqual((one["all"]["blocked"], one["split"]), (0, None))

    def test_a_blocked_trade_does_not_count_towards_the_limit(self):
        trades = [t(1, "2026-12-01 09:20:00", expiry_day=True), t(2, "2026-12-01 09:40:00"), t(3, "2026-12-01 10:00:00")]
        blocked = sm.replay(trades, {"no_expiry": True, "trade_limit": 2})
        self.assertEqual(blocked, {1: "expiry"})                                   # trades 2 and 3 are the day's 1st and 2nd

    def test_only_losses_booked_by_the_entry_count(self):
        loss = t(1, "2026-12-01 09:20:00", -2000, exit_="2026-12-01 11:00:00")    # closes at 11:00
        before = t(2, "2026-12-01 10:30:00")                                      # entered while the loss was still open
        after = t(3, "2026-12-01 11:00:00")                                       # entered at the moment it closed
        self.assertEqual(sm.replay([loss, before, after], {"daily_stop": 1500}), {3: "stop"})

    def test_a_blocked_loss_does_not_trigger_the_stop_or_cool_off(self):
        bad = t(1, "2026-12-01 09:40:00", -2000, expiry_day=True)
        nxt = t(2, "2026-12-01 09:50:00")
        self.assertEqual(sm.replay([bad, nxt], {"no_expiry": True, "daily_stop": 1500, "cool_off": 15}), {1: "expiry"})

    def test_cool_off_boundary(self):
        loss = t(1, "2026-12-01 10:00:00", -100, exit_="2026-12-01 10:10:00")
        soon, ok = t(2, "2026-12-01 10:24:00"), t(3, "2026-12-01 10:25:00")
        self.assertEqual(sm.replay([loss, soon, ok], {"cool_off": 15}), {2: "cool_off"})

    def test_window_boundaries_and_excluded_setup(self):
        trades = [t(1, "2026-12-01 09:29:00"), t(2, "2026-12-01 09:30:00"), t(3, "2026-12-01 11:00:00"),
                  t(4, "2026-12-01 12:00:00", setup="Breakout")]
        self.assertEqual(sm.replay(trades, {"block_window": {"from": "09:30", "to": "11:00"}, "exclude_setup": "Breakout"}),
                         {2: "window", 4: "setup"})

    def test_overnight_loss_counts_on_the_day_it_closes(self):
        overnight = t(1, "2026-11-30 15:00:00", -2000, exit_="2026-12-01 09:16:00")
        nxt = t(2, "2026-12-01 09:30:00")
        self.assertEqual(sm.replay([overnight, nxt], {"daily_stop": 1500}), {2: "stop"})

    def test_partial_exits_are_separate_trades(self):
        a, b = t(1, "2026-12-01 10:00:00"), t(2, "2026-12-01 10:00:00")          # one entry closed in two parts
        self.assertEqual(sm.replay([a, b], {"trade_limit": 1}), {2: "limit"})

    def test_comparison_numbers(self):
        trades = [t(1, "2026-12-01 09:40:00", 500, expiry_day=True), t(2, "2026-12-01 09:50:00", -300, expiry_day=True),
                  t(3, "2026-12-02 10:00:00", 200)]
        c = sm.simulate(trades, {"no_expiry": True})["all"]
        self.assertEqual((c["blocked"], c["winners_blocked"], c["winners_net"], c["losers_avoided"], c["losers_net"], c["change"]),
                         (2, 1, 500, 1, -300, -200))
        self.assertEqual(c["simulated"]["net"], 200)

    def test_without_the_biggest_trade(self):
        trades = [t(1, "2026-12-01 10:00:00", 5000), t(2, "2026-12-01 11:00:00", -100), t(3, "2026-12-02 10:00:00", 80)]
        w = sm.simulate(trades, {"trade_limit": 1})["without_biggest"]
        self.assertEqual((w["trade_id"], w["actual"]["net"]), (1, -20))


class Split(unittest.TestCase):
    def days_of_trades(self, n_days, net_early, net_late, per_day=2):
        out, i = [], 0
        for d in range(n_days):
            day = f"2026-{10 + d // 28:02d}-{1 + d % 28:02d}"
            for k in range(per_day):
                late = d >= round(n_days * 0.7)
                out.append(t(i, f"{day} {10 + k}:00:00", net_late if late else net_early, expiry_day=True))
                i += 1
        return out

    def test_earliest_70_percent_of_days_never_shuffled(self):
        trades = self.days_of_trades(10, -100, 50)
        early, late = sm.split_days(trades)
        self.assertEqual((len(early), len(late)), (7, 3))
        self.assertLess(max(early), min(late))

    def test_did_not_hold_up_and_too_few(self):
        r = sm.simulate(self.days_of_trades(30, -100, 50), {"no_expiry": True})   # helps early (blocks losers), hurts later
        self.assertEqual(r["split"]["verdict"]["key"], "did_not_hold")
        self.assertIn("Did not hold up on later trades", r["split"]["verdict"]["text"])
        few = sm.simulate(self.days_of_trades(10, -100, 50), {"no_expiry": True})  # later check blocks only 6
        self.assertEqual(few["split"]["verdict"]["key"], "too_few")
        self.assertIn("Too few later trades to judge", few["split"]["verdict"]["text"])


class Scenarios(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.p = [mock.patch.multiple(sm, DATA_DIR=self.dir, FILE=os.path.join(self.dir, "scenarios.json")),
                  mock.patch.multiple(uploads, DATA_DIR=self.dir, FOLDER=os.path.join(self.dir, "uploads"),
                                      INDEX_FILE=os.path.join(self.dir, "uploads.json"))]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        shutil.rmtree(self.dir)

    def test_save_track_since_and_delete(self):
        with self.assertRaises(sm.ScenarioError):
            sm.save({}, now=datetime(2026, 12, 20))
        s = sm.save({"no_expiry": True}, "No expiry", now=datetime(2026, 12, 20, 12, 0))
        old, new1, new2 = (t(1, "2026-12-18 10:00:00", -500, expiry_day=True), t(2, "2026-12-21 10:00:00", -300, expiry_day=True),
                           t(3, "2026-12-21 12:00:00", 200))
        v = sm.saved_view([old, new1, new2])[0]
        self.assertEqual((v["since_trades"], v["since"]["blocked"], v["since"]["change"]), (2, 1, 300))   # the old trade isn't counted
        self.assertEqual(sm.saved_view([old])[0]["since_trades"], 0)
        self.assertEqual(os.stat(sm.FILE).st_mode & 0o777, 0o600)
        sm.delete(s["id"])
        self.assertEqual(sm.saved_view([old]), [])

    def test_bad_values(self):
        for rules in ({"trade_limit": 0}, {"daily_stop": -1}, {"cool_off": 500}, {"block_window": {"from": "11:00", "to": "09:30"}},
                      {"trade_limit": "abc"}):
            with self.assertRaises(sm.ScenarioError):
                sm.clean(rules)

    def test_reuploading_the_same_file_changes_nothing(self):
        with open(SAMPLE, "rb") as f:
            data = f.read()
        uploads.add("tradebook", data, "a.csv")
        before = sm.simulate(journal.analyze(uploads.combined_fills()[0], SETTINGS, date(2026, 12, 31))["trades"], {"trade_limit": 3})
        uploads.add("tradebook", data, "a.csv")
        uploads.add("tradebook", ("\n".join(data.decode().splitlines()[:30]) + "\n").encode(), "part.csv")
        after = sm.simulate(journal.analyze(uploads.combined_fills()[0], SETTINGS, date(2026, 12, 31))["trades"], {"trade_limit": 3})
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
