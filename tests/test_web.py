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
from datetime import datetime, timedelta
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "site", "py"))
import commitments  # noqa: E402
import risk  # noqa: E402
import simulator  # noqa: E402
import uploads  # noqa: E402
import web  # noqa: E402

with open(os.path.join(ROOT, "tests", "fixtures", "tradebook.csv"), "rb") as f:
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


class SampleAccount(Browser):
    CASE = os.path.join(ROOT, "site", "case-study.html")

    def test_the_case_study_quotes_the_sample_correctly(self):
        r = self.ok("/api/report")
        soon = next(p for p in r["patterns"] if p["key"] == "revenge")
        with open(self.CASE, encoding="utf-8") as f:
            text = f.read()
        self.assertIn(f"up ₹{round(r['summary']['pnl']):,} after", text)
        self.assertIn(f"lost ₹{round(-soon['pnl']):,} on {soon['count']} trades", text)
        self.assertIn(f"{len(r['trades'])} invented trades", text)
        day = next(d for d in r["days"] if d["date"] == "2026-05-07")
        thing = next(x for x in r["reviews"] if x["date"] == "2026-05-07")["one_thing"]
        self.assertIn(f"7 May ended up ₹{round(day['pnl']):,}, thanks to", text)
        self.assertEqual((thing["rule"], "still broke your rule" in thing["why"]), ("cool", True))
        feb = next(m for m in r["months"] if m["month"] == "2026-02")
        self.assertIn(f"February ended up ₹{round(feb['pnl']):,}. <strong>One trade made ₹{round(feb['one_trade']['net']):,}. "
                      f"Without it, the month lost ₹{round(-feb['one_trade']['without']):,}.", text)
        self.assertEqual(feb["one_thing"]["rule"], "cool")
        loss, soon, win = r["replays"]["2026-05-07"]["events"][1:4]
        self.assertEqual((loss["time"], soon["time"], len(soon["broke"]), win["trade_ids"]), ("10:02", "10:09", 1, soon["trade_ids"]))
        self.assertIn(f"went on to make ₹{round(win['net']):,}", text)
        self.assertIn(f"down ₹{round(-soon['booked']):,} and", text)
        self.assertIn(f"The trade made ₹{round(win['net']):,} and the mood picked is Frustrated", text)
        self.assertEqual({x["mood"] for x in r["trades"] if x["id"] in soon["trade_ids"]}, {"frustrated"})

    def test_the_case_study_quotes_the_strategies_correctly(self):
        r = self.ok("/api/report")
        with open(self.CASE, encoding="utf-8") as f:
            text = f.read()
        by, kind = {t["id"]: t for t in r["trades"]}, r["strategies"]["types"][0]
        legs = [by[i]["net"] for i in kind["trade_ids"]]
        self.assertIn(f"won {round(100 * sum(x > 0 for x in legs) / len(legs))}% of the time counted contract by contract", text)
        self.assertIn(f"Counted as whole trades, they won {kind['win_rate']}%", text)
        last = [s for s in r["strategies"]["list"] if s["name"] == "Long strangle"][-1]
        note = r["similar"]["entries"][str(last["trade_ids"][0])][0]
        self.assertEqual((last["in_date"], note["n"]), ("2026-04-27", 10))
        self.assertIn(f"strangle made ₹{round(last['net']):,}. The note next to it says the 10 before it lost ₹{round(-note['net']):,} in total", text)
        self.assertIn(f"The call lost ₹{round(-last['legs'][0]['net']):,} and the put made ₹{round(last['legs'][1]['net']):,}", text)
        self.assertIn(f"won {note['win_rate']}% and lost ₹{round(-note['net']):,} after charges", text)

    def test_the_case_study_quotes_the_measured_habits_correctly(self):
        r = self.ok("/api/report")
        with open(self.CASE, encoding="utf-8") as f:
            text = f.read()
        big, total = next(p for p in r["patterns"] if p["key"] == "oversized"), r["summary"]["pnl"]
        self.assertEqual(big["conf"], "leaning")
        self.assertIn(f"{big['count']} entries were at least 1.5 times the usual size, and the extra quantity made about ₹{round(big['pnl']):,}.", text)
        self.assertIn(f"down about ₹{round(big['pnl'] - total):,} instead of up ₹{round(total):,}.", text)
        self.assertIn(f"The extra size made ₹{round(big['pnl']):,} across {big['count']} entries. "
                      f"These entries won {big['win_rate']}% of the time, against {big['others_win_rate']}% for the others.", text)

    def test_the_report_cards_cover_the_whole_sample(self):
        r = self.ok("/api/report")
        self.assertAlmostEqual(sum(m["pnl"] for m in r["months"]), r["summary"]["pnl"], delta=1)
        self.assertEqual(sum(m["trades"] for m in r["months"]), len(r["trades"]))
        self.assertEqual([m["month"] for m in r["months"] if m["so_far"]], ["2026-05"])   # shown as it stood on 27 May

    def test_every_sample_day_can_be_replayed(self):
        r = self.ok("/api/report")
        self.assertEqual(set(r["replays"]), {d["date"] for d in r["days"]})
        for d in r["days"]:
            p = r["replays"][d["date"]]
            self.assertAlmostEqual(p["events"][-1]["booked"], d["pnl"], delta=0.05)
            self.assertEqual(any(e["broke"] for e in p["events"]), not d["clean"])

    def test_the_sample_strategies_have_one_clear_result_and_some_too_few(self):
        r = self.ok("/api/report")
        types = {t["name"]: (t["n"], t["verdict"]) for t in r["strategies"]["types"]}
        self.assertEqual(types, {"Long strangle": (11, "loss"), "Bull call spread": (3, "early"), "Iron condor": (1, "early")})
        by = {t["id"]: t for t in r["trades"]}
        for s in r["strategies"]["list"]:
            self.assertAlmostEqual(s["net"], sum(by[i]["net"] for i in s["trade_ids"]), delta=0.02)
        day = next(d for d in r["days"] if d["date"] == "2026-04-01")   # a strangle and a condor: six contracts, two trades
        self.assertEqual((day["contracts_taken"], day["trades_taken"], day["clean"]), (6, 2, True))
        last = r["strategies"]["list"][-1]
        note = next(x for x in r["similar"]["entries"][str(last["trade_ids"][0])] if x["key"] == "strategy")
        self.assertEqual(self.ok("/api/similar", {"ref": last["trade_ids"][0], "key": note["key"]})["ids"],
                         [i for s in r["strategies"]["list"][:-1] if s["name"] == last["name"] for i in s["trade_ids"]])

    def test_counting_a_strategy_separately_never_reaches_your_own(self):
        r = self.ok("/api/report")
        refs = r["strategies"]["list"][0]["refs"]
        apart = self.ok("/api/strategies", {"refs": refs, "separate": True})
        self.assertEqual((len(apart["strategies"]["list"]), len(apart["strategies"]["separate"])), (14, 1))
        self.assertEqual(apart["summary"], r["summary"])   # only the count moves, never the money
        self.assertNotIn("strategies.json", self.ok("/api/backup")["files"])
        back = self.ok("/api/strategies", {"refs": refs, "separate": False})
        self.assertEqual(back["strategies"], r["strategies"])
        self.assertTrue(self.refused("/api/strategies", {"refs": ["nothing"], "separate": True}))

    def test_your_own_strategy_choices_are_backed_up(self):
        rows = ["Trade Date,Symbol,Expiry,Trade Time,Side,Quantity,Price"]
        for kind, out in (("CE", 90), ("PE", 130)):
            rows += [f"01-12-2026,NIFTY 25000 {kind},08-12-2026,10:00:00,Buy,65,100", f"01-12-2026,NIFTY 25000 {kind},08-12-2026,11:00:00,Sell,65,{out}"]
        r = self.ok("/api/upload", "\n".join(rows).encode(), "mine.csv")
        self.assertEqual([s["name"] for s in r["strategies"]["list"]], ["Long straddle"])
        self.ok("/api/strategies", {"refs": r["strategies"]["list"][0]["refs"], "separate": True})
        saved = self.ok("/api/backup")
        self.assertIn("strategies.json", saved["files"])
        self.ok("/api/erase")
        r = self.ok("/api/restore", json.dumps(saved).encode())
        self.assertEqual((r["strategies"]["list"], len(r["strategies"]["separate"])), ([], 1))

    def test_it_comes_with_labels_and_a_few_left_to_try(self):
        r = self.ok("/api/report")
        self.assertEqual(len(r["tagging"]["recent"]), 6)
        self.assertEqual([s["id"] for s in r["next_steps"]][:1], ["day"])
        self.assertTrue(r["playbook"])

    def test_labels_on_the_sample_never_reach_your_own(self):
        key = self.ok("/api/report")["tagging"]["recent"][0]["keys"][0]
        r = self.ok("/api/tags/quick", {"items": [{"key": key, "setup": "Pullback", "mood": "calm"}]})
        self.assertEqual(len(r["tagging"]["recent"]), 5)
        self.assertEqual(self.ok("/api/backup")["files"], {})
        r = self.ok("/api/upload", SAMPLE, "mine.csv")
        self.assertEqual((r["source"], [t for t in r["trades"] if t["setup"] or t["mood"]]), ("upload", []))
        mine = r["tagging"]["recent"][0]["keys"][0]
        self.ok("/api/tags/quick", {"items": [{"key": mine, "setup": "Range", "mood": "bored"}]})
        r = self.ok("/api/files/remove", {"id": r["files"]["tradebook"][0]["id"]})
        self.assertEqual((r["source"], len(r["tagging"]["recent"])), ("sample", 5))   # the earlier sample label is still there
        r = self.ok("/api/upload", SAMPLE, "mine.csv")
        self.assertEqual([(t["setup"], t["mood"]) for t in r["trades"] if t["note_key"] == mine], [("Range", "bored")])

    def test_undo_and_clearing_a_label_that_came_with_the_sample(self):
        r = self.ok("/api/report")
        key = r["tagging"]["recent"][0]["keys"][0]
        self.ok("/api/tags/quick", {"items": [{"key": key, "setup": "Range", "mood": "calm"}]})
        self.assertEqual(len(self.ok("/api/tags/quick", {"items": [{"key": key}]})["tagging"]["recent"]), 6)
        t = next(t for t in r["trades"] if t["setup"] and t["mood"])
        self.ok("/api/tags/setup", {"keys": [t["note_key"]], "setup": None})
        r = self.ok("/api/note", {"key": t["note_key"], "mood": None, "text": ""})
        t = next(x for x in r["trades"] if x["note_key"] == t["note_key"])
        self.assertEqual((t["setup"], t["mood"]), (None, None))


