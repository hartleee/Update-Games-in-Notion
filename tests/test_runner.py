"""End-to-end runs with every network layer replaced by fakes."""

import re
from unittest import mock

from gamesync import config as cfg
from gamesync import hltb, igdb, notion, picker, runner, steam, storage, updater
from tests.base import FakeResponse, GameSyncTestCase
from tests.factories import make_game, make_page, number

HADES = make_game(1, "Hades", 2020)
DOOM_93 = make_game(2, "Doom", 1993, total_rating_count=300)
DOOM_16 = make_game(3, "Doom", 2016, total_rating_count=9000)
MEGA = make_game(4, "Mega Man 64", 2000, game_type=11)

SEARCH = {"hades": [HADES], "doom": [DOOM_93, DOOM_16]}
SLUGS = {"mega-man-64": MEGA}


def fake_igdb_post(calls):
    def post(body, token, endpoint="games"):
        calls.append((endpoint, body))
        if endpoint == "multiquery":
            return [{"name": m.group(1), "result": SEARCH.get(m.group(2).lower(), [])}
                    for m in re.finditer(r'query games "(q\d+)" \{ search "([^"]*)";', body)]
        m = re.search(r'where slug = "([^"]+)"', body)
        if m:
            return [SLUGS[m.group(1)]] if m.group(1) in SLUGS else []
        m = re.search(r'search "([^"]*)"', body)
        if m:
            return SEARCH.get(m.group(1).lower(), [])
        return []
    return post


class RunnerBase(GameSyncTestCase):
    def setUp(self):
        super().setUp()
        self.igdb_calls = []
        self.pages = []
        self.patches = {}
        specs = {
            "get_pages": mock.patch.object(notion, "get_pages", side_effect=lambda all_rows=False: self.pages),
            "token": mock.patch.object(igdb, "get_token", return_value="tok"),
            "post": mock.patch.object(igdb, "post", fake_igdb_post(self.igdb_calls)),
            "hltb": mock.patch.object(hltb, "get_data", return_value={"main": 10.0, "main_extra": None,
                                                                      "completionist": None}),
            "steam": mock.patch.object(steam, "get_reviews", return_value={
                "app_id": 1, "positive": 9, "negative": 1, "total": 10}),
            "browser": mock.patch.object(runner.webbrowser, "open"),
            "request": mock.patch.object(notion, "notion_request", return_value=FakeResponse(200, {})),
            "image": mock.patch.object(notion, "add_image_block"),
        }
        for name, p in specs.items():
            self.patches[name] = p.start()
            self.addCleanup(p.stop)

    @property
    def writes(self):
        """Every PATCH sent to Notion as (page_id, properties)."""
        out = []
        for c in self.patches["request"].call_args_list:
            method, url = c.args[:2]
            if method == "PATCH" and "/pages/" in url:
                out.append((url.rsplit("/", 1)[1], c.kwargs["json"]["properties"]))
        return out

    def written(self, page_id):
        return {pid: props for pid, props in self.writes}.get(page_id)


