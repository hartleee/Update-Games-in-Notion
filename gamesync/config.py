"""
Settings for the Notion game sync.  Everything you might want to tweak lives here.

HOW A ROW GETS SYNCED
  A row is synced when ANY of these is true:
    1. The Name starts with the trigger:   ;;Game Name     or   ;;Game Name (2023)
       (also accepted: ;;Game Name;;  and the legacy styles in EXTRA_TRIGGERS)
    2. The Name contains an IGDB link:     https://www.igdb.com/games/mega-man-64
    3. The "Sync" checkbox is checked (the Name can then be written normally).
       If the row's "IGDB" column holds an IGDB link, that exact game is used (no searching),
       so "paste the link into the IGDB column + tick Sync" works too.
  DLC:  ;;Base Game DLC - DLC Name

  After a successful sync the Name becomes the official IGDB name and "Sync" is unchecked.
"""

import os
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"   # cache.json, state.json, sync.log, dry_run_report.html, lock file

load_dotenv(BASE_DIR / ".env")
load_dotenv()  # also honour a .env in the current folder (does not override)

# =============================================================================
# MODES  (also settable from the command line: see README)
# =============================================================================

DRY_RUN = False          # True = write nothing to Notion; produce data/dry_run_report.html
UNATTENDED = False       # True = no browser, no prompts (for scheduled runs)
REFRESH_STEAM = False    # also refresh Steam review counts on rows that were synced earlier
REFRESH_ONLY = False     # ONLY refresh Steam review counts (skip the normal sync)
FORCE_REFRESH = False    # ignore the "refreshed recently" age check
FIND_DUPLICATES = False  # only report rows that describe the same game (nothing is synced)

# =============================================================================
# TRIGGERS
# =============================================================================

TRIGGER_PREFIX = ";;"
# Older styles that still count as a trigger. Make this [] to turn them off.
EXTRA_TRIGGERS = [("{{", "}}"), ("@@", "@@")]

# =============================================================================
# SEARCH EDGE CASES
# =============================================================================

# Text swaps applied to every search (case-insensitive, whole phrase only).
# Use this for "Warhammer 40K" vs "Warhammer 40,000" style problems.
# Left side = what you might type, right side = what IGDB calls it.
QUERY_REPLACEMENTS = {
    "warhammer 40k": "warhammer 40,000",
    "warhammer 40000": "warhammer 40,000",
    "warhammer 40 000": "warhammer 40,000",
    "middle earth": "middle-earth",
    # "cod": "call of duty",
    # "gta": "grand theft auto",
}

# Hard overrides: when a name always resolves wrong, pin it to an IGDB game ID.
# Key = the name as you'd type it (case/punctuation ignored), value = IGDB id. Example:
#   "some tricky game": 12345,
# (Or just paste the game's IGDB link into the Name instead.)
NAME_OVERRIDES = {
}

# Which IGDB game types count as a "game" when searching by name:
#   0 main game, 8 remake, 9 remaster, 11 port, 10 expanded game, 4 standalone expansion
#   (1 dlc, 2 expansion ...). A game missing from searches may simply be a type that is
#   not listed here, e.g. a port. Pasting its IGDB link works regardless of type.
ALLOWED_GAME_TYPES = (0, 8, 9)

# IGDB renamed "category" to "game_type". If IGDB ever breaks this again, change it here.
IGDB_TYPE_FIELD = "game_type"

# When you give a year, ONLY games released that year are searched.
# Set to True to retry without the year if nothing is found for that year.
YEAR_FALLBACK_TO_ANY_YEAR = False

# Auto-pick vs ask-me tuning (scores run 0..1):
AUTO_PICK_MIN_SCORE = 0.60   # best match must be at least this similar to the query
AUTO_PICK_GAP = 0.15         # ...and beat the runner-up by at least this much
MAX_CANDIDATES = 8           # most choices shown per game in the picker
POPULARITY_WEIGHT = 0.30     # how much rating count influences picker ordering (0..1)

# =============================================================================
# STEAM / REFRESH
# =============================================================================

STEAM_REVIEW_LANGUAGE = "all"      # "all" or e.g. "english"
REFRESH_MIN_AGE_DAYS = 7           # --refresh-steam skips rows synced/refreshed more recently
REFRESH_RETRY_MISSING_DAYS = 30    # rows with no Steam page are re-checked this rarely