class AfterMarketReview(Browser):
    def test_files_are_told_apart_without_saving_anything(self):
        self.assertEqual(self.ok("/api/file-kind", SAMPLE), {"kind": "tradebook"})
        self.assertEqual(self.ok("/api/file-kind", LEDGER), {"kind": "ledger"})
        for data, word in ((b"%PDF-1.7", "PDF"), (b"PK\x03\x04 broken", "couldn't"), (b"", "empty")):
            r = self.ok("/api/file-kind", data)
            self.assertIsNone(r["kind"])
            self.assertIn(word, r["error"])
        self.assertEqual(os.listdir(self.dir), [])

    def test_finished_days_are_kept_apart_from_the_sample_and_backed_up(self):
        day = self.ok("/api/report")["reviews"][-1]["date"]
        r = self.ok("/api/review/done", {"date": day})
        self.assertTrue(r["reviews"][-1]["reviewed"])
        self.assertNotIn("day", [s["id"] for s in r["next_steps"]])
        self.assertEqual(self.ok("/api/backup")["files"], {})
        r = self.ok("/api/upload", SAMPLE, "mine.csv")
        self.assertFalse(any(x["reviewed"] for x in r["reviews"]))
        day = r["reviews"][-1]["date"]
        self.ok("/api/review/done", {"date": day})
        backup = json.dumps(self.ok("/api/backup")).encode()
        self.assertFalse(any(x["reviewed"] for x in self.ok("/api/erase")["reviews"]))
        self.assertTrue(self.ok("/api/restore", backup)["reviews"][-1]["reviewed"])

    def test_an_unknown_day_is_refused(self):
        self.assertIn("no trades", self.refused("/api/review/done", {"date": "2020-01-01"}))
        self.assertIn("no trades", self.refused("/api/review/done", {}))


