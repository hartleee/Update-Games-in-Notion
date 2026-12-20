"""`--check`: confirm the setup works before the first real run (keys, Notion columns, services)."""

import importlib
import os
import re

import requests

from . import config as cfg
from . import httputil, igdb, notion, schema, steam
from .logutil import log
from .schema import FAIL, INFO, OK, WARN

NOTION_VERSION_MIN = "2025-09-03"   # the first version with data sources


def _have(*names):
    return all(os.getenv(n) for n in names)


# =============================================================================
# INDIVIDUAL CHECKS: each appends (level, text) lines
# =============================================================================

def check_env(add):
    for name in ("NOTION_TOKEN", "NOTION_VERSION", "DATABASE_ID", "IGDB_CLIENT_ID", "TWITCH_CLIENT_SECRET"):
        if os.getenv(name):
            add(OK, f"{name} is set")
        else:
            add(FAIL, f"{name} is missing: add it to your .env file (see .env.example)")
    version = os.getenv("NOTION_VERSION") or ""
    if version:
        if not re.fullmatch(r"\d{4}-\d\d-\d\d", version):
            add(FAIL, f"NOTION_VERSION '{version}' does not look like a date such as {NOTION_VERSION_MIN}")
        elif version < NOTION_VERSION_MIN:
            add(FAIL, f"NOTION_VERSION {version} is too old: use {NOTION_VERSION_MIN} or newer (data sources)")


def check_packages(add):
    for module, pip_name in (("requests", "requests"), ("dotenv", "python-dotenv"),
                             ("rapidfuzz", "rapidfuzz"), ("howlongtobeatpy", "howlongtobeatpy")):
        try:
            importlib.import_module(module)
            add(OK, f"package {pip_name} is installed")
        except ImportError:
            add(FAIL, f"package {pip_name} is missing: pip install -r requirements.txt")


def check_notion(add):
    """Returns the database schema {name: type} or None."""
    if not _have("NOTION_TOKEN", "NOTION_VERSION", "DATABASE_ID"):
        add(INFO, "Notion not checked: its keys are missing")
        return None
    try:
        found = notion.get_schema()
    except requests.HTTPError as e:
        code = getattr(e.response, "status_code", None)
        if code == 401:
            add(FAIL, "Notion rejected NOTION_TOKEN (401): copy the integration's secret again")
        elif code in (403, 404):
            add(FAIL, f"Notion cannot see the database ({code}): open the database in Notion, click "
                      "... > Connections and add your integration; also check DATABASE_ID")
        else:
            add(FAIL, f"Notion request failed: {e}")
        return None
    except Exception as e:
        hint = " (NOTION_VERSION must be 2025-09-03 or newer)" if "data source" in str(e) else ""
        add(FAIL, f"Notion check failed: {e}{hint}")
        return None
    if not found:
        add(FAIL, "Notion: the database has no readable properties")
        return None
    add(OK, f"Notion: connected, {len(found)} properties found")
    try:
        flagged = [p for p in notion.get_pages() if notion.should_sync(p)]
        add(INFO, f"Notion: {len(flagged)} row(s) are flagged for sync right now")
    except Exception as e:
        add(WARN, f"Notion: could not run the row filter ({e})")
    return found


def check_igdb(add):
    if not _have("IGDB_CLIENT_ID", "TWITCH_CLIENT_SECRET"):
        add(INFO, "IGDB not checked: its keys are missing")
        return
    try:
        token = igdb.get_token(force=True)
        add(OK, "IGDB: Twitch accepted IGDB_CLIENT_ID / TWITCH_CLIENT_SECRET")
    except Exception as e:
        add(FAIL, f"IGDB: could not get a token ({e}): check IGDB_CLIENT_ID and TWITCH_CLIENT_SECRET")
        return
    probes = [
        ("the game-type filter", f"fields name; where {igdb.type_filter()}; limit 1;", "games",
         f"IGDB_TYPE_FIELD ('{cfg.IGDB_TYPE_FIELD}') or ALLOWED_GAME_TYPES in config.py may be out of date"),
        ("link lookups (slug)", 'fields name, slug; where slug = "hades"; limit 1;', "games", ""),
        ("batched searches (multiquery)", 'query games "q0" { fields name; limit 1; };', "multiquery", ""),
    ]
    for what, body, endpoint, hint in probes:
        try:
            igdb.post(body, token, endpoint=endpoint)
            add(OK, f"IGDB: {what} works")
        except Exception as e:
            add(FAIL, f"IGDB: {what} failed ({e}). {hint}".strip())


def check_steam(add):
    result = steam.fetch_reviews(220)    # Half-Life 2
    if result and result is not steam.MISSING:
        add(OK, "Steam: review counts reachable")
    else:
        add(WARN, "Steam: could not read review counts (a temporary problem, or a blocked network)")


def check_hltb(add):
    try:
        from howlongtobeatpy import HowLongToBeat
        client = HowLongToBeat()
        results = client.search("Hades")
        if results:
            add(OK, "HowLongToBeat: search works")
        else:
            add(WARN, "HowLongToBeat: search returned nothing. The site may be down, or the library "
                      "is out of date: pip install -U howlongtobeatpy")
        if hasattr(client, "search_from_id"):
            add(OK, "HowLongToBeat: lookups by id (overrides) are supported")
        else:
            add(WARN, "HowLongToBeat: this version of the library cannot look up an id, so HLTB ID "
                      "overrides will not work: pip install -U howlongtobeatpy")
    except Exception as e:
        add(WARN, f"HowLongToBeat: check failed ({e})")


def check_data_dir(add):
    try:
        cfg.DATA_DIR.mkdir(parents=True, exist_ok=True)
        probe = cfg.DATA_DIR / ".write-test"
        probe.write_text("ok")
        probe.unlink()
        add(OK, f"the data folder is writable ({cfg.DATA_DIR})")
    except OSError as e:
        add(FAIL, f"cannot write to the data folder {cfg.DATA_DIR}: {e}")


# =============================================================================
# RUNNING THEM
# =============================================================================

def collect(live=True):
    """All findings as [(level, text)]. live=False skips every network check."""
    results = []

    def add(level, text):
        results.append((level, text))

    check_env(add)
    check_packages(add)
    check_data_dir(add)
    if live:
        found = check_notion(add)
        if found is not None:
            for level, text in schema.compare(found):
                add(level, f"property {text}")
        check_igdb(add)
        check_steam(add)
        check_hltb(add)
    return results


def run_checks(live=True):
    """Print the findings; returns a process exit code (1 when anything FAILed)."""
    results = collect(live)
    log("Setup check")
    log("-" * 60)
    for level, text in results:
        log(f"  [{level:^4}] {text}")
    counts = {lvl: sum(1 for l, _ in results if l == lvl) for lvl in (OK, WARN, FAIL)}
    log("-" * 60)
    log(f"{counts[OK]} ok, {counts[WARN]} warning(s), {counts[FAIL]} problem(s)")
    if counts[FAIL]:
        log("Fix the [FAIL] lines above, then run --check again.")
    else:
        log("Looks good. Try:  python notion_game_sync.py --dry-run")
    return 1 if counts[FAIL] else 0
