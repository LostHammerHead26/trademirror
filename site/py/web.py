"""The app's request handler, running inside the visitor's own browser (through Pyodide).

The page sends requests like "/api/report" to a background worker, which calls handle() here.
Nothing goes to a server: the `data` folder below is a private area of the browser's own
storage (IndexedDB), which worker.js loads before each request and saves after it.
"""
from __future__ import annotations

import base64
import binascii
import json
import os
import re
import shutil
from datetime import date, datetime, timedelta, timezone

import audit
import combos
import commitments
import habits
import home
import insights
import journal
import monthly
import pictures
import playbook
import replay
import review
import risk
import similar
import simulator
import strategies
import tagging
import uploads

HERE = os.path.dirname(os.path.abspath(__file__))
DATA_DIR = os.path.join(HERE, "data")
SAMPLE_CSV = os.path.join(HERE, "sample", "sample_tradebook.csv")
SAMPLE_NOTES = os.path.join(HERE, "sample", "sample_notes.json")
SAMPLE_TAGS = os.path.join(HERE, "sample", "sample_tags.json")
SAMPLE_DAY = date(2026, 5, 27)     # the sample account is always shown as it stood on this day
SETTINGS_FILE = os.path.join(DATA_DIR, "settings.json")
NOTES_FILE = os.path.join(DATA_DIR, "notes.json")
MAX_UPLOAD = 10 * 1024 * 1024
MAX_BACKUP = 100 * 1024 * 1024
MAX_PICTURES = 40 * 1024 * 1024    # in all, so a backup with every picture in it can still be restored
IST = timezone(timedelta(hours=5, minutes=30))

DEFAULT_SETTINGS = {
    "max_trades_per_day": 4,       # starting values: each visitor changes these to their own rules
    "daily_loss_limit": 1500,
    "revenge_window_minutes": 15,
    "no_expiry": False,
    "charges_per_fill": 20,        # flat estimate for futures and shares
    "charge_rates": dict(journal.DEFAULT_RATES),
    "setups": list(risk.DEFAULT_SETUPS),
    "default_stop_history": [],    # [{"pct": 30, "from": "2026-12-20T10:00:00"}]: applies to later trades only
    "include_late_stops": False,
}

FRIENDLY = (journal.TradebookError, risk.StopError, commitments.CommitmentError, simulator.ScenarioError,
            playbook.CheckError, review.ReviewError, pictures.PictureError, strategies.StrategyError)


# ---------------------------------------------------------------- storage

def _read(path, default):
    try:
        with open(path) as f:
            return json.load(f)
    except (OSError, ValueError):
        return default


def _write(path, obj):
    os.makedirs(DATA_DIR, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, indent=1, ensure_ascii=False)
    os.replace(tmp, path)


def use_own(saving=False):
    """Point the setup labels at the right file, and say whose trades are shown.

    True when showing the visitor's own trades. The sample account appears only until they add a file.

    Labels put on sample trades live in their own two files, which start as a copy of the ones that
    come with the app, made the first time one is changed. They never mix with the visitor's own
    labels and aren't part of a backup."""
    own = uploads.has("tradebook")
    risk.FILE = os.path.join(DATA_DIR, "trade_tags.json" if own else "sample_tags.json")
    if not own and not os.path.exists(risk.FILE):
        if saving:
            os.makedirs(DATA_DIR, exist_ok=True)
            shutil.copyfile(SAMPLE_TAGS, risk.FILE)
        else:
            risk.FILE = SAMPLE_TAGS
    return own


def load_notes():
    if use_own():
        n = _read(NOTES_FILE, {})
    else:
        n = _read(os.path.join(DATA_DIR, "sample_notes.json"), None)
        n = _read(SAMPLE_NOTES, {}) if n is None else n
    return n if isinstance(n, dict) else {}


def _write_notes(notes):
    _write(NOTES_FILE if use_own() else os.path.join(DATA_DIR, "sample_notes.json"), notes)


def save_note(key, mood, text):
    """Store (or, when empty, delete) the note for one trade."""
    if not isinstance(key, str) or not key or len(key) > 300:
        raise journal.TradebookError("That trade couldn't be found. Reload the page and try again.")
    note = insights.clean_note(mood, text)
    notes = load_notes()
    if note:
        notes[key] = {**note, "updated": datetime.now().isoformat(timespec="seconds")}
    else:
        notes.pop(key, None)
    _write_notes(notes)
    return note


