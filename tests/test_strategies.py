"""Option strategies: contracts held together count as one trade. Run: python3 -m unittest discover tests"""
import json
import os
import sys
import tempfile
import unittest
from datetime import date, datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
import commitments  # noqa: E402
import insights  # noqa: E402
import journal  # noqa: E402
import similar  # noqa: E402
import simulator  # noqa: E402
import strategies as st  # noqa: E402

RULES = {"max_trades_per_day": 2, "daily_loss_limit": 100000, "revenge_window_minutes": 15, "no_expiry": False, "charges_per_fill": 0}
HEAD = "Trade Date,Symbol,Expiry,Trade Time,Side,Quantity,Price"
FAR = "29-12-2026"


def leg(what, start, end, result=0, sold=False, qty=10, day=1, expiry=FAR):
    """One contract bought (or sold first) at 200 that makes or loses `result`. end=None leaves it open."""
    a, b, sign = ("Sell", "Buy", -1) if sold else ("Buy", "Sell", 1)
    row = lambda t, s, p: f"{day:02d}-12-2026,NIFTY {what},{expiry},{t if t.count(':') == 2 else t + ':00'},{s},{qty},{p}"
    return [row(start, a, 200)] + ([row(end, b, 200 + sign * result / qty)] if end else [])


def report(*legs, separate=(), **settings):
    fills, _ = journal.parse_tradebook_bytes("\n".join([HEAD] + sum(legs, [])).encode())
    r = journal.analyze(fills, {**RULES, **settings}, date(2026, 12, 20), None, None, separate)
    insights.attach_notes(r["trades"], {})
    return r


def names(r):
    return [s["name"] for s in r["strategies"]["list"]]


class Shapes(unittest.TestCase):
    def check(self, want, *legs):
        out = st.shape([{"strike": k, "type": t, "side": s, "qty": q, "expiry": e} for k, t, s, q, e in legs])
        self.assertEqual(out, want)

    def test_two_contracts(self):
        x = "a"
        for want, a, b in (("Long straddle", (100, "CE", 1), (100, "PE", 1)), ("Short straddle", (100, "CE", -1), (100, "PE", -1)),
                           ("Long strangle", (110, "CE", 1), (90, "PE", 1)), ("Short strangle", (110, "CE", -1), (90, "PE", -1)),
                           ("Bull call spread", (100, "CE", 1), (110, "CE", -1)), ("Bear call spread", (100, "CE", -1), (110, "CE", 1)),
                           ("Bear put spread", (110, "PE", 1), (100, "PE", -1)), ("Bull put spread", (110, "PE", -1), (100, "PE", 1))):
            for pair in ((a, b), (b, a)):
                self.check(want, *[(*l, 10, x) for l in pair])
        self.check("Calendar spread", (100, "CE", -1, 10, "a"), (100, "CE", 1, 10, "b"))

    def test_three_and_four_contracts(self):
        self.check("Long butterfly", (100, "CE", 1, 10, "a"), (110, "CE", -1, 20, "a"), (120, "CE", 1, 10, "a"))
        self.check("Short butterfly", (100, "PE", -1, 10, "a"), (110, "PE", 1, 20, "a"), (120, "PE", -1, 10, "a"))
        ic = lambda s, mid: [(90, "PE", s, 10, "a"), (100, "PE", -s, 10, "a"), (mid, "CE", -s, 10, "a"), (120, "CE", s, 10, "a")]
        self.check("Iron condor", *ic(1, 110))
        self.check("Reverse iron condor", *ic(-1, 110))
        self.check("Iron butterfly", *ic(1, 100))
        self.check("Reverse iron butterfly", *ic(-1, 100))

    def test_anything_else_is_not_named(self):
        self.check(None, (100, "CE", 1, 10, "a"), (110, "CE", 1, 10, "a"))      # two bought calls
        self.check(None, (100, "CE", 1, 10, "a"), (100, "PE", -1, 10, "a"))     # bought a call, sold a put
        self.check(None, (100, "CE", 1, 10, "a"), (100, "PE", 1, 20, "a"))      # different quantities
        self.check(None, (100, "CE", 1, 10, "a"), (100, "PE", 1, 10, "b"))      # different expiries
        self.check(None, (100, "CE", 1, 10, "a"), (110, "CE", -1, 20, "a"), (130, "CE", 1, 10, "a"))

    def test_every_name_is_explained(self):
        self.assertTrue(all(st.ABOUT.values()))
        self.assertEqual(len(st.ABOUT), 15)


