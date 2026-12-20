from unittest import mock

from gamesync import config as cfg
from gamesync import report
from tests.base import GameSyncTestCase
from tests.factories import make_game


class ReportTests(GameSyncTestCase):
    def build(self):
        report.add_row({"kind": "change", "action": "sync", "raw": ";;Hades <b>", "game": "Hades",
                        "year": 2020, "changes": [("Genres", "", "Roguelike"), ("Name", ";;Hades <b>", "Hades")]})
        report.add_row({"kind": "change", "action": "refresh", "raw": "Doom", "game": "Doom", "year": None,
                        "changes": [("Steam Total Reviews", "5", "9")]})
        report.add_row({"kind": "ambiguous", "raw": ";;Doom",
                        "candidates": [make_game(1, "Doom", 1993), make_game(2, "Doom", 2016)]})
        report.add_row({"kind": "nomatch", "raw": ";;Nothing"})
        return report.write_report()

    def test_file_is_written_into_data_dir(self):
        path = self.build()
        self.assertEqual(path, self.data_dir / "dry_run_report.html")
        self.assertTrue(path.exists())

    def test_sections_and_counts(self):
        html = self.build().read_text(encoding="utf-8")
        self.assertIn("Would sync (1)", html)
        self.assertIn("Steam reviews that would be refreshed (1)", html)
        self.assertIn("Needs your choice (1)", html)
        self.assertIn("No match (1)", html)
        self.assertIn("Doom (1993)", html)
        self.assertIn("Doom (2016)", html)

    def test_user_text_is_escaped(self):
        html = self.build().read_text(encoding="utf-8")
        self.assertIn(";;Hades &lt;b&gt;", html)
        self.assertNotIn(";;Hades <b>", html)

    def test_empty_report(self):
        html = report.write_report().read_text(encoding="utf-8")
        self.assertIn("Would sync (0)", html)
        self.assertNotIn("Steam reviews that would be refreshed", html)   # only shown in refresh runs

    def test_refresh_section_shown_in_refresh_mode_even_if_empty(self):
        with mock.patch.object(cfg, "REFRESH_STEAM", True):
            html = report.write_report().read_text(encoding="utf-8")
        self.assertIn("Steam reviews that would be refreshed (0)", html)
