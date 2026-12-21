"""Creates a made-up F&O tradebook (sample_tradebook.csv) for testing the dashboard.

The data is fake, but it deliberately contains the habits the dashboard looks for:
busy days, quick re-entries after a loss, options carried into expiry day, and
trading after a bad start to the day. Running this again always gives the same file.
"""
import csv
import os
import random
from datetime import date, datetime, timedelta

random.seed(42)
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(HERE, "site", "py", "sample", "sample_tradebook.csv")

NIFTY_LOT = 65
BANKNIFTY_LOT = 30
START = date(2026, 11, 9)   # a Monday
WEEKS = 4

rows = []
trade_num = [41800000]


def next_tuesday(d):
    return d + timedelta(days=(1 - d.weekday()) % 7)


def fill(ts, company, inst, strike, expiry, side, qty, price, segment="NSE_FO"):
    trade_num[0] += random.randint(3, 900)
    price = max(0.05, round(price * 20) / 20)
    rows.append({
        "Date": ts.strftime("%d-%m-%Y"),
        "Company": company,
        "Amount": f"{qty * price:.2f}",
        "Exchange": "NSE",
        "Segment": segment,
        "Instrument Type": inst,
        "Strike Price": f"{strike:.0f}" if strike else "",
        "Expiry": expiry.strftime("%d-%m-%Y") if expiry else "",
        "Trade Num": str(trade_num[0]),
        "Trade Time": ts.strftime("%H:%M:%S"),
        "Side": side,
        "Quantity": str(qty),
        "Price": f"{price:.2f}",
    })


def option_trade(entry_ts, exit_ts, spot, expiry, edge, split_exit=False):
    """Buy a NIFTY option and sell it later. `edge` shifts the average outcome."""
    strike = round(spot / 50) * 50 + random.choice([-100, -50, 0, 50, 100])
    cp = random.choice(["CE", "PE"])
    qty = NIFTY_LOT * random.choice([1, 1, 2, 2, 3])
    entry = random.uniform(70, 190)
    move = random.gauss(edge, 14)
    exit_ = max(0.5, entry + move)
    name = f"NIFTY {strike} {cp}"
    fill(entry_ts, name, "OPTIDX", strike, expiry, "Buy", qty, entry)
    if split_exit and qty >= 2 * NIFTY_LOT:
        half = (qty // NIFTY_LOT // 2) * NIFTY_LOT
        mid = entry_ts + (exit_ts - entry_ts) / 2
        fill(mid, name, "OPTIDX", strike, expiry, "Sell", half, entry + move * 0.6)
        fill(exit_ts, name, "OPTIDX", strike, expiry, "Sell", qty - half, exit_)
    else:
        fill(exit_ts, name, "OPTIDX", strike, expiry, "Sell", qty, exit_)
    return (exit_ - entry) * qty


def equity_trade(entry_ts, exit_ts, edge):
    sym, px = random.choice([("RELIANCE", 1480), ("HDFCBANK", 1010), ("INFY", 1620), ("TCS", 3150)])
    qty = random.choice([25, 40, 50, 75])
    entry = px * random.uniform(0.98, 1.02)
    move = random.gauss(edge / 10, 6)
    if random.random() < 0.35:   # short sell first, buy back later
        fill(entry_ts, sym, "EQ", None, None, "Sell", qty, entry, "NSE_EQ")
        fill(exit_ts, sym, "EQ", None, None, "Buy", qty, entry - move, "NSE_EQ")
    else:
        fill(entry_ts, sym, "EQ", None, None, "Buy", qty, entry, "NSE_EQ")
        fill(exit_ts, sym, "EQ", None, None, "Sell", qty, entry + move, "NSE_EQ")
    return move * qty


def futures_trade(entry_ts, exit_ts, edge):
    expiry = date(2026, 11, 24) if entry_ts.date() <= date(2026, 11, 24) else date(2026, 12, 29)
    entry = random.uniform(58800, 59600)
    move = random.gauss(edge * 4, 90)
    qty = BANKNIFTY_LOT
    fill(entry_ts, "BANKNIFTY FUT", "FUTIDX", None, expiry, "Buy", qty, entry)
    fill(exit_ts, "BANKNIFTY FUT", "FUTIDX", None, expiry, "Sell", qty, entry + move)
    return move * qty


spot = 26050.0
# Days on which an option bought late on Monday is carried into Tuesday's expiry.
carry_days = {date(2026, 11, 16), date(2026, 11, 23), date(2026, 11, 30)}
busy_days = {date(2026, 11, 11), date(2026, 11, 19), date(2026, 11, 25), date(2026, 12, 2), date(2026, 12, 4)}

for w in range(WEEKS):
    for d_off in range(5):
        day = START + timedelta(days=7 * w + d_off)
        spot += random.gauss(0, 90)
        expiry = next_tuesday(day)
        target = random.randint(8, 11) if day in busy_days else random.choice([2, 3, 3, 4, 4, 5])
        t = datetime.combine(day, datetime.min.time()).replace(hour=9, minute=random.randint(17, 35))
        day_pnl, n, last_loss = 0.0, 0, False
        while n < target and t.hour < 15:
            revenge = last_loss and random.random() < 0.6
            if revenge:
                t += timedelta(minutes=random.randint(2, 11))
            elif n:
                t += timedelta(minutes=random.randint(18, 55))
            if t.hour >= 15:
                break
            edge = 2.5
            if revenge:
                edge = -7
            if n >= 5:
                edge -= 4
            if day_pnl < -6000:
                edge -= 3
            hold = timedelta(minutes=random.randint(3, 38), seconds=random.randint(0, 59))
            exit_ts = min(t + hold, t.replace(hour=15, minute=24))
            kind = random.random()
            if kind < 0.8:
                pnl = option_trade(t, exit_ts, spot, expiry, edge, split_exit=random.random() < 0.2)
            elif kind < 0.92:
                pnl = equity_trade(t, exit_ts, edge)
            else:
                pnl = futures_trade(t, exit_ts, edge)
            day_pnl += pnl
            last_loss = pnl < 0
            n += 1
            t = exit_ts
        if day in carry_days:
            # Buy a NIFTY option at 15:08 on Monday that expires on Tuesday.
            exp = day + timedelta(days=1)
            strike = round(spot / 50) * 50 + 150
            name = f"NIFTY {strike} CE"
            qty = NIFTY_LOT * 2
            entry_ts = datetime.combine(day, datetime.min.time()).replace(hour=15, minute=8, second=12)
            fill(entry_ts, name, "OPTIDX", strike, exp, "Buy", qty, random.uniform(38, 55))
            if day != date(2026, 11, 23):
                exit_ts = datetime.combine(exp, datetime.min.time()).replace(hour=15, minute=21, second=40)
                fill(exit_ts, name, "OPTIDX", strike, exp, "Sell", qty, random.uniform(1.5, 6))
            # On 23 Nov the option is never sold, so it expires worthless on 24 Nov.

rows.sort(key=lambda r: (datetime.strptime(r["Date"], "%d-%m-%Y"), r["Trade Time"]))
with open(OUT, "w", newline="") as f:
    w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
    w.writeheader()
    w.writerows(rows)
print(f"Wrote {len(rows)} fills to {OUT}")
