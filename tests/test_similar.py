"""Pattern notes: earlier trades like this one. Run: python3 -m unittest discover tests"""
import json
import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
import insights  # noqa: E402
import journal  # noqa: E402
import playbook  # noqa: E402
import similar  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RULES = {"max_trades_per_day": 2, "daily_loss_limit": 1000, "revenge_window_minutes": 15, "no_expiry": False, "charges_per_fill": 0}
HEAD = "Trade Date,Symbol,Expiry,Trade Time,Side,Quantity,Price"


def trade(day, start, end, result, qty=10, kind="CE", sell=True):
    """One trade in December 2026 that makes or loses `result`. sell=False leaves it open."""
    rows = [f"{day:02d}-12-2026,NIFTY 25000 {kind},29-12-2026,{start}:00,Buy,{qty},200"]
    return rows + ([f"{day:02d}-12-2026,NIFTY 25000 {kind},29-12-2026,{end}:00,Sell,{qty},{200 + result / qty}"] if sell else [])


def report(*trades, **settings):
    fills, _ = journal.parse_tradebook_bytes("\n".join([HEAD] + sum(trades, [])).encode())
    r = journal.analyze(fills, {**RULES, **settings}, date(2026, 12, 20), None, None)
    insights.attach_notes(r["trades"], {})
    r["similar"] = similar.build(r["trades"], r["open_positions"], r["rules"])
    return r


def lines(r, i=-1):
    t = sorted(r["trades"], key=lambda t: t["entry"])[i]
    return {x["key"]: x for x in r["similar"]["entries"][t["id"]]}


TEN = [trade(d, "10:00", "10:20", 300 if d % 2 else -100) for d in range(1, 11)]   # five won 300, five lost 100


class Conditions(unittest.TestCase):
    def test_only_earlier_trades_count(self):
        r = report(*TEN, trade(11, "10:00", "10:20", -5000), trade(12, "10:00", "10:20", 9000))
        x = lines(r, 10)["conditions"]                     # neither its own loss nor the later win
        self.assertEqual((x["n"], x["net"], x["win_rate"], x["verdict"]), (10, 1000, 50, "profit"))
        self.assertEqual(x["label"], "NIFTY calls entered 09:30–11:00 not on expiry day")
        self.assertEqual(x["text"], "10 earlier trades, 50% won, +₹1,000 after charges.")

    def test_a_trade_still_running_is_not_earlier(self):
        r = report(*TEN[:9], trade(10, "10:00", "10:40", 100), trade(10, "10:30", "10:50", 100, kind="PE"))
        self.assertEqual(lines(r)["conditions"]["n"], 9)
        self.assertEqual(lines(r)["conditions"]["verdict"], "early")

    def test_too_few_says_so_and_gives_no_result(self):
        r = report(*TEN[:4])
        self.assertEqual((lines(r)["conditions"]["net"], lines(r)["conditions"]["win_rate"]), (None, None))
        self.assertEqual(lines(r)["conditions"]["text"], "Only 3 earlier trades like this. It takes 10 to say anything useful.")
        self.assertEqual(lines(r, 0)["conditions"]["text"], "No earlier trades like this. It takes 10 to say anything useful.")

    def test_loss_and_mostly_one_trade(self):
        r = report(*[trade(d, "10:00", "10:20", -100) for d in range(1, 11)], trade(11, "10:00", "10:20", 100))
        self.assertEqual(lines(r)["conditions"]["verdict"], "loss")
        r = report(*[trade(d, "10:00", "10:20", -100) for d in range(1, 10)], trade(10, "10:00", "10:20", 5000), trade(11, "10:00", "10:20", 100))
        x = lines(r)["conditions"]
        self.assertEqual((x["verdict"], x["net"]), ("one", 4100))
        self.assertIn("without it, −₹900", x["more"])

    def test_same_match_as_check_a_trade(self):
        r = report(*TEN, *[trade(d, "10:30", "10:40", 50, kind="PE") for d in range(1, 4)], trade(11, "10:00", "10:20", 1, kind="PE"))
        x = lines(r)["conditions"]
        earlier = [t for t in r["trades"] if t["in_date"] < "2026-12-11"]
        c = playbook.check(earlier, {"index": "NIFTY", "type": "Puts", "time": "10:00", "expiry": False})
        self.assertEqual((x["label"], x["n"], x["net"], x["wider"]), (c["result"]["label"], c["result"]["n"], c["result"]["net"], True))


