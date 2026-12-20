"""Turning a Notion Name into 'what to look up': triggers, years, DLC, IGDB links."""

import re

from . import config as cfg
from .textutil import clean_title

# https://www.igdb.com/games/mega-man-64   (scheme and www optional; trailing path/query ignored)
IGDB_URL_RE = re.compile(r"(?<![\w.\-])(?:https?://)?(?:www\.)?igdb\.com/games/([A-Za-z0-9][A-Za-z0-9_\-]*)",
                         re.IGNORECASE)

# A "(1999)" at the end of a name only counts as a release year when it is plausible;
# anything else (e.g. "(0000)") stays part of the name.
YEAR_MIN, YEAR_MAX = 1940, 2100


def extract_igdb_slug(text):
    m = IGDB_URL_RE.search(text or "")
    return m.group(1).lower() if m else None


def strip_trigger(raw):
    """Return the game text inside a trigger (;;Name or {{Name}}), or None if not triggered."""
    raw = clean_title(raw)
    for opener, closer in cfg.trigger_pairs():
        if raw.startswith(opener):
            inner = raw[len(opener):].rstrip()
            if closer and inner.endswith(closer):
                inner = inner[:-len(closer)]
            return clean_title(inner)
    return None


def parse_title(raw):
    """
    -> {"type": "url",  "slug": "mega-man-64"}
       {"type": "dlc",  "base": ..., "dlc": ...}
       {"type": "game", "query": ..., "year": 2023 or None}
    """
    raw = clean_title(raw)

    slug = extract_igdb_slug(raw)
    if slug:
        return {"type": "url", "slug": slug}

    stripped = strip_trigger(raw)
    content = stripped if stripped is not None else raw

    if "DLC -" in content:
        base, dlc = content.split("DLC -", 1)
        return {"type": "dlc", "base": clean_title(base), "dlc": clean_title(dlc)}

    year = None
    ym = re.search(r"\((\d{4})\)\s*$", content)
    if ym and YEAR_MIN <= int(ym.group(1)) <= YEAR_MAX:
        year = int(ym.group(1))
        content = clean_title(content[:ym.start()])

    return {"type": "game", "query": content, "year": year}
