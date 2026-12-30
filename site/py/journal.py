"""The analysis engine: reads a tradebook, pairs fills into round trips, charges them,
tags each trip against your rules and works out P&L and habits.

This file only reads and calculates. It has no connection to any broker and
cannot place, change or cancel orders.
"""
from __future__ import annotations

import csv
import io
import re
import zipfile
import xml.etree.ElementTree as ET
from collections import defaultdict, deque
from datetime import date, datetime, time, timedelta

import strategies

# ---------------------------------------------------------------- reading the file

# Different brokers name their columns differently. Each field lists the names we accept
# (lower-case, spaces and punctuation removed).
ALIASES = {
    "date": ["tradedate", "date", "orderdate", "transactiondate"],
    "time": ["tradetime", "time", "ordertime", "executiontime", "orderexecutiontime"],
    "datetime": ["tradedatetime", "executiontimestamp", "timestamp", "datetime"],
    "trade_no": ["tradeno", "tradeid", "tradenum", "tradenumber"],
    "symbol": ["symbol", "tradingsymbol", "underlying", "company", "scripname", "scrip", "instrumentname",
               "instrument", "stock", "contract", "securityname"],
    "side": ["side", "buysell", "bs", "tradetype", "transactiontype", "buyorsell", "action", "type"],
    "qty": ["quantity", "qty", "tradedquantity", "tradedqty", "filledqty", "filledquantity"],
    "price": ["price", "rate", "tradeprice", "tradedprice", "avgprice", "averageprice", "executionprice"],
    "expiry": ["expiry", "expirydate", "expdate"],
    "strike": ["strikeprice", "strike"],
    "opttype": ["optiontype", "opttype", "callput", "optype"],
    "insttype": ["instrumenttype", "insttype"],
}
REQUIRED = ["symbol", "qty", "price"]   # buy/sell can also come from the sign of the quantity

DATE_FORMATS = ["%d-%m-%Y", "%Y-%m-%d", "%d/%m/%Y", "%d-%b-%Y", "%d %b %Y", "%Y/%m/%d",
                "%d-%m-%y", "%d/%m/%y", "%d-%b-%y", "%d %b %y", "%b %d, %Y", "%d.%m.%Y", "%d-%B-%Y", "%d %B %Y"]
TIME_FORMATS = ["%H:%M:%S", "%H:%M", "%I:%M:%S %p", "%I:%M %p", "%H:%M:%S.%f"]
EXCEL_EPOCH = date(1899, 12, 30)


class TradebookError(Exception):
    """A problem with the uploaded file, explained in plain language."""


def _norm(h: str) -> str:
    return re.sub(r"[^a-z0-9]", "", (h or "").lower())


def _excel_serial(s: str):
    """Excel stores dates as day numbers (46000 = 9 Dec 2025) and times as fractions of a day."""
    if re.fullmatch(r"\d+(\.\d+)?", s or ""):
        return float(s)
    return None


def _parse_date(s: str):
    s = (s or "").strip()
    v = _excel_serial(s)
    if v is not None and 20000 < v < 80000:
        return EXCEL_EPOCH + timedelta(days=int(v))
    for cand in (s, s[:10], s[:11].strip()):
        for fmt in DATE_FORMATS:
            try:
                return datetime.strptime(cand, fmt).date()
            except ValueError:
                pass
    return None