def set_moods(moods):
    """Set the mood on several trades ({key: mood or None}) without touching any written note."""
    notes = load_notes()
    for key, mood in moods.items():
        old = notes.get(key) or {}
        if (old.get("mood") or None) == (mood or None):
            continue   # nothing to change
        note = insights.clean_note(mood, old.get("text"))
        if note:
            notes[key] = {**note, "updated": datetime.now().isoformat(timespec="seconds")}
        else:
            notes.pop(key, None)
    _write_notes(notes)


def load_settings():
    s = {**DEFAULT_SETTINGS, **_read(SETTINGS_FILE, {})}
    s["charge_rates"] = {**journal.DEFAULT_RATES, **(s.get("charge_rates") or {})}
    s["setups"] = s.get("setups") or list(risk.DEFAULT_SETUPS)
    s["default_stop_history"] = list(s.get("default_stop_history") or [])
    hist = s["default_stop_history"]
    s["default_stop_pct"] = hist[-1].get("pct") if hist else None
    return s


def save_settings(s):
    s.pop("default_stop_pct", None)   # worked out from the history when loading
    _write(SETTINGS_FILE, s)


# ---------------------------------------------------------------- the report

def _commitment(lead):
    m = commitments.from_lead(lead)
    return {"kind": m[0], "params": m[1], "note": m[2]} if m else None


def review_file(own):
    """Finished reviews of the sample are kept apart from the visitor's own, and aren't backed up."""
    return os.path.join(DATA_DIR, "reviews.json" if own else "sample_reviews.json")


def picture_folder(own):
    """Chart pictures added to the sample are kept apart from the visitor's own, and aren't backed up."""
    return os.path.join(DATA_DIR, "pictures" if own else "sample_pictures")


def strategies_file(own):
    """"Count separately" choices made on the sample are kept apart from the visitor's own, and aren't backed up."""
    return os.path.join(DATA_DIR, "strategies.json" if own else "sample_strategies.json")


def finish_review(incoming):
    review.finish(build_report(), incoming.get("date"), review_file(use_own()))


def build_report():
    s = load_settings()
    own = use_own()
    source = "upload" if own else "sample"
    if own:
        fills, skipped = uploads.combined_fills()
    else:
        with open(SAMPLE_CSV, "rb") as f:
            fills, skipped = journal.parse_tradebook_bytes(f.read())
    files = uploads.listing()
    ledger = uploads.combined_ledger() if own else None
    report = journal.analyze(fills, s, datetime.now(IST).date() if own else SAMPLE_DAY, None, ledger,
                             separate=strategies.load(strategies_file(own)))
    trades = report["trades"]
    report["has_ledger"] = bool(files["ledger"])
    report["files"] = files
    insights.attach_notes(trades, load_notes())
    risk.attach(trades, risk.load(), s["default_stop_history"])
    pictures.attach(trades, picture_folder(own))
    report["tagging"] = tagging.queue(trades)
    report["risk"] = risk.summary(trades, s["include_late_stops"])
    report["by_setup"] = risk.by_setup(trades, s["include_late_stops"])
    report["audit"] = audit.rule_audit(trades, report["rules"])
    insights.rate_habits(report["patterns"], trades)
    habits.attach(report)   # after the line above: these three are counted per entry and rate themselves
    report["headline"] = insights.headline(report["patterns"])
    report["habit"] = (insights.main_habit(report["patterns"]) or {}).get("key")
    report["insights"] = insights.build(report)
    report["combos"] = combos.find(trades)
    for lead in report["combos"]["leads"]:
        lead["commitment"] = _commitment(lead)
        for other in lead.get("also", []):
            other["commitment"] = _commitment(other)
    report["commitments"] = commitments.view(trades + report["open_entries"] if own else [])
    report["scenarios"] = simulator.saved_view(trades, report["open_entries"]) if own else []
    report["playbook"] = playbook.build(trades)
    report["indices"] = playbook.indices(trades)
    report["similar"] = similar.build(trades, report["open_positions"], report["rules"], report["strategies"]["list"])
    report["strategies"].update(similar.strategy_types(report["strategies"]["list"], trades))
    report["moods"] = insights.MOODS
    report["discipline"] = audit.discipline(trades)
    report["discipline"]["level"] = audit.level(report["discipline"]["score"])
    report["milestones"] = audit.milestones(trades, report["discipline"])
    report.update({"settings": s, "source": source, "has_upload": own, "skipped_rows": skipped})
    report["reviews"] = review.build(report, review.load(review_file(own)))
    report["months"] = monthly.build(report, datetime.now(IST).date() if own else SAMPLE_DAY)
    report["replays"] = replay.build(report)
    report["next_steps"] = home.steps(report)
    return report


