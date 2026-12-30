"""Option strategies: contracts held together, counted as one trade.

Contracts are matched only when all of this is true: same index or stock, opened within 5 minutes of
each other, all held at the same time, and they form a known shape in matching quantities (a straddle,
strangle, spread, butterfly or condor). Anything else stays as separate trades; nothing is guessed.
You can say "Count separately" for any match, and undo it.

Pure matching plus one small file of your own "count separately" choices. The result of a strategy is
the sum of its contracts' own net P&L, never worked out a second way. Describes past trades only.
"""
from __future__ import annotations

import json
import os
import re
import threading
from collections import defaultdict
from datetime import timedelta
from itertools import combinations

WITHIN = timedelta(minutes=5)
MAX_LEGS = 8   # contracts looked at together, so a very busy five minutes can't slow the page
_lock = threading.Lock()

ABOUT = {
    "Long straddle": "Bought a call and a put at the same strike.",
    "Short straddle": "Sold a call and a put at the same strike.",
    "Long strangle": "Bought a call and a put at different strikes.",
    "Short strangle": "Sold a call and a put at different strikes.",
    "Bull call spread": "Bought a call and sold a higher-strike call.",
    "Bear call spread": "Sold a call and bought a higher-strike call.",
    "Bull put spread": "Sold a put and bought a lower-strike put.",
    "Bear put spread": "Bought a put and sold a lower-strike put.",
    "Calendar spread": "Bought and sold the same strike in two different expiries.",
    "Long butterfly": "Bought the outer strikes and sold double the middle one.",
    "Short butterfly": "Sold the outer strikes and bought double the middle one.",
    "Iron condor": "Sold a call and a put, and bought ones further out.",
    "Reverse iron condor": "Bought a call and a put, and sold ones further out.",
    "Iron butterfly": "Sold a call and a put at one strike, and bought ones further out.",
    "Reverse iron butterfly": "Bought a call and a put at one strike, and sold ones further out.",
}


class StrategyError(ValueError):
    pass


# ---------------------------------------------------------------- the shape of a set of contracts

def _parse(key):
    m = re.match(r"(.+?) (\d+(?:\.\d+)?) (CE|PE)\|(\d{4}-\d\d-\d\d)$", key)
    return {"on": m[1], "strike": float(m[2]), "type": m[3], "expiry": m[4]} if m else None


def shape(legs):
    """The strategy these contracts make, or None. Each leg: strike, type, expiry, side (+1 bought, -1 sold), qty."""
    n, one = len(legs), lambda f: len({x[f] for x in legs}) == 1
    if n == 2 and one("qty"):
        a, b = sorted(legs, key=lambda x: (x["strike"], x["type"]))
        if one("expiry") and not one("type") and one("side"):
            return ("Long " if a["side"] > 0 else "Short ") + ("straddle" if one("strike") else "strangle")
        if one("expiry") and one("type") and not one("side") and not one("strike"):
            return ("Bull " if a["side"] > 0 else "Bear ") + ("call" if a["type"] == "CE" else "put") + " spread"
        if not one("expiry") and one("type") and one("strike") and not one("side"):
            return "Calendar spread"
    if n == 3 and one("expiry") and one("type"):
        a, b, c = sorted(legs, key=lambda x: x["strike"])
        if a["strike"] < b["strike"] < c["strike"] and b["strike"] - a["strike"] == c["strike"] - b["strike"] \
                and a["side"] == c["side"] == -b["side"] and a["qty"] == c["qty"] and b["qty"] == 2 * a["qty"]:
            return ("Long" if a["side"] > 0 else "Short") + " butterfly"
    if n == 4 and one("expiry") and one("qty"):
        puts, calls = ([x for x in sorted(legs, key=lambda x: x["strike"]) if x["type"] == k] for k in ("PE", "CE"))
        if len(puts) == 2 and puts[0]["strike"] < puts[1]["strike"] <= calls[0]["strike"] < calls[1]["strike"] \
                and puts[0]["side"] == calls[1]["side"] == -puts[1]["side"] == -calls[0]["side"]:
            name = "iron butterfly" if puts[1]["strike"] == calls[0]["strike"] else "iron condor"
            return name.capitalize() if puts[0]["side"] > 0 else "Reverse " + name
    return None


# ---------------------------------------------------------------- finding them

def ref(key, side, entry):
    """A lasting name for one entry, so "count separately" survives new trades and re-added files."""
    return f"{key}@{entry:%Y-%m-%d %H:%M:%S}@{'B' if side > 0 else 'S'}"


def _entries(rows):
    """Rows closed in parts were one entry. exit is None while any of it is still open."""
    found = {}
    for r in rows:
        p = _parse(r["key"])
        if not p or not r["time_known"]:
            continue
        e = found.setdefault((r["key"], r["side"], r["entry"]), {**p, "key": r["key"], "side": r["side"], "entry": r["entry"], "exit": r["entry"],
                                                                "qty": 0, "ids": [], "ref": ref(r["key"], r["side"], r["entry"])})
        e["qty"] += r["qty"]
        e["ids"].append(r["id"])
        e["exit"] = None if r["exit"] is None or e["exit"] is None else max(e["exit"], r["exit"])
    return sorted(found.values(), key=lambda e: (e["entry"], e["key"], e["side"]))


