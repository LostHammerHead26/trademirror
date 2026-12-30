"""Averaging down, oversizing and holding losers too long. Run: python3 -m unittest discover tests"""
import copy
import os
import sys
import unittest
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
import audit  # noqa: E402
import habits  # noqa: E402
import insights  # noqa: E402
import journal  # noqa: E402
import monthly  # noqa: E402
import review  # noqa: E402
import similar  # noqa: E402

RULES = {"max_trades_per_day": 5, "daily_loss_limit": 100000, "revenge_window_minutes": 15, "no_expiry": False, "charges_per_fill": 0}
HEAD = "Trade Date,Symbol,Expiry,Trade Time,Side,Quantity,Price"
THREE = list(habits.HABITS)


def fill(day, time, side, price, qty=10, name="NIFTY 25000 CE"):
    return f"{day:02d}-12-2026,{name},29-12-2026,{time if time.count(':') == 2 else time + ':00'},{side},{qty},{price}"


def trade(day, start, end, result, qty=10, **k):
    return [fill(day, start, "Buy", 200, qty, **k), fill(day, end, "Sell", 200 + result / qty, qty, **k)]


def before(*rows, **settings):
    fills, _ = journal.parse_tradebook_bytes("\n".join([HEAD] + [x for r in rows for x in ([r] if isinstance(r, str) else r)]).encode())
    r = journal.analyze(fills, {**RULES, **settings}, date(2026, 12, 20))
    insights.attach_notes(r["trades"], {})
    insights.rate_habits(r["patterns"], r["trades"])
    r["source"] = "upload"
    return r


def report(*rows, **settings):
    r = habits.attach(before(*rows, **settings))
    r["habit"] = (insights.main_habit(r["patterns"]) or {}).get("key")
    r["similar"] = similar.build(r["trades"], r["open_positions"], r["rules"], r["strategies"]["list"])
    return r


def card(r, key):
    return next(p for p in r["patterns"] if p["key"] == key)


def flagged(r, key):
    return [t["id"] for t in r["trades"] if key in t["flags"]]


TEN = [trade(d, "10:00", "10:10", 100 if d % 2 else -100) for d in range(1, 11)]   # ten trades of 10, held 10 minutes