def _parse_time(s: str):
    s = (s or "").strip()
    v = _excel_serial(s)
    if v is not None and v < 1:
        secs = int(round(v * 86400)) % 86400
        return time(secs // 3600, secs % 3600 // 60, secs % 60)
    for fmt in TIME_FORMATS:
        try:
            return datetime.strptime(s, fmt).time()
        except ValueError:
            pass
    m = re.search(r"(\d{1,2}):(\d{2})(?::(\d{2}))?", s)   # e.g. "09:24:00 IST"
    if m:
        return time(int(m.group(1)), int(m.group(2)), int(m.group(3) or 0))
    return None


def _parse_datetime(s: str):
    s = (s or "").strip()
    v = _excel_serial(s)
    if v is not None and 20000 < v < 80000:
        return datetime.combine(EXCEL_EPOCH, time()) + timedelta(seconds=round(v * 86400))
    try:
        return datetime.fromisoformat(s.replace("Z", "")).replace(tzinfo=None)
    except ValueError:
        pass
    for sep in (" ", "T"):
        if sep in s:
            d, _, t = s.partition(sep)
            dd, tt = _parse_date(d), _parse_time(t)
            if dd and tt:
                return datetime.combine(dd, tt)
    return None


def _num(s) -> float:
    s = re.sub(r"[^0-9.\-]", "", str(s or ""))
    try:
        return float(s)
    except ValueError:
        return 0.0


def read_xlsx(data: bytes):
    """Read the first sheet of an Excel file into rows of text, using only Python's built-ins."""
    m = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
    r_ns = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"
    try:
        z = zipfile.ZipFile(io.BytesIO(data))
        shared = []
        if "xl/sharedStrings.xml" in z.namelist():
            for si in ET.fromstring(z.read("xl/sharedStrings.xml")).iter(m + "si"):
                shared.append("".join(t.text or "" for t in si.iter(m + "t")))
        wb = ET.fromstring(z.read("xl/workbook.xml"))
        rid = next(wb.iter(m + "sheet")).get(r_ns + "id")
        rels = ET.fromstring(z.read("xl/_rels/workbook.xml.rels"))
        target = next(r.get("Target") for r in rels if r.get("Id") == rid)
        path = target.lstrip("/") if target.startswith("/") else "xl/" + target
        sheet = ET.fromstring(z.read(path))
    except (zipfile.BadZipFile, KeyError, StopIteration, ET.ParseError):
        raise TradebookError("I couldn't open that Excel file. Try saving it as CSV and uploading that.") from None

    def col_index(ref):
        n = 0
        for ch in re.match(r"[A-Z]+", ref).group(0):
            n = n * 26 + ord(ch) - 64
        return n - 1

    rows = []
    for row in sheet.iter(m + "row"):
        cells = {}
        for c in row.iter(m + "c"):
            t, v = c.get("t"), c.find(m + "v")
            if t == "s" and v is not None:
                val = shared[int(v.text)]
            elif t == "inlineStr":
                val = "".join(x.text or "" for x in c.iter(m + "t"))
            else:
                val = v.text if v is not None and v.text else ""
            cells[col_index(c.get("r"))] = val
        rows.append([cells.get(i, "") for i in range(max(cells) + 1)] if cells else [])
    return rows


def parse_tradebook_bytes(data: bytes):
    """Accepts a CSV or an Excel (.xlsx) tradebook."""
    if data[:2] == b"PK":
        return parse_rows(read_xlsx(data))
    return parse_tradebook(data.decode("utf-8-sig", errors="replace"))


def parse_tradebook(text: str):
    """Turn CSV text into a list of fills (one row per buy or sell)."""
    return parse_rows(list(csv.reader(io.StringIO(text.lstrip("﻿")))))


def parse_rows(rows):
    if not rows:
        raise TradebookError("The file is empty.")

    # Some broker exports have a few lines of account details before the real header row.
    header_idx, colmap = None, {}
    for i, row in enumerate(rows[:40]):
        norm = [_norm(c) for c in row]
        found = {}
        for field, names in ALIASES.items():
            for name in names:
                if name in norm and norm.index(name) not in found.values():
                    found[field] = norm.index(name)
                    break
        if all(f in found for f in REQUIRED) and ("date" in found or "datetime" in found):
            header_idx, colmap = i, found
            break
    if header_idx is None:
        txt = " ".join(" ".join(r) for r in rows[:12]).lower()
        if "ledger" in txt:
            raise TradebookError("This looks like a financial ledger. Upload the tradebook (your list of trades) instead.")
        first = ", ".join(c for c in rows[0] if c)[:300]
        raise TradebookError(
            "I couldn't find the columns I need (date, time, symbol, buy/sell side, quantity, price). "
            f"The first row of your file is: {first}")
    if "time" not in colmap and "datetime" not in colmap:
        raise TradebookError("This file has dates but no trade times. Times are needed to spot "
                             "patterns like trading soon after a loss. Please export the tradebook with trade times.")

    def get(row, field):
        idx = colmap.get(field)
        return str(row[idx]).strip() if idx is not None and idx < len(row) else ""

    fills, skipped, seen = [], 0, set()
    for seq, row in enumerate(rows[header_idx + 1:]):
        cells = [str(c).strip() for c in row if str(c).strip()]
        if len(cells) < 3 or re.match(r"(grand\s*)?totals?\b", cells[0], re.I):
            continue   # blank lines, account-name lines and totals rows aren't trades
        ts = None
        if "datetime" in colmap:
            ts = _parse_datetime(get(row, "datetime"))
        if ts is None and "date" in colmap:
            d = _parse_date(get(row, "date"))
            t = _parse_time(get(row, "time")) if "time" in colmap else None
            if d is None and t is None:
                ts = _parse_datetime(get(row, "time"))   # the "time" column sometimes holds date and time
            elif d and t:
                ts = datetime.combine(d, t)
        raw_qty = _num(get(row, "qty"))
        side_raw = get(row, "side").upper()
        side = "BUY" if side_raw.startswith("B") else "SELL" if side_raw.startswith("S") else None
        if side is None and "side" not in colmap and raw_qty:
            side = "SELL" if raw_qty < 0 else "BUY"   # e.g. trade confirmations: sells have a negative quantity
        qty = abs(int(round(raw_qty)))
        price = _num(get(row, "price"))
        symbol = get(row, "symbol")
        if ts is None or side is None or qty == 0 or not symbol:
            skipped += 1
            continue
        tno = get(row, "trade_no")
        if tno:   # the same fill listed twice (some exports repeat rows) is counted once
            k = (tno, ts, side, qty, price)
            if k in seen:
                continue
            seen.add(k)

        expiry = _parse_date(get(row, "expiry"))
        strike = get(row, "strike")
        strike = f"{_num(strike):g}" if strike and _num(strike) else ""
        opttype = get(row, "opttype").upper()
        opttype = {"CALL": "CE", "PUT": "PE", "C": "CE", "P": "PE"}.get(opttype, opttype)
        insttype = get(row, "insttype").upper()
        sym_up = symbol.upper()
        is_option = (opttype in ("CE", "PE") or insttype.startswith("OPT")
                     or bool(re.search(r"\d ?(CE|PE)$", sym_up)))
        is_future = not is_option and (insttype.startswith("FUT") or bool(re.search(r"FUT$", sym_up)))

        name = symbol
        if strike and strike not in name:
            name += f" {strike}"
        if opttype in ("CE", "PE") and not re.search(r"(CE|PE)\b", name.upper()):
            name += f" {opttype}"
        key = name + (f"|{expiry.isoformat()}" if expiry else "")
        label = name + (f" ({expiry.strftime('%d %b')})" if expiry and (is_option or is_future) else "")
        fills.append({"seq": seq, "ts": ts, "key": key, "name": label, "side": side, "qty": qty,
                      "price": price, "expiry": expiry, "is_option": is_option, "is_future": is_future,
                      "time_known": True, "trade_no": tno})

    if not fills:
        raise TradebookError("I found the right columns, but no rows I could read. Check that the "
                             "date, side (Buy/Sell), quantity and price columns are filled in.")
    return fills, skipped


def parse_ledger_bytes(data: bytes):
    """Read a broker financial ledger (CSV or Excel) and return the net F&O obligation per
    trade date: {"2026-01-15": 250.00, ...}. Credit is positive, debit negative.

    The obligation is the day's trading cash flow after all charges, so the day's exact
    charges = (sell value - buy value) - obligation.
    """
    if data[:2] == b"PK":
        rows = read_xlsx(data)
    else:
        rows = list(csv.reader(io.StringIO(data.decode("utf-8-sig", errors="replace"))))
    header, cols = None, {}
    for i, row in enumerate(rows[:30]):
        cells = [str(c).strip() for c in row]
        n = next((j for j, c in enumerate(cells) if re.search(r"narration|particulars|description", c, re.I)), None)
        if n is not None:
            find = lambda rx: next((j for j, c in enumerate(cells) if re.search(rx, c, re.I)), None)
            header = i
            cols = {"n": n, "td": find(r"trade\s*date"), "d": find(r"^date$"), "dr": find(r"debit"), "cr": find(r"credit")}
            break
    if header is None or cols["dr"] is None or cols["cr"] is None:
        raise TradebookError("That doesn't look like a financial ledger: I need Narration, Debit and Credit columns.")
    out = {}
    for row in rows[header + 1:]:
        cell = lambda j: str(row[j]).strip() if j is not None and j < len(row) else ""
        if not re.search(r"derivative|f&o|fno", cell(cols["n"]), re.I):
            continue
        d = _parse_date(cell(cols["td"] if cols["td"] is not None else cols["d"]))
        if d:
            out[d.isoformat()] = out.get(d.isoformat(), 0.0) + _num(cell(cols["cr"])) - _num(cell(cols["dr"]))
    if not out:
        raise TradebookError("I read the ledger but found no F&O (derivative) obligation lines in it.")
    return out


# ---------------------------------------------------------------- round trips and charges

# Typical charges for index and stock options at a flat-fee broker. Brokerage differs between brokers and
# the statutory rates change now and then, so each visitor should check them in Settings.
DEFAULT_RATES = {
    "brokerage_per_order": 20.0,   # ₹ for each buy or sell
    "stt_sell_pct": 0.15,          # securities transaction tax, % of what you sell
    "txn_pct": 0.03503,            # exchange transaction charges, % of what you buy and sell
    "gst_pct": 18.0,               # GST, % of brokerage + transaction charges
    "sebi_per_crore": 10.0,        # SEBI fee, ₹ per crore bought and sold
    "stamp_buy_pct": 0.003,        # stamp duty, % of what you buy
}
CHARGE_PARTS = {"brokerage": "Brokerage", "stt": "STT", "transaction": "Exchange transaction charges", "gst": "GST",
                "sebi": "SEBI fee", "stamp": "Stamp duty", "other": "Rounding and other", "estimate": "Estimate"}


def exchange_of(key):
    """SENSEX and BANKEX options trade on BSE; the rest on NSE. Charges are billed per exchange."""
    return "BSE" if re.match(r"(SENSEX|BANKEX)\b", key) else "NSE"


def charge_parts(orders, buy_value, sell_value, rates):
    """One day's charges on one exchange, item by item, from your broker's rates.
    STT and stamp duty are billed in whole rupees, as on contract notes."""
    r = {**DEFAULT_RATES, **(rates or {})}
    turnover = buy_value + sell_value
    brokerage = orders * r["brokerage_per_order"]
    transaction = turnover * r["txn_pct"] / 100
    return {"brokerage": brokerage, "stt": float(round(sell_value * r["stt_sell_pct"] / 100)), "transaction": transaction,
            "gst": (brokerage + transaction) * r["gst_pct"] / 100, "sebi": turnover * r["sebi_per_crore"] / 1e7,
            "stamp": float(round(buy_value * r["stamp_buy_pct"] / 100))}


def _day_parts(per_exchange, rates):
    """Add up charge items over the exchanges traded that day."""
    out = defaultdict(float)
    for orders, buy, sell in per_exchange.values():
        for k, v in charge_parts(orders, buy, sell, rates).items():
            out[k] += v
    return dict(out)


SAME_ENTRY = timedelta(seconds=60)   # trade files don't say which fills were one order, so fills this close together are one entry


def _entry(entries, run, lots, f, q):
    """The entry this fill belongs to: one decision to buy (or sell first), however many fills it took.

    `run` holds the entries of the position that is open now. Fills join an entry when they came within 60 seconds
    of its first fill. Fills in the same second are always together, as everywhere else in the journal.
    Trades with no known time are never joined.
    """
    near = run[-1] if run else None
    e = next((x for x in run if f["ts"] in x["times"]), None)
    if not e and near and near["timed"] and f["time_known"] and f["ts"] - near["ts"] <= SAME_ENTRY:
        e = near
    if not e:
        held = sum(abs(l[0]) for l in lots)
        e = {"no": len(entries) + 1, "ts": f["ts"], "times": set(), "timed": f["time_known"], "side": 1 if q > 0 else -1, "qty": 0, "value": 0.0,
             "avg_before": sum(abs(l[0]) * l[1] for l in lots) / held if held else None, "held": sorted({l[4]["no"] for l in lots})}
        entries.append(e)
        run.append(e)
    e["times"].add(f["ts"])
    e["qty"] += abs(q)
    e["value"] += abs(q) * f["price"]
    return e


def build_trips(fills, today: date, per_fill: float = 19.0, exact_day_charges=None, ledger=None, rates=None):
    """Pair fills first-in-first-out per contract (symbol + expiry + strike + call/put).

    Every matched piece is one round trip: buying 2 lots and selling them as 1 + 1 makes
    2 trips. Options never closed and now past expiry are counted as expiring at ₹0.
    Each day's charges are shared among the trips that touch that day, by turnover.
    Charges per day come from, in order: figures passed in as exact, the ledger (exact), your broker's
    rates (`rates`, calculated), or a flat estimate per buy or sell. Each day also gets an
    item-by-item breakdown; where the total is exact, the gap to the calculated items is
    shown as "Rounding and other".
    """
    book = defaultdict(deque)   # contract -> open lots [signed qty, price, time, time known, entry]
    entries, runs = [], {}      # every decision to enter, and those behind each contract's open position
    meta, trips, day_fills, day_cash = {}, [], defaultdict(int), defaultdict(float)
    day_ex = defaultdict(lambda: defaultdict(lambda: [0, 0.0, 0.0]))   # day -> exchange -> [orders, buy, sell]
    day_other = defaultdict(int)   # day -> futures and share fills (flat estimate)

    def trip(f, lot_px, lot_ts, lot_tk, came_in, m, side, exit_px, exit_ts, exit_tk, expired=False):
        return {"name": f["name"], "key": f["key"], "expiry": f["expiry"], "is_option": f["is_option"],
                "is_future": f["is_future"], "side": side, "qty": m, "entry": lot_px, "exit": exit_px,
                "in_ts": lot_ts, "out_ts": exit_ts, "gross": side * m * (exit_px - lot_px),
                "turnover": m * (exit_px + lot_px), "time_known": lot_tk and exit_tk, "expired": expired,
                "entry_no": came_in["no"]}

    for f in sorted(fills, key=lambda f: (f["ts"], f["seq"])):
        day_fills[f["ts"].date()] += 1
        day_cash[f["ts"].date()] += f["qty"] * f["price"] * (1 if f["side"] == "SELL" else -1)
        # Your broker's rates come from an options contract note, so only option fills use them.
        # Futures and shares are charged differently; they keep the flat estimate per buy or sell.
        if f["is_option"]:
            ex = day_ex[f["ts"].date()][exchange_of(f["key"])]
            ex[0] += 1
            ex[2 if f["side"] == "SELL" else 1] += f["qty"] * f["price"]
        else:
            day_other[f["ts"].date()] += 1
        meta[f["key"]] = f
        q = f["qty"] if f["side"] == "BUY" else -f["qty"]
        lots = book[f["key"]]
        while q:
            if lots and (lots[0][0] > 0) != (q > 0):
                lot = lots[0]
                m = min(abs(lot[0]), abs(q))
                side = 1 if lot[0] > 0 else -1
                trips.append(trip(f, lot[1], lot[2], lot[3], lot[4], m, side, f["price"], f["ts"], f["time_known"]))
                lot[0] -= side * m
                q += side * m
                if lot[0] == 0:
                    lots.popleft()
            else:
                if not lots:
                    runs[f["key"]] = []
                lots.append([q, f["price"], f["ts"], f["time_known"], _entry(entries, runs[f["key"]], lots, f, q)])
                q = 0

    open_positions = []
    for key, lots in book.items():
        f = meta[key]
        left = [l for l in lots if l[0]]
        if not left:
            continue
        if f["is_option"] and f["expiry"] and f["expiry"] < today:
            expiry_ts = datetime.combine(f["expiry"], time(15, 30))
            for qty, px, ts, tk, came_in in left:
                trips.append(trip(f, px, ts, tk, came_in, abs(qty), 1 if qty > 0 else -1, 0.0, expiry_ts, True, expired=True))
        else:
            pos = sum(l[0] for l in left)
            open_positions.append({
                "name": f["name"], "direction": "LONG" if pos > 0 else "SHORT", "qty": abs(pos),
                "avg_price": round(sum(abs(l[0]) * l[1] for l in left) / max(1, sum(abs(l[0]) for l in left)), 2),
                "since": left[0][2].isoformat(sep=" "),
                "key": key, "expiry": f["expiry"].isoformat() if f["expiry"] else None,
                "lots": [{"qty": abs(l[0]), "price": l[1], "since": l[2].isoformat(sep=" "), "time_known": l[3], "entry_no": l[4]["no"]}
                         for l in left],
                "note": "Past expiry: final settlement price unknown" if f["expiry"] and f["expiry"] < today else "",
            })

    exact, ledger = exact_day_charges or {}, ledger or {}
    day_charges, day_source, day_parts = {}, {}, {}
    for d, n in day_fills.items():
        key = d.isoformat()
        if rates:
            parts = _day_parts(day_ex[d], rates)
            if day_other[d]:
                parts["estimate"] = day_other[d] * per_fill
        else:
            parts = {"estimate": n * per_fill}
        c, src = sum(parts.values()), ("calculated" if rates else "estimate")
        if key in exact:
            c, src = float(exact[key]), "exact"
        elif key in ledger:
            x = day_cash[d] - ledger[key]
            if 0 <= x < abs(day_cash[d]) + 5000:   # ignore a ledger line that can't be this day's charges
                c, src = x, "ledger"
        if src in ("exact", "ledger"):
            parts = dict(parts) if rates else {}
            parts["other"] = c - sum(parts.values())
        day_charges[d], day_source[d], day_parts[d] = c, src, parts
    touch = defaultdict(float)
    for t in trips:
        t["in_date"], t["out_date"] = t["in_ts"].date(), t["out_ts"].date()
        for d in (t["in_date"], t["out_date"]):
            touch[d] += t["turnover"] / 2
    for t in trips:
        shares = [(d, (t["turnover"] / 2) / touch[d]) for d in (t["in_date"], t["out_date"]) if touch[d]]
        t["charges"] = sum(day_charges.get(d, 0) * w for d, w in shares)
        t["charges_detail"] = defaultdict(float)
        for d, w in shares:
            for k, v in day_parts.get(d, {}).items():
                t["charges_detail"][k] += v * w
        t["net"] = t["gross"] - t["charges"]

    trips.sort(key=lambda t: t["in_ts"])
    for i, t in enumerate(trips, 1):
        t["id"] = i
    kinds = set(day_source.values())
    source = kinds.pop() if len(kinds) == 1 else "mixed" if kinds else "estimate"
    detail = defaultdict(float)
    for parts in day_parts.values():
        for k, v in parts.items():
            detail[k] += v
    return trips, open_positions, {"total": sum(day_charges.values()), "source": source, "per_fill": per_fill,
                                   "estimated_days": sum(1 for v in day_source.values() if v in ("estimate", "calculated")),
                                   "detail": detail,
                                   "entries": [{"no": e["no"], "side": e["side"], "qty": e["qty"], "price": e["value"] / e["qty"],
                                                "avg_before": e["avg_before"], "held": e["held"], "time_known": e["timed"]} for e in entries],
                                   "exact_days": {d for d, v in day_source.items() if v not in ("estimate", "calculated")}}


# ---------------------------------------------------------------- rules

def rules_from_settings(settings):
    return {
        "max_trades": int(settings.get("max_trades_per_day") or 0),
        "daily_loss": float(settings.get("daily_loss_limit") or 0),
        "cool_off": float(settings.get("revenge_window_minutes") or 15),
        "no_expiry": bool(settings.get("no_expiry")),
    }


def match_strategies(trips, open_positions, separate):
    """Mark contracts held together as one strategy, on closed trips and open positions. See strategies.py."""
    rows = [{"id": t["id"], "key": t["key"], "side": t["side"], "qty": t["qty"], "entry": t["in_ts"], "exit": t["out_ts"], "time_known": t["time_known"]} for t in trips]
    rows += [{"id": f"open:{p['key']}", "key": p["key"], "side": 1 if p["direction"] == "LONG" else -1, "qty": l["qty"],
              "entry": datetime.fromisoformat(l["since"]), "exit": None, "time_known": l["time_known"]} for p in open_positions for l in p["lots"]]
    found = strategies.both(rows, separate)
    of = {i: n for n, s in enumerate(found[0], 1) for i in s["ids"]}
    for t in trips:
        t["strategy"] = of.get(t["id"])
    for p in open_positions:
        p["strategy"] = of.get(f"open:{p['key']}")
    return found


def still_open(open_positions, found):
    """Every buy or sell that hasn't been closed yet, in the same form as a trip but with no result.
    Each one counts as the trade it becomes when you close it, so closing it never changes the day's count."""
    of = {r: n for n, s in enumerate(found, 1) for r in s["refs"]}
    out = []
    for p in open_positions:
        side = 1 if p["direction"] == "LONG" else -1
        for n, l in enumerate(p["lots"]):
            ts = datetime.fromisoformat(l["since"])
            out.append({"id": f"open:{p['key']}:{n}", "name": p["name"], "key": p["key"], "side": side, "qty": l["qty"], "entry": l["price"],
                        "in_ts": ts, "in_date": ts.date(), "out_date": None, "expiry": date.fromisoformat(p["expiry"]) if p["expiry"] else None,
                        "is_option": False, "time_known": l["time_known"], "net": None, "strategy": of.get(strategies.ref(p["key"], side, ts)), "lot": l})
    return out


def tag_trips(trips, rules, waiting=()):
    """Walk each day in entry order and record the rule state at the moment each trip was entered.
    A strategy is one trade: its contracts share a number, and only its overall result can be a loss.
    `waiting` holds entries still open: they take their place in the count and are checked the same way."""
    by_day = defaultdict(list)
    for t in sorted([*trips, *waiting], key=lambda t: t["in_ts"]):
        by_day[t["in_date"]].append(t)
    for d, day in by_day.items():
        number = {}
        for t in day:
            n = t["nth"] = number.setdefault(strategies.unit(t), len(number) + 1)
            t["over_limit"] = bool(rules["max_trades"]) and n > rules["max_trades"]
            t["expiry_day"] = bool(t["expiry"]) and t["expiry"] == (t["out_date"] or t["in_date"])
            t["held_into_expiry"] = bool(t["is_option"] and t["expiry"] and t["in_date"] < t["expiry"] <= t["out_date"])
            t["day_pnl_before"] = None
            t["after_stop"] = t["revenge"] = False
            t["revenge_gap_min"] = None
            if t["time_known"]:   # some trades have no times, so these checks can't apply
                closed = [x for x in trips if x is not t and x["time_known"] and x["out_date"] == d
                          and x["out_ts"] <= t["in_ts"] and not (x["in_date"] == d and x["in_ts"] > t["in_ts"])]
                realised = sum(x["net"] for x in closed)
                t["day_pnl_before"] = round(realised, 2)
                t["after_stop"] = bool(rules["daily_loss"]) and realised <= -rules["daily_loss"]
                losses = strategies.losses(closed, "out_ts")
                if losses:
                    gap = (t["in_ts"] - max(losses)).total_seconds() / 60
                    t["revenge_gap_min"] = round(gap, 1)
                    t["revenge"] = gap <= rules["cool_off"]
            t["broke"] = t["over_limit"] or t["after_stop"] or t["revenge"] or (rules["no_expiry"] and t["expiry_day"])
            t["flags"] = [k for k, on in (("overtrading", t["over_limit"]), ("revenge", t["revenge"]),
                                          ("after_loss_limit", t["after_stop"]), ("expiry_day", t["expiry_day"]),
                                          ("held_into_expiry", t["held_into_expiry"])) if on]
    return trips


# ---------------------------------------------------------------- habits

PATTERNS = {
    "overtrading": {"title": "Overtrading",
                    "explain": "Trades taken after you had already reached your max trades for the day."},
    "revenge": {"title": "Trading soon after a loss",
                "explain": "Trades opened within {w} minutes of closing a losing trade."},
    "held_into_expiry": {"title": "Holding options into expiry",
                         "explain": "Option positions bought before expiry day and still held on expiry day (or left to expire)."},
    "after_loss_limit": {"title": "Trading past your daily loss limit",
                         "explain": "Trades opened after the day's booked loss had already reached your daily loss limit."},
    # Measured whether or not your no-expiry rule is on: a habit can cost money before you make a rule for it.
    "expiry_day": {"title": "Trading on expiry day",
                   "explain": "Trades in contracts that expired on the day you closed them."},
}


NOTHING_FLAGGED = "No rule breaks or flagged habits this week."


def inr(x: float, sign: bool = True) -> str:
    """Format rupees the Indian way, e.g. −₹1,23,456."""
    neg = x < 0 and round(abs(x)) > 0
    n = str(int(round(abs(x))))
    if len(n) > 3:
        head, tail = n[:-3], n[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        n = ",".join(parts) + "," + tail
    pre = "−" if neg else ("+" if sign and round(x) > 0 else "")
    return f"{pre}₹{n}"


def _plural(n, word):
    return f"{n} {word}" + ("" if n == 1 else "s")


def outcome(ts):
    """"netting +₹500", or what can honestly be said while some of these trades are still open."""
    done, left = [t for t in ts if t["net"] is not None], strategies.count(t for t in ts if t["net"] is None)
    if not done:
        return "still open, so there's no result yet"
    return f"netting {inr(sum(t['net'] for t in done))}" + (f" so far, with {left} still open" if left else "")


def extras(ts, number=False):
    """What the trades past your limit made, or that some are still open."""
    n = strategies.count(ts)
    if any(t["net"] is None for t in ts):
        return f"{_plural(n, 'extra trade')}, {outcome(ts)}."
    return f"The {_plural(n, 'extra trade') if number or n > 1 else 'extra trade'} netted {inr(sum(t['net'] for t in ts))}."


def _rounded(detail):
    """Charge items in a fixed order, rounded; items that are ₹0 are left out."""
    return {k: round(detail[k], 2) for k in CHARGE_PARTS if k in detail and round(detail[k], 2)}


def _detail(ts):
    total = defaultdict(float)
    for t in ts:
        for k, v in t.get("charges_detail", {}).items():
            total[k] += v
    return _rounded(total)


def _stats(ts):
    n = len(ts)
    wins = [t for t in ts if t["net"] > 0]
    losses = [t for t in ts if t["net"] < 0]
    return {
        "trades": n,
        "pnl": round(sum(t["net"] for t in ts), 2),
        "gross": round(sum(t["gross"] for t in ts), 2),
        "charges": round(sum(t["charges"] for t in ts), 2),
        "wins": len(wins),
        "win_rate": round(100 * len(wins) / n, 1) if n else None,
        "avg_win": round(sum(t["net"] for t in wins) / len(wins), 2) if wins else None,
        "avg_loss": round(sum(t["net"] for t in losses) / len(losses), 2) if losses else None,
        "avg_pnl": round(sum(t["net"] for t in ts) / n, 2) if n else None,
    }


# ---------------------------------------------------------------- the full report

def analyze(fills, settings, today: date | None = None, exact_day_charges=None, ledger=None, separate=()):
    today = today or date.today()
    per_fill = float(settings.get("charges_per_fill", 19) or 0)
    rates = settings.get("charge_rates") or None
    trips, open_positions, charges = build_trips(fills, today, per_fill, exact_day_charges, ledger, rates)
    rules = rules_from_settings(settings)
    found, apart = match_strategies(trips, open_positions, separate)
    waiting = still_open(open_positions, found)
    tag_trips(trips, rules, waiting)
    for w in waiting:   # pattern notes read these from the position
        w["lot"].update({k: w[k] for k in ("over_limit", "after_stop", "revenge", "strategy")})
    max_trades, loss_limit, window = rules["max_trades"], rules["daily_loss"], int(rules["cool_off"])

    by_entry_day, by_exit_day = defaultdict(list), defaultdict(list)
    for t in trips:
        by_entry_day[t["in_date"]].append(t)
        by_exit_day[t["out_date"]].append(t)
    for t in waiting:
        by_entry_day[t["in_date"]].append(t)

    # --- day by day (P&L is booked on the day a trip closes)
    days = []
    for d in sorted(set(by_entry_day) | set(by_exit_day)):
        closed = sorted(by_exit_day.get(d, []), key=lambda t: t["out_ts"])
        taken = by_entry_day.get(d, [])
        running, worst = 0.0, 0.0
        for t in closed:
            if t["time_known"]:
                running += t["net"]
                worst = min(worst, running)
        s = _stats(closed)
        day_detail = _detail(closed)
        days.append({
            "date": d.isoformat(), "weekday": d.strftime("%a"), "trades_taken": strategies.count(taken), "contracts_taken": len(taken),
            "still_open": strategies.count(t for t in taken if t["net"] is None),
            "trades_closed": s["trades"], "pnl": s["pnl"], "gross": s["gross"], "charges": s["charges"],
            "charges_detail": day_detail,
            "charges_exact": bool(closed) and all(x in charges["exact_days"] for t in closed for x in (t["in_date"], t["out_date"])),
            "win_rate": s["win_rate"], "worst_point": round(worst, 2),
            "broke_max_trades": bool(max_trades and strategies.count(taken) > max_trades),
            "hit_loss_limit": bool(loss_limit and worst <= -loss_limit),
            "trades_after_limit": sum(1 for t in taken if t["after_stop"]),
            "clean": not any(t["broke"] for t in taken),
        })

    # --- habits and what they cost
    total = _stats(trips)
    patterns = []
    for key, meta in PATTERNS.items():
        hit = [t for t in trips if key in t["flags"]]
        rest = [t for t in trips if key not in t["flags"]]
        s, r = _stats(hit), _stats(rest)
        enabled = not ((key == "overtrading" and not max_trades) or (key == "after_loss_limit" and not loss_limit))
        patterns.append({
            "key": key, "title": meta["title"], "explain": meta["explain"].format(w=window),
            "enabled": enabled, "count": s["trades"], "pnl": s["pnl"], "win_rate": s["win_rate"],
            "avg_pnl": s["avg_pnl"], "others_win_rate": r["win_rate"], "others_avg_pnl": r["avg_pnl"],
            "pnl_without": round(total["pnl"] - s["pnl"], 2), "trade_ids": [t["id"] for t in hit],
        })

    # --- rule breaks, one line per day and rule
    rule_breaks = []
    for d in days:
        dd = date.fromisoformat(d["date"])
        if d["broke_max_trades"]:
            extra = [t for t in by_entry_day[dd] if t["over_limit"]]
            rule_breaks.append({
                "date": d["date"], "rule": "Max trades per day",
                "detail": f"{d['trades_taken']} trades taken (limit {max_trades}). {extras(extra, True)}",
            })
        if d["hit_loss_limit"]:
            after = [t for t in by_entry_day.get(dd, []) if t["after_stop"]]
            msg = f"Booked loss reached {inr(d['worst_point'])} (limit {inr(-loss_limit)}). "
            msg += (f"You took {_plural(len(after), 'more trade')} after that, {outcome(after)}."
                    if after else "You stopped trading after that.")
            rule_breaks.append({"date": d["date"], "rule": "Daily loss limit", "detail": msg})

    # --- weekly summary
    weeks = defaultdict(list)
    for d in days:
        dd = date.fromisoformat(d["date"])
        weeks[dd - timedelta(days=dd.weekday())].append(d)
    weekly, prev_pnl = [], None
    for monday in sorted(weeks):
        wdays = weeks[monday]
        wtrades = [t for t in trips if monday <= t["out_date"] < monday + timedelta(days=7)]
        s = _stats(wtrades)
        active = [d for d in wdays if d["trades_closed"]]
        green = sum(1 for d in active if d["pnl"] > 0)
        red = sum(1 for d in active if d["pnl"] < 0)
        best = max(active, key=lambda d: d["pnl"]) if active else None
        worst = min(active, key=lambda d: d["pnl"]) if active else None

        def fmt_day(d):
            return datetime.fromisoformat(d["date"]).strftime("%a %d %b")

        notes = [f"Net result {inr(s['pnl'])} after charges from {_plural(s['trades'], 'trade')}, win rate {s['win_rate']}%."
                 if s["trades"] else "No trades closed this week, so there's no result yet."]
        if active:
            notes.append(f"{_plural(green, 'green day')}, {_plural(red, 'red day')}. "
                         f"Best day {fmt_day(best)} ({inr(best['pnl'])}), worst day {fmt_day(worst)} ({inr(worst['pnl'])}).")
        if prev_pnl is not None and s["trades"]:
            notes.append(f"Compared with the week before ({inr(prev_pnl)}), this week was "
                         f"{'better' if s['pnl'] > prev_pnl else 'worse' if s['pnl'] < prev_pnl else 'the same'}.")
        pat = {}
        for p in PATTERNS:
            hit = [t for t in wtrades if p in t["flags"]]
            pat[p] = {"count": len(hit), "pnl": round(sum(t["net"] for t in hit), 2)}
        opened = [t for t in waiting if monday <= t["in_date"] < monday + timedelta(days=7)]
        over_days = sum(1 for d in wdays if d["broke_max_trades"])
        limit_days = sum(1 for d in wdays if d["hit_loss_limit"])
        if over_days:
            extra = pat["overtrading"]
            notes.append(f"You went over your {max_trades}-trade limit on {_plural(over_days, 'day')}"
                         + (f"; the {_plural(extra['count'], 'extra trade')} netted {inr(extra['pnl'])}." if extra["count"] else "."))
        if pat["revenge"]["count"]:
            notes.append(f"{_plural(pat['revenge']['count'], 'trade')} opened within {window} minutes of a loss, "
                         f"netting {inr(pat['revenge']['pnl'])}.")
        if pat["held_into_expiry"]["count"]:
            notes.append(f"{_plural(pat['held_into_expiry']['count'], 'option position')} carried into expiry day, "
                         f"netting {inr(pat['held_into_expiry']['pnl'])}.")
        if pat["expiry_day"]["count"]:
            notes.append(f"{_plural(pat['expiry_day']['count'], 'trade')} in contracts expiring that day, "
                         f"netting {inr(pat['expiry_day']['pnl'])}"
                         + ("." if rules["no_expiry"] else " (your no-expiry rule is off, so these don't count as rule breaks)."))
        if limit_days:
            after = pat["after_loss_limit"]
            notes.append(f"Your daily loss limit was reached on {_plural(limit_days, 'day')}; "
                         + (f"{_plural(after['count'], 'trade')} taken after that netted {inr(after['pnl'])}."
                            if after["count"] else "a trade you took after that is still open." if any(t["after_stop"] for t in opened)
                            else "you stopped trading after reaching it."))
        broke_open = strategies.count(t for t in opened if t["broke"])
        if broke_open:
            notes.append(f"{_plural(broke_open, 'trade')} that broke a rule {'is' if broke_open == 1 else 'are'} still open, so there's no result yet.")
        if not (over_days or limit_days or broke_open or any(v["count"] for v in pat.values())):
            notes.append(NOTHING_FLAGGED)
        weekly.append({
            "week_start": monday.isoformat(), "week_end": (monday + timedelta(days=4)).isoformat(),
            "pnl": s["pnl"], "trades": s["trades"], "win_rate": s["win_rate"], "green_days": green,
            "red_days": red, "rule_break_days": sum(1 for d in wdays if not d["clean"]),
            "patterns": pat, "notes": notes,
        })
        prev_pnl = s["pnl"]

    # The headline (costliest habit, ranked by cost and evidence) is worked out in insights.headline().
    headline = None

    out_trades = []
    for t in trips:
        out_trades.append({
            "id": t["id"], "name": t["name"], "direction": "LONG" if t["side"] > 0 else "SHORT",
            "kind": "Option" if t["is_option"] else "Future" if t["is_future"] else "Equity",
            "entry": t["in_ts"].isoformat(sep=" "), "exit": t["out_ts"].isoformat(sep=" "),
            "in_date": t["in_date"].isoformat(), "out_date": t["out_date"].isoformat(),
            "expiry": t["expiry"].isoformat() if t["expiry"] else None, "key": t["key"],
            "qty": t["qty"], "avg_entry": round(t["entry"], 2), "avg_exit": round(t["exit"], 2),
            "gross": round(t["gross"], 2), "charges": round(t["charges"], 2), "net": round(t["net"], 2),
            "charges_detail": _detail([t]),
            "pnl": round(t["net"], 2), "expired": t["expired"], "time_known": t["time_known"],
            "nth": t["nth"], "nth_of_day": t["nth"], "day_pnl_before": t["day_pnl_before"],
            "over_limit": t["over_limit"], "after_stop": t["after_stop"], "revenge": t["revenge"],
            "expiry_day": t["expiry_day"], "held_into_expiry": t["held_into_expiry"], "broke": t["broke"],
            "flags": t["flags"], "revenge_gap_min": t["revenge_gap_min"], "strategy": t["strategy"], "entry_no": t["entry_no"],
            "minutes_held": round((t["out_ts"] - t["in_ts"]).total_seconds() / 60, 1),
        })

    return {
        "summary": {**total, "trading_days": len([d for d in days if d["trades_taken"]]),
                    "first_date": days[0]["date"] if days else None, "last_date": days[-1]["date"] if days else None,
                    "green_days": sum(1 for d in days if d["pnl"] > 0), "red_days": sum(1 for d in days if d["pnl"] < 0),
                    "trades_without_time": sum(1 for t in trips if not t["time_known"]),
                    "total_charges": round(charges["total"], 2), "charges_source": charges["source"],
                    "charges_per_fill": charges["per_fill"], "estimated_charge_days": charges["estimated_days"],
                    "charges_detail": _rounded(charges["detail"])},
        "charge_labels": CHARGE_PARTS,
        "rules": rules, "headline": headline, "days": days, "patterns": patterns, "rule_breaks": rule_breaks,
        "weekly": weekly, "trades": out_trades, "open_positions": open_positions,
        "open_entries": [{"id": t["id"], "name": t["name"], "key": t["key"], "direction": "LONG" if t["side"] > 0 else "SHORT", "qty": t["qty"],
                          "avg_entry": round(t["entry"], 2), "entry": t["in_ts"].isoformat(sep=" "), "exit": None, "in_date": t["in_date"].isoformat(),
                          "entry_no": t["lot"]["entry_no"], "out_date": None, "net": None, "expiry": t["expiry"].isoformat() if t["expiry"] else None,
                          **{k: t[k] for k in ("time_known", "strategy", "nth", "over_limit", "after_stop", "revenge", "revenge_gap_min", "expiry_day", "broke", "flags")}}
                         for t in waiting],
        "entries": charges["entries"],   # read by habits.py
        "strategies": {"list": strategies.describe(found, out_trades, open_positions),
                       "separate": strategies.describe(apart, out_trades, open_positions)},
    }
