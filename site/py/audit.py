"""Rule audit and discipline score. Pure calculations: no files, no network, no page code.

The discipline score checks whether you FOLLOW your plan. The rule audit checks whether
the plan itself is right, rule by rule, in rupees, with honest confidence. All wording
describes past trades; none of it recommends a trade.
"""
from __future__ import annotations

import math

from journal import inr

MIN_TRADES = 10            # below this a rule is "too early to judge"
FIRM_TRADES = 30           # the evidence meter is full at this many blocked trades
Z_STRONG = 1.96            # 95% two-sided
LIMIT_WHAT_IFS = [2, 3, 4, 5, 6, 8]
CONF_ORDER = {"strong": 0, "leaning": 1, "early": 2}


def _plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def _wins(trips):
    return sum(1 for t in trips if t["net"] > 0)


def z_test(blocked, rest):
    """Two-proportion z-test on win rate, blocked trades vs the rest.

    Returns (level, z). Fewer than 10 blocked trades (or nothing to compare with) is "early".
    """
    if len(blocked) < MIN_TRADES or not rest:
        return "early", 0.0
    n1, n2 = len(blocked), len(rest)
    p1, p2 = _wins(blocked) / n1, _wins(rest) / n2
    p = (p1 * n1 + p2 * n2) / (n1 + n2)
    se = math.sqrt(p * (1 - p) * (1 / n1 + 1 / n2))
    z = (p1 - p2) / se if se else 0.0
    return ("strong" if abs(z) >= Z_STRONG else "leaning"), z


def limit_what_ifs(trips, limits=LIMIT_WHAT_IFS):
    """For each possible trade limit L: how many trips were trade number > L that day, and what they netted."""
    return [{"limit": L, "n": len(b), "net": round(sum(t["net"] for t in b), 2)}
            for L in limits for b in [[t for t in trips if t["nth"] > L]]]


def suggested_limit(alts, current):
    """Smallest limit above the current one whose blocked trades netted ₹0 or less."""
    for a in alts:
        if a["limit"] > current and a["net"] <= 0:
            return a
    return None


def _one(rule_id, name, setting, on, trips, pick):
    blocked = [t for t in trips if pick(t)]
    rest = [t for t in trips if not pick(t)]
    net = sum(t["net"] for t in blocked)
    best = max((t["net"] for t in blocked), default=0.0)
    worst = min((t["net"] for t in blocked), default=0.0)
    level, z = z_test(blocked, rest)
    many = len(blocked) > 1
    return {
        "id": rule_id, "name": name, "setting": setting, "on": on, "n": len(blocked),
        "days": len({t["in_date"] for t in blocked}), "net": round(net, 2), "saved": round(-net, 2),
        "win_rate": round(100 * _wins(blocked) / len(blocked)) if blocked else 0,
        "base_win": round(100 * _wins(rest) / len(rest)) if rest else 0,
        "best": round(best, 2), "worst": round(worst, 2),
        "without_best": round(net - best, 2) if many else 0.0,
        "without_worst": round(net - worst, 2) if many else 0.0,
        "conf": level, "z": round(z, 2), "trade_ids": [t["id"] for t in blocked],
    }


def _coach(a, rules):
    """Descriptive coach copy for one rule. Never recommends a trade."""
    blocks = "blocks" if a["on"] else "would block"
    if a["conf"] == "early":
        return [f"Only {_plural(a['n'], 'trade')} so far. I'll judge this rule once there are {MIN_TRADES}."]
    if a["verdict"] == "neutral":
        return ["The trades it " + blocks + " broke even, so it hasn't made a difference in rupees yet."]
    lines = []
    if a["verdict"] == "protects":
        if a["conf"] == "strong":
            line = (f"The trades it {blocks} won {a['win_rate']}% against {a['base_win']}% for the rest. "
                    + ("This rule is doing its job. Keep it." if a["on"] else "This one is worth turning on."))
            if a["n"] > 1 and a["without_worst"] < 0:
                line += " It still holds without the worst trade."
            lines.append(line)
        else:
            lines.append("Leaning helpful, but not proven yet. "
                         + ("Keep it while the evidence builds." if a["on"] else "Worth watching while the evidence builds."))
        return lines
    # costs
    if a["n"] > 1 and abs(a["without_best"]) < 0.25 * abs(a["net"]):
        lines.append(f"Most of that is one trade ({inr(a['best'])}). "
                     f"Without it, these trades made {inr(a['without_best'])}.")
    if a["id"] == "limit" and a.get("suggestion"):
        s = a["suggestion"]
        lines.append(f"A limit of {s['limit']} would only block trades that netted {inr(s['net'])}."
                     if s["n"] else f"A limit of {s['limit']} wouldn't have blocked any of your trades.")
    if a["conf"] == "strong":
        lines.append("The evidence says this rule is costing you. Consider loosening it." if a["on"]
                     else "The evidence says this rule would have cost you. Leaving it off looks right.")
    else:
        lines.append("Not proven either way, so " + ("keep it for now." if a["on"] else "leave it as it is for now.")
                     + " I'll flag it again at 30 trades.")
    return lines


