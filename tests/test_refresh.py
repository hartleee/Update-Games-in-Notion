import time
from datetime import datetime, timedelta
from unittest import mock

from gamesync import config as cfg
from gamesync import igdb, notion, refresh, report, steam, storage
from tests.base import GameSyncTestCase
from tests.factories import date, make_game, make_page, number

DAY = 86400


def iso_days_ago(days):
    return (datetime.now().astimezone() - timedelta(days=days)).isoformat(timespec="seconds")


def fresh_state():
    return {"failed": {}, "refresh": {}, "no_steam": {}}


class SelectCandidatesTests(GameSyncTestCase):
    def test_due_row_is_selected(self):
        page = make_page("Hades", **{"Last Synced": date(iso_days_ago(30))})
        self.assertEqual(refresh.select_candidates([page], fresh_state()), [page])

    def test_never_synced_row_is_due(self):
        self.assertEqual(len(refresh.select_candidates([make_page("Hades")], fresh_state())), 1)

    def test_recently_synced_row_is_skipped(self):
        page = make_page("Hades", **{"Last Synced": date(iso_days_ago(1))})
        self.assertEqual(refresh.select_candidates([page], fresh_state()), [])

    def test_recent_refresh_in_state_is_respected_even_without_last_synced_column(self):
        page = make_page("Hades", **{"Last Synced": None})
        state = fresh_state()
        state["refresh"][page["id"]] = time.time() - DAY
        self.assertEqual(refresh.select_candidates([page], state), [])
        state["refresh"][page["id"]] = time.time() - 30 * DAY
        self.assertEqual(len(refresh.select_candidates([page], state)), 1)

    def test_rows_without_a_steam_page_are_rechecked_rarely(self):
        page = make_page("Hades")
        state = fresh_state()
        state["no_steam"][page["id"]] = time.time() - 5 * DAY
        self.assertEqual(refresh.select_candidates([page], state), [])
        state["no_steam"][page["id"]] = time.time() - 40 * DAY
        self.assertEqual(len(refresh.select_candidates([page], state)), 1)

    def test_force_refresh_ignores_age_checks(self):
        page = make_page("Hades", **{"Last Synced": date(iso_days_ago(0))})
        state = fresh_state()
        state["no_steam"][page["id"]] = time.time()
        with mock.patch.object(cfg, "FORCE_REFRESH", True):
            self.assertEqual(len(refresh.select_candidates([page], state)), 1)

    def test_rows_flagged_for_sync_or_without_steam_columns_or_name_are_excluded(self):
        flagged = make_page(";;Hades")
        no_cols = make_page("Hades", **{k: None for k in (
            "Steam Positive Reviews", "Steam Negative Reviews", "Steam Total Reviews")})
        nameless = make_page("")
        self.assertEqual(refresh.select_candidates([flagged, no_cols, nameless], fresh_state()), [])


class PlannedSearchTests(GameSyncTestCase):
    def test_no_search_when_an_id_is_known(self):
        self.assertEqual(refresh.planned_searches(make_page("Hades", **{"Steam App ID": number(5)})), [])
        self.assertEqual(refresh.planned_searches(make_page("Hades", **{"IGDB ID": number(5)})), [])

    def test_search_uses_release_year_with_unrestricted_fallback(self):
        page = make_page("Hades", **{"Release date": date("2020-09-17")})
        pairs = refresh.planned_searches(page)
        self.assertIn(("Hades", 2020), pairs)
        self.assertIn(("Hades", None), pairs)

    def test_search_without_release_date(self):
        self.assertEqual(refresh.planned_searches(make_page("Hades")), [("Hades", None)])


class ResolveTests(GameSyncTestCase):
    def test_steam_app_id_column_wins(self):
        page = make_page("Hades", **{"Steam App ID": number(1145360)})
        res = refresh.resolve_app_id(page, "tok")
        self.assertEqual((res["app_id"], res["reason"]), (1145360, None))

    def test_igdb_id_column_then_steam_link(self):
        page = make_page("Hades", **{"IGDB ID": number(113112)})
        game = make_game(113112)
        with mock.patch.object(igdb, "get_game_by_id", return_value=game) as by_id, \
                mock.patch.object(steam, "find_app_id", return_value=1145360):
            res = refresh.resolve_app_id(page, "tok")
        by_id.assert_called_once_with(113112, "tok")
        self.assertEqual(res["app_id"], 1145360)
        self.assertEqual(res["game"], game)

    def test_name_search_with_release_year(self):
        page = make_page("Hades", **{"Release date": date("2020-09-17")})
        game = make_game(1)
        with mock.patch.object(igdb, "find_main_game", return_value=("pick", game)) as find, \
                mock.patch.object(steam, "find_app_id", return_value=99):
            res = refresh.resolve_app_id(page, "tok")
        find.assert_called_once_with("Hades", "tok", 2020)
        self.assertEqual(res["app_id"], 99)

    def test_year_restricted_miss_retries_without_year(self):
        page = make_page("Hades", **{"Release date": date("2020-09-17")})
        results = [("none", None), ("pick", make_game(1))]
        with mock.patch.object(igdb, "find_main_game", side_effect=results) as find, \
                mock.patch.object(steam, "find_app_id", return_value=99):
            res = refresh.resolve_app_id(page, "tok")
        self.assertEqual(find.call_count, 2)
        self.assertEqual(res["app_id"], 99)

    def test_ambiguous_and_missing(self):
        page = make_page("Doom")
        with mock.patch.object(igdb, "find_main_game", return_value=("ambiguous", [make_game(1)])):
            self.assertEqual(refresh.resolve_app_id(page, "tok")["reason"], "ambiguous")
        with mock.patch.object(igdb, "find_main_game", return_value=("none", None)):
            self.assertEqual(refresh.resolve_app_id(page, "tok")["reason"], "nomatch")

    def test_game_without_steam_page(self):
        with mock.patch.object(igdb, "find_main_game", return_value=("pick", make_game(1))), \
                mock.patch.object(steam, "find_app_id", return_value=None):
            res = refresh.resolve_app_id(make_page("Console Exclusive"), "tok")
        self.assertEqual((res["app_id"], res["reason"]), (None, "nosteam"))