class ChartPictures(Browser):
    JPEG = base64.b64encode(b"\xff\xd8\xff\xe0" + b"chart" * 50 + b"\xff\xd9").decode()

    def charts(self, report):
        """Different pictures shown: an entry closed in parts shares one."""
        return sorted({t["chart"] for t in report["trades"] if t["chart"]})

    def test_own_pictures_are_kept_apart_from_the_sample_and_backed_up(self):
        sample = self.ok("/api/report")["trades"][0]["note_key"]
        self.assertEqual(len(self.charts(self.ok("/api/picture/add", {"key": sample, "image": self.JPEG}))), 1)
        self.assertEqual(self.ok("/api/backup")["files"], {})
        own = self.ok("/api/upload", SAMPLE, "mine.csv")
        self.assertEqual(self.charts(own), [])
        key = own["trades"][-1]["note_key"]
        ref = self.charts(self.ok("/api/picture/add", {"key": key, "image": self.JPEG}))[0]
        self.assertTrue(self.ok("/api/picture", {"chart": ref})["image"].endswith(self.JPEG))
        backup = self.ok("/api/backup")
        self.assertEqual([v for k, v in backup["files"].items() if k.startswith("pictures/")], [self.JPEG])
        self.assertEqual(self.charts(self.ok("/api/erase")), [])
        self.assertEqual(os.listdir(self.dir), [])
        again = self.ok("/api/restore", json.dumps(backup).encode())
        self.assertIn(key, [t["note_key"] for t in again["trades"] if t["chart"]])
        self.assertEqual(len(self.charts(again)), 1)
        self.assertTrue(self.ok("/api/picture", {"chart": self.charts(again)[0]})["image"].endswith(self.JPEG))
        self.assertEqual(self.charts(self.ok("/api/picture/remove", {"key": key})), [])

    def test_a_backup_with_a_bad_picture_changes_nothing(self):
        own = self.ok("/api/upload", SAMPLE, "mine.csv")
        self.ok("/api/picture/add", {"key": own["trades"][0]["note_key"], "image": self.JPEG})
        good, before = self.ok("/api/backup"), self.ok("/api/report")
        svg = base64.b64encode(b"<svg onload='x'/>").decode()
        for name, data in (("pictures/" + "a" * 32 + ".jpg", svg), ("pictures/../notes.jpg", self.JPEG),
                           ("pictures/" + "a" * 32 + ".svg", self.JPEG), ("sample_pictures/" + "a" * 32 + ".jpg", self.JPEG)):
            bad = {**good, "files": {**good["files"], name: data}}
            self.assertEqual(self.refused("/api/restore", json.dumps(bad).encode()), web.BAD_BACKUP)
        self.assertEqual(self.ok("/api/report"), before)

    def test_every_picture_allowed_still_fits_in_a_backup(self):
        self.assertLess(web.MAX_PICTURES * 4 / 3, web.MAX_BACKUP * 0.6)      # the rest is for files and notes


