"""More patterns from the trades you already have, plus results by mood from your notes.

Pure calculations: no files, no network, no page code. Every finding describes past trades,
says how sure it is, and never recommends a trade. Groups with fewer than 10 trades are
marked "too few to judge", the same rule the rule audit uses.
"""
from __future__ import annotations

from collections import defaultdict
from datetime import date
from statistics import NormalDist, median

from audit import MIN_TRADES, Z_STRONG, z_test
from journal import inr

MOODS = {"calm": "Calm", "confident": "Confident", "fomo": "FOMO", "bored": "Bored",
         "frustrated": "Frustrated", "anxious": "Anxious"}
CLEAR_Z = 1.0                           # below this a group's win rate is too close to the rest to mention
NOTE_MAX = 2000                         # characters kept from a note
TIME_SLOTS = [(9 * 60 + 30, "09:15–09:30"), (11 * 60, "09:30–11:00"), (13 * 60 + 30, "11:00–13:30"),
              (24 * 60, "After 13:30")]
WEEKDAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def _minutes(ts):
    return int(ts[11:13]) * 60 + int(ts[14:16])


def _win_rate(ts):
    return round(100 * sum(1 for t in ts if t["net"] > 0) / len(ts)) if ts else None


# ---------------------------------------------------------------- notes

def note_keys(trades):
    """A lasting name for each trade, so a note stays on it when new trades arrive.

    Trade numbers (1, 2, 3...) shift as trades are added, so the name is the instrument,
    entry time, exit time and quantity. Two identical trades get #2, #3 in order.
    """
    seen, out = defaultdict(int), []
    for t in sorted(trades, key=lambda t: t["id"]):
        k = f"{t['key']}|{t['entry']}|{t['exit']}|{t['qty']}"
        seen[k] += 1
        out.append((t, k if seen[k] == 1 else f"{k}#{seen[k]}"))
    return out


def attach_notes(trades, notes):
    """Add note_key, mood and note to every trade (in place)."""
    for t, k in note_keys(trades):
        n = notes.get(k) or {}
        t["note_key"], t["mood"], t["note"] = k, n.get("mood") or None, n.get("text") or ""
    return trades


def clean_note(mood, text):
    """Check a note from the page. Returns the note to store, or None to delete it."""
    mood = mood if mood in MOODS else None
    text = str(text or "").strip()[:NOTE_MAX]
    return {"mood": mood, "text": text} if (mood or text) else None


# ---------------------------------------------------------------- breakdowns

def biggest(ts):
    """The single trade that moves a group's result most, and the result without it.
    `driven` is True when that one trade makes up most of the result (or flips its sign)."""
    if len(ts) < 2:
        return {"top_id": None, "top_net": 0.0, "without_top": 0.0, "driven": False}
    net = sum(t["net"] for t in ts)
    top = max(ts, key=lambda t: abs(t["net"]))
    without = net - top["net"]
    driven = abs(net) >= 1 and (abs(without) < 0.5 * abs(net) or (without > 0) != (net > 0))
    return {"top_id": top["id"], "top_net": round(top["net"], 2), "without_top": round(without, 2), "driven": driven}


def _group(label, ts, rest):
    level, z = z_test(ts, rest)
    return {"label": label, "n": len(ts), "net": round(sum(t["net"] for t in ts), 2), "win_rate": _win_rate(ts),
            "avg": round(sum(t["net"] for t in ts) / len(ts), 2) if ts else 0.0,
            "conf": level, "z": round(z, 2), "trade_ids": [t["id"] for t in ts], **biggest(ts)}


def _breakdown(bid, title, explain, trades, label_of, order=None, rest_word="the rest"):
    """Split trades into groups; compare each group's win rate with all other trades."""
    groups = defaultdict(list)
    for t in trades:
        lab = label_of(t)
        if lab is not None:
            groups[lab].append(t)
    if len(groups) < 2:
        return None   # everything in one group: nothing to compare
    used = [t for g in groups.values() for t in g]
    labels = [x for x in (order or sorted(groups)) if x in groups]
    out = [_group(lab, groups[lab], [t for t in used if t not in groups[lab]]) for lab in labels]
    return {"id": bid, "title": title, "explain": explain, "groups": out, "n": len(used), "_used": used, "_rest_word": rest_word}


