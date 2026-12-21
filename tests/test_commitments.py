"""One commitment a week (Feature 4). Run: python3 -m unittest discover tests"""
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
import commitments as cm  # noqa: E402

MON = "2026-12-21"                       # a Monday
SAVED = datetime(2026, 12, 21, 8, 0)     # saved before the market opened on Monday


def t(i, entry, net=100, exit_=None, expiry_day=False):
    exit_ = exit_ or entry[:11] + f"{min(23, int(entry[11:13]) + 0):02d}:{entry[14:16]}:30"
    return {"id": i, "entry": entry, "exit": exit_, "in_date": entry[:10], "out_date": exit_[:10], "net": net,
            "expiry_day": expiry_day, "time_known": True}


def c(kind, params=None, start=SAVED, week=MON):
    return {"id": "x", "kind": kind, "params": cm.clean(kind, params), "week_start": week, "start": start.isoformat()}


DURING = datetime(2026, 12, 23, 18, 0)    # Wednesday evening
AFTER = datetime(2026, 12, 26, 10, 0)     # Saturday


class Judging(unittest.TestCase):
    def test_expiry_window_and_its_boundaries(self):
        trades = [t(1, "2026-12-22 09:29:59", expiry_day=True), t(2, "2026-12-22 09:30:00", expiry_day=True, net=500),
                  t(3, "2026-12-22 11:00:00", expiry_day=True), t(4, "2026-12-22 10:00:00")]   # 4: not expiry day
        j = cm.judge(c("expiry_window"), trades, AFTER)
        self.assertEqual((j["status"], j["breaking_ids"]), ("broken", [2]))          # 09:30 counts, 11:00 doesn't
        self.assertTrue(j["made_money"])
        self.assertIn("made money this time, but it still counts as broken", j["summary"])

    def test_not_tested_is_not_kept(self):
        j = cm.judge(c("expiry_window"), [t(1, "2026-12-22 10:00:00")], AFTER)       # traded, but never on expiry day
        self.assertEqual(j["status"], "not_tested")
        self.assertIn("Not tested this week", j["summary"])
        kept = cm.judge(c("expiry_window"), [t(1, "2026-12-22 12:00:00", expiry_day=True)], AFTER)
        self.assertEqual(kept["status"], "kept")
        self.assertEqual(cm.judge(c("expiry_window"), [], AFTER)["status"], "not_tested")
        self.assertEqual(cm.judge(c("expiry_window"), [], DURING)["status"], "no_trades")

    def test_never_backdated(self):
        late_save = datetime(2026, 12, 22, 12, 0)
        trades = [t(1, "2026-12-22 10:00:00", expiry_day=True), t(2, "2026-12-22 12:30:00", expiry_day=True)]
        j = cm.judge(c("expiry_window", start=late_save), trades, AFTER)
        self.assertEqual((j["status"], j["trades_judged"]), ("kept", 1))           # the 10:00 trade came before it was saved
        nxt = cm.judge(c("expiry_window", start=datetime(2026, 12, 18, 20, 0)), [t(9, "2026-12-18 10:00:00", expiry_day=True)], datetime(2026, 12, 19))
        self.assertEqual(nxt["status"], "upcoming")                               # saved for next week; last week's trades don't count

    def test_max_trades(self):
        four = [t(i, f"2026-12-22 {9 + i}:00:00") for i in range(1, 5)]
        self.assertEqual(cm.judge(c("max_trades", {"max": 4}), four, AFTER)["status"], "kept")    # reached the limit, kept it
        self.assertEqual(cm.judge(c("max_trades", {"max": 4}), four[:3], AFTER)["status"], "not_tested")
        five = four + [t(5, "2026-12-22 14:30:00", net=-200)]
        j = cm.judge(c("max_trades", {"max": 4}), five, AFTER)
        self.assertEqual((j["status"], j["breaking_ids"], j["breaking_net"]), ("broken", [5], -200))

    def test_partial_exits_count_as_separate_trades(self):
        same_entry = [t(1, "2026-12-22 10:00:00"), t(2, "2026-12-22 10:00:00")]   # one entry, closed in two parts
        self.assertEqual(cm.judge(c("max_trades", {"max": 1}), same_entry, AFTER)["breaking_ids"], [2])

    def test_no_before_and_no_after_boundaries(self):
        trades = [t(1, "2026-12-22 09:29:00"), t(2, "2026-12-22 09:30:00"), t(3, "2026-12-22 14:29:00"), t(4, "2026-12-22 14:30:00")]
        self.assertEqual(cm.judge(c("no_before", {"time": "09:30"}), trades, AFTER)["breaking_ids"], [1])
        self.assertEqual(cm.judge(c("no_after", {"time": "14:30"}), trades, AFTER)["breaking_ids"], [4])

    def test_cool_off(self):
        loss = t(1, "2026-12-22 10:00:00", net=-300, exit_="2026-12-22 10:10:00")
        soon = t(2, "2026-12-22 10:20:00")                                         # 10 min after the loss closed
        ok = t(3, "2026-12-22 10:25:00")                                           # exactly 15 min: allowed
        j = cm.judge(c("cool_off", {"minutes": 15}), [loss, soon, ok], AFTER)
        self.assertEqual(j["breaking_ids"], [2])
        self.assertEqual(cm.judge(c("cool_off", {"minutes": 15}), [t(1, "2026-12-22 10:00:00")], AFTER)["status"], "not_tested")
        self.assertEqual(cm.judge(c("cool_off", {"minutes": 15}), [loss], AFTER)["status"], "kept")   # a loss, no rushed trade

    def test_daily_stop_with_an_overnight_trade(self):
        overnight = t(1, "2026-12-21 15:00:00", net=-1600, exit_="2026-12-22 09:20:00")   # booked on Tuesday
        after = t(2, "2026-12-22 10:00:00", net=250)
        j = cm.judge(c("daily_stop", {"amount": 1500}), [overnight, after], AFTER)
        self.assertEqual((j["status"], j["breaking_ids"], j["made_money"]), ("broken", [2], True))
        self.assertEqual(cm.judge(c("daily_stop", {"amount": 1500}), [t(1, "2026-12-22 10:00:00", net=-200)], AFTER)["status"], "not_tested")

    def test_same_trades_twice_give_the_same_result(self):
        trades = [t(1, "2026-12-22 09:45:00", expiry_day=True), t(2, "2026-12-22 12:00:00", expiry_day=True)]
        self.assertEqual(cm.judge(c("expiry_window"), trades, AFTER), cm.judge(c("expiry_window"), list(trades), AFTER))

    def test_values_are_checked(self):
        for kind, params in (("expiry_window", {"from": "11:00", "to": "09:30"}), ("max_trades", {"max": 0}),
                             ("cool_off", {"minutes": 999}), ("daily_stop", {"amount": -5}), ("no_before", {"time": "25:00"}),
                             ("nope", {})):
            with self.assertRaises(cm.CommitmentError):
                cm.clean(kind, params)


