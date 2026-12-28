"""Your uploaded tradebooks and ledgers, kept side by side and combined into one history.

Each upload is saved as its own private file in data/uploads/, with a list in data/uploads.json.
Tradebooks are combined so that a trade appearing in two files (for example a full-year file and
today's file) counts once. Two genuinely identical trades inside one file both count.
Ledgers are combined day by day: for each date, the most recently uploaded ledger wins, so
overlapping ledgers never double-count charges.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import threading
from collections import Counter, defaultdict
from datetime import datetime

import journal

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
FOLDER = os.path.join(DATA_DIR, "uploads")
INDEX_FILE = os.path.join(DATA_DIR, "uploads.json")
KINDS = ("tradebook", "ledger")
_lock = threading.RLock()


# ---------------------------------------------------------------- pure helpers (tested directly)

def fingerprint(f):
    """What makes a buy or sell the same one when it appears in two files."""
    return (f.get("trade_no") or "", f["ts"], f["key"], f["side"], f["qty"], round(float(f["price"]), 4))


def merge_fills(groups):
    """Combine fills from several files. For each fingerprint, keep as many copies as the file
    that has the most of them (so overlaps count once, but real repeats inside a file survive)."""
    best = {}
    for gi, fills in enumerate(groups):
        by = defaultdict(list)
        for f in fills:
            by[fingerprint(f)].append((gi, f))
        for k, v in by.items():
            if len(v) > len(best.get(k, [])):
                best[k] = v
    out = sorted((x for v in best.values() for x in v), key=lambda x: (x[1]["ts"], x[0], x[1]["seq"]))
    return [dict(f, seq=i) for i, (_, f) in enumerate(out)]


def new_fills(existing, incoming):
    """How many of `incoming` aren't already in `existing`, and on which dates."""
    have, add = Counter(map(fingerprint, existing)), Counter(map(fingerprint, incoming))
    extra = {k: n - have[k] for k, n in add.items() if n > have[k]}
    return sum(extra.values()), sorted({k[1].date().isoformat() for k in extra})


def merge_ledgers(ledgers):
    """{date: obligation} from several ledgers, oldest upload first; a later upload wins per date."""
    out = {}
    for led in ledgers:
        out.update(led)
    return out or None


def clean_name(name, kind):
    name = os.path.basename(str(name or "")).strip()
    name = re.sub(r"[^\w .,()&+\-]", "_", name)[:80]
    return name or ("Tradebook" if kind == "tradebook" else "Ledger")


# ---------------------------------------------------------------- the files

def _write_private(path, data: bytes):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.write(data)
    os.replace(tmp, path)
    os.chmod(path, 0o600)


def _read_index():
    try:
        with open(INDEX_FILE) as f:
            data = json.load(f)
        return data if isinstance(data, list) else []
    except (OSError, ValueError):
        return []


def _write_index(items):
    _write_private(INDEX_FILE, json.dumps(items, indent=1, ensure_ascii=False).encode())


def _read_file(item):
    with open(os.path.join(FOLDER, item["file"]), "rb") as f:
        return f.read()


def _parse(kind, data):
    """Check and read a file. Raises journal.TradebookError with a plain message if it's wrong."""
    if kind == "tradebook":
        fills, skipped = journal.parse_tradebook_bytes(data)
        days = sorted({f["ts"].date().isoformat() for f in fills})
        return (fills, skipped), {"first": days[0], "last": days[-1], "count": len(fills)}
    led = journal.parse_ledger_bytes(data)
    days = sorted(led)
    return led, {"first": days[0], "last": days[-1], "count": len(days)}


def kind_of(data):
    """Tell a tradebook from a ledger by what's inside. Raises TradebookError if it's neither."""
    problems = []
    for kind in KINDS:
        try:
            _parse(kind, data)
            return kind
        except journal.TradebookError as e:
            problems.append(str(e))
        except Exception:   # a damaged or unusual file must never show a technical error
            raise journal.TradebookError("That file couldn't be read. It may be damaged, or not a tradebook or ledger.")
    as_trades, as_ledger = problems
    raise journal.TradebookError(as_trades if as_ledger.startswith("That doesn't look like") else as_ledger)