def tests_in(bds):
    """How many comparisons a set of breakdowns makes. A two-way split is one comparison."""
    return sum(len(b["groups"]) if len(b["groups"]) > 2 else 1 for b in bds)


def strict_z(k):
    """The z a result must reach to count as strong when k comparisons are made at once
    (Bonferroni: 5% false-alarm chance shared across all k). With one comparison this is 1.96."""
    return max(Z_STRONG, NormalDist().inv_cdf(1 - 0.05 / (2 * max(1, k))))


def _level(g, zcrit):
    if g["n"] < MIN_TRADES:
        return "early"
    return "strong" if abs(g["z"]) >= zcrit else "leaning"


def finalize(bds, seeds=None):
    """Give each breakdown one honest finding.

    - Strong evidence needs the stricter z for the number of groups checked across all splits.
    - Findings are taken strongest first. A later finding whose trades are mostly the same trades as an
      earlier one (for example "Tuesday", when most Tuesday trades were expiry-day trades) is reported as
      that overlap, with the result for the remaining trades judged on its own.
    - If one trade makes up most of a group's result, the finding says so.
    """
    k = tests_in(bds)
    zcrit = strict_z(k)
    for b in bds:
        for g in b["groups"]:
            g["conf"] = _level(g, zcrit)
    picks = []
    for b in bds:
        judged = [g for g in b["groups"] if g["n"] >= MIN_TRADES]
        g = max(judged, key=lambda g: (abs(g["z"]), g["z"] < 0)) if judged else None
        picks.append((b, g))
    accepted = list(seeds or [])   # (label, set of trade ids) of findings already reported
    for b, g in sorted(picks, key=lambda bg: -abs(bg[1]["z"]) if bg[1] else 0):
        used, rest_word = b.pop("_used"), b.pop("_rest_word")
        if g is None:
            b["finding"] = {"text": f"Every group has fewer than {MIN_TRADES} trades, so it's too early to judge.", "conf": "early"}
            continue
        if abs(g["z"]) < CLEAR_Z:
            b["finding"] = {"text": "No group stands out: the win rates are close.", "conf": "none"}
            continue
        ids = set(g["trade_ids"])
        by_id = {t["id"]: t for t in used}

        def mostly_same(sset):
            shared = ids & sset
            if len(shared) >= 0.5 * len(ids):
                return True   # most of the trades are the same
            rest_net = sum(by_id[i]["net"] for i in ids - shared if i in by_id)
            # or the shared trades carry the result: without them it flips sign or shrinks by more than half
            return bool(shared) and abs(g["net"]) >= 1 and ((rest_net > 0) != (g["net"] > 0) or abs(rest_net) < 0.5 * abs(g["net"]))
        same = next(((lab, s) for lab, s in accepted if mostly_same(s)), None)
        if same:
            lab, sset = same
            left = [t for t in used if t["id"] in ids - sset]
            others = [t for t in used if t["id"] not in ids and t["id"] not in sset]
            n_same = len(ids & sset)
            shared_net = sum(by_id[i]["net"] for i in ids & sset if i in by_id)
            text = (f"{g['label']} stands out as {'strong' if g['z'] > 0 else 'weak'}, but {n_same} of its {g['n']} trades were "
                    f"{lab} trades" + (f", which netted {inr(shared_net)}" if n_same < 0.5 * g["n"] else "")
                    + ", so this is mostly the same finding again.")
            if left:
                lvl, zz = z_test(left, others)
                lvl = "early" if len(left) < MIN_TRADES else ("strong" if abs(zz) >= zcrit else "leaning")
                text += (f" The other {_plural(len(left), 'trade')} netted {inr(sum(t['net'] for t in left))} "
                         f"and won {_win_rate(left)}%"
                         + (f", too few to judge on their own." if lvl == "early" else
                            ", which holds up on its own." if lvl == "strong" else ", not proven on their own."))
            b["finding"] = {"text": text, "conf": "overlap", "label": g["label"], "overlaps": lab}
            continue
        ids_others = [t for t in used if t["id"] not in ids]
        word = "Best" if g["z"] > 0 else "Weakest"
        text = (f"{word}: {g['label']}, with {_plural(g['n'], 'trade')} netting {inr(g['net'])} and a {g['win_rate']}% win rate, "
                f"against {_win_rate(ids_others)}% for {rest_word}.")
        text += (f" That gap holds up even allowing for the {k} groups checked." if g["conf"] == "strong" else
                 f" Leaning, not proven: with {k} groups checked, a gap this size can turn up by chance.")
        if g["driven"]:
            text += f" Most of its net is one trade ({inr(g['top_net'])}); without it, {inr(g['without_top'])}."
        b["finding"] = {"text": text, "conf": g["conf"], "label": g["label"]}
        accepted.append((g["label"], ids))
    b_out = [b for b in bds]
    return b_out, {"tests": k, "z_needed": round(zcrit, 2)}


