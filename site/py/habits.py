"""Three habits you measure but haven't made rules for: averaging down, oversizing and holding losers too long.

Pure calculations on the finished report: no files, no network, no page code. Each entry is judged only on
what was known at that moment, and "usual" is the median of your earlier entries in the same index or stock
(at least 10, or nothing is flagged). Entries with no known time, and contracts in an option strategy, are skipped.

Nothing here touches "broke", the discipline score, clean days, limits, the rule audit or any P&L. The amounts
are parts of the net P&L the journal already has. A trade can have more than one habit, so they never add up.
Describes what happened; never suggests a trade.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date, datetime, timedelta
from statistics import median

from audit import MIN_TRADES, Z_STRONG, z_test
from insights import _underlying, biggest
from journal import NOTHING_FLAGGED, inr
from similar import BIG, sizes

SLOW = 2   # times your usual holding time

HABITS = {
    "averaging_down": {
        "title": "Averaging down", "label": "Result of the adds", "unit": ["add", "adds"], "estimate": False, "loss_only": False,
        "explain": "Adding to an open position at a worse price than your average at that moment: lower if you bought first, higher if you "
                   "sold first. Only the added part is counted. Buys or sells within 60 seconds are one entry."},
    "oversized": {
        "title": "Oversizing", "label": "Result of the extra size", "unit": ["entry", "entries"], "estimate": True, "loss_only": False,
        "explain": f"Entries at least {BIG:g} times your usual quantity in that index or stock."},
    "held_loser": {
        "title": "Holding losers too long", "label": "Lost on these trades", "unit": ["trade", "trades"], "estimate": False, "loss_only": True,
        "explain": f"Losing trades opened and closed the same day, held more than twice your usual time in that index or stock."},
}
TOGETHER = "One trade can be in more than one of these habits, so don't add the amounts together."


def _n(n, unit):
    return f"{n} {unit[n != 1]}"


def _time(s):
    return datetime.fromisoformat(s)


def _entries(trades, positions, facts):
    """One record per decision to enter: its closed parts, whether some of it is still open, and the facts about the moment."""
    out = {}
    for f in facts:
        out[f["no"]] = {**f, "trades": [], "lots": 0, "strategy": False, "timed": f["time_known"]}
    for t in trades:
        e = out[t["entry_no"]]
        e["trades"].append(t)
        e["on"], e["strategy"], e["timed"] = _underlying(t), e["strategy"] or bool(t["strategy"]), e["timed"] and t["time_known"]
    for p in positions:
        for l in p["lots"]:
            e = out[l["entry_no"]]
            e["lots"] += 1
            e["on"], e["strategy"] = _underlying(p), e["strategy"] or bool(l.get("strategy"))
    for e in out.values():
        e["done"] = not e["lots"]   # no result until all of it is closed
        if e["done"]:
            e["net"] = sum(t["net"] for t in e["trades"])
            e["start"], e["end"] = min(_time(t["entry"]) for t in e["trades"]), max(_time(t["exit"]) for t in e["trades"])
            e["same_day"] = e["start"].date() == e["end"].date()
            e["held_for"] = e["end"] - e["start"]
    return out


def _averaging(entries):
    out = set()
    for e in entries.values():
        behind = [entries[n] for n in e["held"]]   # what was already open
        if not behind or e["strategy"] or not e["timed"] or any(x["strategy"] or not x["time_known"] for x in behind):
            continue
        if (e["avg_before"] - e["price"]) * e["side"] > 1e-9:
            out.add(e["no"])
    return out


def _held(entries):
    """(losing entries held too long, how many losers had a usual time to compare with)."""
    fair = [e for e in entries.values() if e["done"] and e["timed"] and not e["strategy"] and e["same_day"]]
    out, judged = set(), 0
    for e in fair:
        if e["net"] >= 0:
            continue
        usual = [x["held_for"] for x in fair if x is not e and x["on"] == e["on"] and x["end"] <= e["start"]]
        if len(usual) >= MIN_TRADES:
            judged += 1
            if e["held_for"] > SLOW * median(usual):
                out.add(e["no"])
    return out, judged


def _pct(es):
    return round(100 * sum(1 for e in es if e["net"] > 0) / len(es), 1) if es else None


def _avg(es):
    return round(sum(e["net"] for e in es) / len(es), 2) if es else None


def _pattern(key, hit, entries, share, judged, total):
    """The card for one habit, in the same shape as the journal's other habits. Counts entries, not closed parts."""
    meta, done = HABITS[key], [e for e in entries.values() if e["done"]]
    mine, rest = [e for e in done if e["no"] in hit], [e for e in done if e["no"] not in hit]
    pieces = [{"id": e["no"], "net": e["net"] * share(e)} for e in mine]
    amount = round(sum(x["net"] for x in pieces), 2)
    p = {"key": key, **{k: meta[k] for k in ("title", "explain", "label", "unit", "estimate", "loss_only")}, "enabled": True,
         "count": len(mine), "open": len(hit) - len(mine), "judged": judged, "pnl": amount, "trades_net": round(sum(e["net"] for e in mine), 2),
         "trade_ids": sorted(t["id"] for e in mine for t in e["trades"]), **biggest(pieces)}
    early = "early" if len(mine) < MIN_TRADES else None
    if meta["loss_only"]:   # losers by definition: a win rate, evidence or "total without them" would mean nothing
        return {**p, "conf": early, "z": None, "win_rate": None, "others_win_rate": None, "avg_pnl": None, "others_avg_pnl": None, "pnl_without": None}
    z = z_test(mine, rest)[1]
    return {**p, "z": round(z, 2), "conf": early or ("strong" if abs(z) >= Z_STRONG else "leaning"), "win_rate": _pct(mine), "others_win_rate": _pct(rest),
            "avg_pnl": _avg(mine), "others_avg_pnl": _avg(rest), "pnl_without": round(total - amount, 2)}