class SavedBeforeTheUpdate(Browser):
    def test_someone_who_left_it_on_the_sample_now_sees_their_own_trades(self):
        self.ok("/api/upload", SAMPLE, "mine.csv")
        web._write(web.SETTINGS_FILE, {"data_source": "sample", "daily_loss_limit": 900})
        r = self.ok("/api/report")
        self.assertEqual((r["source"], len(r["trades"]), r["settings"]["daily_loss_limit"]), ("upload", 96, 900))

    def test_the_sample_cannot_save_a_scenario(self):
        self.assertIn("Add your tradebook", self.refused("/api/scenario/save", {"rules": {"trade_limit": 3}}))

    def test_an_earlier_visitor_keeps_everything(self):
        """The same file names as the 21 December version, so earlier visitors' data is found."""
        r = self.ok("/api/upload", SAMPLE, "mine.csv")
        key = r["trades"][0]["note_key"]
        self.ok("/api/note", {"key": key, "mood": "calm", "text": "Waited"})
        self.ok("/api/tags/setup", {"keys": [key], "setup": "Range"})
        self.assertEqual(set(os.listdir(self.dir)) - {"sample_tags.json"},
                         {"notes.json", "trade_tags.json", "uploads.json", "uploads"})
        t = self.ok("/api/report")["trades"][0]
        self.assertEqual((t["mood"], t["note"], t["setup"]), ("calm", "Waited", "Range"))


