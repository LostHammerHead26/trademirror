"""One-minute tagging. Run: python3 -m unittest discover tests"""
import json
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
import risk  # noqa: E402
import tagging  # noqa: E402
import uploads  # noqa: E402
import web  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(ROOT, "tests", "fixtures", "tradebook.csv")
SETTINGS = {"max_trades_per_day": 4, "daily_loss_limit": 1500, "revenge_window_minutes": 15, "no_expiry": False}


def t(i, entry, key="NIFTY 25000 CE|2026-12-22", qty=65, price=100.0, out=None, **kw):
    exit_ = out or entry[:11] + "15:00:00"
    d = {"id": i, "key": key, "name": key.split("|")[0], "entry": entry, "exit": exit_, "in_date": entry[:10],
         "out_date": exit_[:10], "qty": qty, "avg_entry": price, "avg_exit": 150.0, "net": 987.65, "pnl": 987.65, "gross": 1000,
         "direction": "LONG", "time_known": True, "nth": i, "expiry": key.split("|")[1], "expiry_day": False, "expired": False,
         "note_key": f"K{i}", "setup": None, "mood": None, "skipped": False}
    d.update(kw)
    return d


class Queue(unittest.TestCase):
    def test_no_trades_and_one_trade(self):
        self.assertEqual(tagging.queue([]), {"since": None, "recent": [], "older": [], "skipped": []})
        q = tagging.queue([t(1, "2026-12-18 10:00:00")])
        self.assertEqual((len(q["recent"]), len(q["older"])), (1, 0))

    def test_the_result_is_never_in_the_queue(self):
        q = tagging.queue([t(1, "2026-12-18 10:00:00", expired=True)])
        text = json.dumps(q)
        for hidden in ("987.65", "150.0", "avg_exit", "net", "pnl", "gross", "expired", "exit"):
            self.assertNotIn(hidden, text)

    def test_expiry_is_judged_on_the_entry_day(self):
        # Entered the day before and closed on expiry day: saying "expiry day" would hint at how it ended.
        held = t(1, "2026-12-21 10:00:00", out="2026-12-22 15:30:00", expiry_day=True)
        same = t(2, "2026-12-22 10:00:00", expiry_day=True)
        by = {c["ids"][0]: c["expiry_day"] for c in tagging.cards([held, same])}
        self.assertEqual(by, {1: False, 2: True})

    def test_recent_is_this_month_or_the_last_14_days(self):
        self.assertEqual(tagging.recent_from([t(1, "2026-12-18 10:00:00")]), "2026-12-01")
        self.assertEqual(tagging.recent_from([t(1, "2027-01-02 10:00:00")]), "2026-12-19")
        q = tagging.queue([t(1, "2026-11-30 10:00:00"), t(2, "2026-12-01 10:00:00"), t(3, "2026-12-18 10:00:00")])
        self.assertEqual(([c["ids"] for c in q["recent"]], [c["ids"] for c in q["older"]]), ([[3], [2]], [[1]]))

    def test_newest_day_first_then_the_order_taken(self):
        q = tagging.queue([t(1, "2026-12-17 09:20:00"), t(2, "2026-12-17 11:00:00", key="A|2026-12-22"),
                           t(3, "2026-12-18 09:30:00"), t(4, "2026-12-18 10:00:00", key="A|2026-12-22")])
        self.assertEqual([c["ids"][0] for c in q["recent"]], [3, 4, 1, 2])

    def test_partial_exits_are_one_card(self):
        a, b = t(1, "2026-12-18 10:00:00", qty=65), t(2, "2026-12-18 10:00:00", qty=130, price=103.0)
        c = tagging.queue([a, b])["recent"]
        self.assertEqual(len(c), 1)
        self.assertEqual((c[0]["keys"], c[0]["qty"], c[0]["avg_entry"], c[0]["parts"]), (["K1", "K2"], 195, 102.0, 2))
        a["setup"] = a["mood"] = "calm"                       # only one part tagged: still asked, nothing assumed
        c = tagging.queue([a, b])["recent"]
        self.assertEqual((len(c), c[0]["setup"], c[0]["mood"]), (1, None, None))

    def test_done_skipped_and_half_done(self):
        q = tagging.queue([t(1, "2026-12-18 10:00:00", setup="Range", mood="calm"),
                           t(2, "2026-12-18 11:00:00", skipped=True), t(3, "2026-12-18 12:00:00", setup="Range")])
        self.assertEqual([(c["ids"], c["setup"]) for c in q["recent"]], [([3], "Range")])
        self.assertEqual([c["ids"] for c in q["skipped"]], [[2]])


