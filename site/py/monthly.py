"""Monthly report card: one calendar month on one page, next to the month before it.

Pure calculations on the finished report, using its net P&L, rule results and habits as they are.
Results belong to the day a trade closed; rules belong to the day it was opened, as everywhere else
in the app. Describes past trades only; it never suggests one.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date

import audit
import habits
import insights
import review
from journal import inr

FEW = 10      # with fewer trades than this, a month's averages say little
RULE_HABITS = review.HABIT_OF


def _s(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def _name(month, year=True):
    d = date.fromisoformat(month + "-01")
    return f"{d:%B %Y}" if year else f"{d:%B}"


def rule_rows(reviews):
    """Each rule over the month: the days it was kept, broken or not tested, and what breaking it made."""
    rows = {}
    for day in reviews:
        for r in day["rules"]:
            x = rows.setdefault(r["id"], {"id": r["id"], "name": r["name"], "todo": r["todo"], "kept": 0, "broken": 0,
                                          "not_tested": 0, "unknown": 0, "trades": 0, "open": 0, "net": 0.0})
            x[r["status"]] += 1
            x["trades"] += len(r["trade_ids"])
            x["open"] += r["open"]
            x["net"] += r["net"] or 0
    out = []
    for x in rows.values():
        x["net"] = round(x["net"], 2)
        if x["broken"]:
            parts = [f"{_s(x['trades'], 'trade')}, netting {inr(x['net'])}"] * bool(x["trades"]) + [f"{x['open']} still open"] * bool(x["open"])
            x["status"], x["text"] = "broken", f"Broken on {_s(x['broken'], 'day')}: {', and '.join(parts)}."
        elif x["kept"]:
            x["status"], x["text"] = "kept", f"Kept on {_s(x['kept'], 'day')}" + (f", not tested on {x['not_tested']}." if x["not_tested"] else ".")
        elif x["unknown"]:
            x["status"], x["text"] = "unknown", "Some trades have no times, so this can't be checked."
        else:
            x["status"], x["text"] = "not_tested", "Nothing tested this rule."
        out.append(x)
    return out


def one_thing(rules, taken, habit, days):
    """One thing to carry into the next month: the rule with the lowest result among those broken on more
    than one day, since a slip that repeats matters more than one bad day. If breaking it made money, that's a reason
    to look at the rule itself, on purpose, not to drift past it. Otherwise the daily review's choice."""
    broken = [r for r in rules if r["status"] == "broken"]
    if not broken:
        return review.one_thing(rules, taken, habit, 0)
    r = min([r for r in broken if r["broken"] > 1] or broken, key=lambda r: r["net"])
    why = f"You broke this rule on {r['broken']} of {_s(days, 'trading day')}. Those {_s(r['trades'], 'trade')} netted {inr(r['net'])}." \
        if r["trades"] != 1 else f"You broke this rule on {r['broken']} of {_s(days, 'trading day')}. That trade netted {inr(r['net'])}."
    if not r["trades"]:
        why = f"You broke this rule on {r['broken']} of {_s(days, 'trading day')}. There's no result yet, because {_s(r['open'], 'trade')} {'is' if r['open'] == 1 else 'are'} still open."
    if r["net"] > 0:
        why += " It made money, so check the rule audit: keep the rule, or change it on purpose."
    return {"kind": "rule", "rule": r["id"], "habit": RULE_HABITS[r["id"]], "title": r["todo"], "why": why}


def compare(now, before):
    """The month next to the one before it. Plain differences: whether they're good is for you to say."""
    rows = [("Result after charges", "pnl", "inr"), ("Average trade", "avg", "inr"), ("Win rate", "win_rate", "pct"),
            ("Charges per trade", "charges_per_trade", "cost"), ("Trades a day", "per_day", "num"),
            ("Trades that broke a rule", "broke_pct", "pct"), ("Discipline score", "score", "int")]
    out = []
    for label, key, kind in rows:
        a, b = now[key], before[key]
        out.append({"label": label, "kind": kind, "now": a, "before": b,
                    "change": None if a is None or b is None else round(a - b, 2)})
    return out