def _together(es):
    start, ends = max(e["entry"] for e in es), [e["exit"] for e in es if e["exit"] is not None]
    return not ends or start < min(ends)


def _match(first, others):
    """The biggest known shape that includes `first`. Buying more of the same contract counts as one leg."""
    for upto in range(len(others), 0, -1):
        legs = defaultdict(list)
        for e in [first] + others[:upto]:
            legs[(e["key"], e["side"])].append(e)
        mine, *rest = legs.values()   # `first` was added first
        if len({k for k, _ in legs}) < len(legs):   # the same contract both bought and sold: not a held-together set
            continue
        for size in (3, 2, 1):
            for more in combinations(rest[:MAX_LEGS - 1], size):
                picked = [mine, *more]
                es = [e for leg in picked for e in leg]
                name = _together(es) and shape([{**leg[0], "qty": sum(e["qty"] for e in leg)} for leg in picked])
                if name:
                    return name, es
    return None


def find(rows, separate=()):
    """Match rows (closed trades and open positions: id, key, side, qty, entry, exit or None, time_known).
    Returns [{"name", "ids", "refs", "entry"}] in the order they were opened, each row used at most once."""
    waiting, out = [e for e in _entries(rows) if e["ref"] not in separate], []
    while waiting:
        first = waiting.pop(0)
        near = [e for e in waiting if e["on"] == first["on"] and e["entry"] - first["entry"] <= WITHIN and _together([first, e])]
        got = _match(first, near) if near else None
        if got:
            name, es = got
            used = {id(e) for e in es}
            waiting = [e for e in waiting if id(e) not in used]
            out.append({"name": name, "ids": [i for e in es for i in e["ids"]], "refs": sorted(e["ref"] for e in es), "entry": first["entry"]})
    return out


def both(rows, separate=()):
    """(strategies, the matches you asked to count separately)."""
    separate = set(separate)
    kept = find(rows, separate)
    return kept, find([r for r in rows if ref(r["key"], r["side"], r["entry"]) in separate]) if separate else []


# ---------------------------------------------------------------- counting

def unit(t):
    """What counts as one trade: the strategy it belongs to, or the trade itself."""
    return ("s", t["strategy"]) if t.get("strategy") else ("t", t.get("id") or t.get("key"))


def count(ts):
    return len({unit(t) for t in ts})


def losses(closed, when="exit"):
    """When each losing trade closed. A losing contract inside a strategy isn't a loss if the strategy made money."""
    by = defaultdict(list)
    for t in closed:
        by[unit(t)].append(t)
    return [max(t[when] for t in ts) for ts in by.values() if sum(t["net"] for t in ts) < 0]


# ---------------------------------------------------------------- for the page

def describe(found, trades, positions, still_open=True):
    """Strategies with their contracts and one result. A strategy's result is known once every contract is closed."""
    by_id, opened = {t["id"]: t for t in trades}, {f"open:{p['key']}": p for p in positions}
    out = []
    for n, s in enumerate(found, 1):
        ts = [by_id[i] for i in s["ids"] if i in by_id]
        left = list({i: opened[i] for i in s["ids"] if i in opened}.values()) if still_open else []
        legs = [{"name": t["name"], "direction": t["direction"], "qty": t["qty"], "avg_entry": t["avg_entry"], "avg_exit": t["avg_exit"],
                 "expired": t["expired"], "net": t["net"], "id": t["id"]} for t in ts]
        legs += [{"name": p["name"], "direction": p["direction"], "qty": p["qty"], "avg_entry": p["avg_price"], "avg_exit": None,
                  "expired": False, "net": None, "id": None} for p in left]
        out.append({"id": n, "name": s["name"], "about": ABOUT[s["name"]], "on": _parse((ts + left)[0]["key"])["on"], "refs": s["refs"],
                    "entry": s["entry"].isoformat(sep=" "), "in_date": s["entry"].date().isoformat(), "open": bool(left),
                    "exit": None if left else max(t["exit"] for t in ts), "trade_ids": [t["id"] for t in ts],
                    "open_keys": [p["key"] for p in left], "legs": legs,
                    "net": None if left else round(sum(t["net"] for t in ts), 2), "charges": round(sum(t["charges"] for t in ts), 2)})
    return out


# ---------------------------------------------------------------- your "count separately" choices

def load(path):
    try:
        with open(path) as f:
            x = json.load(f)["separate"]
        return [r for r in x if isinstance(r, str)]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def choose(path, report, refs, separate):
    """Count a match separately, or as one again. Only a match that is on the page can be changed."""
    refs = sorted(str(r) for r in refs) if isinstance(refs, list) else []
    if not any(s["refs"] == refs for s in report["strategies"]["separate" if not separate else "list"]):
        raise StrategyError("That strategy has changed. Reload the page and try again.")
    with _lock:
        now = set(load(path))
        now = now | set(refs) if separate else now - set(refs)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        fd = os.open(path + ".tmp", os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # readable by you only
        with os.fdopen(fd, "w") as f:
            json.dump({"separate": sorted(now)}, f, indent=1)
        os.replace(path + ".tmp", path)
