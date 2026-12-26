"""Planned stops, setups and R (Feature 2).

Pure calculations, plus small helpers to store your tags privately in data/trade_tags.json.
Tags are attached to trades the same way notes are (instrument, entry, exit, quantity), so
re-uploading a file never wipes or duplicates them.

Honest timing: the app only sees a trade after you upload it, so a stop you type in is usually
entered after the exit. Each stop records when it was entered; one entered after the exit is
labelled "Added later" and is left out of the headline risk numbers unless you choose to include it.
A default stop (% of the entry premium) applies only to trades entered after you saved it.

Planned risk = |entry - stop| x quantity. R = net P&L (after charges) / planned risk.
"""
from __future__ import annotations

import json
import os
import threading
from collections import defaultdict
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
FILE = os.path.join(DATA_DIR, "trade_tags.json")
DEFAULT_SETUPS = ["Breakout", "Pullback", "Reversal", "Range", "Momentum", "Other"]
MIN_TRADES = 10
_lock = threading.Lock()


class StopError(ValueError):
    """A stop that can't be right: wrong side of the entry, equal to it, or not a positive number."""


# ---------------------------------------------------------------- pure helpers

def _dt(s):
    return datetime.fromisoformat(str(s).replace(" ", "T"))


def check_stop(direction, entry, stop):
    """Bought (LONG): the stop must be below the entry. Sold (SHORT): above it."""
    try:
        stop = float(stop)
    except (TypeError, ValueError):
        raise StopError("Enter the stop as a price, for example 52.5.")
    if stop <= 0:
        raise StopError("The stop has to be a price above zero.")
    if stop == entry:
        raise StopError("The stop can't be the same as your entry price.")
    if direction == "LONG" and stop > entry:
        raise StopError(f"You bought at ₹{entry:g}, so a stop has to be below that.")
    if direction == "SHORT" and stop < entry:
        raise StopError(f"You sold at ₹{entry:g}, so a stop has to be above that.")
    return round(stop, 2)


def default_for(trade, history):
    """The default stop % in force when the trade was entered, or None. Only a default saved
    before the trade's entry counts: changing it later never rewrites older trades."""
    entered = _dt(trade["entry"])
    pct = None
    for h in sorted(history or [], key=lambda h: h["from"]):
        if _dt(h["from"]) <= entered:
            pct = h.get("pct")
    return pct


def plan(trade, tag, history):
    """Stop, risk, R and timing for one trade. Returns None when there's no stop."""
    tag = tag or {}
    entry, qty, d = trade["avg_entry"], trade["qty"], trade["direction"]
    if tag.get("stop") is not None:
        stop, kind, entered = float(tag["stop"]), "manual", tag.get("stop_entered")
        exit_at = _dt(trade["exit"])
        if not trade.get("time_known", True):
            exit_at = exit_at.replace(hour=23, minute=59, second=59)
        late = entered is not None and _dt(entered) > exit_at
    else:
        pct = default_for(trade, history)
        if not pct:
            return None
        stop = round(entry * (1 - pct / 100) if d == "LONG" else entry * (1 + pct / 100), 2)
        kind, entered, late = "default", None, False
    risk = abs(entry - stop) * qty
    if risk <= 0:
        return None
    worse = (lambda px: px < stop) if d == "LONG" else (lambda px: px > stop)
    return {"stop": stop, "kind": kind, "entered": entered, "late": late, "risk": round(risk, 2),
            "r": round(trade["net"] / risk, 2), "beyond_stop": bool(trade["net"] < 0 and worse(trade["avg_exit"]))}


def attach(trades, tags, history):
    """Add setup and plan to every trade (in place)."""
    for t in trades:
        tag = tags.get(t.get("note_key")) or {}
        t["setup"] = tag.get("setup") or None
        t["skipped"] = bool(tag.get("skipped"))
        t["plan"] = plan(t, tag, history)
    return trades


