"""Trades still open count towards the daily limit and your other rules. Run: python3 -m unittest discover tests"""
import os
import random
import sys
import unittest
from datetime import date, datetime

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
import commitments  # noqa: E402
import home  # noqa: E402
import insights  # noqa: E402
import journal  # noqa: E402
import monthly  # noqa: E402
import replay  # noqa: E402
import review  # noqa: E402
import similar  # noqa: E402
import simulator  # noqa: E402

RULES = {"max_trades_per_day": 2, "daily_loss_limit": 1000, "revenge_window_minutes": 15, "no_expiry": False, "charges_per_fill": 0}
HEAD = "Trade Date,Symbol,Expiry,Trade Time,Side,Quantity,Price"
TODAY = date(2026, 12, 20)


def fill(day, time, side, strike=25000, price=100, qty=10, kind="CE"):
    return f"{day:02d}-12-2026,NIFTY {strike} {kind},29-12-2026,{time}:00,{side},{qty},{price}"


def closed(day, start, end, result=100, **k):
    return [fill(day, start, "Buy", **k), fill(day, end, "Sell", **{**k, "price": 100 + result / 10})]


def report(*rows, **settings):
    flat = [x for r in rows for x in ([r] if isinstance(r, str) else r)]
    fills, _ = journal.parse_tradebook_bytes("\n".join([HEAD] + flat).encode())
    r = journal.analyze(fills, {**RULES, **settings}, TODAY)
    insights.attach_notes(r["trades"], {})
    r["reviews"], r["source"] = review.build(r, {}), "upload"
    return r


def rule(r, rid, i=-1):
    return next(x for x in r["reviews"][i]["rules"] if x["id"] == rid)


class TheLimit(unittest.TestCase):
    def test_an_open_trade_counts_and_keeps_its_place(self):
        r = report(closed(7, "10:00", "10:05"), fill(7, "11:00", "Buy", 25100), closed(7, "12:00", "12:05", 300, strike=25200))
        d = r["days"][-1]
        self.assertEqual((d["trades_taken"], d["still_open"], d["trades_closed"], d["broke_max_trades"], d["clean"]), (3, 1, 2, True, False))
        self.assertEqual([t["nth"] for t in r["trades"]], [1, 3])        # the one in between is number 2
        self.assertEqual([t["over_limit"] for t in r["trades"]], [False, True])
        self.assertEqual(rule(r, "limit")["text"], "3 trades, 1 still open, and your limit is 2. The extra trade netted +₹300.")

    def test_at_the_limit_is_kept(self):
        r = report(closed(7, "10:00", "10:05"), fill(7, "11:00", "Buy", 25100))
        self.assertEqual((rule(r, "limit")["status"], rule(r, "limit")["text"]), ("kept", "2 trades, 1 still open, and your limit is 2."))
        self.assertEqual(r["rule_breaks"], [])

    def test_the_open_trade_itself_can_be_the_one_too_many(self):
        r = report(closed(7, "10:00", "10:05"), closed(7, "11:00", "11:05"), fill(7, "12:00", "Buy", 25100))
        self.assertEqual(rule(r, "limit")["text"], "3 trades, 1 still open, and your limit is 2. 1 extra trade, still open, so there's no result yet.")
        self.assertIn("still open, so there's no result yet", r["rule_breaks"][0]["detail"])
        self.assertEqual(r["reviews"][-1]["broke"], {"count": 0, "net": 0, "others": 2, "others_net": 200, "open": 1})
        self.assertEqual(r["reviews"][-1]["one_thing"]["rule"], "limit")
        self.assertIn("1 trade that broke a rule is still open, so there's no result yet.", r["weekly"][-1]["notes"])
        self.assertEqual(r["summary"]["pnl"], 200)                       # an open trade never adds to any result

    def test_buying_the_same_contract_again(self):
        """Bought, sold, bought again and held."""
        r = report(closed(7, "10:00", "10:20"), fill(7, "10:30", "Buy", price=110))
        self.assertEqual(r["days"][-1]["trades_taken"], 2)

    def test_open_contracts_of_one_strategy_count_once(self):
        r = report(fill(7, "10:00", "Buy", 25200), fill(7, "10:01", "Buy", 24800, kind="PE"), closed(7, "12:00", "12:05"))
        self.assertEqual((r["days"][-1]["trades_taken"], r["days"][-1]["still_open"]), (2, 1))
        self.assertEqual(r["trades"][0]["nth"], 2)

    def test_a_day_with_only_an_open_trade_is_a_trading_day(self):
        r = report(closed(7, "10:00", "10:05"), fill(8, "10:00", "Buy", 25100))
        self.assertEqual([(d["date"][-2:], d["trades_taken"], d["trades_closed"], d["pnl"]) for d in r["days"]], [("07", 1, 1, 100), ("08", 1, 0, 0)])
        r.update(tagging={"recent": [], "older": []}, commitments=None)
        self.assertEqual([s["title"] for s in home.steps(r)], ["Review Mon 7 Dec"])   # the open day waits until something closes
        self.assertEqual(report(fill(8, "10:00", "Buy", 25100))["weekly"][0]["notes"][0], "No trades closed this week, so there's no result yet.")


