from unittest import mock

from gamesync import config as cfg
from gamesync import hltb, logutil, notion, report, steam, updater
from tests.base import GameSyncTestCase
from tests.factories import (checkbox, date, files, make_game, make_page, multi, number, rich)

HLTB = {"main": 12.5, "main_extra": 20.0, "completionist": None}
STEAM = {"app_id": 1145360, "positive": 90, "negative": 10, "total": 100}


class UpdaterBase(GameSyncTestCase):
    def setUp(self):
        super().setUp()
        for target, ret in ((hltb, ("get_data", HLTB)), (steam, ("get_reviews", STEAM))):
            name, value = ret
            p = mock.patch.object(target, name, return_value=value)
            self.addCleanup(p.stop)
            setattr(self, f"mock_{name}", p.start())
        p = mock.patch.object(notion, "notion_request")
        self.addCleanup(p.stop)
        self.req = p.start()
        p = mock.patch.object(notion, "add_image_block")
        self.addCleanup(p.stop)
        self.image = p.start()

    def sent(self):
        """The properties dict of the PATCH that update_page sent."""
        self.req.assert_called_once()
        method, url = self.req.call_args.args[:2]
        self.assertEqual(method, "PATCH")
        return self.req.call_args.kwargs["json"]


class FillTests(UpdaterBase):
    def test_fills_empty_fields(self):
        page = make_page(";;Hades")
        self.assertTrue(updater.update_page(page, make_game()))
        props = self.sent()["properties"]
        self.assertEqual(props["Name"]["title"][0]["text"]["content"], "Hades")
        self.assertEqual([o["name"] for o in props["Genres"]["multi_select"]], ["Roguelike"])
        self.assertEqual([o["name"] for o in props["Platforms"]["multi_select"]],
                         ["PC (Microsoft Windows)", "Nintendo Switch"])
        self.assertEqual(props["Developer"]["rich_text"][0]["text"]["content"], "Supergiant Games")
        self.assertEqual(props["Release date"]["date"]["start"], "2020-06-01")

    def test_never_overwrites_filled_fields(self):
        page = make_page(";;Hades", **{"Genres": multi("RPG"), "Developer": rich("Me"),
                                       "Release date": date("1999-01-01"),
                                       "Time to complete (Main Story)": number(3)})
        updater.update_page(page, make_game())
        props = self.sent()["properties"]
        for untouched in ("Genres", "Developer", "Release date", "Time to complete (Main Story)"):
            self.assertNotIn(untouched, props)
        self.assertIn("Platforms", props)

    def test_name_is_always_replaced(self):
        updater.update_page(make_page(";;hades (2020)"), make_game(name="Hades"))
        self.assertEqual(self.sent()["properties"]["Name"]["title"][0]["text"]["content"], "Hades")

    def test_franchises_are_merged_and_commas_removed(self):
        page = make_page(";;Hades", **{"Franchises": multi("Old")})
        updater.update_page(page, make_game(franchises=[{"name": "Hades, the series"}]))
        names = [o["name"] for o in self.sent()["properties"]["Franchises"]["multi_select"]]
        self.assertEqual(names, ["Hades the series", "Old"])

    def test_franchises_untouched_when_nothing_new(self):
        page = make_page(";;Hades", **{"Franchises": multi("Same")})
        updater.update_page(page, make_game(franchises=[{"name": "Same"}]))
        self.assertNotIn("Franchises", self.sent()["properties"])

    def test_developer_is_capped_to_notion_limit(self):
        companies = [{"developer": True, "company": {"name": "X" * 500}} for _ in range(10)]
        updater.update_page(make_page(";;Hades"), make_game(involved_companies=companies))
        self.assertLessEqual(len(self.sent()["properties"]["Developer"]["rich_text"][0]["text"]["content"]), 2000)