def summary(trades, include_late=False):
    """Headline risk numbers and how many trades are tagged."""
    n = len(trades)
    with_setup = sum(1 for t in trades if t.get("setup"))
    with_stop = [t for t in trades if t.get("plan")]
    late = [t for t in with_stop if t["plan"]["late"]]
    used = [t for t in with_stop if include_late or not t["plan"]["late"]]
    out = {"trades": n, "with_setup": with_setup, "with_stop": len(with_stop), "late": len(late),
           "used": len(used), "include_late": include_late, "manual": sum(1 for t in with_stop if t["plan"]["kind"] == "manual"),
           "default": sum(1 for t in with_stop if t["plan"]["kind"] == "default")}
    if used:
        rs = [t["plan"]["r"] for t in used]
        beyond = [t for t in used if t["plan"]["beyond_stop"]]
        out.update(avg_r=round(sum(rs) / len(rs), 2), planned_risk=round(sum(t["plan"]["risk"] for t in used), 2),
                   beyond=len(beyond), beyond_net=round(sum(t["net"] for t in beyond), 2),
                   beyond_extra=round(sum(-t["net"] - t["plan"]["risk"] for t in beyond if -t["net"] > t["plan"]["risk"]), 2),
                   enough=len(used) >= MIN_TRADES)
    else:
        why = ("No trade has a stop yet." if not with_stop else
               ("Your only stop was" if len(with_stop) == 1 else f"All {len(with_stop)} stops were")
               + " added after the exit. Switch on “include stops added later” to count "
               + ("it." if len(with_stop) == 1 else "them."))
        out.update(avg_r=None, empty=why, enough=False)
    return out


def by_setup(trades, include_late=False):
    """Trades, net P&L, win rate and average R for each setup (tagged trades only)."""
    groups = defaultdict(list)
    for t in trades:
        if t.get("setup"):
            groups[t["setup"]].append(t)
    rows = []
    for name, ts in groups.items():
        with_r = [t["plan"]["r"] for t in ts if t.get("plan") and (include_late or not t["plan"]["late"])]
        rows.append({"setup": name, "n": len(ts), "net": round(sum(t["net"] for t in ts), 2),
                     "win_rate": round(100 * sum(1 for t in ts if t["net"] > 0) / len(ts)),
                     "avg_r": round(sum(with_r) / len(with_r), 2) if with_r else None, "r_trades": len(with_r),
                     "early": len(ts) < MIN_TRADES, "trade_ids": [t["id"] for t in ts]})
    return sorted(rows, key=lambda r: (r["early"], -r["n"]))


def clean_setups(names):
    out, seen = [], set()
    for x in names or []:
        x = " ".join(str(x).split())[:30]
        if x and x.lower() not in seen:
            seen.add(x.lower())
            out.append(x)
    if not out:
        raise StopError("Keep at least one setup in your list.")
    return out[:20]


# ---------------------------------------------------------------- storage

def load():
    try:
        with open(FILE) as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save(tags):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # readable by you only
    with os.fdopen(fd, "w") as f:
        json.dump(tags, f, indent=1, ensure_ascii=False)
    os.replace(tmp, FILE)


def set_setup(keys, setup):
    """Give several trades the same setup (or clear it with None). Other tags are kept."""
    with _lock:
        tags = load()
        for k in keys:
            t = dict(tags.get(k) or {})
            if setup:
                t["setup"] = setup
            else:
                t.pop("setup", None)
            if t:
                tags[k] = t
            else:
                tags.pop(k, None)
        _save(tags)


def set_states(states):
    """Set setup and skipped for several trades: {key: {"setup": str|None, "skipped": bool}}.
    Stops are kept. Used by one-minute tagging to tag, skip and undo."""
    with _lock:
        tags = load()
        for k, state in states.items():
            t = {x: v for x, v in (tags.get(k) or {}).items() if x not in ("setup", "skipped")}
            if state.get("setup"):
                t["setup"] = state["setup"]
            if state.get("skipped"):
                t["skipped"] = True
            if t:
                tags[k] = t
            else:
                tags.pop(k, None)
        _save(tags)


def set_stop(key, trade, stop, now=None):
    """Record a planned stop for one trade, with the time it was entered (or clear it with None)."""
    with _lock:
        tags = load()
        t = dict(tags.get(key) or {})
        if stop in (None, ""):
            t.pop("stop", None)
            t.pop("stop_entered", None)
        else:
            t["stop"] = check_stop(trade["direction"], trade["avg_entry"], stop)
            t["stop_entered"] = (now or datetime.now()).isoformat(timespec="seconds")
        if t:
            tags[key] = t
        else:
            tags.pop(key, None)
        _save(tags)
