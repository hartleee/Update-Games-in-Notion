"""
Entry point:   python notion_game_sync.py [--check] [--dry-run] [--unattended] [--refresh-steam] [--refresh-only] [--find-duplicates]

All settings live in gamesync/config.py. See README.md.
"""

from gamesync.runner import main

if __name__ == "__main__":
    raise SystemExit(main())