class SyncRunTests(RunnerBase):
    def test_exact_match_is_synced(self):
        self.pages = [make_page(";;Hades", page_id="h")]
        runner.run()
        props = self.written("h")
        self.assertEqual(props["Name"]["title"][0]["text"]["content"], "Hades")
        self.assertEqual(props["Time to complete (Main Story)"], {"number": 10.0})
        self.assertEqual(props["Steam Total Reviews"], {"number": 10})

    def test_names_are_searched_in_batches_not_one_by_one(self):
        self.pages = [make_page(";;Hades", page_id="h"), make_page(";;Doom", page_id="d")]
        with mock.patch.object(runner.picker, "run_picker", return_value={}):
            runner.run()
        endpoints = [e for e, _ in self.igdb_calls]
        self.assertEqual(endpoints, ["multiquery"])

    def test_igdb_link_in_name_is_synced_regardless_of_game_type(self):
        self.pages = [make_page("https://www.igdb.com/games/mega-man-64", page_id="m")]
        runner.run()
        self.assertEqual(self.written("m")["Name"]["title"][0]["text"]["content"], "Mega Man 64")
        bodies = [b for _, b in self.igdb_calls]
        self.assertTrue(any('where slug = "mega-man-64"' in b for b in bodies))
        self.assertFalse(any("game_type = (" in b for b in bodies))

    def test_igdb_link_that_does_not_exist_is_a_no_match(self):
        self.pages = [make_page("https://www.igdb.com/games/nope", page_id="n")]
        runner.run()
        self.assertEqual(self.written("n")["Sync Status"]["rich_text"][0]["text"]["content"],
                         runner.STATUS_NO_MATCH)

    def test_sync_checkbox_with_plain_name(self):
        from tests.factories import checkbox
        self.pages = [make_page("Hades", page_id="h", **{"Sync": checkbox(True)})]
        runner.run()
        props = self.written("h")
        self.assertEqual(props["Sync"], {"checkbox": False})

    def test_rows_without_any_trigger_are_ignored(self):
        self.pages = [make_page("Hades", page_id="h")]
        runner.run()
        self.assertEqual(self.writes, [])
        self.assertEqual(self.igdb_calls, [])

    def test_no_match_gets_status_and_state(self):
        self.pages = [make_page(";;Zzzz Unknown", page_id="z")]
        runner.run()
        self.assertEqual(self.written("z")["Sync Status"]["rich_text"][0]["text"]["content"],
                         runner.STATUS_NO_MATCH)
        self.assertEqual(storage.load_state()["failed"]["z"]["status"], "nomatch")

    def test_failed_update_gets_error_status(self):
        self.pages = [make_page(";;Hades", page_id="h")]
        with mock.patch.object(updater, "update_page", return_value=False):
            runner.run()
        self.assertEqual(self.written("h")["Sync Status"]["rich_text"][0]["text"]["content"],
                         runner.STATUS_ERROR)
        self.assertEqual(storage.load_state()["failed"]["h"]["status"], "failed")

    def test_success_clears_old_failure_state(self):
        state = storage.load_state()
        state["failed"]["h"] = {"raw": ";;Hades", "status": "nomatch", "ts": 1}
        storage.save_state(state)
        self.pages = [make_page(";;Hades", page_id="h")]
        runner.run()
        self.assertNotIn("h", storage.load_state()["failed"])


class PickerFlowTests(RunnerBase):
    def test_interactive_choice_is_applied(self):
        self.pages = [make_page(";;Doom", page_id="d")]

        def choose(pending):
            self.assertEqual(len(pending), 1)
            ids = [g["id"] for g in pending[0]["candidates"]]
            self.assertEqual(ids[0], 3)                  # the widely rated 2016 game is offered first
            return {0: 2}                                # ...but the user picks the 1993 one

        with mock.patch.object(picker, "run_picker", side_effect=choose):
            runner.run()
        self.assertEqual(self.written("d")["Release date"], {"date": {"start": "1993-06-01"}})

    def test_skipped_choices_are_left_unchanged_and_marked(self):
        self.pages = [make_page(";;Doom", page_id="d")]
        with mock.patch.object(picker, "run_picker", return_value={0: None}):
            runner.run()
        props = self.written("d")
        self.assertEqual(list(props), ["Sync Status"])
        self.assertEqual(props["Sync Status"]["rich_text"][0]["text"]["content"], runner.STATUS_NEEDS_CHOICE)

    def test_cancelled_picker_skips_everything(self):
        self.pages = [make_page(";;Doom", page_id="d")]
        with mock.patch.object(picker, "run_picker", side_effect=KeyboardInterrupt):
            runner.run()
        self.assertEqual(list(self.written("d")), ["Sync Status"])

    def test_picker_not_opened_when_nothing_is_ambiguous(self):
        self.pages = [make_page(";;Hades", page_id="h")]
        with mock.patch.object(picker, "run_picker") as rp:
            runner.run()
        rp.assert_not_called()