class Matching(unittest.TestCase):
    def test_one_result_that_is_the_sum_of_its_contracts(self):
        r = report(leg("25000 PE", "10:00", "10:30", 700), leg("25200 CE", "10:03", "10:40", -200), charges_per_fill=20)
        s = r["strategies"]["list"][0]
        self.assertEqual((s["name"], s["on"], s["open"], len(s["legs"])), ("Long strangle", "NIFTY", False, 2))
        self.assertEqual((s["net"], s["charges"]), (round(sum(t["net"] for t in r["trades"]), 2), 80.0))
        self.assertEqual((s["net"], r["summary"]["pnl"]), (420, 420))
        self.assertEqual((s["entry"], s["exit"]), ("2026-12-01 10:00:00", "2026-12-01 10:40:00"))
        self.assertEqual({t["strategy"] for t in r["trades"]}, {1})

    def test_must_be_close_together_and_overlap(self):
        self.assertEqual(names(report(leg("25000 PE", "10:00", "10:30"), leg("25200 CE", "10:05:00", "10:40"))), ["Long strangle"])
        self.assertEqual(names(report(leg("25000 PE", "10:00", "10:30"), leg("25200 CE", "10:05:01", "10:40"))), [])
        self.assertEqual(names(report(leg("25000 PE", "10:00", "10:02"), leg("25200 CE", "10:02", "10:40"))), [])    # one after the other
        self.assertEqual(names(report(leg("25000 PE", "10:00", "10:30"), [x.replace("NIFTY", "SENSEX") for x in leg("25200 CE", "10:01", "10:40")])), [])

    def test_the_biggest_shape_wins(self):
        r = report(leg("24800 PE", "10:00", "11:00"), leg("25000 PE", "10:01", "11:00", sold=True),
                   leg("25200 CE", "10:02", "11:00", sold=True), leg("25400 CE", "10:03", "11:00"))
        self.assertEqual(names(r), ["Iron condor"])
        self.assertEqual({t["nth"] for t in r["trades"]}, {1})

    def test_filled_or_closed_in_parts(self):
        r = report(leg("25000 PE", "10:00:00", "10:30", qty=5), leg("25000 PE", "10:00:02", "10:30", qty=5), leg("25200 CE", "10:01", "10:40"))
        self.assertEqual((names(r), len(r["trades"])), (["Long strangle"], 3))
        parts = leg("25200 CE", "10:01", None) + [f"01-12-2026,NIFTY 25200 CE,{FAR},{t}:00,Sell,5,210" for t in ("10:20", "10:35")]
        r = report(leg("25000 PE", "10:00", "10:30"), parts)
        self.assertEqual((names(r), r["strategies"]["list"][0]["net"]), (["Long strangle"], 100))

    def test_a_later_add_stays_its_own_trade(self):
        r = report(leg("25000 PE", "10:00", "10:30"), leg("25200 CE", "10:01", "10:30"), leg("25200 CE", "10:04", "10:31"))
        self.assertEqual((names(r), sorted(t["strategy"] or 0 for t in r["trades"])), (["Long strangle"], [0, 1, 1]))

    def test_each_trade_is_used_once(self):
        r = report(leg("25000 PE", "10:00", "10:30"), leg("25200 CE", "10:01", "10:30"), leg("25300 CE", "10:02", "10:30"))
        ids = [i for s in r["strategies"]["list"] for i in s["trade_ids"]]
        self.assertEqual((len(ids), len(set(ids))), (2, 2))

    def test_no_times_shares_and_futures_are_left_alone(self):
        rows = [{"id": i, "key": k, "side": 1, "qty": 1, "entry": datetime(2026, 12, 1, 10), "exit": datetime(2026, 12, 1, 11), "time_known": tk}
                for i, (k, tk) in enumerate((("NIFTY 25000 CE|2026-12-29", False), ("NIFTY 25000 PE|2026-12-29", False), ("NIFTY FUT|2026-12-29", True), ("RELIANCE", True)))]
        self.assertEqual(st.find(rows), [])

    def test_still_open_then_half_closed_then_done(self):
        a, b = leg("25000 PE", "10:00", None), leg("25200 CE", "10:01", None)
        s = report(a, b)["strategies"]["list"][0]
        self.assertEqual((s["open"], s["net"], s["exit"], len(s["open_keys"])), (True, None, None, 2))
        r = report(leg("25000 PE", "10:00", "10:30", 900), b)
        s = r["strategies"]["list"][0]
        self.assertEqual((s["open"], s["net"], len(s["trade_ids"]), len(s["open_keys"])), (True, None, 1, 1))
        self.assertEqual(r["open_positions"][0]["strategy"], 1)
        self.assertEqual(report(leg("25000 PE", "10:00", "10:30", 900), leg("25200 CE", "10:01", "10:45", -300))["strategies"]["list"][0]["net"], 600)