# ---------------------------------------------------------------- settings

def update_settings(incoming):
    s = load_settings()
    for k in ("max_trades_per_day", "daily_loss_limit", "revenge_window_minutes"):
        if k in incoming:
            v = _number(incoming[k])
            s[k] = v if k == "daily_loss_limit" else int(v)
    if "no_expiry" in incoming:
        s["no_expiry"] = bool(incoming["no_expiry"])
    if isinstance(incoming.get("charge_rates"), dict):
        caps = {"brokerage_per_order": 1000, "sebi_per_crore": 10000}
        for k in journal.DEFAULT_RATES:
            if k in incoming["charge_rates"]:
                v = float(incoming["charge_rates"][k])
                if not 0 <= v <= caps.get(k, 100):
                    raise journal.TradebookError("Charges can't be negative, and percentages must be 100 or less.")
                s["charge_rates"][k] = v
    if "setups" in incoming:
        s["setups"] = risk.clean_setups(incoming["setups"])
    if "include_late_stops" in incoming:
        s["include_late_stops"] = bool(incoming["include_late_stops"])
    if "default_stop_pct" in incoming:
        v = incoming["default_stop_pct"]
        v = None if v in (None, "") else float(v)
        if v is not None and not 0 < v < 100:
            raise risk.StopError("The default stop has to be between 0 and 100% of the premium.")
        if v != s.get("default_stop_pct"):   # each change applies only to trades entered after now
            s["default_stop_history"].append({"pct": v, "from": datetime.now().isoformat(timespec="seconds")})
    save_settings(s)


def _number(v):
    v = float(v or 0)
    if not 0 <= v < 1e12:   # also refuses "nan" and "inf"
        raise ValueError("number")
    return v


# ---------------------------------------------------------------- adding files

def check_file_type(data):
    """Explain the common wrong file types in plain words, before trying to read the file."""
    if not data:
        raise journal.TradebookError("The file is empty.")
    if len(data) > MAX_UPLOAD:
        raise journal.TradebookError("That file is larger than 10 MB.")
    if data[:4] == b"\xd0\xcf\x11\xe0":
        raise journal.TradebookError("This is an older Excel file (.xls) or it has a password. Open it in Excel or "
                                     "Google Sheets, save it as .xlsx or CSV without a password, then add that file.")
    if data[:4] == b"%PDF":
        raise journal.TradebookError("This is a PDF. Download the Excel or CSV version from your broker instead.")


def file_kind(data):
    """Tradebook or ledger? Reads the file and saves nothing."""
    try:
        check_file_type(data)
        return {"kind": uploads.kind_of(data)}
    except journal.TradebookError as e:
        return {"kind": None, "error": str(e)}


def add_file(kind, data, name):
    check_file_type(data)
    try:
        result = uploads.add(kind, data, name)   # checks the file first; nothing is saved if it fails
    except FRIENDLY:
        raise
    except Exception:   # a damaged or unusual file must never show a technical error
        raise journal.TradebookError("That file couldn't be read. It may be damaged, or not a tradebook or ledger.")
    return {**build_report(), "upload_result": result}


# ---------------------------------------------------------------- backup, restore, erase

BACKUP_FORMAT = "trademirror-backup"
JSON_FILES = {"settings.json": dict, "uploads.json": list, "notes.json": dict, "trade_tags.json": dict,
              "commitments.json": (dict, list), "scenarios.json": (dict, list), "reviews.json": dict, "strategies.json": dict}
UPLOAD_NAME = re.compile(r"(tradebook|ledger)-[0-9]{8}-[0-9]{6}-[0-9a-f]{6}\.(csv|xlsx)")
PICTURE_NAME = re.compile(r"pictures/[0-9a-f]{32}\.jpg")
BAD_BACKUP = "That isn't a TradeMirror backup, or it's damaged. Nothing was changed."


