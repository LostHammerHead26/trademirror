"""What-if simulator (Feature 5).

Replays your trades day by day, in the order you entered them, with a set of rules switched on:
trade limit, daily loss stop, cool-off after a loss, no expiry-day trades, a blocked time window,
and an excluded setup. A blocked trade is simply removed: it does not count towards later trade
limits, losses or cool-offs, and at each entry only losses already booked by that time are used.
Each kept trade keeps its own net P&L after charges (no second P&L calculation).

To guard against fitting rules to history, results are also split by date: the earliest 70% of
trading days ("Earlier trades") and the latest 30% ("Later check"), never shuffled. A saved scenario
is then tracked on trades entered after you saved it ("Since you saved this"), the fairest test.

Removing past trades can't show what you would have done instead.
"""
from __future__ import annotations

import json
import math
import os
import re
import secrets
import threading
from collections import defaultdict
from datetime import datetime

import strategies
from insights import drawdown
from journal import inr

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
FILE = os.path.join(DATA_DIR, "scenarios.json")
MIN_LATER = 10
EARLIER_SHARE = 0.7
CAVEAT = "Removing past trades can't show what you would have done instead."
_lock = threading.Lock()


class ScenarioError(ValueError):
    pass


def _dt(s):
    return datetime.fromisoformat(str(s).replace(" ", "T"))


def _hm(v):
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(v or ""))
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        raise ScenarioError("Enter times like 09:30.")
    return f"{int(m[1]):02d}:{m[2]}"


def clean(rules):
    """Check a set of rules from the page. Missing or empty means the rule is off."""
    r = rules or {}
    out = {}
    try:
        if r.get("trade_limit") not in (None, ""):
            out["trade_limit"] = int(r["trade_limit"])
            if not 1 <= out["trade_limit"] <= 50:
                raise ScenarioError("Trade limit has to be between 1 and 50.")
        if r.get("daily_stop") not in (None, ""):
            out["daily_stop"] = round(float(r["daily_stop"]), 2)
            if out["daily_stop"] <= 0:
                raise ScenarioError("The daily loss stop has to be more than ₹0.")
        if r.get("cool_off") not in (None, ""):
            out["cool_off"] = int(r["cool_off"])
            if not 1 <= out["cool_off"] <= 240:
                raise ScenarioError("Cool-off has to be between 1 and 240 minutes.")
        if r.get("no_expiry"):
            out["no_expiry"] = True
        w = r.get("block_window")
        if w:
            out["block_window"] = {"from": _hm(w.get("from")), "to": _hm(w.get("to"))}
            if out["block_window"]["from"] >= out["block_window"]["to"]:
                raise ScenarioError("The blocked window has to end after it starts.")
        if r.get("exclude_setup"):
            out["exclude_setup"] = str(r["exclude_setup"])[:30]
    except (TypeError, ValueError, AttributeError) as e:
        if isinstance(e, ScenarioError):
            raise
        raise ScenarioError("Please enter numbers and times only.")
    return out


def describe(rules):
    parts = []
    if "trade_limit" in rules:
        parts.append(f"at most {rules['trade_limit']} trades a day")
    if "daily_stop" in rules:
        parts.append(f"stop after losing {inr(rules['daily_stop'], False)} in a day")
    if "cool_off" in rules:
        parts.append(f"wait {rules['cool_off']} min after a loss")
    if rules.get("no_expiry"):
        parts.append("no expiry-day trades")
    if "block_window" in rules:
        parts.append(f"no trades {rules['block_window']['from']}–{rules['block_window']['to']}")
    if "exclude_setup" in rules:
        parts.append(f"no {rules['exclude_setup']} trades")
    return "; ".join(parts) if parts else "no rules (your actual trades)"


# ---------------------------------------------------------------- the replay

def replay(trades, rules, waiting=()):
    """Return {trade id: reason it was blocked} for the trades these rules would have blocked.
    Trades still open (`waiting`) have no result to compare, but they take their place in the trade limit."""
    blocked, kept = {}, []
    for t in sorted([*sorted(trades, key=lambda t: t["id"]), *waiting], key=lambda t: t["entry"]):
        entered, day = _dt(t["entry"]), t["in_date"]
        timed = t.get("time_known", True)
        today = [k for k in kept if k["in_date"] == day]
        booked = [k for k in kept if k["out_date"] == day and _dt(k["exit"]) <= entered] if timed else []
        why = None
        if rules.get("exclude_setup") and t.get("setup") == rules["exclude_setup"]:
            why = "setup"
        elif rules.get("no_expiry") and t.get("expiry_day"):
            why = "expiry"
        elif timed and "block_window" in rules and rules["block_window"]["from"] <= entered.strftime("%H:%M") < rules["block_window"]["to"]:
            why = "window"
        elif "trade_limit" in rules and strategies.unit(t) not in {strategies.unit(k) for k in today} and strategies.count(today) >= rules["trade_limit"]:
            why = "limit"
        elif "daily_stop" in rules and sum(k["net"] for k in booked) <= -rules["daily_stop"]:
            why = "stop"
        elif "cool_off" in rules:
            losses = strategies.losses(booked)
            if losses and (entered - max(_dt(x) for x in losses)).total_seconds() / 60 < rules["cool_off"]:
                why = "cool_off"
        if why:
            if t["out_date"]:
                blocked[t["id"]] = why
        else:
            kept.append(t)
    return blocked


def _stats(ts):
    n = len(ts)
    days = defaultdict(float)
    for t in ts:
        days[t["out_date"]] += t["net"]
    dd = drawdown([{"date": d, "pnl": v} for d, v in sorted(days.items())])
    return {"net": round(sum(t["net"] for t in ts), 2), "trades": n,
            "win_rate": round(100 * sum(1 for t in ts if t["net"] > 0) / n) if n else None,
            "max_drawdown": dd["largest"]["amount"] if dd and dd["largest"] else 0.0}


