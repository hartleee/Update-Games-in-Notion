from unittest import mock

from gamesync import config as cfg
from gamesync import titles
from tests.base import GameSyncTestCase


class TriggerTests(GameSyncTestCase):
    def test_default_prefix(self):
        self.assertEqual(titles.strip_trigger(";;Hades"), "Hades")
        self.assertEqual(titles.strip_trigger(";; Hades (2020)"), "Hades (2020)")

    def test_optional_closing_marker(self):
        self.assertEqual(titles.strip_trigger(";;Hades;;"), "Hades")

    def test_legacy_styles_accepted_by_default(self):
        self.assertEqual(titles.strip_trigger("{{Hades}}"), "Hades")
        self.assertEqual(titles.strip_trigger("@@Hades"), "Hades")

    def test_legacy_styles_can_be_turned_off(self):
        with mock.patch.object(cfg, "EXTRA_TRIGGERS", []):
            self.assertIsNone(titles.strip_trigger("{{Hades}}"))
            self.assertIsNone(titles.strip_trigger("@@Hades"))
            self.assertEqual(titles.strip_trigger(";;Hades"), "Hades")

    def test_custom_prefix(self):
        with mock.patch.object(cfg, "TRIGGER_PREFIX", "!!"):
            self.assertEqual(titles.strip_trigger("!!Hades"), "Hades")
            self.assertIsNone(titles.strip_trigger(";;Hades"))

    def test_plain_name_is_not_a_trigger(self):
        self.assertIsNone(titles.strip_trigger("Hades"))


class ParseTitleTests(GameSyncTestCase):
    def test_game_with_year(self):
        self.assertEqual(titles.parse_title(";;Hades (2020)"),
                         {"type": "game", "query": "Hades", "year": 2020})

    def test_plain_name_for_sync_checkbox(self):
        self.assertEqual(titles.parse_title("Hades II"), {"type": "game", "query": "Hades II", "year": None})

    def test_year_must_be_at_end(self):
        self.assertIsNone(titles.parse_title("Blade Runner (1997) Remix")["year"])

    def test_dlc(self):
        p = titles.parse_title(";;Skyrim DLC - Dawnguard")
        self.assertEqual(p, {"type": "dlc", "base": "Skyrim", "dlc": "Dawnguard"})

    def test_multiline_names_are_cleaned(self):
        self.assertEqual(titles.parse_title(";;Half\nLife")["query"], "Half Life")


class IgdbUrlTests(GameSyncTestCase):
    def test_slug_extraction_variants(self):
        for text in ("https://www.igdb.com/games/mega-man-64",
                     "http://igdb.com/games/mega-man-64",
                     "igdb.com/games/mega-man-64",
                     "https://www.igdb.com/games/mega-man-64/",
                     "https://www.igdb.com/games/mega-man-64?utm=x#reviews",
                     "https://www.igdb.com/games/Mega-Man-64",
                     "  https://www.igdb.com/games/mega-man-64  "):
            self.assertEqual(titles.extract_igdb_slug(text), "mega-man-64", text)

    def test_slug_with_digits_and_underscores(self):
        self.assertEqual(titles.extract_igdb_slug("igdb.com/games/doom--1"), "doom--1")

    def test_other_urls_are_not_igdb(self):
        self.assertIsNone(titles.extract_igdb_slug("https://store.steampowered.com/app/220"))
        self.assertIsNone(titles.extract_igdb_slug("https://www.igdb.com/platforms/pc"))
        self.assertIsNone(titles.extract_igdb_slug(""))
        self.assertIsNone(titles.extract_igdb_slug(None))

    def test_parse_title_url(self):
        self.assertEqual(titles.parse_title("https://www.igdb.com/games/mega-man-64"),
                         {"type": "url", "slug": "mega-man-64"})

    def test_url_wins_over_trigger_text(self):
        self.assertEqual(titles.parse_title(";;https://www.igdb.com/games/hades")["type"], "url")
