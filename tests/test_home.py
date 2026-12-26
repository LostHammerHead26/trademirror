"""The Overview's one action and one habit. Run: python3 -m unittest discover tests"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "site", "py"))
import home  # noqa: E402
import insights  # noqa: E402

REVIEW = {"text": "No more than 3 trades a day"}


def report(recent=0, active=None, review=None, current=None, source="upload", trades=1):
    return {"trades": [{}] * trades, "source": source, "tagging": {"recent": [{}] * recent},
            "commitments": {"active": active, "review": review, "weeks": {"current": current, "next": "2026-12-28"}}}


def ids(**k):
    return [s["id"] for s in home.steps(report(**k))]


class Steps(unittest.TestCase):
    def test_order_is_fixed(self):
        self.assertEqual(ids(recent=3, review=REVIEW), ["tag", "review"])
        self.assertEqual(ids(recent=3), ["tag", "choose"])
        self.assertEqual(ids(review=REVIEW), ["review"])

    def test_up_to_date(self):
        self.assertEqual(ids(active={"status": "kept_so_far"}), [])
        self.assertEqual(ids(active={"status": "broken"}, recent=1), ["tag"])

    def test_no_trades_and_one_trade(self):
        self.assertEqual(ids(trades=0), ["add"])
        one = home.steps(report(recent=1))[0]
        self.assertEqual(one["title"], "Tag 1 recent trade")

    def test_the_week_you_can_still_choose(self):
        self.assertIn("next week", home.steps(report())[0]["title"])
        self.assertIn("this week", home.steps(report(current="2026-12-21"))[0]["title"])

    def test_sample_never_asks_for_a_commitment(self):
        self.assertEqual(ids(source="sample", recent=2), ["tag"])
        self.assertEqual(ids(source="sample"), [])


class Habit(unittest.TestCase):
    def p(self, key, count, pnl, conf):
        return {"key": key, "title": key.capitalize(), "count": count, "pnl": pnl, "conf": conf, "win_rate": 40.0, "others_win_rate": 60.0,
                "pnl_without": 100.0, "driven": False, "top_net": 0.0}

    def test_the_card_and_the_sentence_agree(self):
        ps = [self.p("early", 3, -9000, "early"), self.p("leaning", 20, -4000, "leaning"), self.p("strong", 30, -2000, "strong")]
        self.assertEqual(insights.main_habit(ps)["key"], "strong")
        self.assertIn("strong", insights.headline(ps))

    def test_too_early_or_nothing(self):
        few = [self.p("early", 3, -9000, "early"), self.p("good", 30, 500, "strong")]
        self.assertIsNone(insights.main_habit(few))
        self.assertIn("too few to judge", insights.headline(few))
        self.assertIsNone(insights.main_habit([]))


if __name__ == "__main__":
    unittest.main()
