"""Checks for the in-browser request handler: every request, backup and restore, and bad input.

Run from the website folder:  python3 -m unittest discover tests
"""
import base64
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "site", "py"))
import commitments  # noqa: E402
import risk  # noqa: E402
import simulator  # noqa: E402
import uploads  # noqa: E402
import web  # noqa: E402

with open(web.SAMPLE_CSV, "rb") as f:
    SAMPLE = f.read()
LEDGER = b"Date,Narration,Debit,Credit\n10-11-2026,Derivative obligation,0,50\n"


class Browser(unittest.TestCase):
    """Every test gets its own empty data folder, like a first-time visitor."""

    def setUp(self):
        d = self.dir = tempfile.mkdtemp()
        j = lambda n: os.path.join(d, n)
        self.p = [mock.patch.multiple(web, DATA_DIR=d, SETTINGS_FILE=j("settings.json"), NOTES_FILE=j("notes.json")),
                  mock.patch.multiple(uploads, DATA_DIR=d, FOLDER=j("uploads"), INDEX_FILE=j("uploads.json")),
                  mock.patch.multiple(risk, DATA_DIR=d, FILE=j("trade_tags.json")),
                  mock.patch.multiple(commitments, DATA_DIR=d, FILE=j("commitments.json")),
                  mock.patch.multiple(simulator, DATA_DIR=d, FILE=j("scenarios.json"))]
        for x in self.p:
            x.start()

    def tearDown(self):
        for x in self.p:
            x.stop()
        shutil.rmtree(self.dir)

    def ok(self, path, body=None, name=""):
        raw = body if isinstance(body, bytes) else json.dumps(body or {}).encode()
        good, text = web.handle(path, raw, name)
        self.assertTrue(good, text)
        return json.loads(text)

    def refused(self, path, body=None):
        raw = body if isinstance(body, bytes) else json.dumps(body or {}).encode()
        good, text = web.handle(path, raw)
        self.assertFalse(good)
        return json.loads(text)["error"]


class Requests(Browser):
    def test_first_visit_shows_the_sample(self):
        r = self.ok("/api/report")
        self.assertEqual((r["source"], r["has_upload"], len(r["trades"])), ("sample", False, 96))

    def test_upload_then_note_tag_stop_and_settings(self):
        r = self.ok("/api/upload", SAMPLE, "mine.csv")
        self.assertEqual((r["source"], len(r["trades"]), r["files"]["tradebook"][0]["name"]), ("upload", 96, "mine.csv"))
        self.assertFalse(self.ok("/api/upload", SAMPLE, "again.csv")["upload_result"]["stored"])
        t = r["trades"][0]
        r = self.ok("/api/note", {"key": t["note_key"], "mood": "calm", "text": "Waited"})
        self.assertEqual(r["trades"][0]["mood"], "calm")
        r = self.ok("/api/tags/setup", {"keys": [t["note_key"]], "setup": "Breakout"})
        self.assertEqual(r["trades"][0]["setup"], "Breakout")
        self.refused("/api/tags/setup", {"keys": [t["note_key"]], "setup": "Not in the list"})
        r = self.ok("/api/settings", {"max_trades_per_day": 6, "default_stop_pct": 30})
        self.assertEqual((r["settings"]["max_trades_per_day"], r["settings"]["default_stop_pct"]), (6, 30))
        self.assertEqual(self.ok("/api/settings", {"data_source": "sample"})["source"], "sample")

    def test_ledger_removal_scenario_and_commitment(self):
        r = self.ok("/api/upload", SAMPLE, "mine.csv")
        self.assertTrue(self.ok("/api/upload-ledger", LEDGER, "ledger.csv")["has_ledger"])
        rules = {"trade_limit": 3}
        self.ok("/api/simulate", {"rules": rules})
        r = self.ok("/api/scenario/save", {"rules": rules, "name": "Three a day"})
        self.assertEqual(self.ok("/api/scenario/delete", {"id": r["scenarios"][0]["id"]})["scenarios"], [])
        r = self.ok("/api/commitment/create", {"kind": "max_trades", "params": {"max": 3}, "week": "next"})
        r = self.ok("/api/commitment/drop", {"id": r["commitments"]["active"]["id"]})
        self.assertIsNone(r["commitments"]["active"])
        r = self.ok("/api/files/remove", {"id": r["files"]["tradebook"][0]["id"]})
        self.assertEqual((r["source"], r["has_upload"]), ("sample", False))

    def test_wrong_files_get_a_plain_explanation(self):
        self.assertIn(".xls", self.refused("/api/upload", b"\xd0\xcf\x11\xe0" + b"x" * 50))
        self.assertIn("PDF", self.refused("/api/upload", b"%PDF-1.7"))
        self.assertIn("empty", self.refused("/api/upload", b""))
        self.assertIn("couldn't open", self.refused("/api/upload", b"PK\x03\x04 broken"))
        self.assertIn("columns", self.refused("/api/upload", b"a,b,c\n1,2,3\n"))
        self.assertEqual(self.ok("/api/report")["source"], "sample")

    def test_bad_requests_are_refused(self):
        for bad in ("nan", "inf", -1, "abc"):
            self.refused("/api/settings", {"daily_loss_limit": bad})
        self.refused("/api/settings", b"[1]")
        self.refused("/api/settings", b"not json")
        self.refused("/api/nothing")
        self.assertEqual(self.ok("/api/report")["settings"]["daily_loss_limit"], 1500)


class Backups(Browser):
    def fill(self):
        r = self.ok("/api/upload", SAMPLE, "mine.csv")
        self.ok("/api/upload-ledger", LEDGER, "ledger.csv")
        return self.ok("/api/note", {"key": r["trades"][0]["note_key"], "mood": "calm", "text": "नोट ✓"})

    def test_erase_then_restore_brings_everything_back(self):
        before = self.fill()
        backup = json.dumps(self.ok("/api/backup")).encode()
        self.assertEqual(self.ok("/api/erase")["source"], "sample")
        self.assertEqual(os.listdir(self.dir), [])
        self.assertEqual(self.ok("/api/restore", backup), before)

    def test_bad_backups_change_nothing(self):
        before = self.fill()
        good = self.ok("/api/backup")
        b64 = lambda s: base64.b64encode(s).decode()
        broken = [b"", b"[]", b"{}", b"not json", json.dumps({**good, "version": 9}).encode()]
        for files in ({"../web.py": b64(b"x")}, {"uploads/../../web.py": b64(b"x")}, {"other.json": b64(b"{}")},
                      {"settings.json": b64(b"[]")}, {"settings.json": "%%%"},
                      {"settings.json": b64(b'{"charge_rates": "x"}')},
                      {"uploads.json": good["files"]["uploads.json"]},                       # lists files it doesn't hold
                      {**good["files"], "uploads.json": b64(b'[{"file": "nope", "kind": "tradebook"}]')}):
            broken.append(json.dumps({**good, "files": files}).encode())
        for raw in broken:
            self.assertIn("Nothing was changed", self.refused("/api/restore", raw))
            self.assertEqual(self.ok("/api/report"), before)


if __name__ == "__main__":
    unittest.main()
