"""The optional 'IGDB' URL column, the 'HLTB ID' column, and how rows are routed because of them."""

from unittest import mock

from gamesync import igdb, notion, refresh, runner, steam
from tests.factories import checkbox, make_game, make_page, number, rich, url
from tests.test_runner import RunnerBase
from tests.test_updater import HLTB, UpdaterBase

LINK = "https://www.igdb.com/games/hades"


class RoutingTests(RunnerBase):
    def test_column_slug_is_read_from_url_or_text_column(self):
        self.assertEqual(notion.get_igdb_column_slug(make_page(**{"IGDB": url(LINK)})), "hades")
        self.assertEqual(notion.get_igdb_column_slug(make_page(**{"IGDB": rich(LINK + "/")})), "hades")
        self.assertIsNone(notion.get_igdb_column_slug(make_page(**{"IGDB": url(None)})))
        self.assertIsNone(notion.get_igdb_column_slug(make_page(**{"IGDB": url("https://example.com/hades")})))
        self.assertIsNone(notion.get_igdb_column_slug(make_page()))

    def test_should_sync_rules(self):
        self.assertFalse(notion.should_sync(make_page("Hades", **{"IGDB": url(LINK)})))   # no Sync tick
        self.assertTrue(notion.should_sync(make_page("Hades", **{"IGDB": url(LINK), "Sync": checkbox(True)})))
        self.assertTrue(notion.should_sync(make_page("", **{"IGDB": url(LINK), "Sync": checkbox(True)})))
        self.assertFalse(notion.should_sync(make_page("", **{"Sync": checkbox(True)})))
        self.assertTrue(notion.should_sync(make_page(";;Hades")))

    def test_trigger_beats_column_but_name_link_beats_both(self):
        col = {"IGDB": url("https://www.igdb.com/games/mega-man-64")}
        self.assertIsNone(notion.igdb_slug_for_sync(make_page(";;Hades", **col)))
        self.assertEqual(notion.igdb_slug_for_sync(make_page("Hades", **col)), "mega-man-64")
        self.assertEqual(notion.igdb_slug_for_sync(
            make_page("https://www.igdb.com/games/hades", **col)), "hades")

    def test_ticked_row_with_column_link_syncs_that_exact_game(self):
        self.pages = [make_page("hadez typo", page_id="h",
                                **{"IGDB": url("https://www.igdb.com/games/mega-man-64"),
                                   "Sync": checkbox(True)})]
        runner.run()
        self.assertEqual(self.written("h")["Name"]["title"][0]["text"]["content"], "Mega Man 64")
        self.assertTrue(any('slug = "mega-man-64"' in b for _, b in self.igdb_calls))

    def test_trigger_searches_by_name_even_with_a_column_link(self):
        self.pages = [make_page(";;Hades", page_id="h",
                                **{"IGDB": url("https://www.igdb.com/games/mega-man-64")})]
        runner.run()
        self.assertEqual(self.written("h")["Name"]["title"][0]["text"]["content"], "Hades")


class UpdaterColumnTests(UpdaterBase):
    def test_writes_url_and_id_and_overwrites_stale_values(self):
        page = make_page(";;Hades", **{"IGDB": url("https://www.igdb.com/games/old"),
                                       "IGDB ID": number(99)})
        from gamesync import updater
        updater.update_page(page, make_game(1, "Hades"))
        props = self.sent()["properties"]
        self.assertEqual(props["IGDB"], {"url": "https://www.igdb.com/games/hades"})
        self.assertEqual(props["IGDB ID"], {"number": 1})

    def test_unchanged_url_is_not_rewritten_and_wrong_type_is_ignored(self):
        from gamesync import updater
        page = make_page(";;Hades", **{"IGDB": url("https://www.igdb.com/games/hades")})
        updater.update_page(page, make_game(1, "Hades"))
        self.assertNotIn("IGDB", self.sent()["properties"])
        self.req.reset_mock()
        page = make_page(";;Hades", **{"IGDB": number(5)})
        updater.update_page(page, make_game(1, "Hades"))
        self.assertNotIn("IGDB", self.sent()["properties"])

    def test_hltb_id_pinned_is_passed_and_empty_is_backfilled(self):
        from gamesync import updater
        self.mock_get_data.return_value = {**HLTB, "id": 4242}
        updater.update_page(make_page(";;Hades", **{"HLTB ID": number(None)}), make_game())
        self.assertEqual(self.sent()["properties"]["HLTB ID"], {"number": 4242})
        self.assertIsNone(self.mock_get_data.call_args.args[1])
        self.req.reset_mock()
        updater.update_page(make_page(";;Hades", **{"HLTB ID": number(77)}), make_game())
        self.assertEqual(self.mock_get_data.call_args.args[1], 77)
        self.assertNotIn("HLTB ID", self.sent()["properties"])


class RefreshColumnTests(UpdaterBase):
    def test_refresh_uses_column_slug_and_backfills_it(self):
        page = make_page("Hades", **{"IGDB": url(LINK)})
        self.assertFalse(refresh.needs_igdb_lookup(page))
        self.assertEqual(refresh.planned_searches(page), [])
        with mock.patch.object(igdb, "get_game_by_slug", return_value=make_game(1, "Hades")) as g, \
                mock.patch.object(steam, "find_app_id", return_value=5), \
                mock.patch.object(steam, "fetch_reviews",
                                  return_value={"positive": 9, "negative": 1, "total": 10}):
            res = refresh.refresh_page(page, "tok")
        g.assert_called_once_with("hades", "tok")
        self.assertEqual(res["status"], "refreshed")
        self.assertEqual(self.sent()["properties"]["Steam Total Reviews"], {"number": 10})

    def test_empty_column_gets_filled_by_refresh(self):
        page = make_page("Hades", **{"IGDB": url(None), "IGDB ID": number(1)})
        with mock.patch.object(igdb, "get_game_by_id", return_value=make_game(1, "Hades")), \
                mock.patch.object(steam, "find_app_id", return_value=5), \
                mock.patch.object(steam, "fetch_reviews",
                                  return_value={"positive": 9, "negative": 1, "total": 10}):
            refresh.refresh_page(page, "tok")
        self.assertEqual(self.sent()["properties"]["IGDB"], {"url": "https://www.igdb.com/games/hades"})