class CountsOnce(unittest.TestCase):
    PAIR = [leg("25000 PE", "10:00", "10:30", 900), leg("25200 CE", "10:01", "10:29", -300)]

    def test_trade_limit(self):
        r = report(*self.PAIR, leg("25000 CE", "11:00", "11:10", 5))
        self.assertEqual([t["nth"] for t in r["trades"]], [1, 1, 2])
        d = r["days"][0]
        self.assertEqual((d["trades_taken"], d["contracts_taken"], d["trades_closed"], d["broke_max_trades"]), (2, 3, 3, False))
        self.assertFalse(any(t["over_limit"] for t in r["trades"]))
        over = report(leg("25500 CE", "09:20", "09:25", 5), leg("25500 CE", "09:40", "09:45", 5), *self.PAIR)
        self.assertIn("3 trades taken (limit 2). The 1 extra trade netted +₹600", over["rule_breaks"][0]["detail"])

    def test_a_losing_contract_in_a_winning_strategy_is_not_a_loss(self):
        after = leg("25000 CE", "10:35", "10:50", 5)
        self.assertFalse(report(*self.PAIR, after)["trades"][-1]["revenge"])
        lost = [leg("25000 PE", "10:00", "10:30", 100), leg("25200 CE", "10:01", "10:29", -300)]
        self.assertTrue(report(*lost, after)["trades"][-1]["revenge"])

    def test_simulator_and_commitments_agree(self):
        ts = report(*self.PAIR, leg("25000 CE", "10:35", "10:50", 5), leg("25000 CE", "11:35", "11:50", 5))["trades"]
        self.assertEqual(simulator.replay(ts, {"trade_limit": 2}), {4: "limit"})
        self.assertEqual(simulator.replay(ts, {"trade_limit": 1}), {3: "limit", 4: "limit"})
        self.assertEqual(simulator.replay(ts, {"cool_off": 15}), {})
        judge = lambda kind, p: commitments.judge({"kind": kind, "params": p, "start": "2026-11-30T00:00:00", "week_start": "2026-11-30"}, ts, datetime(2026, 12, 6))
        self.assertEqual(judge("max_trades", {"max": 3})["status"], "kept")
        self.assertEqual(judge("max_trades", {"max": 2})["breaking_ids"], [4])
        self.assertEqual(judge("cool_off", {"minutes": 15})["breaking_ids"], [])

    def test_counting_separately_and_back(self):
        refs = report(*self.PAIR)["strategies"]["list"][0]["refs"]
        r = report(*self.PAIR, separate=refs)
        self.assertEqual((names(r), [s["name"] for s in r["strategies"]["separate"]], [t["nth"] for t in r["trades"]]), ([], ["Long strangle"], [1, 2]))
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "s.json")
            st.choose(f, report(*self.PAIR), refs, True)
            self.assertEqual((st.load(f), oct(os.stat(f).st_mode)[-3:]), (refs, "600"))
            with self.assertRaises(st.StrategyError):
                st.choose(f, report(*self.PAIR), ["made up"], True)
            st.choose(f, r, refs, False)
            self.assertEqual(st.load(f), [])
            open(f, "w").write("broken")
            self.assertEqual(st.load(f), [])


class Notes(unittest.TestCase):
    def test_a_strategy_gets_one_note_about_earlier_ones(self):
        legs = []
        for d in range(1, 13):
            legs += [leg("25000 PE", "10:00", "10:30", 300 if d % 2 else -100, day=d), leg("25200 CE", "10:01", "10:40", 0, day=d)]
        r = report(*legs, leg("25000 CE", "12:00", "12:10", 50, day=5))
        L = r["strategies"]["list"]
        notes = similar.build(r["trades"], r["open_positions"], r["rules"], L)["entries"]
        last = notes[L[-1]["trade_ids"][0]]
        self.assertEqual(last, notes[L[-1]["trade_ids"][1]])
        self.assertEqual([(x["key"], x["label"], x["n"], x["net"], x["win_rate"], x["verdict"]) for x in last], [("strategy", "Long strangles", 11, 1300, 55, "profit")])
        self.assertIn("averaged +₹50", last[0]["more"])                       # compared with the single trade
        ids = similar.matches(r["trades"], [], r["rules"], L[-1]["trade_ids"][0], "strategy", L)
        self.assertEqual(sorted(ids), sorted(i for s in L[:-1] for i in s["trade_ids"]))
        t = similar.strategy_types(L, r["trades"])
        self.assertEqual([(x["name"], x["n"], x["net"], x["win_rate"], x["verdict"]) for x in t["types"]], [("Long strangle", 12, 1200, 50, "profit")])
        self.assertEqual(t["single"], {"n": 1, "net": 50, "win_rate": 100, "avg": 50})

    def test_open_ones_have_no_result_and_share_a_note(self):
        r = report(leg("25000 PE", "10:00", None), leg("25200 CE", "10:01", None))
        L = r["strategies"]["list"]
        n = similar.build(r["trades"], r["open_positions"], r["rules"], L)["open"]
        self.assertEqual([[x["key"] for x in v] for v in n.values()], [["strategy"], ["strategy"]])
        t = similar.strategy_types(L, r["trades"])
        self.assertEqual((t["types"][0]["n"], t["types"][0]["open"], t["single"]["n"]), (0, 1, 0))


if __name__ == "__main__":
    unittest.main()