class Check(Browser):
    def test_check_and_bad_input(self):
        pick = {"index": "NIFTY", "type": "Puts", "time": "14:14", "expiry": False}
        r = self.ok("/api/check", pick)
        self.assertEqual([s["n"] for s in r["ladder"]], [5, 11, 17])
        self.assertTrue(self.refused("/api/check", {**pick, "time": "nope"}))
        self.assertTrue(self.refused("/api/tags/quick", {"items": [{"key": "missing"}]}))
        self.assertTrue(self.refused("/api/tags/quick", {}))


class Requests(Browser):
    def test_first_visit_shows_the_sample(self):
        r = self.ok("/api/report")
        self.assertEqual((r["source"], r["has_upload"], len(r["trades"])), ("sample", False, 241))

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
        self.assertEqual(self.ok("/api/settings", {"data_source": "sample"})["source"], "upload")

    def test_a_trade_still_open_counts_in_the_report_and_simulator(self):
        now = datetime.now()
        day, exp = (now - timedelta(days=2)).strftime("%d-%m-%Y"), (now + timedelta(days=30)).strftime("%d-%m-%Y")
        row = lambda k, at, side, price: f"{day},NIFTY {k} CE,{exp},{at}:00,{side},65,{price}"
        rows = ["Trade Date,Symbol,Expiry,Trade Time,Side,Quantity,Price", row(25000, "10:00", "Buy", 100), row(25000, "10:20", "Sell", 110),
                row(25100, "11:00", "Buy", 100), row(25200, "12:00", "Buy", 100), row(25200, "12:20", "Sell", 110)]
        r = self.ok("/api/upload", "\n".join(rows).encode(), "mine.csv")
        self.assertEqual((r["days"][-1]["trades_taken"], r["days"][-1]["still_open"], len(r["trades"])), (3, 1, 2))
        self.assertEqual(self.ok("/api/simulate", {"rules": {"trade_limit": 2}})["all"]["blocked"], 1)

    def test_averaging_down_and_oversizing_show_on_an_open_trade(self):
        now = datetime.now()
        exp, at = (now + timedelta(days=30)).strftime("%d-%m-%Y"), lambda n: (now - timedelta(days=n)).strftime("%d-%m-%Y")
        row = lambda n, time, side, qty, price: f"{at(n)},NIFTY 25000 CE,{exp},{time}:00,{side},{qty},{price}"
        rows = ["Trade Date,Symbol,Expiry,Trade Time,Side,Quantity,Price"] + [x for n in range(14, 4, -1) for x in (row(n, "10:00", "Buy", 65, 100), row(n, "10:20", "Sell", 65, 110))]
        rows += [row(3, "10:00", "Buy", 130, 100), row(3, "10:30", "Buy", 65, 90)]
        r = self.ok("/api/upload", "\n".join(rows).encode(), "mine.csv")
        self.assertEqual([t["flags"] for t in r["open_entries"]], [["oversized"], ["averaging_down"]])
        by = {p["key"]: (p["count"], p.get("open"), p["pnl"]) for p in r["patterns"]}
        self.assertEqual((by["averaging_down"], by["oversized"], by["held_loser"]), ((0, 1, 0), (0, 1, 0), (0, 0, 0)))
        self.assertNotIn("entries", r)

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
