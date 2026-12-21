"""Planned stops, setups and R (Feature 2). Run: python3 -m unittest discover tests"""
import json
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date, datetime
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
import insights  # noqa: E402
import journal  # noqa: E402
import risk  # noqa: E402
import uploads  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(ROOT, "site", "py", "sample", "sample_tradebook.csv")
SETTINGS = {"max_trades_per_day": 4, "daily_loss_limit": 1500, "revenge_window_minutes": 15, "no_expiry": False}


def tr(i=1, direction="LONG", entry=100.0, exit_=90.0, qty=65, net=None, at="2026-12-15 10:00:00", out="2026-12-15 10:30:00", **kw):
    side = 1 if direction == "LONG" else -1
    d = {"id": i, "direction": direction, "avg_entry": entry, "avg_exit": exit_, "qty": qty, "entry": at, "exit": out,
         "net": net if net is not None else side * (exit_ - entry) * qty - 20, "time_known": True, "note_key": f"K{i}"}
    d.update(kw)
    return d


class Stops(unittest.TestCase):
    def test_right_side_of_the_entry(self):
        self.assertEqual(risk.check_stop("LONG", 100, 80), 80)
        self.assertEqual(risk.check_stop("SHORT", 100, 120), 120)
        for d, stop in (("LONG", 120), ("SHORT", 80), ("LONG", 100), ("SHORT", 100), ("LONG", 0), ("LONG", "abc")):
            with self.assertRaises(risk.StopError):
                risk.check_stop(d, 100, stop)

    def test_risk_and_r_for_bought_and_sold(self):
        long_ = risk.plan(tr(net=-670), {"stop": 90, "stop_entered": "2026-12-15 09:59:00"}, [])
        self.assertEqual((long_["risk"], long_["r"], long_["kind"], long_["late"]), (650, -1.03, "manual", False))
        short = risk.plan(tr(direction="SHORT", entry=100, exit_=80, net=1280), {"stop": 110, "stop_entered": "2026-12-15 09:59:00"}, [])
        self.assertEqual((short["risk"], short["r"]), (650, 1.97))

    def test_loss_beyond_the_stop(self):
        p = risk.plan(tr(exit_=70), {"stop": 90, "stop_entered": "2026-12-15 09:59:00"}, [])
        self.assertTrue(p["beyond_stop"])
        self.assertFalse(risk.plan(tr(exit_=95), {"stop": 90, "stop_entered": "2026-12-15 09:59:00"}, [])["beyond_stop"])
        s = risk.plan(tr(direction="SHORT", entry=100, exit_=130), {"stop": 110, "stop_entered": "2026-12-15 09:59:00"}, [])
        self.assertTrue(s["beyond_stop"])
        expired = risk.plan(tr(exit_=0.0, out="2026-12-15 15:30:00"), {"stop": 90, "stop_entered": "2026-12-15 09:59:00"}, [])
        self.assertTrue(expired["beyond_stop"])

    def test_added_later_is_labelled_and_left_out_by_default(self):
        later = tr(i=1, net=-670)
        before = tr(i=2, net=300, exit_=105)
        tags = {"K1": {"stop": 90, "stop_entered": "2026-12-16 20:00:00"},    # after the exit
                "K2": {"stop": 90, "stop_entered": "2026-12-15 10:30:00"}}    # exactly at the exit: not later
        trades = risk.attach([later, before], tags, [])
        self.assertEqual((later["plan"]["late"], before["plan"]["late"]), (True, False))
        s = risk.summary(trades)
        self.assertEqual((s["with_stop"], s["late"], s["used"]), (2, 1, 1))
        self.assertEqual(risk.summary(trades, include_late=True)["used"], 2)

    def test_all_late_gives_an_honest_empty_state(self):
        t = risk.attach([tr()], {"K1": {"stop": 90, "stop_entered": "2026-12-20 09:00:00"}}, [])
        self.assertIn("added after the exit", risk.summary(t)["empty"])
        self.assertIn("No trade has a stop yet", risk.summary(risk.attach([tr()], {}, []))["empty"])
        self.assertEqual(risk.summary([])["trades"], 0)

    def test_default_stop_only_for_later_trades(self):
        hist = [{"pct": 30, "from": "2026-12-15 10:00:00"}]
        old = tr(i=1, at="2026-12-15 09:59:59")
        new = tr(i=2, at="2026-12-15 10:00:00")                               # exactly at the save time: counts
        risk.attach([old, new], {}, hist)
        self.assertIsNone(old["plan"])
        self.assertEqual((new["plan"]["kind"], new["plan"]["stop"], new["plan"]["late"]), ("default", 70.0, False))
        # A manual stop overrides the default; switching the default off later doesn't touch older trades.
        risk.attach([new], {"K2": {"stop": 95, "stop_entered": "2026-12-15 09:00:00"}}, hist + [{"pct": None, "from": "2026-12-16"}])
        self.assertEqual(new["plan"]["kind"], "manual")
        short = tr(i=3, direction="SHORT", at="2026-12-15 11:00:00")
        risk.attach([short], {}, hist)
        self.assertEqual(short["plan"]["stop"], 130.0)

    def test_overnight_and_unknown_times(self):
        overnight = tr(out="2026-12-17 09:20:00")
        risk.attach([overnight], {"K1": {"stop": 90, "stop_entered": "2026-12-16 18:00:00"}}, [])
        self.assertFalse(overnight["plan"]["late"])                           # entered while the position was open
        dated = tr(out="2026-12-15 00:00:00", time_known=False)
        risk.attach([dated], {"K1": {"stop": 90, "stop_entered": "2026-12-15 18:00:00"}}, [])
        self.assertFalse(dated["plan"]["late"])                               # same day, time unknown: not called late