def rule_audit(trips, rules):
    """One entry per rule: what the trades it blocks (or would block) made, and how sure we can be.

    trips: list of dicts with net, nth, in_date, id, over_limit, after_stop, revenge, expiry_day.
    rules: max_trades, daily_loss, cool_off, no_expiry.
    """
    out = [
        _one("limit", "Trade limit", f"{rules['max_trades']} trades a day", bool(rules["max_trades"]),
             trips, lambda t: t["over_limit"]),
        _one("stop", "Daily loss stop", f"Stop at {inr(-rules['daily_loss'])}", bool(rules["daily_loss"]),
             trips, lambda t: t["after_stop"]),
        _one("cool", "Cool-off after a loss", f"{rules['cool_off']:g} min", True,
             trips, lambda t: t["revenge"]),
        _one("expiry", "Avoid expiry-day trades", "No trades in contracts expiring that day", bool(rules["no_expiry"]),
             trips, lambda t: t["expiry_day"]),
    ]
    alts = limit_what_ifs(trips)
    for a in out:
        a["verdict"] = "protects" if a["net"] < 0 else "costs" if a["net"] > 0 else "neutral"
        if a["id"] == "limit":
            a["alts"] = alts
            a["suggestion"] = suggested_limit(alts, rules["max_trades"])
            # The bar chart always includes the current limit, even when it isn't one of the standard what-ifs.
            cur = rules["max_trades"]
            a["bars"] = alts if cur in LIMIT_WHAT_IFS or cur < 1 else limit_what_ifs(trips, sorted(set(LIMIT_WHAT_IFS) | {cur}))
        prefix = "" if a["on"] else "Would have "
        word = {"protects": "protected you", "costs": "cost you", "neutral": "made no difference"}[a["verdict"]]
        a["headline"] = (prefix + word).capitalize() if not a["on"] else word.capitalize()
        a["amount"] = abs(a["net"])
        a["robustness"] = None
        if a["n"] > 1 and a["verdict"] == "protects":
            a["robustness"] = {"which": "worst", "trade_net": a["worst"], "value": a["without_worst"],
                               "text": f"Without its worst trade ({inr(a['worst'])}): "
                                       + (f"still protected {inr(-a['without_worst'], False)}" if a["without_worst"] < 0
                                          else f"would have cost {inr(a['without_worst'], False)}")}
        elif a["n"] > 1 and a["verdict"] == "costs":
            a["robustness"] = {"which": "best", "trade_net": a["best"], "value": a["without_best"],
                               "text": f"Without its best trade ({inr(a['best'])}): {inr(a['without_best'])}"}
        a["evidence"] = {"n": a["n"], "of": FIRM_TRADES, "fill": min(a["n"], FIRM_TRADES) / FIRM_TRADES,
                         "text": (f"{a['n']} of {FIRM_TRADES} trades for a firm verdict" if a["n"] < FIRM_TRADES
                                  else f"{a['n']} trades, enough for a firm verdict")
                                 + (", already significant on win rate" if a["conf"] == "strong" else "")}
        a["coach"] = _coach(a, rules)
        a["action"] = None
        if a["id"] == "expiry" and not a["on"] and a["verdict"] == "protects":
            a["action"] = {"label": "Turn this rule on", "settings": {"no_expiry": True}}
        if a["id"] == "limit" and a["verdict"] == "costs" and a.get("suggestion"):
            L = a["suggestion"]["limit"]
            a["action"] = {"label": f"Try a limit of {L}", "settings": {"max_trades_per_day": L}}
    out.sort(key=lambda a: (CONF_ORDER[a["conf"]], -abs(a["net"])))
    return out


