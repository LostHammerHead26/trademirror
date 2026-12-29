"""Chart pictures. Run: python3 -m unittest discover tests"""
import base64
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
import insights  # noqa: E402
import journal  # noqa: E402
import pictures  # noqa: E402

JPEG = b"\xff\xd8\xff\xe0" + b"chart" * 50 + b"\xff\xd9"
OTHER = b"\xff\xd8\xff\xe0" + b"later" * 60 + b"\xff\xd9"
b64 = lambda d: base64.b64encode(d).decode()


def t(i, entry="2026-12-18 10:00:00", key="NIFTY 25000 CE|2026-12-22", direction="LONG"):
    return {"id": i, "key": key, "entry": entry, "direction": direction, "note_key": f"K{i}"}


class Pictures(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.folder = os.path.join(self.dir, "pictures")

    def tearDown(self):
        shutil.rmtree(self.dir)

    def charts(self, trades):
        return [x["chart"] for x in pictures.attach(trades, self.folder)]

    def refused(self, *a, **k):
        with self.assertRaises(pictures.PictureError) as e:
            pictures.add(*a, **k)
        return str(e.exception)

    def test_nothing_saved_yet(self):
        self.assertEqual(self.charts([t(1)]), [None])
        self.assertEqual(self.charts([]), [])
        self.assertFalse(os.path.exists(self.folder))

    def test_save_see_replace_and_remove(self):
        trades = [t(1), t(2, "2026-12-18 11:00:00")]
        pictures.add(trades, "K1", b64(JPEG), self.folder)
        ref, none = self.charts(trades)
        self.assertIsNone(none)
        self.assertEqual(pictures.read(ref, self.folder)["image"], "data:image/jpeg;base64," + b64(JPEG))
        path = os.path.join(self.folder, os.listdir(self.folder)[0])
        os.utime(path, (1, 1))
        old = self.charts(trades)[0]
        pictures.add(trades, "K1", b64(OTHER), self.folder)
        self.assertNotEqual(self.charts(trades)[0], old)          # so the page never shows the old one
        self.assertEqual(pictures.read(ref, self.folder)["image"], "data:image/jpeg;base64," + b64(OTHER))
        self.assertEqual(len(os.listdir(self.folder)), 1)
        pictures.remove(trades, "K1", self.folder)
        pictures.remove(trades, "K1", self.folder)                # removing twice does no harm
        self.assertEqual(self.charts(trades), [None, None])
        with self.assertRaises(pictures.PictureError):
            pictures.read(ref, self.folder)

    def test_only_you_can_read_it_on_this_computer(self):
        pictures.add([t(1)], "K1", b64(JPEG), self.folder)
        path = os.path.join(self.folder, os.listdir(self.folder)[0])
        self.assertEqual((os.stat(self.folder).st_mode & 0o777, os.stat(path).st_mode & 0o777), (0o700, 0o600))
        self.assertNotIn("NIFTY", path)

    def test_one_entry_closed_in_parts_shares_a_picture(self):
        trades = [t(1), t(2), t(3, direction="SHORT"), t(4, key="NIFTY 25000 PE|2026-12-22")]
        pictures.add(trades, "K2", b64(JPEG), self.folder)
        a, b, short, other = self.charts(trades)
        self.assertTrue(a and a == b)
        self.assertEqual((short, other), (None, None))

    def test_wrong_pictures_change_nothing(self):
        trades = [t(1)]
        pictures.add(trades, "K1", b64(JPEG), self.folder)
        for bad in (None, "", 5, ["x"], "not base64!", b64(b"\x89PNG\r\n\x1a\n" + b"x" * 50), b64(b"<svg onload='x'>"), b64(JPEG[:-2])):
            self.assertIn("couldn't be read", self.refused(trades, "K1", bad, self.folder))
        big = b"\xff\xd8\xff" + b"x" * pictures.MAX_BYTES + b"\xff\xd9"
        self.assertIn("too large", self.refused(trades, "K1", b64(big), self.folder))
        for key in ("K9", None, ["K1"], "../../x"):
            self.assertIn("trade couldn't be found", self.refused(trades, key, b64(JPEG), self.folder))
        self.assertEqual(pictures.read(self.charts(trades)[0], self.folder)["image"][-8:], b64(JPEG)[-8:])
        self.assertEqual(len(os.listdir(self.folder)), 1)

    def test_reading_stays_inside_the_folder(self):
        with open(os.path.join(self.dir, "notes.jpg"), "w") as f:
            f.write("private")
        os.makedirs(self.folder)
        for ref in ("../notes", "../notes.1", "/etc/hosts", "", None, 7, ["a"], "a" * 31, "A" * 32, "a" * 32 + "\n"):
            with self.assertRaises(pictures.PictureError):
                pictures.read(ref, self.folder)

    def test_there_is_a_limit_in_all_but_replacing_still_works(self):
        trades = [t(1), t(2, "2026-12-18 11:00:00")]
        pictures.add(trades, "K1", b64(JPEG), self.folder, max_total=400)
        self.assertIn("already take up", self.refused(trades, "K2", b64(JPEG), self.folder, max_total=400))
        pictures.add(trades, "K1", b64(OTHER), self.folder, max_total=400)

    def test_it_stays_on_its_trade_when_more_trades_arrive(self):
        with open(os.path.join(os.path.dirname(os.path.abspath(pictures.__file__)), "sample", "sample_tradebook.csv"), "rb") as f:
            fills, _ = journal.parse_tradebook_bytes(f.read())
        rules = {"max_trades_per_day": 4, "daily_loss_limit": 1500, "revenge_window_minutes": 15, "no_expiry": False}
        load = lambda f: insights.attach_notes(journal.analyze(f, rules)["trades"], {})
        some = load(fills[40:])                                  # first without the earliest trades
        pictures.add(some, some[-1]["note_key"], b64(JPEG), self.folder)
        want = (some[-1]["key"], some[-1]["entry"], some[-1]["direction"])
        now = pictures.attach(load(fills), self.folder)
        self.assertEqual({(x["key"], x["entry"], x["direction"]) for x in now if x["chart"]}, {want})


if __name__ == "__main__":
    unittest.main()