def compare(trades, blocked):
    kept = [t for t in trades if t["id"] not in blocked]
    gone = [t for t in trades if t["id"] in blocked]
    winners = [t for t in gone if t["net"] > 0]
    losers = [t for t in gone if t["net"] < 0]
    return {"actual": _stats(trades), "simulated": _stats(kept), "blocked": len(gone),
            "winners_blocked": len(winners), "winners_net": round(sum(t["net"] for t in winners), 2),
            "losers_avoided": len(losers), "losers_net": round(sum(t["net"] for t in losers), 2),
            "change": round(sum(t["net"] for t in kept) - sum(t["net"] for t in trades), 2),
            "blocked_ids": [t["id"] for t in gone]}


def split_days(trades):
    """The earliest 70% of trading days (by entry date) and the latest 30%, in date order."""
    days = sorted({t["in_date"] for t in trades})
    if len(days) < 2:
        return days, []
    cut = min(len(days) - 1, max(1, math.ceil(len(days) * EARLIER_SHARE)))
    return days[:cut], days[cut:]


def verdict(earlier, later):
    if later["blocked"] < MIN_LATER:
        return {"key": "too_few", "text": f"Too few later trades to judge: these rules blocked {later['blocked']} in the later check, fewer than {MIN_LATER}."}
    if earlier["change"] > 0 and later["change"] <= 0:
        return {"key": "did_not_hold", "text": "Did not hold up on later trades: it helped on earlier trades but not on the later check."}
    if earlier["change"] > 0 and later["change"] > 0:
        return {"key": "held", "text": "Helped on both earlier trades and the later check. That's encouraging, but it's still a look back at past trades."}
    if earlier["change"] <= 0 and later["change"] > 0:
        return {"key": "later_only", "text": "Didn't help on earlier trades; it helped only on the later check."}
    return {"key": "no_help", "text": "Didn't help on either earlier trades or the later check."}


def simulate(trades, rules, waiting=()):
    """Everything the simulator card shows for one set of rules."""
    rules = clean(rules)
    if not trades:
        return {"rules": rules, "text": describe(rules), "empty": True, "caveat": CAVEAT}
    blocked = replay(trades, rules, waiting)
    out = {"rules": rules, "text": describe(rules), "empty": False, "caveat": CAVEAT,
           "all": compare(trades, blocked),
           "reasons": {why: sum(1 for v in blocked.values() if v == why) for why in set(blocked.values())}}
    big = max(trades, key=lambda t: abs(t["net"]))
    rest = [t for t in trades if t["id"] != big["id"]]
    out["without_biggest"] = {"trade_id": big["id"], "trade_net": round(big["net"], 2), "name": big.get("name", ""),
                              "date": big["in_date"], **compare(rest, replay(rest, rules, waiting))} if rest else None
    early_days, late_days = split_days(trades)
    if late_days:
        ed, ld = set(early_days), set(late_days)
        day_of = {t["id"]: t["in_date"] for t in trades}
        e = compare([t for t in trades if t["in_date"] in ed], {i: w for i, w in blocked.items() if day_of[i] in ed})
        l = compare([t for t in trades if t["in_date"] in ld], {i: w for i, w in blocked.items() if day_of[i] in ld})
        out["split"] = {"earlier": {**e, "from": early_days[0], "to": early_days[-1], "days": len(early_days)},
                        "later": {**l, "from": late_days[0], "to": late_days[-1], "days": len(late_days)},
                        "verdict": verdict(e, l)}
    else:
        out["split"] = None
    out["untimed"] = sum(1 for t in trades if not t.get("time_known", True))
    return out


# ---------------------------------------------------------------- saved scenarios

def load():
    try:
        with open(FILE) as f:
            data = json.load(f)
        if isinstance(data, dict) and isinstance(data.get("items"), list):
            return data
    except (OSError, ValueError):
        pass
    return {"items": []}


def _save(data):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = FILE + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)   # readable by you only
    with os.fdopen(fd, "w") as f:
        json.dump(data, f, indent=1, ensure_ascii=False)
    os.replace(tmp, FILE)


def save(rules, name=None, now=None):
    rules = clean(rules)
    if not rules:
        raise ScenarioError("Switch on at least one rule before saving.")
    now = now or datetime.now()
    with _lock:
        data = load()
        if len(data["items"]) >= 20:
            raise ScenarioError("You can keep up to 20 scenarios. Delete one first.")
        item = {"id": secrets.token_hex(5), "name": (str(name or "").strip()[:40] or describe(rules)),
                "rules": rules, "saved": now.isoformat(timespec="seconds")}
        data["items"].append(item)
        _save(data)
        return item


def delete(sid):
    with _lock:
        data = load()
        if not any(x["id"] == sid for x in data["items"]):
            raise ScenarioError("That scenario couldn't be found. Reload the page.")
        data["items"] = [x for x in data["items"] if x["id"] != sid]
        _save(data)


def saved_view(trades, waiting=()):
    """Each saved scenario, tracked on trades entered after it was saved."""
    out = []
    for s in reversed(load()["items"]):
        since = [t for t in trades if _dt(t["entry"]) >= _dt(s["saved"])]
        item = {**s, "text": describe(s["rules"]), "since_trades": len(since)}
        if since:
            # Replay with the whole day's context, but count only trades entered after saving.
            blocked = replay([t for t in trades if t["in_date"] >= since[0]["in_date"]], s["rules"], waiting)
            item["since"] = compare(since, {i: w for i, w in blocked.items() if i in {t["id"] for t in since}})
        out.append(item)
    return out
