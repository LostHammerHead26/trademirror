"""Playbook and pre-trade check. Run: python3 -m unittest discover tests"""
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date, timedelta
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
import journal  # noqa: E402
import playbook as pb  # noqa: E402
import uploads  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(ROOT, "tests", "fixtures", "tradebook.csv")
SETTINGS = {"max_trades_per_day": 4, "daily_loss_limit": 1500, "revenge_window_minutes": 15, "no_expiry": False}
PICK = {"index": "NIFTY", "type": "Calls", "time": "10:00", "expiry": False}


def t(i, net, hm="10:00", index="NIFTY", kind="CE", expiry=False, day=None, setup=None, out=None):
    d = day or (date(2026, 6, 1) + timedelta(days=i % 60)).isoformat()
    exp = d if expiry else "2026-12-31"
    return {"id": i, "net": net, "entry": f"{d} {hm}:00", "in_date": d, "out_date": out or d, "time_known": True, "expiry": exp,
            "expiry_day": (out or d) == exp, "key": f"{index} 25000 {kind}|{exp}", "direction": "LONG", "setup": setup}


class Check(unittest.TestCase):
    def test_exact_match_is_used_when_there_are_ten(self):
        trades = [t(i, 100) for i in range(10)] + [t(50 + i, -50, kind="PE") for i in range(10)]
        r = pb.check(trades, PICK)
        self.assertEqual((r["used"], [s["n"] for s in r["ladder"]]), (0, [10, 20, 20]))
        self.assertEqual((r["result"]["n"], r["result"]["net"], r["result"]["win_rate"], r["result"]["compare"]), (10, 1000, 100, "better"))
        self.assertEqual(r["result"]["label"], "NIFTY calls entered 09:30–11:00 not on expiry day")

    def test_it_widens_in_a_fixed_order_not_to_the_best_group(self):
        # 9 exact losers; the wider index+time+expiry group has 12. The widest group looks far better but isn't chosen.
        trades = [t(i, -100) for i in range(9)] + [t(50 + i, -100, kind="PE") for i in range(3)]
        trades += [t(100 + i, 900, index="SENSEX") for i in range(30)]
        r = pb.check(trades, PICK)
        self.assertEqual((r["used"], r["result"]["n"], r["result"]["net"]), (1, 12, -1200))
        self.assertEqual(r["result"]["label"], "NIFTY trades entered 09:30–11:00 not on expiry day")

    def test_too_few_shows_no_result(self):
        r = pb.check([t(i, 500) for i in range(9)], PICK)
        self.assertEqual((r["used"], r["result"], [s["n"] for s in r["ladder"]]), (None, None, [9, 9, 9]))
        one = pb.check([t(1, 500)], PICK)
        self.assertIsNone(one["result"])
        with self.assertRaises(pb.CheckError):
            pb.check([], PICK)

    def test_time_boundaries(self):
        trades = [t(i, 100, hm="09:29") for i in range(10)] + [t(50 + i, -100, hm="09:30") for i in range(10)] + [t(90 + i, 7, hm="11:00") for i in range(10)]
        net = lambda hm: pb.check(trades, dict(PICK, time=hm))["result"]["net"]
        self.assertEqual([net("09:15"), net("09:29"), net("09:30"), net("10:59"), net("11:00")], [1000, 1000, -1000, -1000, 70])

    def test_expiry_means_expiring_on_the_day_you_enter(self):
        # Entered the day before expiry and held into it: beforehand, that was not an expiry-day trade.
        held = [t(i, -100, day="2026-12-30", out="2026-12-31") for i in range(10)]
        self.assertTrue(all(x["expiry_day"] for x in held))
        self.assertEqual(pb.check(held, PICK)["ladder"][0]["n"], 10)
        self.assertEqual(pb.check(held, dict(PICK, expiry=True))["ladder"][2]["n"], 0)

    def test_one_big_trade_is_called_out(self):
        trades = [t(i, 20) for i in range(11)] + [t(20, 9000)] + [t(50 + i, -50 if i % 2 else 40, kind="PE", index="SENSEX", hm="14:00") for i in range(40)]
        r = pb.check(trades, PICK)["result"]
        self.assertTrue(r["driven"])
        self.assertEqual((r["compare"], r["without_top"]), ("same", 220))
        self.assertIn("most of it is one trade", r["text"])

    def test_only_trades_like_this(self):
        r = pb.check([t(i, 100) for i in range(12)], PICK)["result"]
        self.assertEqual((r["rest_n"], r["compare"]), (0, "same"))
        self.assertIn("nothing to compare", r["text"])

    def test_picks_are_checked(self):
        trades = [t(i, 1) for i in range(3)]
        for bad in (None, {}, dict(PICK, index="GOLD"), dict(PICK, type="Both"), dict(PICK, time="09:14"), dict(PICK, time="15:31"),
                    dict(PICK, time="10:75"), dict(PICK, time=""), dict(PICK, expiry=None), dict(PICK, expiry="no")):
            with self.assertRaises(pb.CheckError):
                pb.check(trades, bad)

    def test_only_options_can_be_checked(self):
        share = dict(t(99, 5), key="TESTCO", expiry=None)
        self.assertEqual(pb.indices([share, t(1, 1, index="SENSEX"), t(2, 1), t(3, 1)]), ["NIFTY", "SENSEX"])
        self.assertEqual(pb.indices([share]), [])

    def test_reminders(self):
        trades = [t(i, 1) for i in range(3)]
        c = {"status": "kept_so_far", "kind": "expiry_window", "params": {"from": "09:30", "to": "11:00"}, "text": "No expiry-day trades entered between 09:30 and 11:00"}
        got = lambda p, cm, rules=None: pb.check(trades, p, rules, cm)["reminders"]
        self.assertIn("no expiry-day trades entered between", got(dict(PICK, expiry=True), c)[0])
        self.assertEqual(got(PICK, c), [])
        self.assertEqual(got(dict(PICK, expiry=True, time="11:00"), c), [])
        self.assertEqual(got(dict(PICK, expiry=True), dict(c, status="upcoming")), [])
        self.assertEqual(len(got(dict(PICK, expiry=True), None, {"no_expiry": True})), 1)
        after = {"status": "no_trades", "kind": "no_after", "params": {"time": "14:30"}, "text": "No trades entered after 14:30"}
        self.assertEqual([len(got(dict(PICK, time=x), after)) for x in ("14:29", "14:30")], [0, 1])

    def test_it_never_tells_you_to_trade(self):
        trades = [t(i, 100) for i in range(12)] + [t(50 + i, -50, kind="PE") for i in range(12)]
        for kind in ("Calls", "Puts"):
            text = str(pb.check(trades, dict(PICK, type=kind))).lower()
            for word in ("should", "recommend", "take this", "go ahead", "avoid", "buy ", "sell "):
                self.assertNotIn(word, text)


