"""Playbook and pre-trade check: your own record, looked up before you trade.

Pure calculations on the trades the report already holds (net P&L after charges is used as-is).
Both describe past trades only. Neither says whether to take a trade.

Pre-trade check: you give four conditions (index, call or put, time, expires today). It uses your
exact matches if there are at least 10. If not, it widens the match in a fixed order, so it can't
pick whichever group looks best: all four, then index + time + expiry, then time + expiry.

Playbook: conditions, alone or in pairs, where you did clearly better or worse than on your other
trades. An entry needs at least 10 trades but no more than half of them (a bigger group is just your
normal trading), a clear gap in win rate, a result that isn't mostly one trade, and trades that aren't
mostly the same as an entry already listed.
"""
from __future__ import annotations

import re
from collections import defaultdict
from itertools import combinations

from audit import MIN_TRADES, z_test
from combos import CONDITIONS, LEAD_Z, SAME_TRADES, phrase
from insights import _underlying, biggest
from journal import inr
from simulator import split_days

LADDER = (("index", "type", "time", "expiry"), ("index", "time", "expiry"), ("time", "expiry"))
LADDER_NAMES = ("All four", "Index, time and expiry", "Time and expiry")
MAX_SHOWN = 3
OPEN, CLOSE = "09:15", "15:30"


class CheckError(ValueError):
    pass


def _expiry(t):
    """Whether the contract expired on the day you ENTERED it, which is what you know beforehand."""
    if not t.get("expiry"):
        return None
    return "Expiry day" if t["expiry"] == t["in_date"] else "Not expiry day"


VALUE = {"index": CONDITIONS["index"][1], "type": CONDITIONS["type"][1], "time": CONDITIONS["time"][1],
         "expiry": _expiry, "setup": CONDITIONS["setup"][1]}


def _summary(ts, rest):
    """Result of a group of trades, and how it compares with all your other trades."""
    n, net = len(ts), sum(t["net"] for t in ts)
    out = {"n": n, "net": round(net, 2), "win_rate": round(100 * sum(1 for t in ts if t["net"] > 0) / n) if n else None,
           "avg": round(net / n, 2) if n else 0.0, "trade_ids": [t["id"] for t in ts], **biggest(ts)}
    rn = len(rest)
    out["rest_n"] = rn
    out["rest_win_rate"] = round(100 * sum(1 for t in rest if t["net"] > 0) / rn) if rn else None
    out["rest_avg"] = round(sum(t["net"] for t in rest) / rn, 2) if rn else None
    _, z = z_test(ts, rest)
    out["z"] = round(z, 2)
    better = rn and z >= LEAD_Z and out["avg"] > out["rest_avg"]
    worse = rn and z <= -LEAD_Z and out["avg"] < out["rest_avg"]
    out["compare"] = "early" if n < MIN_TRADES else "better" if better and not out["driven"] else \
        "worse" if worse and not out["driven"] else "same"
    return out


# ---------------------------------------------------------------- pre-trade check

def indices(trades):
    """What you've traded options on, most traded first. Shares and futures have no call or put to check."""
    n = defaultdict(int)
    for t in trades:
        if VALUE["type"](t):
            n[_underlying(t)] += 1
    return sorted(n, key=lambda k: (-n[k], k))


def clean_pick(pick, known):
    p = pick if isinstance(pick, dict) else {}
    if p.get("index") not in known:
        raise CheckError("Pick what you're trading.")
    if p.get("type") not in ("Calls", "Puts"):
        raise CheckError("Pick call or put.")
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(p.get("time") or ""))
    hm = f"{int(m[1]):02d}:{m[2]}" if m and int(m[2]) < 60 else ""
    if not OPEN <= hm <= CLOSE:
        raise CheckError("Enter a time in market hours, 09:15 to 15:30.")
    if not isinstance(p.get("expiry"), bool):
        raise CheckError("Say whether the contract expires today.")
    return {"index": p["index"], "type": p["type"], "time": hm, "expiry": p["expiry"]}


def _pick_values(p):
    slot = VALUE["time"]({"time_known": True, "entry": f"2000-01-01 {p['time']}:00"})
    return {"index": p["index"], "type": p["type"], "time": slot, "expiry": "Expiry day" if p["expiry"] else "Not expiry day"}


