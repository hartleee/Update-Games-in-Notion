"""Pure text helpers: cleaning, name normalisation, fuzzy similarity, timestamps."""

import re
import unicodedata
from datetime import datetime, timedelta, UTC

from rapidfuzz import fuzz

from . import config as cfg

# letters that don't decompose into "base letter + accent"
_FOLD = str.maketrans({"ß": "ss", "æ": "ae", "œ": "oe", "ø": "o", "đ": "d", "ł": "l", "þ": "th"})


def clean_title(text):
    if not text:
        return ""
    text = text.replace("\n", " ").replace("\r", " ").replace("\t", " ")
    return re.sub(r"\s+", " ", text).strip()


def apply_replacements(text):
    out = text
    for k in sorted(cfg.QUERY_REPLACEMENTS, key=len, reverse=True):
        pattern = r"(?<!\w)" + re.escape(k) + r"(?!\w)"
        out = re.sub(pattern, cfg.QUERY_REPLACEMENTS[k], out, flags=re.IGNORECASE)
    return clean_title(out)


def compare_key(text):
    """
    Loose form used to compare names: swaps applied, accents and apostrophes dropped,
    punctuation ignored, no leading 'the'. Non-Latin scripts are kept as they are.
    """
    t = apply_replacements(text or "")
    t = "".join(c for c in unicodedata.normalize("NFKD", t) if not unicodedata.combining(c))
    t = t.lower().translate(_FOLD).replace("&", " and ")
    t = re.sub(r"['‘’`]", "", t)
    t = re.sub(r"[\W_]+", " ", t).strip()
    return re.sub(r"^the\s+", "", t)


def similarity(a, b):
    """0..1 similarity of two compare_key strings (rapidfuzz)."""
    if not a or not b:
        return 0.0
    return max(fuzz.ratio(a, b), fuzz.token_sort_ratio(a, b)) / 100.0


def query_variants(query):
    """The query plus a few spelling variants to try when the first finds nothing."""
    base = apply_replacements(query)
    no_apostrophes = re.sub(r"['’]", "", base)
    variants = [
        base,
        clean_title(re.sub(r"[:\-–—'’!?.]", " ", base)),
        clean_title(re.sub(r"[:\-–—!?.]", " ", no_apostrophes)),
    ]

    if "&" in base:
        variants.append(clean_title(base.replace("&", "and")))
    if re.search(r"\band\b", base, flags=re.IGNORECASE):
        variants.append(clean_title(re.sub(r"\band\b", "&", base, flags=re.IGNORECASE)))

    seen, out = set(), []
    for v in variants:
        if v and v.lower() not in seen:
            seen.add(v.lower())
            out.append(v)
    return out


# ---- dates ------------------------------------------------------------------

def ts_to_dt(ts):
    """
    UTC datetime for a unix timestamp. Done with date arithmetic because
    datetime.fromtimestamp() fails for negative values (games before 1970) on Windows.
    """
    return datetime(1970, 1, 1, tzinfo=UTC) + timedelta(seconds=ts)


def year_of(game):
    ts = game.get("first_release_date")
    return ts_to_dt(ts).year if ts is not None else None


def release_date_str(game):
    """YYYY-MM-DD of a game's first release, or None."""
    ts = game.get("first_release_date")
    return ts_to_dt(ts).date().isoformat() if ts is not None else None


def now_iso():
    """Current local time as an ISO string with UTC offset (for Notion date fields)."""
    return datetime.now().astimezone().isoformat(timespec="seconds")


# ---- misc -------------------------------------------------------------------

def clean_option(name):
    """Notion multi-select names can't contain commas and max out at 100 chars."""
    return name.replace(",", "")[:100]


def hours(value):
    try:
        v = float(value)
    except (TypeError, ValueError):
        return None
    return round(v, 1) if v > 0 else None