class OtherRules(unittest.TestCase):
    def test_soon_after_a_loss_and_past_the_loss_limit(self):
        r = report(closed(7, "10:00", "10:05", -1200), fill(7, "10:10", "Buy", 25100))
        self.assertEqual((rule(r, "cool")["status"], rule(r, "stop")["status"]), ("broken", "broken"))
        self.assertEqual(rule(r, "cool")["text"], "You opened 1 trade within 15 minutes of a loss, still open, so there's no result yet.")
        note = similar.build(r["trades"], r["open_positions"], r["rules"])["open"]
        self.assertEqual({x["key"] for x in next(iter(note.values()))}, {"conditions", "revenge", "after_stop"})

    def test_commitment(self):
        r = report(closed(7, "10:00", "10:05"), fill(7, "11:00", "Buy", 25100))
        c = {"id": "x", "kind": "max_trades", "params": {"max": 1}, "week_start": "2026-12-07", "start": "2026-12-07T09:00:00"}
        got = commitments.judge(c, r["trades"] + r["open_entries"], datetime(2026, 12, 7, 16))
        self.assertEqual((got["status"], got["summary"], got["breaking_ids"]), ("broken", "Broken by 1 trade, still open, so there's no result yet.", []))
        for kind, p in (("cool_off", {"minutes": 15}), ("daily_stop", {"amount": 500}), ("no_after", {"time": "14:00"})):
            self.assertIn(commitments.judge({**c, "kind": kind, "params": p}, r["trades"] + r["open_entries"], datetime(2026, 12, 7, 16))["status"],
                          ("kept_so_far", "not_tested_yet"))

    def test_simulator_gives_it_a_place(self):
        r = report(closed(7, "10:00", "10:05"), fill(7, "11:00", "Buy", 25100), closed(7, "12:00", "12:05"))
        self.assertEqual(simulator.replay(r["trades"], {"trade_limit": 2}, r["open_entries"]), {r["trades"][1]["id"]: "limit"})
        self.assertEqual(simulator.replay(r["trades"], {"trade_limit": 1}, r["open_entries"]), {r["trades"][1]["id"]: "limit"})

    def test_replay_and_report_card(self):
        r = report(closed(7, "10:00", "10:05"), closed(7, "11:00", "11:05"), fill(7, "12:00", "Buy", 25100))
        p = replay.build(r)["2026-12-07"]
        self.assertEqual((p["events"][-1]["nth"], p["events"][-1]["trade_ids"], p["events"][-1]["open_now"]), ([3, 3], [], 1))
        self.assertIn("You first broke a rule at 12:00. From then on you opened 1 trade, still open, so there's no result yet. The 2 before that netted +₹200.", p["look_back"])
        r["habit"] = None
        m = monthly.build(r, TODAY)[-1]
        self.assertEqual((next(x["text"] for x in m["rules"] if x["id"] == "limit"), m["per_day"], m["trades"]), ("Broken on 1 day: 1 still open.", 3.0, 2))
        self.assertIn("There's no result yet", m["one_thing"]["why"])


class ClosingItChangesNothing(unittest.TestCase):
    """The count, the numbering and the rules broken are the same before and after a trade is closed."""

    def test_random_weeks(self):
        rnd = random.Random(3)
        for _ in range(150):
            rows, left = [], []
            for day in (7, 8, 9):
                for i in range(rnd.randint(0, 5)):
                    at, k = 9 * 60 + 20 + i * 60 + rnd.randint(0, 30), {"strike": 24000 + 50 * rnd.randint(0, 40) + 5000 * i + 200000 * day}
                    hm = lambda m: f"{m // 60:02d}:{m % 60:02d}"
                    if rnd.random() < .3:
                        rows.append(fill(day, hm(at), "Buy", **k))
                        left.append(fill(14, "10:00", "Sell", **k))   # closed the week after
                    else:
                        rows += closed(day, hm(at), hm(at + rnd.randint(2, 40)), rnd.choice([300, -300, -700]), **k)
            if not rows:
                continue
            a, b = report(*rows), report(*rows, *left)
            same = lambda r: [(d["date"], d["trades_taken"], d["contracts_taken"], d["trades_closed"], d["pnl"], d["clean"], d["broke_max_trades"]) for d in r["days"] if d["date"] < "2026-12-14"]
            self.assertEqual(same(a), same(b))
            tags = lambda ts: sorted((t["entry"], t["nth"], t["over_limit"], t["after_stop"], t["revenge"]) for t in ts)
            self.assertEqual(tags(a["trades"] + a["open_entries"]), tags(b["trades"]))
            self.assertEqual([[(x["id"], x["status"]) for x in v["rules"]] for v in a["reviews"]],
                             [[(x["id"], x["status"]) for x in v["rules"]] for v in b["reviews"] if v["date"] < "2026-12-14"])
            replay.build(a)


if __name__ == "__main__":
    unittest.main()