def _time_slot(t):
    if not t["time_known"]:
        return None
    m = _minutes(t["entry"])
    return next(lab for end, lab in TIME_SLOTS if m < end)


def _underlying(t):
    return t["key"].split("|")[0].split()[0]


def _option_type(t):
    word = t["key"].split("|")[0].split()[-1]
    return {"CE": "Calls", "PE": "Puts"}.get(word, "Futures and shares")


HABIT_WORD = {"expiry_day": "expiry-day", "overtrading": "over-the-limit", "revenge": "soon-after-a-loss",
              "after_loss_limit": "past-the-loss-limit", "held_into_expiry": "held-into-expiry",
              "averaging_down": "averaging-down", "oversized": "oversized"}


def habit_seeds(patterns):
    """Habits with enough trades to judge, as (label, trade ids): a split that mostly repeats one of
    these (say Tuesday, when most Tuesday trades were expiry-day trades) is reported as that overlap."""
    return [(HABIT_WORD.get(p["key"], p["title"].lower()), set(p["trade_ids"]))
            for p in patterns if p.get("conf") in ("strong", "leaning") and p["count"]]


def breakdowns(trades, seeds=None):
    found = [
        _breakdown("time", "By time of day", "When you entered the trade.", trades, _time_slot,
                   [lab for _, lab in TIME_SLOTS], "other times"),
        _breakdown("weekday", "By weekday", "The day you entered the trade.", trades,
                   lambda t: WEEKDAYS[date.fromisoformat(t["in_date"]).weekday()], WEEKDAYS, "other days"),
        _breakdown("index", "By index or stock", "What you traded.", trades, _underlying, None, "everything else"),
        _breakdown("type", "Calls or puts", "The kind of option.", trades, _option_type,
                   ["Calls", "Puts", "Futures and shares"], "the others"),
        _breakdown("side", "Bought first or sold first", "Whether you opened by buying or by selling.", trades,
                   lambda t: "Bought first" if t["direction"] == "LONG" else "Sold first",
                   ["Bought first", "Sold first"], "the others"),
    ]
    return finalize([b for b in found if b], seeds)[0]


def mood_breakdown(trades):
    """Results by the mood you noted. Shown once 10 trades have a mood."""
    noted = [t for t in trades if t.get("mood")]
    if len(noted) < MIN_TRADES:
        return {"ready": False, "noted": len(noted), "needed": MIN_TRADES}
    b = _breakdown("mood", "By mood", "The mood you noted on each trade.", noted,
                   lambda t: MOODS[t["mood"]], list(MOODS.values()), "your other moods")
    if not b:
        only = MOODS[noted[0]["mood"]]
        return {"ready": False, "noted": len(noted), "needed": MIN_TRADES,
                "text": f"All {len(noted)} noted trades have the same mood ({only}), so there's nothing to compare yet."}
    finalize([b])
    return {"ready": True, "noted": len(noted), **b}