class Behaviour(unittest.TestCase):
    def test_soon_after_a_loss_past_the_limit_and_the_loss_limit(self):
        days = []
        for d in range(1, 11):
            days += [trade(d, "10:00", "10:20", -600), trade(d, "10:40", "10:50", -500), trade(d, "10:55", "11:10", 50)]
        x = lines(report(*days, trade(11, "10:00", "10:20", -600), trade(11, "10:40", "10:50", -500), trade(11, "10:55", "11:10", 50)))
        self.assertEqual({k: (v["n"], v["net"], v["verdict"]) for k, v in x.items() if v["kind"] == "behaviour"},
                         {k: (10, 500, "profit") for k in ("revenge", "over_limit", "after_stop")})
        self.assertEqual([v["label"] for v in x.values()][1:],
                         ["Opened within 15 minutes of a loss", "Past your limit of 2 trades a day", "After your daily loss limit was reached"])

    def test_nothing_shown_when_you_did_none_of_them(self):
        self.assertEqual(list(lines(report(*TEN))), ["conditions"])

    def test_bigger_than_usual_needs_a_usual(self):
        self.assertNotIn("big", lines(report(*TEN[:9], trade(10, "10:00", "10:20", 5, qty=20))))
        self.assertNotIn("big", lines(report(*TEN, trade(11, "10:00", "10:20", 5, qty=14))))
        x = lines(report(*TEN, trade(11, "10:00", "10:20", 5, qty=20), trade(12, "10:00", "10:20", 5, qty=20)))
        self.assertEqual((x["big"]["n"], x["big"]["verdict"]), (1, "early"))

    def test_closing_in_parts_is_one_entry_at_its_full_size(self):
        parts = trade(11, "10:00", "10:20", 5, qty=20, sell=False) + [f"11-12-2026,NIFTY 25000 CE,29-12-2026,{t}:00,Sell,10,210" for t in ("10:10", "10:20")]
        r = report(*TEN, parts)
        a, b = [t for t in r["trades"] if t["in_date"] == "2026-12-11"]
        self.assertEqual(r["similar"]["entries"][a["id"]], r["similar"]["entries"][b["id"]])
        self.assertIn("big", lines(r))
        self.assertEqual(lines(r)["conditions"]["n"], 10)      # the first part doesn't count as earlier than the second


class StillOpen(unittest.TestCase):
    def test_an_open_position_gets_the_same_note_it_has_once_closed(self):
        before = [*TEN, trade(11, "10:00", "10:20", -600), trade(11, "10:40", "10:50", -500)]
        r = report(*before, trade(11, "10:55", "", 0, qty=20, kind="PE", sell=False))
        now = r["similar"]["open"][r["open_positions"][0]["key"]]
        self.assertEqual([x["key"] for x in now], ["conditions", "revenge", "over_limit", "after_stop", "big"])
        later = report(*before, trade(11, "10:55", "11:30", 777, qty=20, kind="PE"))
        self.assertEqual(now, list(lines(later).values()))


class Together(unittest.TestCase):
    def test_every_note_matches_a_recount_and_never_includes_itself_or_later(self):
        with open(os.path.join(ROOT, "tests", "fixtures", "tradebook.csv"), "rb") as f:
            fills, _ = journal.parse_tradebook_bytes(f.read())
        r = journal.analyze(fills, RULES, date(2026, 12, 20), None, None)
        insights.attach_notes(r["trades"], {})
        ts, seen = r["trades"], 0
        for i, notes in similar.build(ts, r["open_positions"], r["rules"])["entries"].items():
            me = next(t for t in ts if t["id"] == i)
            for x in notes:
                ids = similar.matches(ts, r["open_positions"], r["rules"], i, x["key"])
                got = [t for t in ts if t["id"] in ids]
                self.assertEqual(len(got), x["n"])
                self.assertTrue(all(t["exit"] <= me["entry"] and t["id"] != i for t in got))
                if x["net"] is not None:
                    seen += 1
                    self.assertAlmostEqual(sum(t["net"] for t in got), x["net"], 1)
        self.assertGreater(seen, 20)
        self.assertEqual(set(similar.build(ts, r["open_positions"], r["rules"])["entries"]), {t["id"] for t in ts})

    def test_trades_without_times(self):
        r = report(*TEN)
        for t in r["trades"]:
            t["time_known"] = False
        self.assertEqual(similar.build(r["trades"], [], r["rules"])["entries"][r["trades"][0]["id"]], [])

    def test_it_never_tells_you_what_to_do(self):
        r = report(*TEN, trade(11, "10:00", "10:20", -600), trade(11, "10:22", "10:50", -500), trade(11, "10:55", "11:30", 7, qty=20))
        text = json.dumps(r["similar"]).lower()
        for word in ("should", "avoid", "consider", "recommend", "buy ", "sell ", "will "):
            self.assertNotIn(word, text)


if __name__ == "__main__":
    unittest.main()
