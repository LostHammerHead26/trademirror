"""One-minute tagging: a queue of trades that still need a setup and a mood.

Pure calculations on the trades the report already holds. The queue never includes the result
(net P&L, exit price, or whether the trade expired): the page shows those only after a trade is
tagged, so a setup isn't chosen because the trade won. Saving reuses the existing setup and mood
storage; the only new stored thing is a "skipped" marker on trades you don't want to be asked about.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, timedelta

RECENT_DAYS = 14


def recent_from(trades):
    """The first day that counts as recent: the start of the latest trade's month, or 14 days
    before the latest trade if that's earlier (so a new month doesn't drop last week's trades)."""
    if not trades:
        return None
    last = date.fromisoformat(max(t["in_date"] for t in trades))
    return min(last.replace(day=1), last - timedelta(days=RECENT_DAYS)).isoformat()


def _shared(values):
    """The value every piece has, or None if they differ or any is missing."""
    s = set(values)
    return s.pop() if len(s) == 1 else None


def cards(trades):
    """One card per decision to enter. A position closed in parts is several trades in the
    journal, but it was one entry, so you're asked about it once."""
    groups = defaultdict(list)
    for t in trades:
        groups[(t["key"], t["entry"], t["direction"])].append(t)
    out = []
    for ts in groups.values():
        first = min(ts, key=lambda t: t["id"])
        qty = sum(t["qty"] for t in ts)
        out.append({
            "ids": sorted(t["id"] for t in ts), "keys": [t["note_key"] for t in ts], "parts": len(ts),
            "name": first["name"], "direction": first["direction"], "in_date": first["in_date"],
            "entry": first["entry"], "time_known": first["time_known"], "qty": qty,
            "avg_entry": round(sum(t["avg_entry"] * t["qty"] for t in ts) / qty, 2) if qty else first["avg_entry"],
            "nth": min(t["nth"] for t in ts), "expiry_day": bool(first["expiry"]) and first["expiry"] == first["in_date"],
            "setup": _shared(t.get("setup") for t in ts), "mood": _shared(t.get("mood") for t in ts),
            "skipped": all(t.get("skipped") for t in ts),
        })
    return out


def queue(trades):
    """Cards that still need a setup or a mood: recent ones first, older ones optional.
    Newest day first (easiest to remember); within a day, in the order you took them."""
    since = recent_from(trades)
    every = cards(trades)
    todo = [c for c in every if not c["skipped"] and not (c["setup"] and c["mood"])]
    todo.sort(key=lambda c: (c["entry"], c["ids"][0]))
    todo.sort(key=lambda c: c["in_date"], reverse=True)   # stable: keeps the order within each day
    return {"since": since, "recent": [c for c in todo if c["in_date"] >= since] if since else [],
            "older": [c for c in todo if c["in_date"] < since] if since else [],
            "skipped": [c for c in every if c["skipped"]]}
