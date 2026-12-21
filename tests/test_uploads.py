"""Checks for combining uploaded files.

Run: python3 -m unittest discover tests
"""
import os
import shutil
import sys
import tempfile
import unittest
from datetime import date
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
import journal  # noqa: E402
import uploads  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SAMPLE = os.path.join(ROOT, "site", "py", "sample", "sample_tradebook.csv")
SETTINGS = {"max_trades_per_day": 4, "daily_loss_limit": 1500, "revenge_window_minutes": 15,
            "no_expiry": False, "charges_per_fill": 19}
LEDGER = b"Date,Narration,Debit,Credit\n09-11-2026,Derivative obligation,100,0\n10-11-2026,Derivative obligation,0,50\n"


def sample_lines():
    with open(SAMPLE, newline="") as f:
        lines = f.read().splitlines()
    return lines[0], lines[1:]


def csv_bytes(header, rows):
    return ("\n".join([header] + rows) + "\n").encode()


class Isolated(unittest.TestCase):
    """Every test gets its own empty data folder."""

    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.p = mock.patch.multiple(uploads, DATA_DIR=self.dir, FOLDER=os.path.join(self.dir, "uploads"),
                                     INDEX_FILE=os.path.join(self.dir, "uploads.json"))
        self.p.start()

    def tearDown(self):
        self.p.stop()
        shutil.rmtree(self.dir)


class Combining(Isolated):
    def test_overlapping_pieces_add_up_to_the_whole_file(self):
        header, rows = sample_lines()
        full, _ = journal.parse_tradebook(csv_bytes(header, rows).decode())
        cut = len(rows) * 6 // 10
        r1 = uploads.add("tradebook", csv_bytes(header, rows[:cut]), "first.csv")
        r2 = uploads.add("tradebook", csv_bytes(header, rows[len(rows) - cut:]), "second.csv")   # overlaps r1
        self.assertTrue(r1["stored"] and r2["stored"])
        self.assertEqual(r1["added"] + r2["added"], len(full))
        self.assertIn("were already saved", r2["message"])
        combined, _ = uploads.combined_fills()
        a = journal.analyze(full, SETTINGS, date(2026, 12, 31))["summary"]
        b = journal.analyze(combined, SETTINGS, date(2026, 12, 31))["summary"]
        self.assertEqual((a["trades"], a["pnl"]), (b["trades"], b["pnl"]))

    def test_nothing_new_is_not_kept(self):
        header, rows = sample_lines()
        uploads.add("tradebook", csv_bytes(header, rows), "all.csv")
        same = uploads.add("tradebook", csv_bytes(header, rows), "all.csv")
        self.assertIn("already added this exact file", same["message"])
        part = uploads.add("tradebook", csv_bytes(header, rows[:20]), "part.csv")
        self.assertFalse(part["stored"])
        self.assertTrue(part["message"].startswith("Nothing new: all"))
        self.assertEqual(len(uploads.listing()["tradebook"]), 1)

    def test_repeats_inside_one_file_both_count(self):
        f = {"trade_no": "", "ts": date(2026, 12, 1), "key": "K", "side": "BUY", "qty": 65, "price": 10.0, "seq": 0}
        merged = uploads.merge_fills([[f, dict(f, seq=1)], [dict(f)]])
        self.assertEqual(len(merged), 2)
        self.assertEqual([x["seq"] for x in merged], [0, 1])

    def test_bad_file_is_not_saved(self):
        with self.assertRaises(journal.TradebookError):
            uploads.add("tradebook", b"hello,world\n1,2\n", "bad.csv")
        self.assertFalse(os.path.exists(os.path.join(self.dir, "uploads.json")))

    def test_files_are_private_and_can_be_removed(self):
        header, rows = sample_lines()
        r = uploads.add("tradebook", csv_bytes(header, rows), "../../etc/My File<1>.csv")
        item = uploads.listing()["tradebook"][0]
        self.assertEqual(item["name"], "My File_1_.csv")
        stored = os.listdir(os.path.join(self.dir, "uploads"))
        self.assertEqual(os.stat(os.path.join(self.dir, "uploads", stored[0])).st_mode & 0o777, 0o600)
        uploads.remove(r["id"])
        self.assertEqual(uploads.listing()["tradebook"], [])
        self.assertEqual(os.listdir(os.path.join(self.dir, "uploads")), [])

    def test_later_ledger_wins_per_day(self):
        uploads.add("ledger", LEDGER, "old.csv")
        uploads.add("ledger", b"Date,Narration,Debit,Credit\n10-11-2026,Derivative obligation,0,70\n", "new.csv")
        self.assertEqual(uploads.combined_ledger(), {"2026-11-09": -100.0, "2026-11-10": 70.0})

    def test_earlier_single_file_is_moved_in_once(self):
        header, rows = sample_lines()
        with open(os.path.join(self.dir, "uploaded_tradebook.csv"), "wb") as f:
            f.write(csv_bytes(header, rows))
        with open(os.path.join(self.dir, "uploaded_ledger.csv"), "wb") as f:
            f.write(LEDGER)
        files = uploads.listing()
        self.assertEqual(files["tradebook"][0]["name"], "Your earlier tradebook.csv")
        self.assertEqual(len(files["ledger"]), 1)
        self.assertFalse(os.path.exists(os.path.join(self.dir, "uploaded_tradebook.csv")))
        self.assertEqual(len(uploads.listing()["tradebook"]), 1)   # not moved twice


if __name__ == "__main__":
    unittest.main()
