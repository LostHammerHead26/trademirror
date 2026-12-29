"""Chart pictures: one picture per entry, so you can see what you were looking at when you took a trade.

A picture belongs to the decision to enter (contract, entry time and side), the same grouping one-minute
tagging uses. So a position closed in parts shares one picture, and adding the same file again, or more
files, never loses it. The page shrinks each picture and redraws it as a plain JPEG first, which also
drops hidden details such as the place a photo was taken. Pictures are never part of any calculation.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import os
import re

MAX_BYTES = 2 * 1024 * 1024        # after the page has shrunk it; most are 100 to 300 KB
NAME = re.compile(r"[0-9a-f]{32}")
GONE = "That picture couldn't be found. Reload the page and try again."


class PictureError(Exception):
    """A problem to show in plain words."""


def name_for(trade):
    """A lasting file name for the trade's entry. It gives nothing away about the trade."""
    return hashlib.sha256("|".join([trade["key"], trade["entry"], trade["direction"]]).encode()).hexdigest()[:32]


def is_picture(data):
    """A complete JPEG of a sensible size (a cut-off file has no end marker)."""
    return len(data) <= MAX_BYTES and data[:3] == b"\xff\xd8\xff" and data[-2:] == b"\xff\xd9"


def _path(folder, name):
    return os.path.join(folder, name + ".jpg")


def attach(trades, folder):
    """Add `chart` to every trade: None, or the picture's name and when it was saved ("name.time"),
    which changes when the picture is replaced. The picture itself is fetched only when it's shown."""
    try:
        saved = {f.name[:-4]: int(f.stat().st_mtime * 1000) for f in os.scandir(folder) if f.name.endswith(".jpg")}
    except OSError:
        saved = {}
    for t in trades:
        name = name_for(t)
        t["chart"] = f"{name}.{saved[name]}" if name in saved else None
    return trades


def _trade(trades, key):
    t = next((t for t in trades if t.get("note_key") == key), None)
    if not t:
        raise PictureError("That trade couldn't be found. Reload the page and try again.")
    return t


def add(trades, key, image, folder, max_total=None):
    """Save (or replace) the picture for a trade's entry. `image` is the JPEG as base64 text."""
    t = _trade(trades, key)
    try:
        data = base64.b64decode(image, validate=True)
    except (binascii.Error, TypeError, ValueError):
        raise PictureError("That picture couldn't be read. Try another one.")
    if len(data) > MAX_BYTES:
        raise PictureError("That picture is too large. Try a smaller one.")
    if not is_picture(data):
        raise PictureError("That picture couldn't be read. Try another one.")
    os.makedirs(folder, mode=0o700, exist_ok=True)
    path = _path(folder, name_for(t))
    if max_total:
        used = sum(f.stat().st_size for f in os.scandir(folder) if f.path != path)
        if used + len(data) > max_total:
            raise PictureError(f"Your chart pictures already take up {max_total // 1048576} MB, the most this can hold. "
                               "Remove some you no longer need first.")
    tmp = path + ".tmp"
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as f:   # readable by you only
        f.write(data)
    os.replace(tmp, path)


def remove(trades, key, folder):
    try:
        os.remove(_path(folder, name_for(_trade(trades, key))))
    except FileNotFoundError:
        pass   # already gone, which is what was asked for


def read(ref, folder):
    """The picture behind a trade's `chart` value, ready for the page to show."""
    name = str(ref or "").split(".")[0]
    if not NAME.fullmatch(name):
        raise PictureError(GONE)
    try:
        with open(_path(folder, name), "rb") as f:
            return {"image": "data:image/jpeg;base64," + base64.b64encode(f.read()).decode()}
    except OSError:
        raise PictureError(GONE)