# ---------------------------------------------------------------- daily check-ins

CHECKIN_MOODS = {"calm": "Calm", "confident": "Confident", "anxious": "Anxious", "tired": "Tired", "frustrated": "Frustrated"}


def morning_mood(trades, checkins):
    """Results by the mood you gave in the morning check-in, for trades entered that day."""
    tagged = [dict(t, _m=checkins[t["in_date"]]["mood"]) for t in trades
              if (checkins.get(t["in_date"]) or {}).get("mood") in CHECKIN_MOODS]
    days = len({t["in_date"] for t in tagged})
    if len(tagged) < MIN_TRADES:
        return {"ready": False, "noted": len(tagged), "needed": MIN_TRADES, "days": days}
    b = _breakdown("morning_mood", "By morning mood", "How you said you felt in the morning check-in, for the trades you took that day.",
                   tagged, lambda t: CHECKIN_MOODS[t["_m"]], list(CHECKIN_MOODS.values()), "your other mornings")
    if not b:
        return {"ready": False, "noted": len(tagged), "needed": MIN_TRADES, "days": days,
                "text": "Every check-in so far has the same morning mood, so there's nothing to compare yet."}
    finalize([b])
    return {"ready": True, "noted": len(tagged), "days": days, **b}


def self_rating(days, checkins):
    """Your evening rating (1-5) on days you kept every rule, against days you broke one."""
    rated = [(d, checkins[d["date"]]["rating"]) for d in days
             if d["trades_taken"] and isinstance((checkins.get(d["date"]) or {}).get("rating"), int)]
    clean = [r for d, r in rated if d["clean"]]
    broke = [r for d, r in rated if not d["clean"]]
    avg = lambda xs: round(sum(xs) / len(xs), 1) if xs else None
    out = {"days": len(rated), "clean_avg": avg(clean), "broke_avg": avg(broke), "clean_days": len(clean),
           "broke_days": len(broke), "high_but_broke": sum(1 for r in broke if r >= 4)}
    if len(rated) < MIN_TRADES:
        out.update(conf="early", text=f"{_plural(len(rated), 'trading day')} rated so far. "
                                      f"I'll compare your ratings with your rule breaks once there are {MIN_TRADES}.")
    elif not clean or not broke:
        out.update(conf="early", text="Every rated day so far was " + ("clean" if clean else "a rule-break day")
                                      + ", so there's nothing to compare yet.")
    else:
        gap = out["clean_avg"] - out["broke_avg"]
        out["conf"] = "clear"
        out["text"] = (f"You rated clean days {out['clean_avg']:g} and rule-break days {out['broke_avg']:g} on average. "
                       + ("Your ratings match what actually happened." if gap >= 1 else
                          "Your ratings barely change on days you broke a rule." if gap > -0.25 else
                          "You rated rule-break days higher than clean days."))
        if out["high_but_broke"]:
            out["text"] += f" On {_plural(out['high_but_broke'], 'day')} you rated yourself 4 or 5 but broke a rule."
    return out


# ---------------------------------------------------------------- single findings