def make_backup():
    files = {}
    for name in JSON_FILES:
        path = os.path.join(DATA_DIR, name)
        if os.path.exists(path):
            with open(path, "rb") as f:
                files[name] = base64.b64encode(f.read()).decode()
    for item in uploads._read_index():
        files["uploads/" + item["file"]] = base64.b64encode(uploads._read_file(item)).decode()
    folder = picture_folder(True)
    for name in sorted(os.listdir(folder)) if os.path.isdir(folder) else []:
        if PICTURE_NAME.fullmatch("pictures/" + name):
            with open(os.path.join(folder, name), "rb") as f:
                files["pictures/" + name] = base64.b64encode(f.read()).decode()
    return {"format": BACKUP_FORMAT, "version": 1, "made": datetime.now().isoformat(timespec="seconds"), "files": files}


def _checked_backup(raw):
    """Decode a backup and check every file in it. Returns {name: bytes}."""
    if len(raw) > MAX_BACKUP:
        raise journal.TradebookError("That backup is too large.")
    try:
        b = json.loads(raw)
        if b["format"] != BACKUP_FORMAT or b["version"] != 1:
            raise ValueError("format")
        files = {k: base64.b64decode(v, validate=True) for k, v in b["files"].items()}
        for name, data in files.items():
            if name in JSON_FILES:
                if not isinstance(json.loads(data), JSON_FILES[name]):
                    raise ValueError(name)
            elif PICTURE_NAME.fullmatch(name):
                if not pictures.is_picture(data):
                    raise ValueError(name)
            elif not (name.startswith("uploads/") and UPLOAD_NAME.fullmatch(name[8:])):
                raise ValueError(name)
        for item in json.loads(files.get("uploads.json", b"[]")):
            if "uploads/" + item["file"] not in files or item["kind"] not in uploads.KINDS:
                raise ValueError("missing upload")
        return files
    except (ValueError, KeyError, TypeError, AttributeError, binascii.Error):
        raise journal.TradebookError(BAD_BACKUP)


def _clear_data():
    os.makedirs(DATA_DIR, exist_ok=True)
    for name in os.listdir(DATA_DIR):   # the folder itself is the browser-storage mount, so keep it
        path = os.path.join(DATA_DIR, name)
        shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)


