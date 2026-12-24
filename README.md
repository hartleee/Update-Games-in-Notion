# Notion game sync

Fill a Notion games database from **IGDB** (cover, platforms, genres, developer, release date, ...),
**HowLongToBeat** (hours to complete) and **Steam** (review counts), while keeping your own columns
(priority, ratings, who plays it, ...) for sorting and filtering.

Also check out [this project](https://github.com/RedSkiesReaperr/notion-igdb-autocomplete) which does something similar and is written in Go. I needed syncing from Steam and HLTB as well, so I decided to build this version. 

## AI Disclosure
This project was developed with assistance from AI coding tools: Anthropic's Claude and OpenAI's ChatGPT. They were used to write and refactor code, write tests, and draft documentation. I defined the requirements, reviewed the changes, and ran the code against my own Notion database.

## Setup

```
pip install -r requirements.txt          # add requirements-dev.txt to run the tests with pytest
cp .env.example .env                     # then fill it in
python notion_game_sync.py --check       # confirms keys, Notion columns and services
python notion_game_sync.py --dry-run     # look before you leap
```

`.env` needs: `NOTION_TOKEN`, `NOTION_VERSION`, `DATABASE_ID`, `IGDB_CLIENT_ID`, `TWITCH_CLIENT_SECRET`.

Add `data/` to `.gitignore` (cache, state, log, dry-run report and lock file live there).

## Using it

A row is synced when **any** of these is true:

| You do this | Example |
|---|---|
| Start the Name with `;;` | `;;Hades`  `;;Hades (2020)`  `;;Hades;;` |
| Paste an IGDB link into the Name | `https://www.igdb.com/games/mega-man-64` |
| Tick the **Sync** checkbox on a normally-named row | `Hades` + Sync |
| Paste an IGDB link into the **IGDB** column and tick Sync | the exact game, whatever the Name says |
| DLC | `;;Skyrim DLC - Dawnguard` |

- A year in brackets restricts the search to games released that year.
- An IGDB link skips searching entirely, and ignores the game-type filter, so ports, DLC and odd
  entries work. If a game is missing from name searches, it may be a type that is not in
  `ALLOWED_GAME_TYPES` (config.py), or just paste its link.
- After a successful sync the Name becomes the official IGDB name and **Sync** is unchecked.
- Only **empty** cells are filled (Franchises are merged). Your own edits are never overwritten.
- If several games match a name, the run carries on and collects them. At the end a page opens in
  your browser with one card per game (cover, developer/publisher, platforms, genre / perspective /
  mode / theme tags; best guess first). Pick one, or Skip.

## Notion properties

| Property | Type | Required |
|---|---|---|
| Name | Title | yes |
| Sync | Checkbox | yes |
| Last Synced | Date | yes (stamped on every sync / refresh) |
| Cover | Files & media | yes |
| Platforms, Genres, Franchises | Multi-select | yes |
| Release date | Date | yes |
| Developer | Text | yes |
| Time to complete (Main Story / Main + Sides / Completionist) | **Number** | yes |
| Steam Positive / Negative / Total Reviews | **Number** | yes |
| Sync Status | Text or Select | optional: "Synced ...", "No match ...", "Needs choice ..." |
| IGDB | URL | optional: the game's IGDB page, written on every sync; paste one and tick Sync to pin the game |
| IGDB ID, Steam App ID | Number | optional: makes review refreshes exact and fast |
| HLTB ID | Number | optional: filled automatically; type another HowLongToBeat id to fix a bad match |
| Player Perspective, Game Modes, Themes | Multi-select | optional: filled when present |

A missing or wrong-typed property is skipped with a one-time warning rather than failing the row.
Property names are all set at the bottom of `gamesync/config.py`.

## Modes

```
python notion_game_sync.py                        normal run (opens the picker if needed)
python notion_game_sync.py --dry-run              write nothing; open data/dry_run_report.html
python notion_game_sync.py --unattended           scheduled runs: no browser, no prompts
python notion_game_sync.py --refresh-steam        also refresh Steam review counts on due rows
python notion_game_sync.py --refresh-only         only refresh Steam review counts
python notion_game_sync.py --refresh-only --force-refresh   every row, ignoring the age check
python notion_game_sync.py --check                setup check (keys, columns, services); exit code 1 on problems
python notion_game_sync.py --find-duplicates      report rows that look like the same game (nothing is changed)
```

`DRY_RUN`, `UNATTENDED`, `REFRESH_STEAM` and `REFRESH_ONLY` can also be switched on permanently in `config.py`.

**Refreshing reviews** overwrites the three Steam count columns. A row is "due" when its **Last Synced**
(or the last refresh) is older than `REFRESH_MIN_AGE_DAYS` (7). Rows with no Steam page are re-checked
only every `REFRESH_RETRY_MISSING_DAYS` (30). With **Steam App ID** or **IGDB ID** columns the lookup
is exact and cheap; without them the row's name and release year are searched on IGDB, and ambiguous
names are skipped.

**Duplicates.** After a sync, any row that now repeats another row's game (same IGDB id/link, or the same
name) is logged as `[DUPLICATE]`, shown in the dry-run report, and its Sync Status says "Possible duplicate
of ...". Only rows involved in that run are reported; `--find-duplicates` checks the whole database and
writes `data/duplicates_report.html`. Turn off with `CHECK_DUPLICATES` / `MARK_DUPLICATES_IN_STATUS`.

