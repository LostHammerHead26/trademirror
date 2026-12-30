"""After-market review: one trading day, the rules that held, and one thing to work on next.

Pure calculations on the finished report. It uses the net P&L, rule flags and habits the report
already holds, and never works them out a second time. It describes your own behaviour against your
own rules; it never suggests a trade. The only stored thing is which days you've finished reviewing.
"""
from __future__ import annotations

import json
import os
import threading
from collections import defaultdict
from datetime import datetime

from journal import extras, inr, outcome
from strategies import count

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
FILE = os.path.join(DATA_DIR, "reviews.json")
_lock = threading.Lock()

# The commitment template closest to each rule, so one thing can become a promise for the week.
def as_commitment(rid, rules):
    return {"limit": {"kind": "max_trades", "params": {"max": rules["max_trades"]}},
            "stop": {"kind": "daily_stop", "params": {"amount": rules["daily_loss"]}},
            "cool": {"kind": "cool_off", "params": {"minutes": int(rules["cool_off"])}},
            "expiry": {"kind": "expiry_window", "params": {"from": "09:15", "to": "15:30"}}}[rid]


HABIT_OF = {"limit": "overtrading", "stop": "after_loss_limit", "cool": "revenge", "expiry": "expiry_day"}


class ReviewError(ValueError):
    pass