class AveragingDown(unittest.TestCase):
    def test_only_the_added_part_is_flagged(self):
        r = report(fill(1, "10:00", "Buy", 200), fill(1, "10:05", "Buy", 180), fill(1, "10:20", "Sell", 170, 20))
        p = card(r, "averaging_down")
        self.assertEqual([t["avg_entry"] for t in r["trades"] if "averaging_down" in t["flags"]], [180])
        self.assertEqual((p["count"], p["pnl"], p["label"], p["conf"]), (1, -100, "Result of the adds", "early"))

    def test_the_result_can_be_a_profit(self):
        p = card(report(fill(1, "10:00", "Buy", 200), fill(1, "10:05", "Buy", 180), fill(1, "10:20", "Sell", 190, 20)), "averaging_down")
        self.assertEqual(p["pnl"], 100)

    def test_adding_at_a_better_or_equal_price_is_not_averaging_down(self):
        for px in (200, 210):
            self.assertEqual(flagged(report(fill(1, "10:00", "Buy", 200), fill(1, "10:05", "Buy", px), fill(1, "10:20", "Sell", 190, 20)), "averaging_down"), [])

    def test_sold_first_means_a_higher_price(self):
        up = report(fill(1, "10:00", "Sell", 200), fill(1, "10:05", "Sell", 220), fill(1, "10:20", "Buy", 230, 20))
        down = report(fill(1, "10:00", "Sell", 200), fill(1, "10:05", "Sell", 180), fill(1, "10:20", "Buy", 230, 20))
        self.assertEqual((card(up, "averaging_down")["pnl"], card(down, "averaging_down")["count"]), (-100, 0))

    def test_compared_with_the_average_not_the_last_price(self):
        # 200 and 100 average 150: a buy at 140 is worse than the average, one at 160 isn't
        for px, n in ((140, 2), (160, 1)):
            r = report(fill(1, "10:00", "Buy", 200), fill(1, "10:05", "Buy", 100), fill(1, "10:10", "Buy", px), fill(1, "10:20", "Sell", 150, 30))
            self.assertEqual(card(r, "averaging_down")["count"], n)

    def test_average_is_of_what_was_still_open(self):
        # the 200 lot was already sold, so 120 is above the 100 still held
        r = report(fill(1, "10:00", "Buy", 200), fill(1, "10:05", "Buy", 100), fill(1, "10:10", "Sell", 150), fill(1, "10:15", "Buy", 120), fill(1, "10:20", "Sell", 150, 20))
        self.assertEqual(card(r, "averaging_down")["count"], 1)

    def test_filled_within_a_minute_is_one_entry(self):
        end = fill(1, "10:20", "Sell", 170, 20)
        two = lambda t: card(report(fill(1, "10:00:00", "Buy", 200), fill(1, t, "Buy", 180), end), "averaging_down")["count"]
        self.assertEqual((two("10:01:00"), two("10:01:01")), (0, 1))

    def test_sixty_seconds_run_from_the_first_fill(self):
        r = report(*[fill(1, t, "Buy", px) for t, px in (("10:00:00", 200), ("10:00:50", 199), ("10:01:40", 198))], fill(1, "10:20", "Sell", 170, 30))
        self.assertEqual(card(r, "averaging_down")["count"], 1)

    def test_buying_again_after_closing_is_a_new_position(self):
        r = report(trade(1, "10:00", "10:05", -100), fill(1, "10:06", "Buy", 150), fill(1, "10:20", "Sell", 140))
        self.assertEqual(card(r, "averaging_down")["count"], 0)

    def test_added_the_next_day_still_counts(self):
        r = report(fill(1, "10:00", "Buy", 200), fill(2, "10:00", "Buy", 180), fill(2, "10:20", "Sell", 170, 20))
        self.assertEqual(card(r, "averaging_down")["count"], 1)

    def test_an_add_closed_in_parts_counts_once(self):
        r = report(fill(1, "10:00", "Buy", 200), fill(1, "10:05", "Buy", 180), fill(1, "10:20", "Sell", 170, 15), fill(1, "10:25", "Sell", 160, 5))
        p = card(r, "averaging_down")
        self.assertEqual((len(p["trade_ids"]), p["count"], p["pnl"]), (2, 1, -150))

    def test_a_strategy_is_skipped(self):
        r = report(fill(1, "10:00", "Buy", 200), fill(1, "10:01", "Buy", 200, name="NIFTY 25000 PE"), fill(1, "10:30", "Buy", 180),
                   fill(1, "11:00", "Sell", 170, 20), fill(1, "11:00", "Sell", 200, name="NIFTY 25000 PE"))
        self.assertTrue(r["strategies"]["list"])
        self.assertEqual(card(r, "averaging_down")["count"], 0)


class Oversizing(unittest.TestCase):
    def test_result_of_the_extra_size(self):
        r = report(*TEN, trade(11, "10:00", "10:10", -300, qty=30), trade(12, "10:00", "10:10", 600, qty=20))
        p = card(r, "oversized")        # -300 x 2/3 and +600 x 1/2: winners count too
        self.assertEqual((p["count"], p["pnl"], p["trades_net"], p["estimate"]), (2, 100, 300, True))
        self.assertEqual(p["pnl_without"], round(r["summary"]["pnl"] - 100, 2))

    def test_needs_ten_earlier_in_the_same_index(self):
        self.assertEqual(card(report(*TEN[:9], trade(11, "10:00", "10:10", -300, qty=30)), "oversized")["count"], 0)
        self.assertEqual(card(report(*TEN[:9], trade(11, "10:00", "10:10", -300, qty=30)), "oversized")["judged"], 0)
        self.assertEqual(card(report(*TEN, trade(11, "10:00", "10:10", -300, qty=30, name="SENSEX 85000 CE")), "oversized")["count"], 0)

    def test_exactly_one_and_a_half_times_counts(self):
        self.assertEqual([card(report(*TEN, trade(11, "10:00", "10:10", -300, qty=q)), "oversized")["count"] for q in (14, 15)], [0, 1])

    def test_later_trades_never_change_an_earlier_flag(self):
        a = report(*TEN, trade(11, "10:00", "10:10", -300, qty=15))
        b = report(*TEN, trade(11, "10:00", "10:10", -300, qty=15), *[trade(d, "10:00", "10:10", 50, qty=90) for d in range(12, 19)])
        self.assertEqual(flagged(a, "oversized"), [11])
        self.assertIn(11, flagged(b, "oversized"))
        self.assertEqual(a["trades"][10]["habit_net"], b["trades"][10]["habit_net"])

    def test_closed_in_parts_is_one_entry(self):
        r = report(*TEN, fill(11, "10:00", "Buy", 200, 20), fill(11, "10:10", "Sell", 190), fill(11, "10:20", "Sell", 180))
        p = card(r, "oversized")
        self.assertEqual((p["count"], len(p["trade_ids"]), p["pnl"]), (1, 2, -150))

    def test_filled_in_parts_is_one_entry_in_the_note_too(self):
        r = report(*TEN, fill(11, "10:00:00", "Buy", 200), fill(11, "10:00:12", "Buy", 199), fill(11, "10:20", "Sell", 190, 20))
        self.assertEqual((card(r, "oversized")["count"], card(r, "averaging_down")["count"]), (1, 0))
        self.assertEqual(r["days"][-1]["trades_taken"], 2)         # the daily count is unchanged

    def test_habit_and_pattern_note_always_agree(self):
        rows = [*TEN, trade(11, "10:00", "10:10", -300, qty=15), trade(11, "11:00", "11:10", 5, qty=14), fill(12, "10:00", "Buy", 200, 20), fill(12, "10:10", "Sell", 190),
                fill(12, "10:20", "Sell", 180), fill(13, "10:00:00", "Buy", 200), fill(13, "10:00:09", "Buy", 199), fill(13, "11:00", "Sell", 190, 20),
                fill(14, "10:00", "Buy", 200, 40), fill(14, "10:30", "Buy", 190, 10), fill(14, "11:00", "Sell", 205, 15)]
        r = report(*rows)
        for t in r["trades"]:
            noted = any(x["key"] == "big" for x in r["similar"]["entries"][t["id"]])
            self.assertEqual("oversized" in t["flags"], noted, t)
        self.assertEqual(any(x["key"] == "big" for x in r["similar"]["open"][r["open_positions"][0]["key"]]), "oversized" in r["open_entries"][0]["flags"])