def _store(kind, data, name, meta):
    stamp = datetime.now()
    fname = f"{kind}-{stamp:%Y%m%d-%H%M%S}-{secrets.token_hex(3)}" + (".xlsx" if data[:2] == b"PK" else ".csv")
    _write_private(os.path.join(FOLDER, fname), data)
    item = {"id": secrets.token_hex(6), "kind": kind, "file": fname, "name": clean_name(name, kind),
            "added": stamp.isoformat(timespec="seconds"), "sha256": hashlib.sha256(data).hexdigest(), **meta}
    items = _read_index()
    items.append(item)
    _write_index(items)
    return item


def migrate():
    """Move a tradebook or ledger saved by an earlier version into the list, once."""
    legacy = [("tradebook", "uploaded_tradebook.xlsx"), ("tradebook", "uploaded_tradebook.csv"),
              ("ledger", "uploaded_ledger.xlsx"), ("ledger", "uploaded_ledger.csv")]
    with _lock:
        for kind, fname in legacy:
            path = os.path.join(DATA_DIR, fname)
            if not os.path.exists(path):
                continue
            with open(path, "rb") as f:
                data = f.read()
            try:
                _, meta = _parse(kind, data)
            except journal.TradebookError:
                continue   # leave a file we can't read where it is
            if not any(i.get("sha256") == hashlib.sha256(data).hexdigest() for i in _read_index()):
                _store(kind, data, f"Your earlier {kind}{os.path.splitext(fname)[1]}", meta)
            os.remove(path)


def listing():
    """The files you've added, for the page (newest first within each kind)."""
    migrate()
    items = _read_index()
    return {k: [{x: i[x] for x in ("id", "name", "added", "first", "last", "count")}
                for i in reversed(items) if i["kind"] == k] for k in KINDS}


def has(kind):
    migrate()
    return any(i["kind"] == kind for i in _read_index())


def combined_fills():
    """All your tradebooks as one list of fills, plus the number of rows that couldn't be read."""
    migrate()
    groups, skipped = [], 0
    for item in _read_index():
        if item["kind"] == "tradebook":
            (fills, sk), _ = _parse("tradebook", _read_file(item))
            groups.append(fills)
            skipped += sk
    return merge_fills(groups), skipped


def combined_ledger():
    migrate()
    return merge_ledgers([_parse("ledger", _read_file(i))[0] for i in _read_index() if i["kind"] == "ledger"])


def add(kind, data, name):
    """Check a new file and keep it if it adds anything. Returns what changed, in plain numbers."""
    if kind not in KINDS:
        raise ValueError(kind)
    with _lock:
        migrate()
        parsed, meta = _parse(kind, data)   # raises before anything is saved
        digest = hashlib.sha256(data).hexdigest()
        if any(i.get("sha256") == digest for i in _read_index()):
            return {"kind": kind, "stored": False, "added": 0, "total": meta["count"], "new_dates": [],
                    "message": "You've already added this exact file, so nothing changed."}
        if kind == "ledger":
            item = _store(kind, data, name, meta)
            return {"kind": kind, "stored": True, "id": item["id"], "added": meta["count"], "total": meta["count"],
                    "new_dates": [], "message": f"Ledger added: exact charges for {_plural(meta['count'], 'trading day', 'trading days')}."}
        existing, _ = combined_fills()
        added, dates = new_fills(existing, parsed[0])
        if not added:
            return {"kind": kind, "stored": False, "added": 0, "total": meta["count"], "new_dates": [],
                    "message": f"Nothing new: all {meta['count']} buys and sells in this file were already saved."}
        item = _store(kind, data, name, meta)
        already = meta["count"] - added
        span = _span(dates)
        msg = f"Added {_plural(added, 'new buy or sell', 'new buys and sells')} {span}"
        msg += f"; {already} were already saved." if already else "."
        return {"kind": kind, "stored": True, "id": item["id"], "added": added, "total": meta["count"],
                "new_dates": dates, "message": msg}


def remove(item_id):
    with _lock:
        items = _read_index()
        item = next((i for i in items if i["id"] == item_id), None)
        if not item:
            raise journal.TradebookError("That file isn't in your list any more. Reload the page.")
        try:
            os.remove(os.path.join(FOLDER, item["file"]))
        except OSError:
            pass
        _write_index([i for i in items if i["id"] != item_id])
        return item


def _plural(n, one, many):
    return f"{n} {one if n == 1 else many}"


def _span(dates):
    nice = lambda d: datetime.fromisoformat(d).strftime("%-d %b")
    if not dates:
        return ""
    return f"from {nice(dates[0])}" if len(dates) == 1 else f"from {nice(dates[0])} to {nice(dates[-1])}"
