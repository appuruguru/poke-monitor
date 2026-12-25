"""Asks GitHub whether a newer release exists. Only tells the user; it never
downloads or installs anything."""
import json
import re
import urllib.request

from . import __version__
from .config import APP_ID

_REPO = "appuruguru/poke-monitor"
RELEASES_URL = f"https://github.com/{_REPO}/releases/latest"
_API_URL = f"https://api.github.com/repos/{_REPO}/releases/latest"


def parse_version(text: str) -> tuple[int, ...] | None:
    match = re.fullmatch(r"v?(\d+)\.(\d+)\.(\d+)", text.strip())
    return tuple(int(part) for part in match.groups()) if match else None


def is_newer(tag: str, current: str = __version__) -> bool:
    theirs, ours = parse_version(tag), parse_version(current)
    return theirs is not None and ours is not None and theirs > ours


def newer_release() -> str | None:
    """The newer version ("1.2.0"), or None if up to date. Raises OSError or
    ValueError if GitHub can't be reached or understood."""
    req = urllib.request.Request(
        _API_URL, headers={"User-Agent": f"{APP_ID}/{__version__}", "Accept": "application/vnd.github+json"}
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        data = json.load(resp)
    tag = data.get("tag_name") if isinstance(data, dict) else None
    return tag.strip().lstrip("v") if isinstance(tag, str) and is_newer(tag) else None