class HoldingLosers(unittest.TestCase):
    def test_more_than_twice_the_usual_time(self):
        got = [card(report(*TEN, trade(11, "10:00", end, -50)), "held_loser")["count"] for end in ("10:20", "10:21")]
        self.assertEqual(got, [0, 1])

    def test_winners_and_overnight_trades_are_not_flagged(self):
        self.assertEqual(card(report(*TEN, trade(11, "10:00", "12:00", 50)), "held_loser")["count"], 0)
        r = report(*TEN, fill(11, "10:00", "Buy", 200), fill(12, "10:00", "Sell", 150))
        self.assertEqual(card(r, "held_loser")["count"], 0)

    def test_usual_needs_ten_already_closed(self):
        r = report(*TEN[:9], trade(10, "10:30", "14:00", 10, name="NIFTY 25500 CE"), trade(10, "10:00", "11:00", -50))
        self.assertEqual((card(r, "held_loser")["count"], card(r, "held_loser")["judged"]), (0, 0))

    def test_never_judged_like_the_others(self):
        r = report(*TEN, *[trade(d, t, e, -500) for d in range(11, 17) for t, e in (("10:00", "10:50"), ("12:00", "12:50"))])
        p = card(r, "held_loser")
        self.assertGreaterEqual(p["count"], habits.MIN_TRADES)
        self.assertEqual((p["label"], p["pnl"]), ("Lost on these trades", -500 * p["count"]))
        self.assertEqual([p[k] for k in ("conf", "z", "win_rate", "others_win_rate", "pnl_without")], [None] * 5)
        self.assertNotEqual(r["habit"], "held_loser")
        self.assertNotIn("holding losers", (insights.headline(r["patterns"]) or "").lower())
        self.assertNotIn("held_loser", [k for k, _ in insights.habit_seeds(r["patterns"])])

    def test_not_the_headline_when_it_is_the_only_loss(self):
        p = card(report(*TEN, trade(11, "10:00", "12:00", -500)), "held_loser")
        self.assertIsNone(insights.headline([p]))


class StillOpen(unittest.TestCase):
    def test_flag_without_a_result(self):
        r = report(*TEN, fill(11, "10:00", "Buy", 200, 30), fill(11, "10:05", "Buy", 180, 10))
        self.assertEqual([t["flags"] for t in r["open_entries"]], [["oversized"], ["averaging_down"]])
        for key in ("oversized", "averaging_down"):
            p = card(r, key)
            self.assertEqual((p["count"], p["open"], p["pnl"], p["trade_ids"]), (0, 1, 0, []))
        self.assertTrue(any("still open, so there's no result yet" in n for n in r["weekly"][-1]["notes"]))

    def test_partly_closed_waits_for_the_rest(self):
        r = report(*TEN, fill(11, "10:00", "Buy", 200, 30), fill(11, "10:05", "Sell", 180, 10))
        p = card(r, "oversized")
        self.assertEqual((p["count"], p["open"], p["pnl"]), (0, 1, 0))
        self.assertEqual((flagged(r, "oversized"), r["trades"][-1]["habit_net"]), ([11], {}))