def size_after_loss(trades):
    """Do trades opened right after a losing trade tend to be bigger than usual?

    "Usual" is the median quantity for that index or stock, so NIFTY and SENSEX lots compare fairly.
    "Right after a loss" means the last trade you closed that day, before this entry, lost money.
    """
    timed = [t for t in trades if t["time_known"]]
    usual = {}
    for u in {_underlying(t) for t in timed}:
        usual[u] = median(t["qty"] for t in timed if _underlying(t) == u)
    by_day = defaultdict(list)
    for t in timed:
        by_day[t["out_date"]].append(t)
    after, others = [], []
    for t in timed:
        closed = [x for x in by_day[t["in_date"]] if x is not t and x["exit"] <= t["entry"]]
        last = max(closed, key=lambda x: (x["exit"], x["id"])) if closed else None
        (after if last and last["net"] < 0 else others).append(t)
    if not after or not others:
        return None
    ratio = lambda ts: round(sum(t["qty"] / usual[_underlying(t)] for t in ts) / len(ts), 2)
    a, o = ratio(after), ratio(others)
    n = len(after)
    if n < MIN_TRADES:
        text = f"Only {_plural(n, 'trade')} came straight after a loss. I'll judge this once there are {MIN_TRADES}."
        conf = "early"
    else:
        diff = a - o
        conf = "clear"
        text = (f"Right after a loss your trades were {a:.1f}× your usual size, against {o:.1f}× otherwise. "
                + ("You size up after losing." if diff >= 0.25 else "You size down after losing." if diff <= -0.25
                   else "Your size barely changes after a loss."))
    return {"n_after": n, "n_others": len(others), "ratio_after": a, "ratio_others": o, "text": text, "conf": conf,
            "trade_ids": [t["id"] for t in after]}


def holding(trades):
    """How long you hold winners and losers, for trades opened and closed the same day."""
    same = [t for t in trades if t["time_known"] and t["in_date"] == t["out_date"]]
    w = [t["minutes_held"] for t in same if t["net"] > 0]
    lo = [t["minutes_held"] for t in same if t["net"] < 0]
    if not w or not lo:
        return None
    mw, ml = round(median(w), 1), round(median(lo), 1)
    early = min(len(w), len(lo)) < MIN_TRADES
    if early:
        text = f"Too few same-day winners or losers to judge yet ({len(w)} and {len(lo)})."
    elif ml > mw * 1.25:
        text = f"You hold losers longer than winners: typically {_mins(ml)} against {_mins(mw)}."
    elif mw > ml * 1.25:
        text = f"You hold winners longer than losers: typically {_mins(mw)} against {_mins(ml)}."
    else:
        text = f"You hold winners and losers for about the same time: typically {_mins(mw)} and {_mins(ml)}."
    return {"winners_min": mw, "losers_min": ml, "n_winners": len(w), "n_losers": len(lo), "text": text,
            "conf": "early" if early else "clear"}


def _mins(m):
    m = round(m)
    return f"{m} min" if m < 60 else f"{m // 60} h {m % 60} min"


def charges(trades, total_charges, detail=None, labels=None):
    gross = sum(t["gross"] for t in trades)
    eaten = [t for t in trades if t["gross"] > 0 and t["net"] <= 0]
    per_trade = total_charges / len(trades) if trades else 0
    share = round(100 * total_charges / gross) if gross > 0 else None
    text = (f"Charges took {inr(total_charges, False)}, {share}% of what you made before charges." if share is not None
            else f"Charges took {inr(total_charges, False)}, on top of a loss before charges.")
    text += f" An average trade has to make {inr(per_trade, False)} just to cover them."
    if eaten:
        text += f" {_plural(len(eaten), 'trade')} made money before charges but not after."
    parts = sorted(((k, v) for k, v in (detail or {}).items() if k not in ("other", "estimate") and v > 0),
                   key=lambda kv: -kv[1])
    if len(parts) >= 2 and total_charges > 0:
        (k1, v1), (k2, v2) = parts[:2]
        name = lambda k: (labels or {}).get(k, k)
        text += (f" Most of it is {name(k1).lower() if k1 != 'stt' else 'STT'} ({inr(v1, False)}) and "
                 f"{name(k2).lower() if k2 not in ('stt', 'gst') else name(k2)} ({inr(v2, False)}).")
    return {"total": round(total_charges, 2), "gross": round(gross, 2), "share_pct": share, "detail": detail or {},
            "per_trade": round(per_trade, 2), "eaten": len(eaten), "text": text, "trade_ids": [t["id"] for t in eaten]}


