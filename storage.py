"""Where the API key, the scheduling opt-in and the record of sent posts live.

None of them goes into a workflow or an image. The folder is ComfyUI's "__supabird" system user folder,
which ComfyUI does not serve over HTTP.
"""

import json
import os
import time
from pathlib import Path

import folder_paths

MAX_ENTRIES = 500


def folder():
    return os.path.join(folder_paths.get_user_directory(), "__supabird")


def key_file():
    return os.path.join(folder(), "api_key.txt")


def api_key():
    try:
        with open(key_file(), encoding="utf-8-sig") as f:
            key = f.read().strip()
    except FileNotFoundError:
        key = ""
    if not key:
        raise ValueError(f"No SupaBird API key. Put the key in this file: {key_file()}")
    if not key.isascii() or any(c.isspace() for c in key):
        raise ValueError("The SupaBird API key has spaces or unusual characters in it. Copy it again.")
    return key


def scheduling_file():
    return os.path.join(folder(), "allow_scheduling.txt")


def scheduling_allowed():
    """Only the owner of this computer can turn scheduling on: nothing in a workflow reaches this file."""
    try:
        with open(scheduling_file(), encoding="utf-8-sig") as f:
            return f.read().strip().lower() == "yes"
    except (FileNotFoundError, UnicodeDecodeError):
        return False


def _ledger_path():
    return os.path.join(folder(), "sent.json")


def _load():
    try:
        with open(_ledger_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (FileNotFoundError, ValueError):
        return {}


def _save(data):
    os.makedirs(folder(), exist_ok=True)
    tmp = _ledger_path() + ".tmp"
    Path(tmp).write_text(json.dumps(data), encoding="utf-8")
    os.replace(tmp, _ledger_path())


def lookup(digest):
    return _load().get(digest)


def record(digest, entry):
    data = _load()
    data.pop(digest, None)
    data[digest] = {**entry, "at": int(time.time())}
    while len(data) > MAX_ENTRIES:
        data.pop(next(iter(data)))
    _save(data)


def forget(digest):
    data = _load()
    if data.pop(digest, None) is not None:
        _save(data)