class UnattendedTests(RunnerBase):
    def test_ambiguous_rows_are_left_for_an_interactive_run(self):
        self.pages = [make_page(";;Doom", page_id="d"), make_page(";;Hades", page_id="h")]
        with mock.patch.object(cfg, "UNATTENDED", True), mock.patch.object(picker, "run_picker") as rp:
            runner.run()
        rp.assert_not_called()
        self.patches["browser"].assert_not_called()
        self.assertIn("Name", self.written("h"))
        self.assertEqual(list(self.written("d")), ["Sync Status"])
        self.assertEqual(storage.load_state()["failed"]["d"]["status"], "ambiguous")

    def test_recent_failures_are_not_retried_until_the_name_changes(self):
        self.pages = [make_page(";;Doom", page_id="d")]
        with mock.patch.object(cfg, "UNATTENDED", True):
            runner.run()
            self.igdb_calls.clear()
            self.patches["request"].reset_mock()
            runner.run()                                       # same name: skipped
            self.assertEqual((self.igdb_calls, self.writes), ([], []))

            self.pages = [make_page(";;Doom (2016)", page_id="d")]   # edited: retried
            runner.run()
            self.assertTrue(self.igdb_calls)

    def test_interactive_runs_ignore_the_failure_memory(self):
        state = storage.load_state()
        state["failed"]["z"] = {"raw": ";;Zzzz Unknown", "status": "nomatch", "ts": 9e12}
        storage.save_state(state)
        self.pages = [make_page(";;Zzzz Unknown", page_id="z")]
        runner.run()
        self.assertTrue(self.igdb_calls)

    def test_retry_window_expires(self):
        state = storage.load_state()
        state["failed"]["z"] = {"raw": ";;Zzzz Unknown", "status": "nomatch", "ts": 1}
        storage.save_state(state)
        self.pages = [make_page(";;Zzzz Unknown", page_id="z")]
        with mock.patch.object(cfg, "UNATTENDED", True):
            runner.run()
        self.assertTrue(self.igdb_calls)


class DryRunTests(RunnerBase):
    def test_nothing_written_and_report_produced(self):
        self.pages = [make_page(";;Hades", page_id="h"), make_page(";;Doom", page_id="d"),
                      make_page(";;Zzzz Unknown", page_id="z")]
        with mock.patch.object(cfg, "DRY_RUN", True):
            runner.run()
        self.assertEqual(self.patches["request"].call_args_list, [])
        report_file = self.data_dir / "dry_run_report.html"
        html = report_file.read_text(encoding="utf-8")
        self.assertIn("Would sync (1)", html)
        self.assertIn("Needs your choice (1)", html)
        self.assertIn("No match (1)", html)
        self.patches["browser"].assert_called_once()
        self.assertFalse((self.data_dir / "state.json").exists())

    def test_unattended_dry_run_does_not_open_a_browser(self):
        self.pages = [make_page(";;Hades", page_id="h")]
        with mock.patch.object(cfg, "DRY_RUN", True), mock.patch.object(cfg, "UNATTENDED", True):
            runner.run()
        self.patches["browser"].assert_not_called()
        self.assertTrue((self.data_dir / "dry_run_report.html").exists())


