"""Combined patterns (Feature 1). Run: python3 -m unittest discover tests"""
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
import combos  # noqa: E402
import journal  # noqa: E402
import uploads  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(ROOT, "site", "py", "sample", "sample_tradebook.csv")
SETTINGS = {"max_trades_per_day": 4, "daily_loss_limit": 1500, "revenge_window_minutes": 15, "no_expiry": False}


def t(i, net, entry, index="NIFTY", kind="CE", expiry_day=False, out=None):
    return {"id": i, "net": net, "entry": entry, "exit": out or entry, "in_date": entry[:10], "out_date": (out or entry)[:10],
            "time_known": True, "expiry": "2026-12-15", "expiry_day": expiry_day,
            "key": f"{index} 25000 {kind}|2026-12-15", "direction": "LONG"}


def background(start=1000):
    """Plenty of ordinary winning trades on varied days, times, indices and option types."""
    out, days = [], ["2026-11-02", "2026-11-03", "2026-11-04", "2026-11-05", "2026-11-06"]
    for i in range(60):
        out.append(t(start + i, 100 if i % 5 else -60, f"{days[i % 5]} {['09:20', '10:00', '12:00', '14:00'][i % 4]}:00",
                     index=["NIFTY", "SENSEX"][i % 2], kind=["CE", "PE"][(i // 2) % 2]))
    return out


class Finding(unittest.TestCase):
    def test_no_trades_and_one_trade(self):
        self.assertEqual(combos.find([])["leads"], [])
        self.assertEqual(combos.find([t(1, 100, "2026-12-15 10:00:00")])["leads"], [])

    def test_a_clear_pair_is_shown_as_a_lead_to_test(self):
        # NIFTY on expiry-day mornings loses; NIFTY otherwise and expiry otherwise both win.
        bad = [t(i, -400, "2026-12-15 10:00:00", expiry_day=True) for i in range(12)]
        ok = [t(100 + i, 120, "2026-12-15 13:00:00", expiry_day=True) for i in range(12)]          # NIFTY expiry, later
        ok += [t(200 + i, 120, "2026-12-15 10:00:00", index="SENSEX", expiry_day=True) for i in range(12)]
        out = combos.find(bad + ok + background())
        labels = [c["label"] for c in out["leads"]]
        self.assertTrue(any("NIFTY" in x and "09:30–11:00" in x for x in labels), labels)
        lead = out["leads"][0]
        self.assertEqual((lead["tag"], lead["direction"], lead["n"]), ("Lead to test", "worse", 12))
        self.assertEqual(len(lead["parents"]), 2)
        self.assertLessEqual(len(out["leads"]), 3)

    def test_too_few_trades_is_not_shown(self):
        bad = [t(i, -400, "2026-12-15 10:00:00", expiry_day=True) for i in range(9)]
        ok = [t(100 + i, 120, "2026-12-15 13:00:00", expiry_day=True) for i in range(15)]
        self.assertEqual([c for c in combos.find(bad + ok + background())["leads"] if c["n"] < 10], [])

    def test_a_pair_driven_by_one_trade_is_dropped(self):
        # 11 SENSEX puts on Friday mornings: they look worse only because of one -₹5,000 trade.
        g = [t(i, 1500, "2026-12-18 10:00:00", index="SENSEX", kind="PE") for i in range(2)]
        g += [t(10 + i, -1, "2026-12-18 10:00:00", index="SENSEX", kind="PE") for i in range(8)]
        g.append(t(99, -5000, "2026-12-18 10:00:00", index="SENSEX", kind="PE"))
        ids = {x["id"] for x in g}
        trades = g + background()
        shown = lambda out: [c for c in out["leads"] if ids <= set(c["trade_ids"]) and len(c["trade_ids"]) == len(ids)]
        self.assertEqual(shown(combos.find(trades)), [])
        # Without the robustness check the same group would have been shown: so the check is what drops it.
        real = combos._direction
        with mock.patch.object(combos, "_direction", side_effect=lambda grp, rest: real(grp, rest) if len(grp) == 11 else real(g, rest)):
            self.assertTrue(shown(combos.find(trades)))

    def test_near_duplicates_are_shown_once(self):
        # The same 12 losing trades are Tuesday + expiry and also NIFTY + expiry.
        bad = [t(i, -400, "2026-12-15 10:00:00", expiry_day=True) for i in range(12)]   # 15 Dec is a Tuesday
        ok = [t(100 + i, 120, "2026-12-15 13:00:00", index="SENSEX", expiry_day=True) for i in range(14)]
        ok += [t(200 + i, 120, "2026-12-17 10:00:00", expiry_day=True) for i in range(14)]
        out = combos.find(bad + ok + background())
        sets = [set(c["trade_ids"]) for c in out["leads"]]
        for i in range(len(sets)):
            for j in range(i + 1, len(sets)):
                self.assertLess(len(sets[i] & sets[j]), 0.6 * min(len(sets[i]), len(sets[j])))

    def test_bar_is_one_direction_95_percent(self):
        self.assertEqual(combos.LEAD_Z, 1.645)

    def test_a_pair_between_the_old_and_new_bar_is_shown(self):
        # 12 trades, 3 wins (25%) against about 60% in each parent's other trades: z is about -2, not -3.
        g = [t(i, 100 if i < 3 else -80, "2026-12-15 10:00:00", expiry_day=True) for i in range(12)]
        rest = [t(100 + i, 100 if i % 5 < 3 else -80, "2026-12-15 13:00:00", expiry_day=True) for i in range(20)]
        rest += [t(200 + i, 100 if i % 5 < 3 else -80, "2026-12-16 10:00:00", index="SENSEX") for i in range(20)]
        out = combos.find(g + rest)
        hit = [c for c in out["leads"] if set(c["trade_ids"]) == {x["id"] for x in g}]
        self.assertTrue(hit, [c["label"] for c in out["leads"]])
        self.assertTrue(all(1.645 <= abs(p["z"]) for p in hit[0]["parents"]))

    def test_a_near_duplicate_is_mentioned_on_the_lead(self):
        bad = [t(i, -400, "2026-12-15 10:00:00", expiry_day=True) for i in range(12)]
        ok = [t(100 + i, 120, "2026-12-15 13:00:00", index="SENSEX", expiry_day=True) for i in range(14)]
        ok += [t(200 + i, 120, "2026-12-17 10:00:00", expiry_day=True) for i in range(14)]
        out = combos.find(bad + ok + background())
        also = [a for c in out["leads"] for a in c.get("also", [])]
        self.assertTrue(also)
        self.assertTrue(all(a["shared"] >= 0.6 * a["n"] or a["shared"] >= 7 for a in also))

    def test_time_boundaries(self):
        self.assertEqual(combos._slot(t(1, 0, "2026-12-15 09:29:59")), "09:15–09:30")
        self.assertEqual(combos._slot(t(1, 0, "2026-12-15 09:30:00")), "09:30–11:00")
        self.assertEqual(combos._slot(t(1, 0, "2026-12-15 11:00:00")), "11:00–13:30")
        self.assertEqual(combos._slot(t(1, 0, "2026-12-15 13:30:00")), "After 13:30")

    def test_overnight_trades_use_the_entry_day_and_time(self):
        x = t(1, 0, "2026-12-14 15:20:00", out="2026-12-16 09:20:00")
        self.assertEqual(combos.CONDITIONS["weekday"][1](x), "Monday")
        self.assertEqual(combos._slot(x), "After 13:30")

    def test_plain_words(self):
        self.assertEqual(combos.phrase([{"key": "index", "value": "NIFTY"}, {"key": "time", "value": "09:30–11:00"}]),
                         "NIFTY trades entered 09:30–11:00")
        self.assertEqual(combos.phrase([{"key": "type", "value": "Puts"}, {"key": "expiry", "value": "Expiry day"}], other=True),
                         "Other puts on expiry day")
        self.assertEqual(combos.phrase([{"key": "type", "value": "Calls"}, {"key": "time", "value": "After 13:30"}]),
                         "Calls entered after 13:30")


class FromFiles(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.p = mock.patch.multiple(uploads, DATA_DIR=self.dir, FOLDER=os.path.join(self.dir, "uploads"),
                                     INDEX_FILE=os.path.join(self.dir, "uploads.json"))
        self.p.start()

    def tearDown(self):
        self.p.stop()
        shutil.rmtree(self.dir)

    def test_reuploading_the_same_file_changes_nothing(self):
        with open(SAMPLE, "rb") as f:
            data = f.read()
        uploads.add("tradebook", data, "a.csv")
        before = combos.find(journal.analyze(uploads.combined_fills()[0], SETTINGS, date(2026, 12, 31))["trades"])
        uploads.add("tradebook", data, "a.csv")                              # same file again
        lines = data.decode().splitlines()
        uploads.add("tradebook", ("\n".join(lines[:40]) + "\n").encode(), "part.csv")   # an overlapping part
        after = combos.find(journal.analyze(uploads.combined_fills()[0], SETTINGS, date(2026, 12, 31))["trades"])
        self.assertEqual(before, after)

    def test_partial_exits_count_as_separate_trades(self):
        with open(SAMPLE, "rb") as f:
            fills, _ = journal.parse_tradebook_bytes(f.read())
        trades = journal.analyze(fills, SETTINGS, date(2026, 12, 31))["trades"]
        out = combos.find(trades)
        for c in out["leads"]:
            self.assertGreaterEqual(c["n"], 10)
            self.assertTrue(set(c["trade_ids"]) <= {x["id"] for x in trades})


if __name__ == "__main__":
    unittest.main()