def _put(files):
    _clear_data()
    for name, data in files.items():
        path = os.path.join(DATA_DIR, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as f:
            f.write(data)


def restore_backup(raw):
    """Replace everything with the backup. If the result can't be shown, put things back."""
    files = _checked_backup(raw)
    before = {k: base64.b64decode(v) for k, v in make_backup()["files"].items()}
    _put(files)
    try:
        report = build_report()
        json.dumps(report)
        return report
    except Exception:
        _put(before)
        raise journal.TradebookError(BAD_BACKUP)


# ---------------------------------------------------------------- requests

def _json(body):
    incoming = json.loads(body or b"{}")
    if not isinstance(incoming, dict):
        raise journal.TradebookError("That couldn't be read. Try again.")
    return incoming


def _set_setup(incoming):
    keys, setup = incoming.get("keys"), incoming.get("setup") or None
    if not isinstance(keys, list) or not 0 < len(keys) <= 2000 or \
            not all(isinstance(k, str) and 0 < len(k) <= 300 for k in keys):
        raise journal.TradebookError("Pick at least one trade first.")
    if setup is not None and setup not in load_settings()["setups"]:
        raise journal.TradebookError("That setup isn't in your list. Add it in Settings first.")
    use_own(saving=True)
    risk.set_setup(keys, setup)


def tag_trades(items, trades, setups):
    """Tag, skip or undo from one-minute tagging. Everything is checked before anything is saved."""
    known = {t["note_key"]: t for t in trades}
    if not isinstance(items, list) or not 0 < len(items) <= 2000:
        raise journal.TradebookError("Pick at least one trade first.")
    states, moods = {}, {}
    for i in items:
        t = known.get(i.get("key")) if isinstance(i, dict) and isinstance(i.get("key"), str) else None
        if not t:
            raise journal.TradebookError("That trade couldn't be found. Reload the page and try again.")
        setup, mood = i.get("setup") or None, i.get("mood") or None
        if setup is not None and setup not in setups and setup != t.get("setup"):
            raise journal.TradebookError("That setup isn't in your list. Add it in Settings first.")
        if mood is not None and mood not in insights.MOODS:
            raise journal.TradebookError("Pick one of the moods shown.")
        states[t["note_key"]] = {"setup": setup, "skipped": bool(i.get("skipped"))}
        moods[t["note_key"]] = mood
    use_own(saving=True)
    risk.set_states(states)
    set_moods(moods)


def _check(incoming):
    r = build_report()
    return playbook.check(r["trades"], incoming, r["rules"], r["commitments"]["active"])


def _similar(incoming):
    """The earlier trades behind one pattern note."""
    r = build_report()
    return {"ids": similar.matches(r["trades"], r["open_positions"], r["rules"], incoming.get("ref"), incoming.get("key"), r["strategies"]["list"])}


def _count_strategy(incoming):
    strategies.choose(strategies_file(use_own()), build_report(), incoming.get("refs"), incoming.get("separate") is True)


def _set_stop(incoming):
    key = incoming.get("key")
    trade = next((t for t in build_report()["trades"] if t.get("note_key") == key), None)
    if not trade:
        raise journal.TradebookError("That trade couldn't be found. Reload the page and try again.")
    use_own(saving=True)
    risk.set_stop(key, trade, incoming.get("stop"))


def _add_picture(incoming):
    pictures.add(build_report()["trades"], incoming.get("key"), incoming.get("image"), picture_folder(use_own()), MAX_PICTURES)


def _remove_picture(incoming):
    pictures.remove(build_report()["trades"], incoming.get("key"), picture_folder(use_own()))


def _save_scenario(incoming):
    if not use_own():
        raise journal.TradebookError("Scenarios are tracked on your own trades. Add your tradebook to save one.")
    simulator.save(incoming.get("rules"), incoming.get("name"))


# Each of these changes something, then the page gets a fresh report.
CHANGES = {
    "/api/settings": update_settings,
    "/api/files/remove": lambda i: uploads.remove(str(i.get("id") or "")),
    "/api/note": lambda i: save_note(i.get("key"), i.get("mood"), i.get("text")),
    "/api/picture/add": _add_picture,
    "/api/picture/remove": _remove_picture,
    "/api/tags/quick": lambda i: tag_trades(i.get("items"), build_report()["trades"], load_settings()["setups"]),
    "/api/tags/setup": _set_setup,
    "/api/tags/stop": _set_stop,
    "/api/commitment/create": lambda i: commitments.create(i.get("kind"), i.get("params"), i.get("week")),
    "/api/commitment/drop": lambda i: commitments.drop(str(i.get("id") or "")),
    "/api/commitment/repeat": lambda i: commitments.repeat(str(i.get("id") or "")),
    "/api/scenario/save": _save_scenario,
    "/api/scenario/delete": lambda i: simulator.delete(str(i.get("id") or "")),
    "/api/review/done": finish_review,
    "/api/strategies": _count_strategy,
    "/api/erase": lambda i: _clear_data(),
}


def _route(path, body, name):
    if path == "/api/report":
        return build_report()
    if path in CHANGES:
        CHANGES[path](_json(body))
        return build_report()
    if path == "/api/upload":
        return add_file("tradebook", body, name)
    if path == "/api/upload-ledger":
        return add_file("ledger", body, name)
    if path == "/api/file-kind":
        return file_kind(body)
    if path == "/api/picture":
        return pictures.read(_json(body).get("chart"), picture_folder(use_own()))
    if path == "/api/check":
        return _check(_json(body))
    if path == "/api/similar":
        return _similar(_json(body))
    if path == "/api/simulate":
        r = build_report()
        return simulator.simulate(r["trades"], _json(body).get("rules"), r["open_entries"])
    if path == "/api/backup":
        return make_backup()
    if path == "/api/restore":
        return restore_backup(body)
    return None


def handle(path, body=b"", name=""):
    """Answer one request. Returns (ok, JSON text)."""
    try:
        out = _route(path, bytes(body), name)
        return (False, json.dumps({"error": "Not found"})) if out is None else (True, json.dumps(out))
    except FRIENDLY as e:
        return False, json.dumps({"error": str(e)})
    except (ValueError, TypeError, OverflowError):
        return False, json.dumps({"error": "Please enter numbers only."})
