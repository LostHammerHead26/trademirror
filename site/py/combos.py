"""Combined patterns: where two conditions together explain results better than either alone.

Pure calculations on the trades journal.analyze returns (net P&L after charges is used as-is).
Every pair of conditions is checked; a pair is shown only if:
  1. it has at least 10 trades,
  2. it differs clearly from BOTH parent groups: its win rate differs from the rest of each parent
     with |z| >= 1.645 (a one-direction test at 95%: the pair must be worse, or better, than both
     parents, in the same direction), and its average net per trade points the same way,
  3. the direction still holds after removing the pair's single best and single worst trade,
  4. it isn't nearly the same trades as a pair already shown (60% or more shared).
At most 3 are shown, ranked by rupee impact (the size of the pair's net P&L). Because many
combinations are checked, each is labelled "Lead to test", never "Strong evidence".
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from itertools import combinations

from audit import z_test
from insights import TIME_SLOTS, WEEKDAYS, _minutes, _option_type, _underlying

MIN_TRADES = 10
LEAD_Z = 1.645          # one-direction 95%; loosened from 1.96 at your request (20 Dec 2026)
MAX_SHOWN = 3
SAME_TRADES = 0.6


def _slot(t):
    if not t["time_known"]:
        return None
    m = _minutes(t["entry"])
    return next(lab for end, lab in TIME_SLOTS if m < end)   # 09:30 exactly belongs to 09:30–11:00


# Each condition: name, how it reads in a sentence, and the value for one trade (None = not applicable).
CONDITIONS = {
    "time": ("Time of day", _slot),
    "expiry": ("Expiry day", lambda t: ("Expiry day" if t["expiry_day"] else "Not expiry day") if t.get("expiry") else None),
    "type": ("Calls or puts", lambda t: {"Calls": "Calls", "Puts": "Puts"}.get(_option_type(t))),
    "weekday": ("Weekday", lambda t: WEEKDAYS[date.fromisoformat(t["in_date"]).weekday()]),
    "index": ("Index or stock", _underlying),
    "setup": ("Setup", lambda t: t.get("setup")),   # only trades you've tagged
}


def _stats(ts):
    n = len(ts)
    net = sum(t["net"] for t in ts)
    wins = sum(1 for t in ts if t["net"] > 0)
    return {"n": n, "net": round(net, 2), "win_rate": round(100 * wins / n) if n else None,
            "avg": round(net / n, 2) if n else 0.0}


def _direction(group, rest):
    """+1 if the group did better per trade than `rest`, -1 if worse, 0 if the same."""
    a, b = _stats(group)["avg"], _stats(rest)["avg"]
    return (a > b) - (a < b)


def find(trades, conditions=None):
    """Return {"leads": [...up to 3], "checked": number of pairs looked at}."""
    conditions = conditions or CONDITIONS
    values = {k: {t["id"]: f(t) for t in trades} for k, (_, f) in conditions.items()}
    candidates, checked = [], 0
    for ka, kb in combinations(conditions, 2):
        by_a, by_b, pair = defaultdict(list), defaultdict(list), defaultdict(list)
        for t in trades:
            a, b = values[ka][t["id"]], values[kb][t["id"]]
            if a is not None:
                by_a[a].append(t)
            if b is not None:
                by_b[b].append(t)
            if a is not None and b is not None:
                pair[(a, b)].append(t)
        for (a, b), g in pair.items():
            checked += 1
            if len(g) < MIN_TRADES:
                continue
            ids = {t["id"] for t in g}
            rest_a = [t for t in by_a[a] if t["id"] not in ids]   # same first condition, other second
            rest_b = [t for t in by_b[b] if t["id"] not in ids]
            if not rest_a or not rest_b:
                continue   # the pair is the whole parent group: nothing new
            _, za = z_test(g, rest_a)
            _, zb = z_test(g, rest_b)
            da, db = _direction(g, rest_a), _direction(g, rest_b)
            clear = (abs(za) >= LEAD_Z and abs(zb) >= LEAD_Z and (za > 0) == (zb > 0)
                     and da == db == (1 if za > 0 else -1))
            if not clear:
                continue
            # Robustness: drop the single best and worst trade; the direction must not flip.
            trimmed = sorted(g, key=lambda t: t["net"])[1:-1]
            if _direction(trimmed, rest_a) != da or _direction(trimmed, rest_b) != db:
                continue
            candidates.append({
                "conditions": [{"key": ka, "name": conditions[ka][0], "value": a},
                               {"key": kb, "name": conditions[kb][0], "value": b}],
                "label": phrase([{"key": ka, "value": a}, {"key": kb, "value": b}]),
                "direction": "worse" if da < 0 else "better",
                **_stats(g), "trade_ids": sorted(ids),
                "trimmed": _stats(trimmed),
                "parents": [{"label": phrase([{"key": ka, "value": a}]),
                             "rest_label": phrase([{"key": ka, "value": a}], other=True), **_stats(rest_a), "z": round(za, 2)},
                            {"label": phrase([{"key": kb, "value": b}]),
                             "rest_label": phrase([{"key": kb, "value": b}], other=True), **_stats(rest_b), "z": round(zb, 2)}],
                "tag": "Lead to test",
            })
    leads = []
    for c in sorted(candidates, key=lambda c: -abs(c["net"])):
        s = set(c["trade_ids"])
        same = next((k for k in leads if len(s & set(k["trade_ids"])) >= SAME_TRADES * min(len(s), len(k["trade_ids"]))), None)
        if same:   # nearly the same trades as a lead already shown: mention it on that card instead
            same.setdefault("also", []).append({"label": c["label"], "n": c["n"], "net": c["net"], "win_rate": c["win_rate"],
                                                "shared": len(s & set(same["trade_ids"])),
                                                "conditions": c["conditions"], "direction": c["direction"]})
            continue
        if len(leads) < MAX_SHOWN:
            leads.append(c)
    for c in leads:
        c["text"] = _describe(c)
    return {"leads": leads, "checked": checked, "qualified": len(candidates)}


def phrase(conds, other=False):
    """Plain words for a set of conditions, e.g. "NIFTY trades entered 09:30–11:00 on expiry day"."""
    v = {c["key"]: c["value"] for c in conds}
    kind = {"Calls": "calls", "Puts": "puts"}.get(v.get("type"), "trades")
    noun = f"{v['index']} {kind}" if "index" in v else kind
    quals = []
    if "time" in v:
        quals.append(f"entered {v['time'][0].lower() + v['time'][1:] if v['time'].startswith('After') else v['time']}")
    if "weekday" in v:
        quals.append(f"on {v['weekday']}")
    if "setup" in v:
        quals.append(f"tagged {v['setup']}")
    if "expiry" in v:
        quals.append("on expiry day" if v["expiry"] == "Expiry day" else "not on expiry day")
    text = " ".join([("other " if other else "") + noun] + quals)
    return text[0].upper() + text[1:]


def _describe(c):
    from journal import inr
    p1, p2 = c["parents"]
    return (f"{c['label']}: {c['n']} trades netted {inr(c['net'])} and won {c['win_rate']}%. "
            f"{p1['rest_label']}: {inr(p1['net'])} ({p1['win_rate']}% won). "
            f"{p2['rest_label']}: {inr(p2['net'])} ({p2['win_rate']}% won).")