def discipline(trips):
    """Sticking to your own plan, not profit: 60% weight on trips that kept every rule, 40% on clean days.

    A day counts once it has a trip closing on it; it is clean if no trip entered that day broke a rule.
    """
    days = sorted({t["out_date"] for t in trips})
    broke_days = {t["in_date"] for t in trips if t["broke"]}
    clean_flags = [d not in broke_days for d in days]
    clean_trades = sum(1 for t in trips if not t["broke"])
    clean_days = sum(clean_flags)
    score = round(100 * (0.6 * clean_trades / len(trips) + 0.4 * clean_days / len(days))) if trips else 0
    best = run = 0
    for c in clean_flags:
        run = run + 1 if c else 0
        best = max(best, run)
    cur = 0
    for c in reversed(clean_flags):
        if not c:
            break
        cur += 1
    return {"score": score, "clean_trades": clean_trades, "total_trades": len(trips), "clean_days": clean_days,
            "total_days": len(days), "current_streak": cur, "best_streak": best}


# ---------------------------------------------------------------- levels and milestones (discipline only)

LEVELS = [(0, "Rookie"), (50, "Steady"), (70, "Disciplined"), (85, "Elite")]


def level(score):
    """A name for the discipline score, and how far it is to the next one. Rewards keeping
    your rules only: never profit, and never trading more."""
    idx = max(i for i, (lo, _) in enumerate(LEVELS) if score >= lo)
    nxt = LEVELS[idx + 1] if idx + 1 < len(LEVELS) else None
    return {"name": LEVELS[idx][1], "next": nxt[1] if nxt else None, "points_to_next": (nxt[0] - score) if nxt else 0,
            "index": idx, "levels": [n for _, n in LEVELS]}


def _week(d):
    from datetime import date, timedelta
    x = date.fromisoformat(d)
    return (x - timedelta(days=x.weekday())).isoformat()


def milestones(trips, disc):
    """Six milestones for sticking to your plan. Each has got (bool), a note and progress (0-1)."""
    days = sorted({t["out_date"] for t in trips})
    broke_days = {t["in_date"] for t in trips if t["broke"]}
    clean = {d: d not in broke_days for d in days}
    weeks, months = {}, {}
    for t in trips:
        weeks.setdefault(_week(t["out_date"]), []).append(t)
    for d in days:
        months.setdefault(d[:7], []).append(clean[d])
    clean_weeks = sum(1 for ts in weeks.values() if not any(t["broke"] for t in ts))
    expiry_free = sum(1 for ts in weeks.values() if len(ts) >= 3 and not any(t["expiry_day"] for t in ts))
    clean_months = sum(1 for v in months.values() if len(v) >= 5 and all(v))
    best, score = disc["best_streak"], disc["score"]
    plural = lambda n, w: f"{n} {w}" + ("" if n == 1 else "s")
    return [
        {"id": "streak5", "name": "5-day streak", "got": best >= 5, "progress": min(1, best / 5),
         "note": f"Best run: {plural(best, 'clean day')}"},
        {"id": "clean_week", "name": "Clean week", "got": clean_weeks > 0, "progress": 1 if clean_weeks else 0,
         "note": f"{plural(clean_weeks, 'week')} with no rule breaks" if clean_weeks else "A week with no rule breaks"},
        {"id": "expiry_free", "name": "Expiry-free week", "got": expiry_free > 0, "progress": 1 if expiry_free else 0,
         "note": f"{plural(expiry_free, 'week')} of 3+ trades, none on expiry day" if expiry_free
         else "A week of 3+ trades, none on expiry day"},
        {"id": "streak30", "name": "30-day streak", "got": best >= 30, "progress": min(1, best / 30),
         "note": "Earned" if best >= 30 else f"{30 - best} more than your best run"},
        {"id": "clean_month", "name": "Clean month", "got": clean_months > 0, "progress": 1 if clean_months else 0,
         "note": f"{plural(clean_months, 'month')} with no rule breaks" if clean_months
         else "A month of 5+ trading days, no rule breaks"},
        {"id": "score90", "name": "Score 90+", "got": score >= 90, "progress": min(1, score / 90),
         "note": "Earned" if score >= 90 else f"Now {score}"},
    ]
