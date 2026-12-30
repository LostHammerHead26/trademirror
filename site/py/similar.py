"""Pattern notes: for each trade you took, how earlier trades like it had gone.

Pure calculations on the trades the report already holds (net P&L after charges is used as-is).
"Earlier" means already closed when you entered this one, so a note never includes the trade's own
result or anything that came later. Two kinds of note:

Conditions: index, call or put, time of day and expiry day, matched the same way as "Check a trade".
It uses the closest match with at least 10 earlier trades, widening in a fixed order, so it can't
pick whichever group looks best.

Strategy: contracts held together (strategies.py) get one note, about earlier strategies of the same kind.

Behaviour: only what was true when you entered. Soon after a loss, past your trade limit, after your
daily loss limit, or bigger than your usual size.

Describes past trades only. It never says whether to take a trade.
"""
from __future__ import annotations

from collections import defaultdict
from statistics import median

import strategies
from audit import MIN_TRADES
from combos import phrase
from insights import _underlying
from journal import inr
from playbook import LADDER, VALUE, _compare_text, _summary
from tagging import cards

BIG = 1.5   # times your usual quantity in that index or stock
KEYS = LADDER[0]


def _s(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def _names(rules):
    return {"revenge": f"Opened within {rules['cool_off']:g} minutes of a loss",
            "over_limit": f"Past your limit of {_s(rules['max_trades'], 'trade')} a day",
            "after_stop": "After your daily loss limit was reached",
            "big": "Bigger than your usual size"}


def sizes(trades, positions):
    """How big each entry was beside your usual, by entry number. The pattern note and the oversizing habit both use this.

    "Usual" is the median of your earlier entries in the same index or stock, once there are 10. An entry is
    everything you bought or sold in one go: closed in parts, filled in parts or still partly open, it is one.
    Entries in an option strategy, or with no known time, are never called big.
    """
    rows = [(t["entry_no"], t["key"], t["qty"], bool(t.get("strategy")), t["time_known"]) for t in trades]
    rows += [(l["entry_no"], p["key"], l["qty"], bool(l.get("strategy")), l["time_known"]) for p in positions for l in p["lots"]]
    out, before = {}, defaultdict(list)
    for no, key, qty, strategy, timed in rows:
        e = out.setdefault(no, {"on": _underlying({"key": key}), "qty": 0, "skip": False})
        e["qty"] += qty
        e["skip"] = e["skip"] or strategy or not timed
    for no in sorted(out):   # numbered in the order you took them
        e = out[no]
        u = before[e["on"]]
        e["usual"] = median(u) if len(u) >= MIN_TRADES and not e["skip"] else None
        e["big"] = e["usual"] is not None and e["qty"] >= BIG * e["usual"]
        u.append(e["qty"])
    return out


def _open_entries(positions, trades):
    """Positions still open, with the same facts about the moment you entered as a closed trade has."""
    out = []
    for p in positions:
        lot, since = p["lots"][0], p["since"]
        d, timed = since[:10], lot["time_known"]
        e = {"open": p["key"], "ids": set(), "key": p["key"], "direction": p["direction"], "entry": since, "in_date": d,
             "time_known": timed, "expiry": p["key"].partition("|")[2] or None, "entry_no": lot["entry_no"], "did": set(), "strategy": p.get("strategy")}
        # part of it may be closed already, and that part is a trade of its own
        same = [t for t in trades if (t["key"], t["entry"], t["direction"]) == (p["key"], since, p["direction"])]
        e["ids"] = {t["id"] for t in same}
        e["did"] = {k for k in ("revenge", "over_limit", "after_stop") if lot[k]}   # checked in journal.tag_trips, like any trade
        out.append(e)
    return out


def _entries(trades, positions, rules):
    """One per decision to enter, in the order you took them. A position closed in parts was one entry."""
    by_id = {t["id"]: t for t in trades}
    out = []
    for c in cards(trades):
        ts = [by_id[i] for i in c["ids"]]
        out.append({"open": None, "ids": set(c["ids"]), "key": ts[0]["key"], "direction": c["direction"], "entry": c["entry"],
                    "in_date": c["in_date"], "time_known": c["time_known"], "expiry": ts[0].get("expiry"), "entry_no": ts[0]["entry_no"], "strategy": ts[0].get("strategy"),
                    "did": {k for k in ("revenge", "over_limit", "after_stop") if any(t[k] for t in ts)}})
    out += _open_entries(positions, trades)
    out.sort(key=lambda e: (e["entry"], min(e["ids"], default=0)))
    size = sizes(trades, positions)
    for e in out:
        if size[e["entry_no"]]["big"]:
            e["did"].add("big")
    return out


def _verdict(s):
    return "early" if s["n"] < MIN_TRADES else "one" if s["driven"] else "profit" if round(s["net"]) > 0 else "loss" if round(s["net"]) < 0 else "even"


def _units(trades, strats):
    """Finished strategies and single trades, each as one result."""
    done = [{"id": f"s{s['id']}", "net": s["net"], "name": s["name"], "exit": s["exit"], "ids": s["trade_ids"]} for s in strats if not s["open"]]
    return done, [{"id": t["id"], "net": t["net"], "name": None, "ids": [t["id"]]} for t in trades if not t.get("strategy")]


def strategy_types(strats, trades):
    """Your record for each kind of strategy, most used first, and for your single trades to compare with."""
    done, single = _units(trades, strats)
    out = []
    for name in {s["name"] for s in strats}:
        ts = [u for u in done if u["name"] == name]
        s = _summary(ts, [])
        out.append({"name": name, "about": strategies.ABOUT[name], "n": len(ts), "open": sum(1 for x in strats if x["open"] and x["name"] == name),
                    "net": s["net"], "win_rate": s["win_rate"], "avg": s["avg"], "without_top": s["without_top"], "driven": s["driven"],
                    "verdict": _verdict(s), "trade_ids": [i for u in ts for i in u["ids"]]})
    out.sort(key=lambda x: (-x["n"], x["name"]))
    s = _summary(single, [])
    return {"types": out, "single": {"n": s["n"], "net": s["net"], "win_rate": s["win_rate"], "avg": s["avg"]}, "min": MIN_TRADES}


def _line(kind, key, label, ts, past, wider=False):
    n = len(ts)
    out = {"kind": kind, "key": key, "label": label, "n": n, "wider": wider}
    if n < MIN_TRADES:
        return {**out, "verdict": "early", "net": None, "win_rate": None,
                "text": (f"Only {_s(n, 'earlier trade')} like this" if n else "No earlier trades like this") + f". It takes {MIN_TRADES} to say anything useful."}
    ids = {t["id"] for t in ts}
    s = _summary(ts, [t for t in past if t["id"] not in ids])
    more = _compare_text(s)
    if s["driven"] and "without it" not in more:
        more = f"Most of that is one trade: without it, {inr(s['without_top'])}. {more}"
    return {**out, "verdict": _verdict(s), "net": s["net"], "win_rate": s["win_rate"],
            "text": f"{_s(n, 'earlier trade')}, {s['win_rate']}% won, {inr(s['net'])} after charges.", "more": more}


def _walk(trades, positions, rules, strats=()):
    """Every entry with the earlier trades that match it: (entry, [(kind, key, label, matches, compared with, wider)])."""
    whole, (done, _) = {s["id"]: s for s in strats}, _units(trades, strats)
    entries, names = _entries(trades, positions, rules), _names(rules)
    did = {i: e["did"] for e in entries if not e["open"] for i in e["ids"]}
    values = {t["id"]: {k: VALUE[k](t) for k in KEYS} for t in trades}
    waiting = sorted(trades, key=lambda t: (t["exit"] if t["time_known"] else t["out_date"] + " 99", t["id"]))
    past, k = [], 0
    for e in entries:
        now = e["entry"] if e["time_known"] else e["in_date"]
        while k < len(waiting) and (waiting[k]["exit"] if waiting[k]["time_known"] else waiting[k]["out_date"] + " 99") <= now:
            past.append(waiting[k])
            k += 1
        mine = [t for t in past if t["id"] not in e["ids"]] if e["ids"] else list(past)
        want, found, s = {c: VALUE[c](e) for c in KEYS}, [], whole.get(e["strategy"])
        steps = [keys for keys in LADDER if all(want[c] is not None for c in keys)]
        if s:   # judged as a whole, as it stood when its first contract was opened
            steps, ended = [], [u for u in done if u["exit"] <= s["entry"]]
            alone = [{"id": t["id"], "net": t["net"], "ids": [t["id"]]} for t in mine if not t.get("strategy") and t["exit"] <= s["entry"]]
            found.append(("strategy", "strategy", f"{s['name']}s", [u for u in ended if u["name"] == s["name"]], ended + alone, False))
        for j, keys in enumerate(steps):
            ts = [t for t in mine if all(values[t["id"]][c] == want[c] for c in keys)]
            if len(ts) >= MIN_TRADES or j == len(steps) - 1:
                found.append(("conditions", "conditions", phrase([{"key": c, "value": want[c]} for c in keys]), ts, mine, j > 0))
                break
        for b, label in names.items():
            if b in e["did"]:
                found.append(("behaviour", b, label, [t for t in mine if b in did[t["id"]]], mine, False))
        yield e, found


def build(trades, positions, rules, strats=()):
    """{"entries": {trade id: notes}, "open": {position key: notes}}. Trades closed in parts share one note."""
    out = {"entries": {}, "open": {}}
    for e, found in _walk(trades, positions, rules, strats):
        lines = [_line(*f) for f in found]
        if e["open"]:
            out["open"][e["open"]] = lines
        else:
            out["entries"][min(e["ids"])] = lines
            for t in trades if len(e["ids"]) > 1 else ():
                if t["id"] in e["ids"]:
                    out["entries"][t["id"]] = lines
    return out


def matches(trades, positions, rules, ref, key, strats=()):
    """The earlier trades behind one note. `ref` is a trade id, or the key of an open position."""
    for e, found in _walk(trades, positions, rules, strats):
        if (e["open"] == ref) if isinstance(ref, str) else (not e["open"] and ref in e["ids"]):
            return next(([i for t in ts for i in t.get("ids", [t["id"]])] for _, k, _, ts, _, _ in found if k == key), [])
    return []
