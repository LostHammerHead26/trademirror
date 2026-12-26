"""Checks for the extra patterns and for notes. Run: python3 -m unittest discover tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
import insights  # noqa: E402


def t(i, net, entry="2026-12-08 10:00:00", exit_=None, key="NIFTY 24100 CE|2026-12-08", qty=65, **kw):
    """A minimal trade in the shape journal.analyze returns."""
    d = {"id": i, "net": net, "gross": net + 20, "key": key, "entry": entry, "exit": exit_ or entry[:11] + "10:05:00",
         "in_date": entry[:10], "out_date": (exit_ or entry)[:10], "qty": qty, "time_known": True,
         "direction": "LONG", "expiry": "2026-12-08", "expiry_day": False, "broke": False, "minutes_held": 5.0}
    d.update(kw)
    return d


class Notes(unittest.TestCase):
    def test_note_follows_the_trade_not_its_number(self):
        a = t(1, 100, "2026-12-08 09:20:00")
        b = t(2, -50, "2026-12-08 11:00:00")
        key_b = [k for x, k in insights.note_keys([a, b]) if x is b][0]
        notes = {key_b: {"mood": "fomo", "text": "Chased it"}}
        # A new earlier trade arrives: b is now number 3, but keeps its note.
        new = t(1, 10, "2026-12-07 10:00:00")
        a2, b2 = dict(a, id=2), dict(b, id=3)
        insights.attach_notes([new, a2, b2], notes)
        self.assertEqual((b2["mood"], b2["note"]), ("fomo", "Chased it"))
        self.assertEqual((a2["mood"], a2["note"], new["note"]), (None, "", ""))

    def test_identical_trades_get_separate_keys(self):
        a, b = t(1, 10), t(2, 10)
        keys = [k for _, k in insights.note_keys([a, b])]
        self.assertEqual(len(set(keys)), 2)
        self.assertTrue(keys[1].endswith("#2"))

    def test_clean_note(self):
        self.assertIsNone(insights.clean_note(None, "   "))
        self.assertIsNone(insights.clean_note("not-a-mood", ""))
        self.assertEqual(insights.clean_note("bored", " hi "), {"mood": "bored", "text": "hi"})
        self.assertEqual(len(insights.clean_note(None, "x" * 5000)["text"]), insights.NOTE_MAX)


class Breakdowns(unittest.TestCase):
    def test_one_group_only_is_hidden(self):
        trades = [t(i, 10) for i in range(12)]   # all bought first, all calls, all NIFTY
        ids = [b["id"] for b in insights.breakdowns(trades)]
        self.assertNotIn("side", ids)
        self.assertNotIn("index", ids)
        self.assertNotIn("type", ids)

    def test_time_slots_and_strong_finding(self):
        early = [t(i, -100, "2026-12-08 09:45:00") for i in range(12)]          # all lose
        late = [t(100 + i, 100, "2026-12-08 14:00:00") for i in range(12)]     # all win
        b = {x["id"]: x for x in insights.breakdowns(early + late)}["time"]
        self.assertEqual([g["label"] for g in b["groups"]], ["09:30–11:00", "After 13:30"])
        self.assertEqual(b["groups"][0]["net"], -1200)
        self.assertEqual(b["finding"]["conf"], "strong")
        self.assertTrue(b["finding"]["text"].startswith("Weakest: 09:30–11:00"))

    def test_small_groups_are_too_early(self):
        trades = [t(i, 10, "2026-12-08 09:45:00") for i in range(5)] + [t(9 + i, -10, "2026-12-08 14:00:00") for i in range(5)]
        b = {x["id"]: x for x in insights.breakdowns(trades)}["time"]
        self.assertTrue(all(g["conf"] == "early" for g in b["groups"]))
        self.assertEqual(b["finding"]["conf"], "early")

    def test_close_win_rates_say_nothing_stands_out(self):
        trades = [t(i, 10 if i % 2 else -10, "2026-12-08 09:45:00") for i in range(20)]
        trades += [t(100 + i, 10 if i % 2 else -10, "2026-12-08 14:00:00") for i in range(20)]
        b = {x["id"]: x for x in insights.breakdowns(trades)}["time"]
        self.assertEqual(b["finding"]["conf"], "none")

    def test_unknown_times_are_left_out_of_time_of_day(self):
        trades = [t(i, 10, "2026-12-08 09:45:00") for i in range(3)] + [t(9, 10, "2026-12-08 00:00:00", time_known=False)]
        trades += [t(20 + i, 10, "2026-12-08 14:00:00") for i in range(3)]
        b = {x["id"]: x for x in insights.breakdowns(trades)}["time"]
        self.assertEqual(b["n"], 6)

    def test_mood_needs_ten_and_more_than_one_mood(self):
        trades = [t(i, 10, mood="calm") for i in range(9)]
        self.assertFalse(insights.mood_breakdown(trades)["ready"])
        trades.append(t(9, 10, mood="calm"))
        m = insights.mood_breakdown(trades)
        self.assertFalse(m["ready"])
        self.assertIn("same mood", m["text"])
        trades += [t(10 + i, -10, mood="fomo") for i in range(10)]
        m = insights.mood_breakdown(trades)
        self.assertTrue(m["ready"])
        self.assertEqual([g["label"] for g in m["groups"]], ["Calm", "FOMO"])


class SingleFindings(unittest.TestCase):
    def test_size_after_loss(self):
        trades = []
        for d in range(10):
            day = f"2026-11-{10 + d:02d}"
            trades.append(t(2 * d, -100, f"{day} 09:30:00", f"{day} 09:40:00", qty=65))
            trades.append(t(2 * d + 1, 50, f"{day} 10:00:00", f"{day} 10:10:00", qty=130))   # doubled after a loss
        trades += [t(100 + i, 10, f"2026-12-{1 + i:02d} 09:30:00", f"2026-12-{1 + i:02d} 09:40:00", qty=65) for i in range(10)]
        s = insights.size_after_loss(trades)
        self.assertEqual(s["n_after"], 10)
        self.assertGreater(s["ratio_after"], s["ratio_others"])
        self.assertIn("You size up after losing.", s["text"])

    def test_size_after_loss_compares_within_each_index(self):
        # SENSEX lots are smaller; a normal SENSEX trade after a loss is not "smaller than usual".
        trades = []
        for d in range(10):
            day = f"2026-11-{10 + d:02d}"
            trades.append(t(2 * d, -100, f"{day} 09:30:00", f"{day} 09:40:00", qty=65))
            trades.append(t(2 * d + 1, 50, f"{day} 10:00:00", f"{day} 10:10:00", key="SENSEX 85000 CE|2026-12-08", qty=20))
        trades += [t(100 + i, 10, f"2026-12-{1 + i:02d} 09:30:00", key="SENSEX 85000 CE|2026-12-08", qty=20) for i in range(10)]
        s = insights.size_after_loss(trades)
        self.assertEqual(s["ratio_after"], 1.0)
        self.assertIn("barely changes", s["text"])

    def test_holding_losers_longer(self):
        trades = [t(i, 10, minutes_held=5.0) for i in range(10)] + [t(20 + i, -10, minutes_held=30.0) for i in range(10)]
        self.assertIn("You hold losers longer than winners", insights.holding(trades)["text"])

    def test_charges(self):
        trades = [t(1, 80, gross=100), t(2, -5, gross=15)]
        c = insights.charges(trades, 40)
        self.assertEqual((c["share_pct"], c["per_trade"], c["eaten"]), (35, 20, 1))
        self.assertIn("1 trade made money before charges but not after.", c["text"])

    def test_best_day_and_with_rules(self):
        days = [{"date": "2026-12-07", "pnl": 600}, {"date": "2026-12-08", "pnl": 400}]
        b = insights.best_day(days, 1000)
        self.assertEqual((b["share_pct"], b["without"]), (60, 400))
        r = insights.with_rules([t(1, 100), t(2, -300, broke=True)])
        self.assertEqual((r["with_rules"], r["broke"], r["broke_net"]), (100, 1, -300))
        self.assertIn("would be +₹100 instead of −₹200", r["text"])


class SavingNotes(unittest.TestCase):
    def setUp(self):
        import tempfile
        from unittest import mock
        import web
        self.app, self.dir = web, tempfile.mkdtemp()
        self.patch = mock.patch.multiple(web, DATA_DIR=self.dir, NOTES_FILE=os.path.join(self.dir, "notes.json"), use_own=lambda saving=False: True)
        self.patch.start()

    def tearDown(self):
        import shutil
        self.patch.stop()
        shutil.rmtree(self.dir)

    def test_save_private_then_delete(self):
        self.app.save_note("K1", "fomo", "Chased the move")
        self.app.save_note("K2", None, "Other trade")
        self.assertEqual(self.app.load_notes()["K1"]["mood"], "fomo")
        self.app.save_note("K1", None, "")          # emptied: removed, the other note stays
        self.assertEqual(list(self.app.load_notes()), ["K2"])

    def test_bad_key_is_refused(self):
        with self.assertRaises(self.app.journal.TradebookError):
            self.app.save_note("", "calm", "x")


class HonestFindings(unittest.TestCase):
    """The fixes from your review: evidence bar, overlap, one big trade, headline and odd times."""

    def test_stricter_bar_for_many_splits(self):
        self.assertAlmostEqual(insights.strict_z(1), 1.96, places=2)
        self.assertGreater(insights.strict_z(11), 2.8)

    def test_one_big_trade_is_called_out(self):
        b = insights.biggest([t(1, 5000), t(2, -300), t(3, -200)])
        self.assertEqual((b["top_id"], b["without_top"], b["driven"]), (1, -500, True))
        self.assertFalse(insights.biggest([t(1, 100), t(2, 90), t(3, 110)])["driven"])

    def test_overlap_with_a_habit_is_merged(self):
        # Tuesday trades are mostly expiry-day trades; the expiry-day habit is already a finding.
        trades = [t(i, -100, "2026-12-08 10:00:00", expiry_day=True) for i in range(10)]            # Tue, expiry
        trades += [t(20 + i, 50, "2026-12-08 12:00:00") for i in range(3)]                          # Tue, other
        trades += [t(40 + i, 80 if i % 4 else -30, f"2026-12-{10 + i % 3:02d} 12:00:00") for i in range(30)]
        seeds = [("expiry-day", {i for i in range(10)})]
        wk = {b["id"]: b for b in insights.breakdowns(trades, seeds)}["weekday"]
        self.assertEqual(wk["finding"]["conf"], "overlap")
        self.assertIn("10 of its 13 trades were expiry-day trades", wk["finding"]["text"])
        self.assertIn("The other 3 trades netted +₹150", wk["finding"]["text"])

    def test_overlap_by_money(self):
        # Only 3 of 12 morning trades were expiry-day, but they carry the whole loss.
        trades = [t(i, -1000, "2026-12-08 10:00:00", expiry_day=True) for i in range(3)]
        trades += [t(10 + i, 40, "2026-12-09 10:00:00") for i in range(9)]
        trades += [t(40 + i, 80, "2026-12-10 14:00:00") for i in range(30)]   # afternoons: all wins
        tm = {b["id"]: b for b in insights.breakdowns(trades, [("expiry-day", {0, 1, 2})])}["time"]
        self.assertEqual(tm["finding"]["conf"], "overlap")
        self.assertIn("which netted −₹3,000", tm["finding"]["text"])

    def test_headline_needs_evidence(self):
        p = lambda key, n, pnl, conf: {"key": key, "title": key.title(), "count": n, "pnl": pnl, "conf": conf,
                                       "win_rate": 40.0, "others_win_rate": 60.0, "pnl_without": 1000, "driven": False}
        few = insights.headline([p("revenge", 2, -722, "early")])
        self.assertIn("too few to judge", few)
        self.assertNotIn("costliest habit is", few)
        h = insights.headline([p("revenge", 2, -9999, "early"), p("expiry_day", 40, -6000, "strong")])
        self.assertIn("“expiry_day”: 40 trades netting −₹6,000", h)
        self.assertIn("(strong evidence)", h)
        self.assertIsNone(insights.headline([p("revenge", 5, 300, "early")]))

    def test_times_outside_the_session_are_flagged(self):
        odd = insights.odd_times([t(1, 10, "2026-11-13 15:32:00", "2026-11-16 09:20:00", name="NIFTY 24000 CE"),
                                  t(2, 10, "2026-11-13 10:00:00", name="NIFTY 24100 CE")])
        self.assertEqual([(o["id"], o["when"]) for o in odd], [(1, "entry")])


if __name__ == "__main__":
    unittest.main()