class NumberTests(UpdaterBase):
    def test_hltb_hours_are_numbers_and_missing_values_skipped(self):
        updater.update_page(make_page(";;Hades"), make_game())
        props = self.sent()["properties"]
        self.assertEqual(props["Time to complete (Main Story)"], {"number": 12.5})
        self.assertEqual(props["Time to complete (Main + Sides)"], {"number": 20.0})
        self.assertNotIn("Time to complete (Completionist)", props)

    def test_steam_review_counts(self):
        updater.update_page(make_page(";;Hades"), make_game())
        props = self.sent()["properties"]
        self.assertEqual(props["Steam Positive Reviews"], {"number": 90})
        self.assertEqual(props["Steam Negative Reviews"], {"number": 10})
        self.assertEqual(props["Steam Total Reviews"], {"number": 100})

    def test_text_property_where_number_is_expected_is_skipped_with_one_warning(self):
        page = make_page(";;Hades", **{"Time to complete (Main Story)": rich("")})
        with mock.patch.object(logutil, "log") as log:
            updater.update_page(page, make_game())
        props = self.sent()["properties"]
        self.assertNotIn("Time to complete (Main Story)", props)
        self.assertIn("Time to complete (Main + Sides)", props)
        warnings = [c for c in log.call_args_list if "expected number" in c.args[0]]
        self.assertEqual(len(warnings), 1)

    def test_lookups_skipped_when_nothing_to_fill(self):
        filled = {k: number(1) for k in (
            "Time to complete (Main Story)", "Time to complete (Main + Sides)",
            "Time to complete (Completionist)", "Steam Positive Reviews",
            "Steam Negative Reviews", "Steam Total Reviews")}
        updater.update_page(make_page(";;Hades", **filled), make_game())
        self.mock_get_data.assert_not_called()
        self.mock_get_reviews.assert_not_called()

    def test_failed_lookups_leave_fields_blank(self):
        self.mock_get_data.return_value = None
        self.mock_get_reviews.return_value = None
        updater.update_page(make_page(";;Hades"), make_game())
        props = self.sent()["properties"]
        self.assertNotIn("Time to complete (Main Story)", props)
        self.assertNotIn("Steam Total Reviews", props)

    def test_lookup_exceptions_do_not_abort_the_update(self):
        self.mock_get_data.side_effect = RuntimeError("hltb down")
        self.mock_get_reviews.side_effect = RuntimeError("steam down")
        self.assertTrue(updater.update_page(make_page(";;Hades"), make_game()))
        self.assertIn("Name", self.sent()["properties"])


class OptionalPropertyTests(UpdaterBase):
    def test_optional_fields_filled_when_present(self):
        page = make_page(";;Hades", **{"Player Perspective": multi(), "Game Modes": multi(),
                                       "Themes": multi(), "IGDB ID": number(None),
                                       "Steam App ID": number(None)})
        updater.update_page(page, make_game(game_id=113112))
        props = self.sent()["properties"]
        self.assertEqual(props["Player Perspective"]["multi_select"], [{"name": "Isometric"}])
        self.assertEqual(props["Game Modes"]["multi_select"], [{"name": "Single player"}])
        self.assertEqual(props["Themes"]["multi_select"], [{"name": "Fantasy"}])
        self.assertEqual(props["IGDB ID"], {"number": 113112})
        self.assertEqual(props["Steam App ID"], {"number": 1145360})

    def test_optional_fields_silently_ignored_when_absent(self):
        with mock.patch.object(logutil, "log") as log:
            updater.update_page(make_page(";;Hades"), make_game())
        props = self.sent()["properties"]
        for absent in ("Player Perspective", "Game Modes", "Themes", "IGDB ID", "Steam App ID"):
            self.assertNotIn(absent, props)
        self.assertFalse([c for c in log.call_args_list if "not found" in c.args[0]])

    def test_steam_lookup_runs_for_app_id_even_if_counts_are_filled(self):
        filled = {k: number(1) for k in ("Steam Positive Reviews", "Steam Negative Reviews",
                                         "Steam Total Reviews")}
        page = make_page(";;Hades", **filled, **{"Steam App ID": number(None)})
        updater.update_page(page, make_game())
        props = self.sent()["properties"]
        self.mock_get_reviews.assert_called_once()
        self.assertEqual(props["Steam App ID"], {"number": 1145360})
        self.assertNotIn("Steam Total Reviews", props)