class Playbook(unittest.TestCase):
    def base(self):
        # 40 ordinary trades (60% won), 12 bad NIFTY mornings, spread over the same days
        out = [t(i, 100 if i % 5 < 3 else -90, hm="12:00", index=("NIFTY", "SENSEX")[i % 2], kind=("CE", "PE")[(i // 2) % 2]) for i in range(40)]
        return out + [t(100 + i, -400 if i else 50, hm="10:00", kind=("CE", "PE")[i % 2]) for i in range(12)]

    def test_a_weak_condition_is_listed_once(self):
        b = pb.build(self.base())
        self.assertEqual(len(b["weaker"]), 1)                    # "10:00", "NIFTY 10:00"... are the same trades
        self.assertEqual((b["weaker"][0]["n"], b["weaker"][0]["compare"]), (12, "worse"))
        self.assertIn("09:30–11:00", b["weaker"][0]["label"])

    def test_no_trades_one_trade_and_ordinary_trades(self):
        for trades in ([], [t(1, 5)], [t(i, 10) for i in range(19)]):
            b = pb.build(trades)
            self.assertEqual((b["stronger"], b["weaker"], b["checked"]), ([], [], 0))

    def test_more_than_half_your_trades_is_not_a_strength(self):
        trades = [t(i, 100, hm="12:00") for i in range(30)] + [t(50 + i, -100, hm="10:00") for i in range(14)]
        for s in pb.build(trades)["stronger"]:
            self.assertLessEqual(s["n"], 22)

    def test_mostly_one_trade_is_left_out(self):
        trades = self.base() + [t(200 + i, 5, hm="14:00") for i in range(11)] + [t(300, 9000, hm="14:00")]
        self.assertFalse(any("13:30" in s["label"] and "11:00" not in s["label"] for s in pb.build(trades)["stronger"]))

    def test_recent_days(self):
        self.assertIsNone(pb._recent([t(1, 5)], "better")["holds"])
        ts = [t(i, 5) for i in range(10)]
        self.assertEqual((pb._recent(ts, "better")["holds"], pb._recent(ts, "worse")["holds"]), (True, False))
        self.assertTrue(pb._recent(ts, "worse")["text"].startswith("Different"))

    def test_a_setup_joins_once_tagged(self):
        trades = [t(i, 100 if i % 5 < 2 else -90, hm=("10:00", "12:00", "14:00")[i % 3], index=("NIFTY", "SENSEX")[i % 2], kind=("CE", "PE")[(i // 2) % 2]) for i in range(48)]
        for i, x in enumerate(trades):
            if (i // 4) % 4 == 1:      # spread evenly over index, call/put and time, so only the setup explains it
                x["setup"], x["net"] = "Pullback", 300
        self.assertTrue(any("tagged Pullback" in s["label"] for s in pb.build(trades)["stronger"]))


class FromFiles(unittest.TestCase):
    def test_reuploading_changes_nothing(self):
        d = tempfile.mkdtemp()
        with mock.patch.multiple(uploads, DATA_DIR=d, FOLDER=os.path.join(d, "uploads"), INDEX_FILE=os.path.join(d, "uploads.json")):
            with open(SAMPLE, "rb") as f:
                data = f.read()
            read = lambda: journal.analyze(uploads.combined_fills()[0], SETTINGS, date(2026, 12, 31))["trades"]
            uploads.add("tradebook", data, "a.csv")
            before = (pb.build(read()), pb.check(read(), PICK))
            uploads.add("tradebook", ("\n".join(data.decode().splitlines()[:40]) + "\n").encode(), "part.csv")
            uploads.add("tradebook", data, "a.csv")
            self.assertEqual((pb.build(read()), pb.check(read(), PICK)), before)
        shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