class Saving(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        f = lambda n: os.path.join(self.dir, n)
        self.p = [mock.patch.multiple(web, DATA_DIR=self.dir, NOTES_FILE=f("notes.json"), use_own=lambda saving=False: True),
                  mock.patch.multiple(risk, DATA_DIR=self.dir, FILE=f("trade_tags.json")),
                  mock.patch.multiple(uploads, DATA_DIR=self.dir, FOLDER=f("uploads"), INDEX_FILE=f("uploads.json"))]
        for x in self.p:
            x.start()
        self.trades = [t(1, "2026-12-18 10:00:00"), t(2, "2026-12-18 11:00:00")]

    def tearDown(self):
        for x in self.p:
            x.stop()
        shutil.rmtree(self.dir)

    def tag(self, *items):
        web.tag_trades([dict(i) for i in items], self.trades, ["Breakout", "Range"])

    def test_tagging_and_undo_keep_the_note_and_the_stop(self):
        web.save_note("K1", None, "Waited for the open")
        risk.set_stop("K1", self.trades[0], 90)
        notes, tags = web.load_notes(), risk.load()
        self.tag({"key": "K1", "setup": "Breakout", "mood": "calm"})
        self.assertEqual((web.load_notes()["K1"]["mood"], web.load_notes()["K1"]["text"]), ("calm", "Waited for the open"))
        self.assertEqual((risk.load()["K1"]["setup"], risk.load()["K1"]["stop"]), ("Breakout", 90))
        self.tag({"key": "K1", "setup": None, "mood": None, "skipped": False})                    # undo
        self.assertEqual(risk.load(), tags)
        self.assertEqual((web.load_notes()["K1"]["text"], web.load_notes()["K1"]["mood"]), (notes["K1"]["text"], None))

    def test_skip_then_bring_back_leaves_nothing_behind(self):
        self.tag({"key": "K1", "skipped": True})
        self.assertEqual(risk.load(), {"K1": {"skipped": True}})
        self.tag({"key": "K1", "skipped": False})
        self.assertEqual((risk.load(), web.load_notes()), ({}, {}))

    def test_nothing_is_saved_when_any_part_is_wrong(self):
        good = {"key": "K1", "setup": "Range", "mood": "calm"}
        for bad in ({"key": "nope", "setup": "Range"}, {"key": "K2", "setup": "Unknown"}, {"key": "K2", "mood": "sleepy"}, {}):
            with self.assertRaises(journal.TradebookError):
                self.tag(good, bad)
        for bad in (None, [], "x"):
            with self.assertRaises(journal.TradebookError):
                web.tag_trades(bad, self.trades, ["Range"])
        self.assertEqual((risk.load(), web.load_notes()), ({}, {}))

    def test_a_setup_removed_from_the_list_can_be_kept(self):
        self.trades[0]["setup"] = "Old one"
        self.tag({"key": "K1", "setup": "Old one", "mood": "calm"})
        self.assertEqual(risk.load()["K1"]["setup"], "Old one")

    def test_reuploading_keeps_tags_and_skips(self):
        with open(SAMPLE, "rb") as f:
            data = f.read()

        def read():
            ts = journal.analyze(uploads.combined_fills()[0], SETTINGS, date(2026, 12, 31))["trades"]
            insights.attach_notes(ts, web.load_notes())
            return risk.attach(ts, risk.load(), [])
        uploads.add("tradebook", data, "a.csv")
        self.trades = read()
        first, second = tagging.queue(self.trades)["recent"][:2]
        self.tag(*[{"key": k, "setup": "Range", "mood": "calm"} for k in first["keys"]])
        self.tag(*[{"key": k, "skipped": True} for k in second["keys"]])
        before = tagging.queue(read())
        uploads.add("tradebook", ("\n".join(data.decode().splitlines()[:40]) + "\n").encode(), "part.csv")
        uploads.add("tradebook", data, "a.csv")
        self.assertEqual(tagging.queue(read()), before)
        self.assertEqual(len(before["skipped"]), 1)


if __name__ == "__main__":
    unittest.main()