def reminders(p, rules, commitment):
    """Your own rules and commitment that this trade would go against."""
    out = []
    if commitment and commitment["status"] != "upcoming":
        k, c = commitment["kind"], commitment["params"]
        if (k == "expiry_window" and p["expiry"] and c["from"] <= p["time"] < c["to"]) or \
                (k == "no_before" and p["time"] < c["time"]) or (k == "no_after" and p["time"] >= c["time"]):
            out.append(f"This would break your commitment this week: {commitment['text'][0].lower() + commitment['text'][1:]}.")
    if rules.get("no_expiry") and p["expiry"]:
        out.append("Your rules say no trades in contracts expiring that day.")
    return out


def check(trades, pick, rules=None, commitment=None):
    """Your record for one kind of trade."""
    p = clean_pick(pick, indices(trades))
    want = _pick_values(p)
    values = {t["id"]: {k: VALUE[k](t) for k in want} for t in trades}
    steps = []
    for keys, name in zip(LADDER, LADDER_NAMES):
        ts = [t for t in trades if all(values[t["id"]][k] == want[k] for k in keys)]
        steps.append((keys, name, ts))
    used = next((i for i, s in enumerate(steps) if len(s[2]) >= MIN_TRADES), None)
    out = {"pick": p, "exact_label": phrase([{"key": k, "value": want[k]} for k in LADDER[0]]),
           "ladder": [{"name": name, "n": len(ts)} for _, name, ts in steps], "used": used,
           "reminders": reminders(p, rules or {}, commitment), "result": None}
    if used is not None:
        keys, _, ts = steps[used]
        ids = {t["id"] for t in ts}
        out["result"] = {"label": phrase([{"key": k, "value": want[k]} for k in keys]),
                         **_summary(ts, [t for t in trades if t["id"] not in ids])}
        r = out["result"]
        r["text"] = _compare_text(r)
    return out


def _compare_text(r):
    if not r["rest_n"]:
        return "These are all your trades, so there's nothing to compare them with."
    rest = f"your other trades won {r['rest_win_rate']}% and averaged {inr(r['rest_avg'])}"
    if r["compare"] in ("better", "worse"):
        return f"{r['compare'].capitalize()} than usual so far: {rest}."
    if r["driven"] and abs(r["z"]) >= LEAD_Z:
        return (f"Looks {'better' if r['z'] > 0 else 'worse'} than usual, but most of it is one trade: "
                f"without it, {inr(r['without_top'])}. For comparison, {rest}.")
    return f"No clear difference from usual: {rest}."


# ---------------------------------------------------------------- playbook

def build(trades):
    """Up to 3 stronger and 3 weaker conditions, biggest effect first."""
    out = {"stronger": [], "weaker": [], "checked": 0, "trades": len(trades), "min": MIN_TRADES}
    if len(trades) < 2 * MIN_TRADES:
        return out
    later = set(split_days(trades)[1])
    found = []
    for size in (1, 2):
        for keys in combinations(VALUE, size):
            groups = defaultdict(list)
            for t in trades:
                v = tuple(VALUE[k](t) for k in keys)
                if None not in v:
                    groups[v].append(t)
            for v, ts in groups.items():
                if not MIN_TRADES <= len(ts) <= len(trades) / 2:
                    continue
                out["checked"] += 1
                ids = {t["id"] for t in ts}
                s = _summary(ts, [t for t in trades if t["id"] not in ids])
                if s["compare"] not in ("better", "worse") or (s["net"] > 0) != (s["compare"] == "better"):
                    continue
                conds = [{"key": k, "value": x} for k, x in zip(keys, v)]
                new = [t for t in ts if t["in_date"] in later]
                s.update(label=phrase(conds), conditions=conds, effect=round(s["net"] - s["n"] * s["rest_avg"], 2),
                         recent=_recent(new, s["compare"]))
                found.append(s)
    for s in sorted(found, key=lambda s: (-abs(s["effect"]), len(s["conditions"]), s["label"])):
        side = out["stronger" if s["compare"] == "better" else "weaker"]
        ids = set(s["trade_ids"])
        if len(side) < MAX_SHOWN and not any(len(ids & set(o["trade_ids"])) >= SAME_TRADES * min(len(ids), o["n"]) for o in side):
            side.append(s)
    return out


def _recent(ts, compare):
    """How the condition did in the latest 30% of trading days."""
    n, net = len(ts), round(sum(t["net"] for t in ts), 2)
    if n < MIN_TRADES:
        text = f"In your latest 30% of trading days: {n} trade{'' if n == 1 else 's'}" + (f", {inr(net)}" if n else "") + ", too few to judge."
        return {"n": n, "net": net, "holds": None, "text": text}
    holds = (net > 0) == (compare == "better")
    return {"n": n, "net": net, "holds": holds,
            "text": f"{'Same' if holds else 'Different'} in your latest 30% of trading days: {n} trades netted {inr(net)}."}