# =============================================================================
# DUPLICATE ROWS
# =============================================================================

CHECK_DUPLICATES = True            # after a sync, warn when a synced row now repeats another game
MARK_DUPLICATES_IN_STATUS = True   # ...and say so in that row's "Sync Status" (if you have the column)

# =============================================================================
# HOWLONGTOBEAT MATCHING
# =============================================================================

# Every HowLongToBeat candidate is scored (name, release year, developer, ...). A game is only
# filled in when its best candidate reaches this score: no data beats the wrong game's data.
# Typical scores: exact name + same year ~1.4, exact name alone 1.25, a near miss ~0.8.
HLTB_MIN_SCORE = 0.85

# When a game keeps matching wrongly (or not at all), pin it to its HowLongToBeat id: the number at
# the end of its page address, howlongtobeat.com/game/62941. Key = IGDB id or the game's name.
#   HLTB_OVERRIDES = {113112: 62941, "some tricky game": 12345}
# (An "HLTB ID" column in Notion does the same thing per row.)
HLTB_OVERRIDES = {
}

# =============================================================================
# UNATTENDED / PERFORMANCE / LOGGING
# =============================================================================

# Unattended runs skip rows that failed recently (unless you edit the Name), so a bad
# name isn't re-searched every run. Interactive runs always retry.
RETRY_FAILED_AFTER_HOURS = 24

CLEAR_IGDB_CACHE_ON_START = False
PICKER_TIMEOUT_MINUTES = 90   # the picker page gives up (skips every row) after this long; 0 = wait forever
MAX_WORKERS = 6          # pages processed at once
LOG_TO_FILE = True       # also write everything to data/sync.log
QUIET = False            # True = no console output (used by the tests)

# =============================================================================
# NOTION PROPERTY NAMES
# =============================================================================

PROP_TITLE = "Name"
PROP_SYNC = "Sync"                 # Checkbox
PROP_LAST_SYNCED = "Last Synced"   # Date
PROP_STATUS = "Sync Status"        # optional: Text or Select
PROP_COVER = "Cover"
PROP_PLATFORMS = "Platforms"
PROP_RELEASE = "Release date"
PROP_DEVELOPER = "Developer"
PROP_GENRES = "Genres"
PROP_FRANCHISES = "Franchises"
PROP_TTC_MAIN = "Time to complete (Main Story)"
PROP_TTC_EXTRA = "Time to complete (Main + Sides)"
PROP_TTC_COMPLETE = "Time to complete (Completionist)"
PROP_STEAM_POS = "Steam Positive Reviews"
PROP_STEAM_NEG = "Steam Negative Reviews"
PROP_STEAM_TOTAL = "Steam Total Reviews"

# Optional properties: filled when they exist in your database, silently ignored otherwise.
PROP_IGDB_ID = "IGDB ID"               # Number - makes review refreshes exact and fast
PROP_STEAM_APPID = "Steam App ID"      # Number - same
PROP_PERSPECTIVE = "Player Perspective"  # Multi-select
PROP_MODES = "Game Modes"              # Multi-select
PROP_THEMES = "Themes"                 # Multi-select
PROP_IGDB_URL = "IGDB"                 # URL - the game's IGDB page; filled on every sync, used for exact lookups
PROP_HLTB_ID = "HLTB ID"               # Number - the matched HowLongToBeat id; type one in to correct a bad match


# =============================================================================
# HELPERS (not settings)
# =============================================================================

def trigger_pairs():
    return [(TRIGGER_PREFIX, TRIGGER_PREFIX)] + list(EXTRA_TRIGGERS)


def notion_headers():
    return {
        "Authorization": f"Bearer {os.getenv('NOTION_TOKEN')}",
        "Content-Type": "application/json",
        "Notion-Version": os.getenv("NOTION_VERSION") or "",
    }


def validate_env():
    needed = ["NOTION_TOKEN", "NOTION_VERSION", "DATABASE_ID", "IGDB_CLIENT_ID", "TWITCH_CLIENT_SECRET"]
    missing = [k for k in needed if not os.getenv(k)]
    if missing:
        raise ValueError(f"Required key(s) not found in environment variables: {', '.join(missing)}")