def best_day(days, total_net):
    if len(days) < 2:
        return None
    d = max(days, key=lambda d: d["pnl"])
    if d["pnl"] <= 0:
        return None
    without = round(total_net - d["pnl"], 2)
    share = round(100 * d["pnl"] / total_net) if total_net > 0 else None
    nice = date.fromisoformat(d["date"]).strftime("%a %-d %b")
    text = f"Your best day, {nice}, made {inr(d['pnl'])}"
    text += f", {share}% of your total." if share is not None and share <= 100 else "."
    text += f" Without it, your total would be {inr(without)}."
    return {"date": d["date"], "pnl": d["pnl"], "share_pct": share, "without": without, "text": text}


def with_rules(trades):
    kept = [t for t in trades if not t["broke"]]
    broke = [t for t in trades if t["broke"]]
    actual = round(sum(t["net"] for t in trades), 2)
    kept_net = round(sum(t["net"] for t in kept), 2)
    if not broke:
        text = "You kept every rule on every trade, so following them fully would change nothing."
    else:
        text = (f"Without the {_plural(len(broke), 'trade')} that broke a rule, your total would be {inr(kept_net)} "
                f"instead of {inr(actual)}.")
    return {"actual": actual, "with_rules": kept_net, "broke": len(broke), "broke_net": round(actual - kept_net, 2),
            "text": text, "trade_ids": [t["id"] for t in broke]}


# ---------------------------------------------------------------- habits and the headline

def rate_habits(patterns, trades):
    """Add evidence and the biggest-trade check to each habit (in place). Every habit is measured,
    whether or not you have a rule for it. Habits are fixed questions, like your rules in the rule audit,
    so each is judged on its own (|z| ≥ 1.96). The splits in breakdowns() are a search across many
    groups, so they need the stricter bar from strict_z()."""
    by_id = {t["id"]: t for t in trades}
    zcrit = Z_STRONG
    for p in patterns:
        hit = [by_id[i] for i in p["trade_ids"] if i in by_id]
        rest = [t for t in trades if t["id"] not in set(p["trade_ids"])]
        _, z = z_test(hit, rest)
        p["z"] = round(z, 2)
        p["conf"] = "early" if len(hit) < MIN_TRADES else ("strong" if abs(z) >= zcrit else "leaning")
        p.update(biggest(hit))
    return patterns


def main_habit(patterns):
    """The costliest habit with enough trades to judge: strong evidence first, then the biggest loss. Or None.
    A habit made only of losing trades (holding losers too long) always looks costly, so it is never picked."""
    judged = [p for p in patterns if p["count"] and p["pnl"] < 0 and p["conf"] != "early" and not p.get("loss_only")]
    return min(judged, key=lambda p: (p["conf"] != "strong", p["pnl"])) if judged else None


def headline(patterns):
    """The habit that cost the most, judged with evidence. A habit seen on fewer than 10 trades is never
    called your costliest; if that's all there is, the headline says it's too early."""
    costly = [p for p in patterns if p["count"] and p["pnl"] < 0 and not p.get("loss_only")]
    p = main_habit(patterns)
    if p:
        sure = "strong evidence" if p["conf"] == "strong" else "leaning, not proven yet"
        if p.get("label"):   # measured per entry, and only part of those trades' result
            text = (f"Your costliest habit is “{p['title'].lower()}”: {_counted(p)}. {p['label']}: {inr(p['pnl'])}{' (an estimate)' if p['estimate'] else ''}. "
                    f"They won {pct_or_dash(p['win_rate'])} against {pct_or_dash(p['others_win_rate'])} on your other entries ({sure}). "
                    f"Without {'the extra size' if p['estimate'] else 'them'} your total would be {'about ' if p['estimate'] else ''}{inr(p['pnl_without'])}.")
            return text + (f" Most of that is one of them ({inr(p['top_net'])})." if p.get("driven") else "")
        text = (f"Your costliest habit is “{p['title'].lower()}”: {_plural(p['count'], 'trade')} netting {inr(p['pnl'])}, "
                f"won {pct_or_dash(p['win_rate'])} against {pct_or_dash(p['others_win_rate'])} on your other trades ({sure}). "
                f"Without those trades your total would be {inr(p['pnl_without'])}.")
        if p.get("driven"):
            text += f" Most of that is one trade ({inr(p['top_net'])})."
        return text
    if costly:
        p = min(costly, key=lambda p: p["pnl"])
        return (f"No habit has clearly cost you yet. The biggest loss so far is “{p['title'].lower()}”, "
                f"but that's only {_counted(p)} ({inr(p['pnl'])}), too few to judge.")
    return None