class Saving(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.p = mock.patch.multiple(cm, DATA_DIR=self.dir, FILE=os.path.join(self.dir, "commitments.json"))
        self.p.start()

    def tearDown(self):
        self.p.stop()
        shutil.rmtree(self.dir)

    def test_one_active_and_weekend_means_next_week(self):
        sun = datetime(2026, 12, 20, 12, 0)
        self.assertNotIn("current", cm.week_choices(sun))
        with self.assertRaises(cm.CommitmentError):
            cm.create("max_trades", {"max": 3}, "current", sun)
        first = cm.create("max_trades", {"max": 3}, "next", sun)
        self.assertEqual((first["week_start"], first["start"]), ("2026-12-21", "2026-12-20T12:00:00"))
        with self.assertRaises(cm.CommitmentError):
            cm.create("no_before", {"time": "09:30"}, "next", sun)                # only one can be active
        self.assertEqual(os.stat(cm.FILE).st_mode & 0o777, 0o600)

    def test_review_repeat_drop_and_history(self):
        cm.create("expiry_window", {}, "current", SAVED)
        trades = [t(1, "2026-12-22 10:00:00", expiry_day=True, net=-400)]
        v = cm.view(trades, AFTER)
        self.assertIsNone(v["active"])
        self.assertEqual((v["review"]["status"], v["review"]["breaking_net"]), ("broken", -400))
        new = cm.repeat(v["review"]["id"], AFTER)                                 # Saturday: repeats for next week
        self.assertEqual(new["week_start"], "2026-12-28")
        v2 = cm.view(trades, AFTER)
        self.assertEqual((v2["active"]["kind"], v2["review"]), ("expiry_window", None))
        self.assertEqual(v2["history"][0]["decision"], "repeated")
        cm.drop(new["id"], AFTER)
        self.assertIsNone(cm.view(trades, AFTER)["active"])
        self.assertTrue(any(h.get("dropped") for h in cm.view(trades, AFTER)["history"]))


class FromLeads(unittest.TestCase):
    def lead(self, conds, direction="worse"):
        return {"label": "x", "direction": direction, "conditions": [{"key": k, "value": v} for k, v in conds]}

    def test_mapping(self):
        k, p, note = cm.from_lead(self.lead([("time", "09:30–11:00"), ("expiry", "Expiry day")]))
        self.assertEqual((k, p), ("expiry_window", {"from": "09:30", "to": "11:00"}))
        k, p, note = cm.from_lead(self.lead([("index", "NIFTY"), ("time", "09:30–11:00")]))
        self.assertEqual((k, p), ("no_before", {"time": "11:00"}))
        self.assertIn("including those from 09:15 to 09:30", note)
        self.assertEqual(cm.from_lead(self.lead([("type", "Calls"), ("time", "After 13:30")]))[0:2], ("no_after", {"time": "13:30"}))
        self.assertIsNone(cm.from_lead(self.lead([("time", "09:30–11:00")], direction="better")))
        self.assertIsNone(cm.from_lead(self.lead([("index", "NIFTY"), ("weekday", "Tuesday")])))


if __name__ == "__main__":
    unittest.main()
