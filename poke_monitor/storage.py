"""Reads and writes save.json: settings, pets, and small bits of app state."""
import json
import logging
import os

from .config import SAVE_FILE

log = logging.getLogger(__name__)

SAVE_VERSION = 1


def load(path: str = SAVE_FILE) -> dict:
    """The saved data, or {} if there is none. An unreadable file is set aside
    as save.json.bad rather than overwritten."""
    try:
        with open(path, encoding="utf8") as f:
            data = json.load(f)
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        log.warning("Couldn't read %s (%s); starting fresh", path, exc)
        try:
            os.replace(path, path + ".bad")
        except OSError:
            pass
        return {}


def save(data: dict, path: str = SAVE_FILE) -> None:
    """Write aside, then swap in, so a crash never leaves half a file."""
    partial = path + ".partial"
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(partial, "w", encoding="utf8") as f:
            json.dump({"version": SAVE_VERSION, **data}, f, indent=2)
        os.replace(partial, path)
    except OSError as exc:  # full disk, locked file: carry on, just unsaved
        log.warning("Couldn't save %s: %s", path, exc)