def _counted(p):
    one, many = p.get("unit") or ("trade", "trades")
    return f"{p['count']} {one if p['count'] == 1 else many}"


def pct_or_dash(x):
    return "–" if x is None else f"{x:g}%"


# ---------------------------------------------------------------- drawdown

def drawdown(days):
    """The largest fall from a peak in your running net P&L, and where you are now.

    Uses each day's closing total (net after charges, booked on the exit date), starting from ₹0
    before your first trade. Rupees only: the app doesn't know your trading capital.
    """
    if not days:
        return None
    run, peak, peak_date, peak_i = 0.0, 0.0, None, -1   # None / -1 = before your first trade
    best = None
    totals = []
    for i, d in enumerate(days):
        run += d["pnl"]
        totals.append(run)
        if run > peak:
            peak, peak_date, peak_i = run, d["date"], i
        fall = peak - run
        if fall > 0.005 and (best is None or fall > best["amount"] + 1e-9):
            best = {"amount": round(fall, 2), "peak": round(peak, 2), "peak_date": peak_date, "peak_i": peak_i,
                    "low": round(run, 2), "low_date": d["date"], "low_i": i}
    if best:
        rec = next((j for j in range(best["low_i"] + 1, len(days)) if totals[j] >= best["peak"] - 0.005), None)
        best.update(recovered=rec is not None, recovered_date=days[rec]["date"] if rec is not None else None,
                    recovered_i=rec, days_to_recover=(rec - best["low_i"]) if rec is not None else None,
                    days_in=best["low_i"] - best["peak_i"])
    current = {"amount": round(max(0.0, peak - run), 2), "peak": round(peak, 2), "peak_date": peak_date,
               "days_since_peak": len(days) - 1 - peak_i, "at_peak": peak - run <= 0.005, "total": round(run, 2)}
    return {"largest": best, "current": current, "days": len(days)}


# ---------------------------------------------------------------- data checks

def odd_times(trades):
    """Trades whose broker file records an entry or exit outside the 09:15–15:30 session.
    These are worth checking against your contract note; the app doesn't change them."""
    out = []
    for t in trades:
        if not t["time_known"] or t.get("expired"):
            continue
        for when, ts in (("entry", t["entry"]), ("exit", t["exit"])):
            m = _minutes(ts)
            if m < 9 * 60 + 15 or m > 15 * 60 + 30:
                out.append({"id": t["id"], "when": when, "time": ts, "name": t["name"], "net": t["net"]})
    return out


def build(report):
    """Everything for the "Where your results come from" section. `report` is journal.analyze's output."""
    trades, s = report["trades"], report["summary"]
    return {
        "breakdowns": breakdowns(trades, habit_seeds(report["patterns"])),
        "splits_checked": tests_in(breakdowns(trades)),
        "mood": mood_breakdown(trades),
        "morning_mood": morning_mood(trades, report.get("checkins") or {}),
        "self_rating": self_rating(report["days"], report.get("checkins") or {}),
        "size_after_loss": size_after_loss(trades),
        "holding": holding(trades),
        "charges": charges(trades, s["total_charges"], s.get("charges_detail"), report.get("charge_labels")) if trades else None,
        "best_day": best_day(report["days"], s["pnl"]),
        "with_rules": with_rules(trades) if trades else None,
        "odd_times": odd_times(trades),
        "drawdown": drawdown(report["days"]),
    }
