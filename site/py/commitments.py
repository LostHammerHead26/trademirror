"""One commitment a week (Feature 4).

You choose one commitment for the current or next trading week (Monday to Friday). Only one can be
active. It is judged only on trades entered after you saved it: it is never backdated.

Results:
  - "upcoming"      the week hasn't started yet
  - "no_trades"     during the week, no trades yet
  - "kept_so_far"   during the week, tested and not broken
  - "not_tested"    the situation it's about never came up (see each template's `tested`)
  - "broken"        at least one trade broke it (even if those trades made money)
  - "kept"          at week end: tested and never broken
The discipline score is not changed by any of this.

Pure judging functions plus private storage in data/commitments.json.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import threading
from collections import defaultdict
from datetime import date, datetime, timedelta

import strategies
from journal import inr, outcome

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
FILE = os.path.join(DATA_DIR, "commitments.json")
_lock = threading.Lock()

TEMPLATES = {
    "expiry_window": {"title": "No expiry-day trades in a time window",
                      "params": {"from": "09:30", "to": "11:00"},
                      "tested": "you traded on an expiry day"},
    "max_trades": {"title": "Max trades a day", "params": {"max": 4},
                   "tested": "a day reached the limit"},
    "no_before": {"title": "No trades before a time", "params": {"time": "09:30"},
                  "tested": "you traded that week"},
    "no_after": {"title": "No trades after a time", "params": {"time": "14:30"},
                 "tested": "you traded that week"},
    "cool_off": {"title": "Wait after a loss", "params": {"minutes": 15},
                 "tested": "you had a losing trade"},
    "daily_stop": {"title": "Stop for the day after losing ₹X", "params": {"amount": 1500},
                   "tested": "a day's booked loss reached the amount"},
}


class CommitmentError(ValueError):
    pass


# ---------------------------------------------------------------- wording and checks

def _dt(s):
    return datetime.fromisoformat(str(s).replace(" ", "T"))


def _mins(ts):
    t = _dt(ts)
    return t.hour * 60 + t.minute


def _hm(v):
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(v or ""))
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        raise CommitmentError("Enter times like 09:30.")
    return f"{int(m[1]):02d}:{m[2]}"


def clean(kind, params):
    """Check the values for a template. Returns the cleaned params."""
    if kind not in TEMPLATES:
        raise CommitmentError("Pick one of the commitment templates.")
    p = {**TEMPLATES[kind]["params"], **(params or {})}
    try:
        if kind == "expiry_window":
            p = {"from": _hm(p["from"]), "to": _hm(p["to"])}
            if p["from"] >= p["to"]:
                raise CommitmentError("The window has to end after it starts.")
        elif kind == "max_trades":
            p = {"max": int(p["max"])}
            if not 1 <= p["max"] <= 50:
                raise CommitmentError("Max trades has to be between 1 and 50.")
        elif kind in ("no_before", "no_after"):
            p = {"time": _hm(p["time"])}
        elif kind == "cool_off":
            p = {"minutes": int(p["minutes"])}
            if not 1 <= p["minutes"] <= 240:
                raise CommitmentError("The wait has to be between 1 and 240 minutes.")
        elif kind == "daily_stop":
            p = {"amount": round(float(p["amount"]), 2)}
            if not 0 < p["amount"] <= 10_000_000:
                raise CommitmentError("The amount has to be more than ₹0.")
    except (TypeError, ValueError, KeyError) as e:
        if isinstance(e, CommitmentError):
            raise
        raise CommitmentError("Please enter numbers and times only.")
    return p


def describe(kind, p):
    return {"expiry_window": f"No expiry-day trades entered between {p.get('from')} and {p.get('to')}",
            "max_trades": f"At most {p.get('max')} trades a day",
            "no_before": f"No trades entered before {p.get('time')}",
            "no_after": f"No trades entered after {p.get('time')}",
            "cool_off": f"Wait {p.get('minutes')} minutes after a losing trade before the next one",
            "daily_stop": f"Stop for the day once the day's booked loss reaches {inr(-abs(p.get('amount') or 0))}"}[kind]


# ---------------------------------------------------------------- weeks

def monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def week_choices(now: datetime):
    """Mondays you can choose: the current week (Mon-Fri only) and the next one."""
    this = monday(now.date())
    out = {"next": (this + timedelta(days=7)).isoformat()}
    if now.weekday() < 5:
        out["current"] = this.isoformat()
    return out


def week_end(week_start) -> datetime:
    return datetime.combine(date.fromisoformat(week_start) + timedelta(days=4), datetime.max.time())


# ---------------------------------------------------------------- judging

def judge(c, trades, now: datetime):
    """Work out a commitment's result from your trades, including any still open (exit and net are None).
    Only trades entered after it was saved, and inside its Monday-Friday week, are judged."""
    start = max(_dt(c["start"]), datetime.combine(date.fromisoformat(c["week_start"]), datetime.min.time()))
    end = week_end(c["week_start"])
    ended = now > end
    ins = [t for t in trades if start <= _dt(t["entry"]) <= end and t.get("time_known", True)]
    trades = [t for t in trades if t["exit"]]
    by_day = defaultdict(list)
    for t in trades:                                     # all of the week's trades, for booked losses
        by_day[t["out_date"]].append(t)
    kind, p = c["kind"], c["params"]
    breaking, tested = [], False

    if kind == "expiry_window":
        exp = [t for t in ins if t.get("expiry_day")]
        tested = bool(exp)
        breaking = [t for t in exp if p["from"] <= _dt(t["entry"]).strftime("%H:%M") < p["to"]]
    elif kind in ("no_before", "no_after"):
        tested = bool(ins)
        cut = p["time"]
        breaking = [t for t in ins if (_dt(t["entry"]).strftime("%H:%M") < cut if kind == "no_before"
                                       else _dt(t["entry"]).strftime("%H:%M") >= cut)]
    elif kind == "max_trades":
        per_day = defaultdict(list)
        for t in sorted(ins, key=lambda t: t["entry"]):   # keeps the order of trades opened together
            per_day[t["in_date"]].append(t)
        for v in per_day.values():
            order = list(dict.fromkeys(strategies.unit(t) for t in v))   # a strategy is one trade
            tested = tested or len(order) >= p["max"]
            breaking += [t for t in v if strategies.unit(t) in order[p["max"]:]]
    elif kind in ("cool_off", "daily_stop"):
        for t in ins:
            entered = _dt(t["entry"])
            closed = [x for x in by_day.get(t["in_date"], []) if x is not t and _dt(x["exit"]) <= entered]
            if kind == "cool_off":
                losses = strategies.losses(closed)
                if losses:
                    if (entered - max(_dt(x) for x in losses)).total_seconds() / 60 < p["minutes"]:
                        breaking.append(t)
            elif sum(x["net"] for x in closed) <= -p["amount"]:
                breaking.append(t)
        week_days = {t["out_date"] for t in trades if start <= _dt(t["exit"]) <= end}
        if kind == "cool_off":
            tested = any(t["net"] < 0 and start <= _dt(t["exit"]) <= end for t in trades)
        else:
            tested = any(_low_point(by_day[d], start) <= -p["amount"] for d in week_days)
    breaking = sorted(breaking, key=lambda t: t["entry"])
    net = round(sum(t["net"] or 0 for t in breaking), 2)

    if now < start and not ins:
        status = "upcoming"
    elif breaking:
        status = "broken"
    elif not ins and not ended:
        status = "no_trades"
    elif not tested:
        status = "not_tested" if ended else ("no_trades" if not ins else "not_tested_yet")
    else:
        status = "kept" if ended else "kept_so_far"
    return {**c, "text": describe(kind, p), "status": status, "ended": ended, "trades_judged": len(ins),
            "breaking_ids": [t["id"] for t in breaking if t["exit"]], "breaking_net": net,
            "made_money": bool(breaking) and net > 0, "tested_when": TEMPLATES[kind]["tested"],
            "week_end": end.date().isoformat(), "summary": _summary(status, breaking, net, kind)}


def _low_point(day_trades, start):
    run, low = 0.0, 0.0
    for t in sorted(day_trades, key=lambda t: t["exit"]):
        run += t["net"]
        if _dt(t["exit"]) >= start:
            low = min(low, run)
    return low


def _summary(status, breaking, net, kind):
    n = len(breaking)
    if status == "broken":
        s = f"Broken by {n} trade{'s' if n != 1 else ''}, {outcome(breaking)}."
        if net > 0:
            s += " Breaking it made money this time, but it still counts as broken."
        return s
    return {"upcoming": "Starts on Monday.", "no_trades": "No trades yet this week.",
            "kept_so_far": "Kept so far.", "kept": "Kept all week.",
            "not_tested": f"Not tested this week: that only happens when {TEMPLATES[kind]['tested']}.",
            "not_tested_yet": f"Not tested yet: that only happens when {TEMPLATES[kind]['tested']}."}[status]


# ---------------------------------------------------------------- storage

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


def active(items, now):
    return next((c for c in items if not c.get("dropped") and week_end(c["week_start"]) >= now), None)


def create(kind, params, week, now=None):
    """Save a new commitment for the current or next week. Its start is now: never backdated."""
    now = now or datetime.now()
    params = clean(kind, params)
    weeks = week_choices(now)
    if week not in weeks:
        raise CommitmentError("This week has ended; choose next week." if week == "current" else "Choose this week or next week.")
    with _lock:
        data = load()
        if active(data["items"], now):
            raise CommitmentError("You already have a commitment for this or next week. Drop it first to choose a new one.")
        for c in data["items"]:                    # deciding what's next settles any week still waiting for a decision
            if week_end(c["week_start"]) < now and not c.get("decision"):
                c["decision"] = "changed"
        c = {"id": secrets.token_hex(5), "kind": kind, "params": params, "week_start": weeks[week],
             "start": now.isoformat(timespec="seconds"), "created": now.isoformat(timespec="seconds")}
        data["items"].append(c)
        _save(data)
        return c


def drop(cid, now=None):
    now = now or datetime.now()
    with _lock:
        data = load()
        c = next((x for x in data["items"] if x["id"] == cid), None)
        if not c:
            raise CommitmentError("That commitment couldn't be found. Reload the page.")
        if week_end(c["week_start"]) >= now:
            c["dropped"] = now.isoformat(timespec="seconds")   # dropped during its week: kept in history, marked dropped
        else:
            c["decision"] = "dropped"
        _save(data)


def repeat(cid, now=None):
    """Start the same commitment again for the next trading week."""
    now = now or datetime.now()
    data = load()
    c = next((x for x in data["items"] if x["id"] == cid), None)
    if not c:
        raise CommitmentError("That commitment couldn't be found. Reload the page.")
    new = create(c["kind"], c["params"], "current" if "current" in week_choices(now) and monday(now.date()).isoformat() != c["week_start"] else "next", now)
    with _lock:
        data = load()
        for x in data["items"]:
            if x["id"] == cid:
                x["decision"] = "repeated"
        _save(data)
    return new


def view(trades, now=None):
    """Everything the Overview card needs."""
    now = now or datetime.now()
    items = load()["items"]
    judged = [judge(c, trades, now) for c in items]
    act = active(items, now)
    current = next((j for j in judged if act and j["id"] == act["id"]), None)
    review = next((j for j in reversed(judged) if j["ended"] and not j.get("decision") and not j.get("dropped")), None)
    history = [j for j in reversed(judged) if j["ended"] or j.get("dropped")]
    return {"active": current, "review": None if current else review, "history": history[:20],
            "templates": TEMPLATES, "weeks": week_choices(now)}


# ---------------------------------------------------------------- from a Combined patterns lead

SLOT_TIMES = {"09:15–09:30": ("09:15", "09:30"), "09:30–11:00": ("09:30", "11:00"),
              "11:00–13:30": ("11:00", "13:30"), "After 13:30": ("13:30", None)}


def from_lead(lead):
    """The closest commitment template for a lead that did worse, or None if no template fits.
    Returns (kind, params, note) where note says honestly what the template can't express."""
    if not lead or lead.get("direction") != "worse":
        return None
    v = {c["key"]: c["value"] for c in lead["conditions"]}
    slot = SLOT_TIMES.get(v.get("time"))
    if not slot:
        return None
    lo, hi = slot
    other = [k for k in v if k not in ("time", "expiry")]
    if v.get("expiry") == "Expiry day":
        kind, params = "expiry_window", {"from": lo, "to": hi or "15:30"}
        covers = "all expiry-day trades in that window"
    elif hi is None:
        kind, params, covers = "no_after", {"time": lo}, "all trades after that time"
    else:
        kind, params = "no_before", {"time": hi}
        covers = "all trades before that time" + ("" if lo == "09:15" else f", including those from 09:15 to {lo}")
    note = f"Based on the lead “{lead['label']}”."
    if other or v.get("expiry") == "Not expiry day" or (kind == "no_before" and lo != "09:15"):
        note += f" The closest template covers {covers}, not only the trades in the lead."
    return kind, params, note