class RefreshPageTests(GameSyncTestCase):
    DATA = {"positive": 95, "negative": 5, "total": 100}

    def setUp(self):
        super().setUp()
        p = mock.patch.object(notion, "notion_request")
        self.addCleanup(p.stop)
        self.req = p.start()

    def page(self, **over):
        base = {"Steam App ID": number(1145360), "Steam Positive Reviews": number(80),
                "Steam Negative Reviews": number(5), "Steam Total Reviews": number(85)}
        base.update(over)
        return make_page("Hades", **base)

    def sent(self):
        self.req.assert_called_once()
        return self.req.call_args.kwargs["json"]["properties"]

    def test_changed_counts_are_overwritten(self):
        with mock.patch.object(steam, "fetch_reviews", return_value=self.DATA):
            out = refresh.refresh_page(self.page(), "tok")
        self.assertEqual(out["status"], "refreshed")
        props = self.sent()
        self.assertEqual(props["Steam Positive Reviews"], {"number": 95})
        self.assertEqual(props["Steam Total Reviews"], {"number": 100})
        self.assertNotIn("Steam Negative Reviews", props)        # unchanged: not rewritten
        self.assertIn("Last Synced", props)

    def test_unchanged_counts_only_touch_last_synced(self):
        page = self.page(**{"Steam Positive Reviews": number(95), "Steam Negative Reviews": number(5),
                            "Steam Total Reviews": number(100)})
        with mock.patch.object(steam, "fetch_reviews", return_value=self.DATA):
            out = refresh.refresh_page(page, "tok")
        self.assertEqual(out["status"], "unchanged")
        self.assertEqual(list(self.sent()), ["Last Synced"])

    def test_missing_ids_are_backfilled(self):
        page = self.page(**{"Steam App ID": number(None), "IGDB ID": number(None)})
        game = make_game(113112)
        with mock.patch.object(igdb, "find_main_game", return_value=("pick", game)), \
                mock.patch.object(steam, "find_app_id", return_value=1145360), \
                mock.patch.object(steam, "fetch_reviews", return_value=self.DATA):
            refresh.refresh_page(page, "tok")
        props = self.sent()
        self.assertEqual(props["Steam App ID"], {"number": 1145360})
        self.assertEqual(props["IGDB ID"], {"number": 113112})

    def test_steam_failure(self):
        with mock.patch.object(steam, "fetch_reviews", return_value=None):
            self.assertEqual(refresh.refresh_page(self.page(), "tok")["status"], "failed")
        self.req.assert_not_called()

    def test_unresolvable_rows_report_why(self):
        page = make_page("Console Exclusive")
        with mock.patch.object(igdb, "find_main_game", return_value=("none", None)):
            self.assertEqual(refresh.refresh_page(page, "tok")["status"], "nomatch")

    def test_exceptions_become_failed(self):
        with mock.patch.object(steam, "fetch_reviews", side_effect=RuntimeError("x")):
            self.assertEqual(refresh.refresh_page(self.page(), "tok")["status"], "failed")

    def test_dry_run_records_changes_and_writes_nothing(self):
        with mock.patch.object(cfg, "DRY_RUN", True), \
                mock.patch.object(steam, "fetch_reviews", return_value=self.DATA):
            out = refresh.refresh_page(self.page(), "tok")
        self.assertEqual(out["status"], "refreshed")
        self.req.assert_not_called()
        row = report.rows[0]
        self.assertEqual(row["action"], "refresh")
        fields = {f: (b, a) for f, b, a in row["changes"]}
        self.assertEqual(fields["Steam Positive Reviews"], ("80", "95"))
        self.assertNotIn("Last Synced", fields)

    def test_dry_run_with_no_changes_records_nothing(self):
        page = self.page(**{"Steam Positive Reviews": number(95), "Steam Negative Reviews": number(5),
                            "Steam Total Reviews": number(100)})
        with mock.patch.object(cfg, "DRY_RUN", True), \
                mock.patch.object(steam, "fetch_reviews", return_value=self.DATA):
            self.assertEqual(refresh.refresh_page(page, "tok")["status"], "unchanged")
        self.assertEqual(report.rows, [])