def _habit(p, taken):
    """One habit over a month's trades. The habits in habits.py count entries and carry their own amount."""
    base = {"key": p["key"], "title": p["title"], "label": p.get("label"), "estimate": bool(p.get("estimate")), "unit": p.get("unit") or ["trade", "trades"]}
    if p.get("label"):
        n, net = habits.amounts(taken, p["key"])
        return {**base, "count": n, "net": net}
    hit = [t for t in taken if p["key"] in t["flags"]]
    return {**base, "count": len(hit), "net": round(sum(t["net"] for t in hit), 2)}


def _month(month, days, trades, reviews, habit, patterns, today):
    closed = [t for t in trades if t["out_date"][:7] == month]
    taken = [t for t in trades if t["in_date"][:7] == month]
    active = [d for d in days if d["trades_closed"]]
    trading = [d for d in days if d["trades_taken"]]
    pnl, charges = round(sum(d["pnl"] for d in days), 2), round(sum(d["charges"] for d in days), 2)
    detail = defaultdict(float)
    for d in days:
        for k, v in (d["charges_detail"] or {}).items():
            detail[k] += v
    broke = [t for t in taken if t["broke"]]
    n, rules = len(closed), rule_rows(reviews)
    big = insights.biggest(closed) if closed else {}
    clean = sum(1 for d in trading if d["clean"])
    m = {
        "month": month, "name": _name(month), "so_far": month >= today.isoformat()[:7],
        "pnl": pnl, "gross": round(sum(d["gross"] for d in days), 2), "charges": charges, "charges_detail": {k: round(v, 2) for k, v in detail.items()},
        "exact_days": sum(1 for d in active if d["charges_exact"]), "closed_days": len(active), "trading_days": len(trading),
        "trades": n, "taken": len(taken), "wins": sum(1 for t in closed if t["net"] > 0),
        "win_rate": round(100 * sum(1 for t in closed if t["net"] > 0) / n, 1) if n else None,
        "avg": round(pnl / n, 2) if n else None, "charges_per_trade": round(charges / n, 2) if n else None,
        "per_day": round(sum(d["trades_taken"] for d in trading) / len(trading), 1) if trading else None,
        "green": sum(1 for d in active if d["pnl"] > 0), "red": sum(1 for d in active if d["pnl"] < 0),
        "days": [{"date": d["date"], "pnl": d["pnl"], "clean": d["clean"]} for d in active],
        "best": max(active, key=lambda d: d["pnl"])["date"] if active else None,
        "worst": min(active, key=lambda d: d["pnl"])["date"] if active else None,
        "clean_days": clean, "broke": {"count": len(broke), "net": round(sum(t["net"] for t in broke), 2)},
        "broke_pct": round(100 * len(broke) / len(taken), 1) if taken else None,
        "score": audit.discipline(taken)["score"] if taken else None,
        "rules": rules, "tagged": sum(1 for t in taken if t.get("setup") and t.get("mood")),
        "one_trade": {"net": big["top_net"], "without": big["without_top"]} if n > 1 and big.get("driven") else None,
    }
    covered = {RULE_HABITS[r["id"]] for r in rules}
    m["habits"] = sorted((h for p in patterns if p["key"] not in covered for h in [_habit(p, taken)] if h["count"]), key=lambda h: h["net"])
    m["one_thing"] = one_thing(rules, taken, habit, len(trading))
    return m


def build(report, today):
    """A card for every month with trading days, oldest first."""
    by_month = defaultdict(list)
    for d in report["days"]:
        by_month[d["date"][:7]].append(d)
    seen = {x["date"]: x for x in report["reviews"]}
    habit = next((p for p in report["patterns"] if p["key"] == report.get("habit")), None)
    out = []
    for month in sorted(by_month):
        days = by_month[month]
        m = _month(month, days, report["trades"], [seen[d["date"]] for d in days], habit, report["patterns"], today)
        prev = out[-1] if out else None
        m["before"] = None
        if prev:
            few = [f"{_name(x['month'], False)} had {_s(x['trades'], 'trade')}" for x in (prev, m) if x["trades"] < FEW]
            notes = []
            if m["so_far"]:
                notes.append(f"{_name(month, False)} isn't over yet, so this isn't a like-for-like comparison.")
            if few:
                notes.append(f"{' and '.join(few)}: too few to read much into the differences.")
            m["before"] = {"name": prev["name"], "rows": compare(m, prev), "note": " ".join(notes)}
        out.append(m)
    return out