def _s(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def _net(ts):
    return round(sum(t["net"] or 0 for t in ts), 2)   # a trade still open has no result yet


# ---------------------------------------------------------------- one day against your rules

def rule_results(day, taken, closed, rules):
    """One line per rule you have on: kept, broken, not tested, or unknown (no trade times)."""
    out = []
    timed = all(t["time_known"] for t in taken)

    def add(rid, name, todo, hit, held, text_broken):
        status, text = ("broken", text_broken(hit)) if hit else held
        done = [t["id"] for t in hit if t["net"] is not None]
        out.append({"id": rid, "name": name, "todo": todo, "status": status, "text": text,
                    "trade_ids": done, "open": len(hit) - len(done), "net": _net(hit) if hit else None})

    no_times = ("unknown", "These trades have no times, so this can't be checked.")
    none_taken = ("not_tested", "You opened no new trades.")

    if rules["max_trades"]:
        n, left = rules["max_trades"], count(t for t in taken if t["net"] is None)
        said = _s(count(taken), "trade") + (f", {left} still open" if left else "")
        add("limit", "Trade limit", f"Stop after {_s(n, 'trade')}", [t for t in taken if t["over_limit"]],
            ("kept", f"{said}, and your limit is {n}.") if taken else none_taken,
            lambda h: f"{said}, and your limit is {n}. {extras(h)}")
    if rules["daily_loss"]:
        x = inr(rules["daily_loss"], False)
        add("stop", "Daily loss limit", f"Stop for the day once you're down {x}", [t for t in taken if t["after_stop"]],
            no_times if not timed else ("kept", f"Your booked loss reached {x}, and you opened nothing after that.") if day["hit_loss_limit"]
            else ("not_tested", f"Your booked loss never reached {x}."),
            lambda h: f"You opened {_s(len(h), 'trade')} after your booked loss had reached {x}, {outcome(h)}.")
    if rules["cool_off"]:
        m = f"{rules['cool_off']:g} minutes"
        lost = any(t["net"] < 0 and t["time_known"] for t in closed)
        add("cool", "Cool-off after a loss", f"Wait {m} after a loss", [t for t in taken if t["revenge"]],
            no_times if not timed else ("kept", f"No trade opened within {m} of a loss.") if lost
            else ("not_tested", "You closed no trade at a loss."),
            lambda h: f"You opened {_s(len(h), 'trade')} within {m} of a loss, {outcome(h)}.")
    if rules["no_expiry"]:
        add("expiry", "No expiry-day trades", "Keep to your no-expiry-day rule", [t for t in taken if t["expiry_day"]],
            ("kept", "You opened nothing that expired that day.") if taken else none_taken,
            lambda h: f"You opened {_s(len(h), 'trade')} in contracts that expired that day, {outcome(h)}.")
    return out


def one_thing(results, taken, habit, streak):
    """The one thing to carry into the next trading day, always about your own rules and habits.

    A broken rule comes first; with several, the one whose trades netted the least. Breaking a rule
    still counts when it made money. With no broken rule, your main habit if it showed up, else
    keep going. `habit` is that habit's entry in the report, or None."""
    broken = [r for r in results if r["status"] == "broken"]
    if broken:
        r = min(broken, key=lambda r: r["net"])   # ties keep the order above
        why = r["text"] + (" It made money this time, but it still broke your rule." if r["net"] > 0 else "")
        return {"kind": "rule", "rule": r["id"], "habit": HABIT_OF[r["id"]], "title": r["todo"], "why": why}
    if not taken:
        return None
    seen = [t for t in taken if habit and habit["key"] in t["flags"]]
    kept = "You kept every rule that could be checked." if any(r["status"] == "unknown" for r in results) else "You broke none of your rules."
    if seen:
        return {"kind": "habit", "rule": None, "habit": habit["key"], "title": f"Watch one habit: {habit['title'].lower()}",
                "why": f"{kept} But {_s(len(seen), 'trade')} showed your main habit to watch, {outcome(seen)}."}
    return {"kind": "keep", "rule": None, "habit": None, "title": "Keep to your rules again",
            "why": kept + (f" That's {streak} trading days in a row." if streak > 1 else "")}


def history(focus, patterns, count_today):
    """What the same behaviour has added up to across every trade, so one day isn't the whole story."""
    p = next((p for p in patterns if focus and p["key"] == focus["habit"]), None)
    if not p or not p["count"]:
        return None
    if p["count"] <= count_today:
        return {"text": "This is the first day it shows up in your trades.", "conf": None}
    if p.get("label"):   # measured per entry, and only part of those trades' result
        return {"text": f"Across all your trades: {p['count']} {p['unit'][p['count'] != 1]}. {p['label']}: {inr(p['pnl'])}{' (an estimate)' if p['estimate'] else ''}.", "conf": p["conf"]}
    return {"text": f"Across all your trades, {p['count']} like this netted {inr(p['pnl'])}.", "conf": p.get("conf")}


def _shown(key, taken, patterns):
    """How often a habit showed up in some finished trades, counted the way its own card counts it."""
    ts = [t for t in taken if t["net"] is not None and key in t["flags"]]
    per_entry = any(p["key"] == key and p.get("label") for p in patterns)
    return len({t["entry_no"] for t in ts}) if per_entry else len(ts)


def _mark(day):
    return f"{day['contracts_taken']}-{day['trades_closed']}"


def build(report, done=None):
    """A review for every trading day, oldest first. `done` holds the days already finished."""
    done = done or {}
    taken, closed = defaultdict(list), defaultdict(list)
    for t in report["trades"]:
        taken[t["in_date"]].append(t)
        closed[t["out_date"]].append(t)
    for t in report.get("open_entries") or []:   # taken that day too, just without a result yet
        taken[t["in_date"]].append(t)
    habit = next((p for p in report["patterns"] if p["key"] == report.get("habit")), None)
    out, before, streak = [], None, 0
    for d in report["days"]:
        date, tk, cl = d["date"], taken[d["date"]], closed[d["date"]]
        res = rule_results(d, tk, cl, report["rules"])
        broke = [t for t in tk if t["broke"]]
        ended, left = [t for t in tk if t["net"] is not None], count(t for t in broke if t["net"] is None)
        bad = [t for t in ended if t["broke"]]
        if tk:
            streak = 0 if broke else streak + 1
        thing = one_thing(res, tk, habit, streak)
        if thing:
            thing["commitment"] = as_commitment(thing["rule"], report["rules"]) if thing["rule"] else None
            thing["history"] = history(thing, report["patterns"], _shown(thing["habit"], tk, report["patterns"]))
        prev = None
        if before and tk:      # did the rule from the day before hold this time?
            now = next((r for r in res if r["id"] == before["rule"]), None)
            prev = {"date": before["date"], "title": before["title"], "status": now["status"]} if now else None
        mark = done.get(date)
        out.append({"date": date, "rules": res, "one_thing": thing, "before": prev,
                    "broke": {"count": len(bad), "net": _net(bad), "others": len(ended) - len(bad),
                              "others_net": _net(t for t in ended if not t["broke"]), "open": left},
                    # new trades for a finished day make it worth another look
                    "closed": d["trades_closed"], "reviewed": isinstance(mark, dict) and mark.get("trades") == _mark(d)})
        if tk:
            before = {"date": date, "rule": thing["rule"], "title": thing["title"]} if thing and thing["rule"] else None
    return out


# ---------------------------------------------------------------- finished days

def load(path=None):
    try:
        with open(path or FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def finish(report, date, path=None, now=None):
    """Remember that you've finished reviewing a day."""
    day = next((d for d in report["days"] if d["date"] == date), None)
    if not day:
        raise ReviewError("That day has no trades. Reload the page and try again.")
    path = path or FILE
    with _lock:
        data = load(path)
        data[date] = {"at": (now or datetime.now()).isoformat(timespec="seconds"), "trades": _mark(day)}
        os.makedirs(os.path.dirname(path), exist_ok=True)
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # readable by you only
        with os.fdopen(fd, "w") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, path)