**HowLongToBeat matching** scores each result on name, release year, developer and type (DLC and mods are
penalised) and refuses matches below `HLTB_MIN_SCORE`. Misses are listed at the end of a run and never
cached. Force a game with `HLTB_OVERRIDES` in `config.py` or by typing an id into the **HLTB ID** column.

If nobody answers the picker page within `PICKER_TIMEOUT_MINUTES` (90), the undecided rows are skipped.

### Unattended (scheduled) runs

The script polls: it has to be started by a scheduler. A run with nothing flagged makes two Notion
calls and exits, so every 15 minutes is cheap. Windows Task Scheduler (adjust paths):

```
schtasks /Create /TN "NotionGameSync" /SC MINUTE /MO 15 /TR "\"C:\path\to\pythonw.exe\" \"C:\path\to\notion_game_sync.py\" --unattended"
```

A weekly review refresh is a second task: `... --unattended --refresh-only`.

Unattended runs leave rows with several possible matches alone and set **Sync Status** to
"Needs choice"; run the script normally when convenient and the picker opens for them.
Rows that failed are not retried for 24 hours unless you edit the Name. Only one run can be active
at a time (lock file), and everything is logged to `data/sync.log`.

## Layout

```
notion_game_sync.py      entry point
gamesync/
  config.py              ALL settings: modes, triggers, edge-case swaps, property names
  runner.py              orchestration + command line
  titles.py              Name parsing: triggers, years, DLC, IGDB links
  igdb.py                IGDB search (batched), lookups, ranking
  hltb.py  steam.py      HowLongToBeat (scored matching) and Steam
  duplicates.py          duplicate-row detection and warnings
  schema.py checks.py    the --check setup report
  notion.py              Notion API + property helpers
  updater.py             writes a matched game into a row
  refresh.py             Steam review refresh
  picker.py              the multiple-match web page
  report.py              dry-run report
  storage.py             cache, state, run lock
  textutil.py httputil.py logutil.py
tests/                   unittest suite (also runs under pytest)
```

## Edge cases you can edit in `config.py`

- `QUERY_REPLACEMENTS`: `"warhammer 40k" -> "warhammer 40,000"` style fixes, applied to every search.
- `NAME_OVERRIDES`: pin a name to an IGDB id.
- `ALLOWED_GAME_TYPES`, `YEAR_FALLBACK_TO_ANY_YEAR`, `AUTO_PICK_MIN_SCORE`, `AUTO_PICK_GAP`, `MAX_CANDIDATES`.

## Tests

```
python -m unittest discover -s tests -t .      # or: pytest
```

The suite replaces every network call with fakes, so it needs no keys and touches nothing real.