class RefreshRunTests(RunnerBase):
    def refreshable(self, page_id="r", **over):
        props = {"Steam App ID": number(220), "Steam Positive Reviews": number(1),
                 "Steam Negative Reviews": number(1), "Steam Total Reviews": number(2)}
        props.update(over)
        return make_page("Half-Life 2", page_id=page_id, **props)

    def test_refresh_only_updates_due_rows_and_remembers(self):
        self.pages = [self.refreshable()]
        data = {"positive": 50, "negative": 5, "total": 55}
        with mock.patch.object(cfg, "REFRESH_ONLY", True), mock.patch.object(cfg, "REFRESH_STEAM", True), \
                mock.patch.object(steam, "fetch_reviews", return_value=data) as fetch:
            runner.run()
            fetch.assert_called_once_with(220)
            props = self.written("r")
            self.assertEqual(props["Steam Total Reviews"], {"number": 55})
            self.assertIn("r", storage.load_state()["refresh"])

            runner.run()                                       # not due again yet
            fetch.assert_called_once()

    def test_refresh_only_skips_the_normal_sync(self):
        self.pages = [make_page(";;Hades", page_id="h")]
        with mock.patch.object(cfg, "REFRESH_ONLY", True), mock.patch.object(cfg, "REFRESH_STEAM", True):
            runner.run()
        self.assertEqual(self.writes, [])
        self.assertEqual(self.igdb_calls, [])

    def test_refresh_after_sync_does_not_touch_rows_just_synced(self):
        self.pages = [make_page(";;Hades", page_id="h"), self.refreshable()]
        data = {"positive": 50, "negative": 5, "total": 55}
        with mock.patch.object(cfg, "REFRESH_STEAM", True), \
                mock.patch.object(steam, "fetch_reviews", return_value=data) as fetch:
            runner.run()
        fetch.assert_called_once_with(220)                     # only the already-synced row
        self.assertIn("Name", self.written("h"))
        self.assertIn("Steam Total Reviews", self.written("r"))

    def test_games_without_steam_pages_are_remembered(self):
        page = make_page("Console Exclusive", page_id="c")
        self.pages = [page]
        with mock.patch.object(cfg, "REFRESH_ONLY", True), mock.patch.object(cfg, "REFRESH_STEAM", True), \
                mock.patch.object(igdb, "find_main_game", return_value=("pick", make_game(9, "Console Exclusive"))), \
                mock.patch.object(steam, "find_app_id", return_value=None):
            runner.run()
        self.assertIn("c", storage.load_state()["no_steam"])

    def test_dry_run_refresh_report(self):
        self.pages = [self.refreshable()]
        with mock.patch.object(cfg, "DRY_RUN", True), mock.patch.object(cfg, "REFRESH_ONLY", True), \
                mock.patch.object(cfg, "REFRESH_STEAM", True), \
                mock.patch.object(steam, "fetch_reviews",
                                  return_value={"positive": 50, "negative": 5, "total": 55}):
            runner.run()
        self.assertEqual(self.writes, [])
        html = (self.data_dir / "dry_run_report.html").read_text(encoding="utf-8")
        self.assertIn("Steam reviews that would be refreshed (1)", html)


class MainTests(GameSyncTestCase):
    def test_flags_set_modes_and_lock_is_released(self):
        with mock.patch.object(runner, "run") as run:
            runner.main(["--dry-run", "--unattended", "--refresh-only", "--force-refresh"])
            self.assertTrue(cfg.DRY_RUN and cfg.UNATTENDED and cfg.REFRESH_ONLY and cfg.FORCE_REFRESH)
            self.assertTrue(cfg.REFRESH_STEAM)                   # refresh-only implies refresh
        run.assert_called_once()
        self.assertTrue(storage.acquire_lock())                  # released after the run
        storage.release_lock()

    def test_refresh_steam_flag(self):
        with mock.patch.object(runner, "run"):
            runner.main(["--refresh-steam"])
            self.assertTrue(cfg.REFRESH_STEAM)
            self.assertFalse(cfg.REFRESH_ONLY)

    def test_second_run_exits_when_locked(self):
        self.assertTrue(storage.acquire_lock())
        with mock.patch.object(runner, "run") as run:
            runner.main([])
        run.assert_not_called()
        storage.release_lock()

    def test_lock_released_even_if_run_crashes(self):
        with mock.patch.object(runner, "run", side_effect=RuntimeError("boom")):
            with self.assertRaises(RuntimeError):
                runner.main([])
        self.assertTrue(storage.acquire_lock())
        storage.release_lock()

    def test_missing_env_is_reported(self):
        with mock.patch.dict("os.environ", {"NOTION_TOKEN": ""}):
            with self.assertRaises(ValueError) as cm:
                runner.main([])
        self.assertIn("NOTION_TOKEN", str(cm.exception))