def amounts(trades, key):
    """(entries, amount) of one habit over some of the report's trades. Entries still partly open have no result yet."""
    ts = [t for t in trades if key in t["habit_net"]]
    return len({t["entry_no"] for t in ts}), round(sum(t["habit_net"][key] for t in ts), 2)


def _week_notes(week, trades, waiting):
    """This week's line for each habit, in place of "nothing flagged"."""
    monday = date.fromisoformat(week["week_start"])
    ours = lambda d: monday <= date.fromisoformat(d) < monday + timedelta(days=7)
    closed, opened, lines = [t for t in trades if ours(t["out_date"])], [t for t in waiting if ours(t["in_date"])], []
    for key, meta in HABITS.items():
        n, net = amounts(closed, key)
        week["patterns"][key] = {"count": n, "pnl": net}
        what = {"averaging_down": f"{_n(n, meta['unit'])} at a worse price than your average", "oversized": f"{_n(n, meta['unit'])} well above your usual size",
                "held_loser": f"{_n(n, ['losing trade', 'losing trades'])} held more than twice your usual time"}[key]
        if n:
            lines.append(f"{what}. {meta['label']}: {inr(net)}{' (an estimate)' if meta['estimate'] else ''}.")
        left = len({t["entry_no"] for t in opened if key in t["flags"]})
        if left:
            lines.append(f"{_n(left, meta['unit'])} flagged as {meta['title'].lower()} {'is' if left == 1 else 'are'} still open, so there's no result yet.")
    if sum(1 for k in HABITS if week["patterns"][k]["count"]) > 1:
        lines.append(TOGETHER)
    if lines:
        week["notes"] = [x for x in week["notes"] if x != NOTHING_FLAGGED] + lines


def attach(report):
    """Add the three habits to a finished report: flags on trades and open entries, a card each, and weekly notes."""
    trades, positions, waiting = report["trades"], report["open_positions"], report["open_entries"]
    entries, size = _entries(trades, positions, report.pop("entries")), sizes(trades, positions)
    slow, slow_judged = _held(entries)
    found = {"averaging_down": _averaging(entries), "oversized": {n for n, s in size.items() if s["big"]}, "held_loser": slow}
    share = {"oversized": lambda e: 1 - size[e["no"]]["usual"] / e["qty"]}
    judged = {"averaging_down": len(entries), "oversized": sum(1 for s in size.values() if s["usual"] is not None), "held_loser": slow_judged}
    for t in trades:
        e = entries[t["entry_no"]]
        mine = [k for k in HABITS if e["no"] in found[k]]
        t["flags"] = t["flags"] + mine
        t["habit_net"] = {k: t["net"] * share.get(k, lambda _: 1)(e) for k in mine} if e["done"] else {}
    for t in waiting:
        t["flags"] = t["flags"] + [k for k in HABITS if t["entry_no"] in found[k]]
    for key in HABITS:
        report["patterns"].append(_pattern(key, found[key], entries, share.get(key, lambda _: 1), judged[key], report["summary"]["pnl"]))
    for week in report["weekly"]:
        _week_notes(week, trades, waiting)
    return report