class NothingElseMoves(unittest.TestCase):
    ROWS = [*TEN, trade(11, "10:00", "10:50", -300, qty=30), fill(12, "10:00", "Buy", 200), fill(12, "10:05", "Buy", 180), fill(12, "10:20", "Sell", 170, 20),
            fill(13, "10:00", "Buy", 200, 40)]

    def test_rules_score_and_results_are_untouched(self):
        a = before(*self.ROWS)
        b = habits.attach(copy.deepcopy(a))
        for key in ("summary", "days", "rule_breaks", "rules", "strategies", "open_positions"):
            self.assertEqual(a[key], b[key], key)
        self.assertEqual(a["patterns"], b["patterns"][:len(a["patterns"])])
        strip = lambda ts: [{k: v for k, v in t.items() if k not in ("flags", "habit_net")} for t in ts]
        self.assertEqual((strip(a["trades"]), strip(a["open_entries"])), (strip(b["trades"]), strip(b["open_entries"])))
        self.assertEqual([[f for f in t["flags"] if f not in THREE] for t in b["trades"]], [t["flags"] for t in a["trades"]])
        self.assertEqual(audit.discipline(a["trades"]), audit.discipline(b["trades"]))
        self.assertEqual(audit.rule_audit(a["trades"], a["rules"]), audit.rule_audit(b["trades"], b["rules"]))

    def test_weekly_monthly_and_review_say_the_same_amounts(self):
        r = report(*self.ROWS)
        r["reviews"] = review.build(r)
        week, month = r["weekly"][1], monthly.build(r, date(2026, 12, 20))[0]
        notes = " ".join(week["notes"])
        self.assertIn("1 entry well above your usual size. Result of the extra size: −₹200 (an estimate).", notes)
        self.assertIn("1 add at a worse price than your average. Result of the adds: −₹100.", notes)
        self.assertIn(habits.TOGETHER, notes)
        self.assertNotIn(journal.NOTHING_FLAGGED, notes)
        got = {h["key"]: (h["count"], h["net"], h["label"]) for h in month["habits"]}
        for key in THREE:
            p = card(r, key)
            self.assertEqual(got[key], (p["count"], p["pnl"], p["label"]))

    def test_wording_never_suggests_a_trade(self):
        r = report(*self.ROWS)
        said = " ".join([str(p) for p in r["patterns"]] + [n for w in r["weekly"] for n in w["notes"]]).lower()
        for word in ("should", "you must", "recommend", "buy more", "sell now", "avoid", "exit earlier"):
            self.assertNotIn(word, said)

    def test_main_habit_and_headline_wording(self):
        adds = [x for d in range(1, 13) for x in (fill(d, "10:00", "Buy", 200), fill(d, "10:05", "Buy", 180), fill(d, "10:20", "Sell", 170, 20))]
        r = report(*adds, max_trades_per_day=0)
        self.assertEqual(r["habit"], "averaging_down")
        self.assertIn("12 adds. Result of the adds: −₹1,200.", insights.headline(r["patterns"]))
        r["reviews"] = review.build(r)
        self.assertEqual(r["reviews"][-1]["one_thing"]["history"]["text"], "Across all your trades: 12 adds. Result of the adds: −₹1,200.")

    def test_no_times_means_no_flags(self):
        rows = [*TEN, trade(11, "10:00", "12:00", -300, qty=50), fill(12, "10:00", "Buy", 200), fill(12, "10:30", "Buy", 150), fill(12, "11:00", "Sell", 100, 20)]
        self.assertTrue(all(card(report(*rows), k)["count"] for k in THREE))
        fills, _ = journal.parse_tradebook_bytes("\n".join([HEAD] + [x for r in rows for x in ([r] if isinstance(r, str) else r)]).encode())
        r = journal.analyze([{**f, "time_known": False} for f in fills], RULES, date(2026, 12, 20))
        insights.attach_notes(r["trades"], {})
        habits.attach(r)
        self.assertFalse([t for t in r["trades"] if set(t["flags"]) & set(THREE)])

    def test_no_trades(self):
        r = report(fill(1, "10:00", "Buy", 200))
        self.assertEqual([(card(r, k)["count"], card(r, k)["pnl"]) for k in THREE], [(0, 0)] * 3)


if __name__ == "__main__":
    unittest.main()