class Setups(unittest.TestCase):
    def test_setup_list(self):
        self.assertEqual(risk.clean_setups([" Breakout ", "breakout", "Gap  fill", ""]), ["Breakout", "Gap fill"])
        with self.assertRaises(risk.StopError):
            risk.clean_setups([" ", ""])

    def test_by_setup_and_the_10_trade_minimum(self):
        trades = [tr(i, net=100 if i % 2 else -50) for i in range(12)]
        for t in trades:
            t["setup"], t["plan"] = "Breakout", {"r": 0.5, "late": False}
        trades += [dict(tr(99, net=10), setup="Range", plan=None)]
        rows = {r["setup"]: r for r in risk.by_setup(trades)}
        self.assertEqual((rows["Breakout"]["n"], rows["Breakout"]["early"], rows["Breakout"]["avg_r"]), (12, False, 0.5))
        self.assertEqual((rows["Range"]["early"], rows["Range"]["avg_r"]), (True, None))


class Saving(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.p = [mock.patch.multiple(risk, DATA_DIR=self.dir, FILE=os.path.join(self.dir, "trade_tags.json")),
                  mock.patch.multiple(uploads, DATA_DIR=self.dir, FOLDER=os.path.join(self.dir, "uploads"),
                                      INDEX_FILE=os.path.join(self.dir, "uploads.json"))]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        shutil.rmtree(self.dir)

    def test_bulk_setup_and_stop_are_private_and_kept_separately(self):
        risk.set_setup(["A", "B"], "Breakout")
        risk.set_stop("A", tr(), 90, now=datetime(2026, 12, 20, 9, 0))
        risk.set_setup(["A"], None)                                           # clearing the setup keeps the stop
        tags = risk.load()
        self.assertEqual(tags["A"], {"stop": 90.0, "stop_entered": "2026-12-20T09:00:00"})
        self.assertEqual(tags["B"], {"setup": "Breakout"})
        self.assertEqual(os.stat(risk.FILE).st_mode & 0o777, 0o600)
        with self.assertRaises(risk.StopError):
            risk.set_stop("A", tr(), 120)                                     # wrong side: nothing saved
        self.assertEqual(risk.load()["A"]["stop"], 90.0)

    def test_reuploading_keeps_tags_and_partial_exits_tag_separately(self):
        with open(SAMPLE, "rb") as f:
            data = f.read()
        uploads.add("tradebook", data, "a.csv")
        trades = journal.analyze(uploads.combined_fills()[0], SETTINGS, date(2026, 12, 31))["trades"]
        insights.attach_notes(trades, {})
        keys = [t["note_key"] for t in trades]
        self.assertEqual(len(keys), len(set(keys)))                          # every trade, incl. partial exits, has its own key
        risk.set_setup(keys[:5], "Pullback")
        uploads.add("tradebook", data, "a.csv")                              # the same file again
        again = journal.analyze(uploads.combined_fills()[0], SETTINGS, date(2026, 12, 31))["trades"]
        insights.attach_notes(again, {})
        risk.attach(again, risk.load(), [])
        self.assertEqual(sum(1 for t in again if t["setup"] == "Pullback"), 5)
        self.assertEqual(len(risk.load()), 5)                                # nothing duplicated


if __name__ == "__main__":
    unittest.main()
