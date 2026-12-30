"""Trade replay: one day in the order it happened, showing only what you knew at each moment.

Pure calculations on the finished report. Results, rule flags and the booked P&L are the report's own.
An opening never carries its result: that arrives with the closing. A tradebook has no market prices,
so nothing here says how an open trade was doing. Describes past trades only.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import datetime, timedelta

from journal import inr, outcome


def _s(n, word):
    return f"{n} {word}{'' if n == 1 else 's'}"


def _net(ts):
    return round(sum(t["net"] or 0 for t in ts), 2)


def _hm(ts):
    return ts[11:16]


def _group(trades, when):
    """One order closed in parts counts as several trades, but it was one moment. Keep it as one."""
    out = defaultdict(list)
    for t in trades:
        out[(t[when], t["key"], t["direction"])].append(t)
    return list(out.values())


def _broken(ts, booked, rules):
    """The rules an opening broke, in words that were true at that moment."""
    out = []
    over = [t for t in ts if t["over_limit"]]
    if over:
        out.append(f"This was trade {over[-1]['nth']} of the day. Your limit is {rules['max_trades']}.")
    if any(t["after_stop"] for t in ts):
        out.append(f"Your booked result was already {inr(booked)}. Your rule is to stop at {inr(-rules['daily_loss'])}.")
    soon = next((t for t in ts if t["revenge"]), None)
    if soon:
        gap = int(soon["revenge_gap_min"])
        out.append(f"You had closed a loss {'less than a minute' if gap < 1 else _s(gap, 'minute')} earlier. Your rule is to wait {rules['cool_off']:g}.")
    if rules["no_expiry"] and any(t["expiry_day"] for t in ts):
        out.append("This contract expired the same day. Your rule is not to trade those." if ts[0]["in_date"] == ts[0]["expiry"]
                   else "You went on to hold this until its expiry day, which your rule says not to do.")
    return out


def _events(date, trades, rules):
    moments = [(g[0]["entry"], 1, "open", g) for g in _group([t for t in trades if t["in_date"] == date], "entry")]
    for g in _group([t for t in trades if t["out_date"] == date], "exit"):
        # at the same second a closing comes before the next opening, but never before its own
        moments.append((g[0]["exit"], 2 if any(t["entry"] == t["exit"] for t in g) else 0, "close", g))
    moments.sort(key=lambda m: (m[0], m[1], m[3][0]["net"] is None, str(m[3][0]["id"]).zfill(9)))

    out, booked, stopped, live = [], 0.0, False, {t["id"] for t in trades if t["in_date"] < date}
    carried = len(live)
    for ts, _, kind, g in moments:
        qty = sum(t["qty"] for t in g)
        price = sum(t["qty"] * t["avg_entry" if kind == "open" else "avg_exit"] for t in g) / qty
        e = {"kind": kind, "time": _hm(ts), "name": g[0]["name"], "trade_ids": [t["id"] for t in g if t["net"] is not None], "qty": qty,
             "price": round(price, 2), "long": g[0]["direction"] == "LONG", "broke": [], "notes": []}
        if kind == "open":
            nth = [t["nth"] for t in g]
            e["nth"], e["broke"] = [nth[0], nth[-1]], _broken(g, booked, rules)
            live |= {t["id"] for t in g}
            if rules["max_trades"] and nth[0] <= rules["max_trades"] == nth[-1]:
                e["notes"].append(f"That was the last trade your limit of {rules['max_trades']} allows.")
        else:
            e["net"], e["expired"] = _net(g), all(t["expired"] for t in g)
            e["opened"] = g[0]["in_date"] if g[0]["in_date"] != date else None
            booked = round(booked + e["net"], 2)
            live -= set(e["trade_ids"])
            if rules["daily_loss"] and booked <= -rules["daily_loss"] and not stopped:
                stopped = True
                e["notes"].append(f"Your booked loss reached {inr(rules['daily_loss'], False)} here. Your rule is to stop for the day.")
            elif rules["cool_off"] and e["net"] < 0 and not stopped:
                until = datetime.fromisoformat(ts) + timedelta(minutes=rules["cool_off"])
                if until.strftime("%H:%M") < "15:30" and until.date().isoformat() == date:
                    e["notes"].append(f"A loss. Your rule is to wait until {until:%H:%M} before the next trade.")
        if not out and carried:
            e["notes"].insert(0, f"You started the day with {_s(carried, 'trade')} still open from before.")
        e["booked"], e["open_now"] = booked, len(live)
        out.append(e)
    return out


def _look_back(events, taken, earlier_days):
    """What only the whole day can show: its high point, and what followed the first broken rule."""
    closes = [e for e in events if e["kind"] == "close"]
    lines = []
    if closes:
        top = max(closes, key=lambda e: e["booked"])
        after = closes[closes.index(top) + 1:]
        if top["booked"] > 0 and after:
            lines.append(f"Your booked result was highest at {top['time']}, at {inr(top['booked'])}. "
                         f"What you closed after that netted {inr(closes[-1]['booked'] - top['booked'])}.")
    if earlier_days and taken:
        n = len(earlier_days)
        lines.append(f"{_s(n, 'trade')} from an earlier day closed here, netting {inr(_net(earlier_days))}.")
    first = next((e for e in events if e["broke"]), None)
    if first:
        at = first["nth"][0]
        later, earlier = [t for t in taken if t["nth"] >= at], [t for t in taken if t["nth"] < at]
        text = f"You first broke a rule at {first['time']}. From then on you opened {_s(len(later), 'trade')}, {outcome(later)}."
        if earlier:
            text += f" The {'one' if len(earlier) == 1 else len(earlier)} before that" + (
                f" netted {inr(_net(earlier))}." if all(t["net"] is not None for t in earlier) else f": {outcome(earlier)}.")
        lines.append(text)
    elif taken:
        lines.append("You broke none of your rules this day.")
    if events and events[-1]["open_now"]:
        n = events[-1]["open_now"]
        lines.append(f"{_s(n, 'trade')} {'was' if n == 1 else 'were'} still open at the end of the day, so {'its result belongs' if n == 1 else 'their results belong'} to a later day.")
    return lines


def build(report):
    """A replay for every trading day, by date. Days whose trades have no times say so instead."""
    by_day = defaultdict(list)
    for t in report["trades"]:
        for d in {t["in_date"], t["out_date"]}:
            by_day[d].append(t)
    for t in report.get("open_entries") or []:
        by_day[t["in_date"]].append(t)
    out = {}
    for d in report["days"]:
        trades = by_day[d["date"]]
        if not all(t["time_known"] for t in trades):
            out[d["date"]] = {"events": [], "look_back": [], "why": "These trades have no times, so the day can't be replayed."}
            continue
        events = _events(d["date"], trades, report["rules"])
        out[d["date"]] = {"events": events, "look_back": _look_back(events, [t for t in trades if t["in_date"] == d["date"]],
                                                                          [t for t in trades if t["in_date"] < d["date"]]), "why": None}
    return out