class BookkeepingTests(UpdaterBase):
    def test_sync_unchecked_last_synced_and_status_written(self):
        page = make_page("Hades", **{"Sync": checkbox(True)})
        updater.update_page(page, make_game())
        props = self.sent()["properties"]
        self.assertEqual(props["Sync"], {"checkbox": False})
        self.assertRegex(props["Last Synced"]["date"]["start"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$")
        self.assertTrue(props["Sync Status"]["rich_text"][0]["text"]["content"].startswith("Synced "))

    def test_sync_not_touched_when_unchecked(self):
        updater.update_page(make_page(";;Hades"), make_game())
        self.assertNotIn("Sync", self.sent()["properties"])

    def test_missing_last_synced_property_warns_but_still_updates(self):
        page = make_page(";;Hades", **{"Last Synced": None})
        with mock.patch.object(logutil, "log") as log:
            self.assertTrue(updater.update_page(page, make_game()))
        self.assertNotIn("Last Synced", self.sent()["properties"])
        self.assertTrue([c for c in log.call_args_list if "Last Synced" in c.args[0]])


class CoverTests(UpdaterBase):
    def test_cover_set_and_image_block_added_after_success(self):
        updater.update_page(make_page(";;Hades"), make_game())
        payload = self.sent()
        url = "https://images.igdb.com/igdb/image/upload/t_1080p/co1abc.jpg"
        self.assertEqual(payload["cover"], {"external": {"url": url}})
        self.assertEqual(payload["properties"]["Cover"]["files"][0]["external"]["url"], url)
        self.image.assert_called_once_with("page-1", url)

    def test_existing_cover_is_left_alone(self):
        updater.update_page(make_page(";;Hades", **{"Cover": files(1)}), make_game())
        payload = self.sent()
        self.assertNotIn("cover", payload)
        self.assertNotIn("Cover", payload["properties"])
        self.image.assert_not_called()

    def test_game_without_cover(self):
        updater.update_page(make_page(";;Hades"), make_game(cover=None))
        self.assertNotIn("cover", self.sent())

    def test_failed_patch_returns_false_and_adds_no_image(self):
        self.req.side_effect = RuntimeError("notion down")
        self.assertFalse(updater.update_page(make_page(";;Hades"), make_game()))
        self.image.assert_not_called()

    def test_image_block_failure_does_not_fail_the_update(self):
        self.image.side_effect = RuntimeError("nope")
        self.assertTrue(updater.update_page(make_page(";;Hades"), make_game()))


class DryRunTests(UpdaterBase):
    def test_nothing_is_written_and_changes_are_recorded(self):
        page = make_page("@@Hades <b>", **{"Sync": checkbox(True)})
        with mock.patch.object(cfg, "DRY_RUN", True):
            self.assertTrue(updater.update_page(page, make_game()))
        self.req.assert_not_called()
        self.image.assert_not_called()

        self.assertEqual(len(report.rows), 1)
        row = report.rows[0]
        self.assertEqual((row["kind"], row["action"], row["raw"], row["game"]),
                         ("change", "sync", "@@Hades <b>", "Hades"))
        fields = {f: (before, after) for f, before, after in row["changes"]}
        self.assertEqual(fields["Name"], ("@@Hades <b>", "Hades"))
        self.assertEqual(fields["Genres"], ("", "Roguelike"))
        self.assertIn("Page cover", fields)
        for hidden in ("Sync", "Sync Status", "Last Synced"):
            self.assertNotIn(hidden, fields)
