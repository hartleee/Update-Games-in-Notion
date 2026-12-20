"""Failure paths, platform quirks and fuzzing: things the happy-path tests don't reach."""

import json
import random
import re
import threading
from datetime import datetime, UTC
from unittest import mock

import requests

from gamesync import config as cfg
from gamesync import igdb, notion, picker, runner, steam, storage, textutil as tx, titles, updater
from tests.base import FakeResponse, GameSyncTestCase
from tests.factories import make_game, make_page, title_prop, url as url_prop


class WindowsLikeDatetime(datetime):
    """datetime whose fromtimestamp() fails for negative values, as Windows' gmtime() does."""

    @classmethod
    def fromtimestamp(cls, ts, tz=None):
        if ts < 0:
            raise OSError(22, "Invalid argument")
        return super().fromtimestamp(ts, tz)


class PortabilityTests(GameSyncTestCase):
    def test_games_released_before_1970_do_not_depend_on_the_platform_gmtime(self):
        game = make_game(1, "Spacewar!", None)
        game["first_release_date"] = int(datetime(1962, 4, 1, tzinfo=UTC).timestamp())
        with mock.patch.object(tx, "datetime", WindowsLikeDatetime):
            self.assertEqual(tx.year_of(game), 1962)
            self.assertEqual(tx.release_date_str(game), "1962-04-01")

    def test_pre_1970_release_date_reaches_notion(self):
        game = make_game(1, "Spacewar!", None)
        game["first_release_date"] = int(datetime(1962, 4, 1, tzinfo=UTC).timestamp())
        with mock.patch.object(tx, "datetime", WindowsLikeDatetime), \
                mock.patch.object(notion, "notion_request") as req, \
                mock.patch.object(notion, "add_image_block"), \
                mock.patch("gamesync.hltb.get_data", return_value=None), \
                mock.patch("gamesync.steam.get_reviews", return_value=None):
            self.assertTrue(updater.update_page(make_page(";;Spacewar!"), game))
        self.assertEqual(req.call_args.kwargs["json"]["properties"]["Release date"],
                         {"date": {"start": "1962-04-01"}})


class TitleEdgeCases(GameSyncTestCase):
    def test_year_zero_is_not_treated_as_a_year(self):
        p = titles.parse_title(";;Some Game (0000)")
        self.assertIsNone(p["year"])
        self.assertEqual(p["query"], "Some Game (0000)")
        igdb.planned_searches(p)        # must not blow up building a date range

    def test_implausible_years_stay_in_the_name(self):
        for text in ("Game (9999)", "Game (1000)", "Game (0001)"):
            self.assertIsNone(titles.parse_title(text)["year"], text)

    def test_plausible_years_still_parse(self):
        for y in (1962, 1985, 2024, 2030):
            self.assertEqual(titles.parse_title(f"Game ({y})")["year"], y)

    def test_look_alike_domains_are_not_igdb(self):
        self.assertIsNone(titles.extract_igdb_slug("https://notigdb.com/games/x"))
        self.assertIsNone(titles.extract_igdb_slug("fooigdb.com/games/x"))
        self.assertEqual(titles.extract_igdb_slug("see https://www.igdb.com/games/x for details"), "x")

    def test_title_property_missing_or_wrong_type(self):
        for props in ({}, {"Name": {"type": "rich_text", "rich_text": []}}):
            page = {"id": "p", "properties": props}
            self.assertEqual(notion.get_title_text(page), "")
            self.assertFalse(notion.should_sync(page))
            self.assertIsNone(notion.find_igdb_slug(page))


class NameMatchingEdgeCases(GameSyncTestCase):
    def test_accents_are_ignored(self):
        self.assertEqual(tx.compare_key("Pokémon Legends: Arceus"), tx.compare_key("Pokemon Legends Arceus"))
        self.assertEqual(tx.compare_key("Ōkami HD"), tx.compare_key("Okami HD"))
        self.assertEqual(tx.compare_key("Crème Brûlée"), "creme brulee")

    def test_apostrophes_are_ignored(self):
        self.assertEqual(tx.compare_key("Marvel's Spider-Man"), tx.compare_key("Marvels Spider Man"))
        self.assertEqual(tx.compare_key("Assassin’s Creed"), tx.compare_key("Assassins Creed"))

    def test_non_latin_names_keep_their_own_identity(self):
        self.assertTrue(tx.compare_key("\u30da\u30eb\u30bd\u30ca5"))
        self.assertNotEqual(tx.compare_key("\u30da\u30eb\u30bd\u30ca5"),
                            tx.compare_key("\u30d5\u30a1\u30a4\u30ca\u30eb\u30d5\u30a1\u30f3\u30bf\u30b8\u30fc"))

    def test_fullwidth_characters_fold_to_ascii(self):
        self.assertEqual(tx.compare_key("\uff28\uff41\uff44\uff45\uff53 \uff12"), "hades 2")

    def test_a_name_with_no_letters_is_never_an_exact_match(self):
        status, _ = igdb.decide_match("...", [make_game(1, "!!!"), make_game(2, "???")])
        self.assertNotEqual(status, "pick")

    def test_variants_cover_the_apostrophe_free_spelling(self):
        self.assertIn("Marvels Spider Man", tx.query_variants("Marvel's Spider-Man"))

    def test_typed_name_without_apostrophe_is_an_exact_match(self):
        game = make_game(1, "Marvel's Spider-Man")
        self.assertEqual(igdb.decide_match("Marvels Spider-Man", [game, make_game(2, "Spider-Man 2")]),
                         ("pick", game))

    def test_later_spelling_variant_can_rescue_a_junk_first_result(self):
        target = make_game(1, "Spider-Man: Miles Morales")
        junk = [make_game(2, "Zork Zero"), make_game(3, "Quake Arena")]

        def post(body, token, endpoint="games"):
            return [target] if 'search "Spider Man Miles Morales"' in body else junk

        with mock.patch.object(igdb, "post", post):
            self.assertEqual(igdb.find_main_game("Spider-Man: Miles Morales", "tok"), ("pick", target))

    def test_genuinely_ambiguous_names_still_ask(self):
        a, b = make_game(1, "Mega Man Legends"), make_game(2, "Mega Man Legends 2")
        with mock.patch.object(igdb, "post", lambda *x, **k: [a, b]):
            status, cands = igdb.find_main_game("Mega Man Legend", "tok")
        self.assertEqual(status, "ambiguous")
        self.assertEqual({g["id"] for g in cands}, {1, 2})        # duplicates across variants collapsed
        self.assertEqual(len(cands), 2)


class NetworkFailureTests(GameSyncTestCase):
    def session(self, *responses):
        s = mock.Mock()
        s.post.side_effect = list(responses)
        return s

    def test_igdb_retries_server_errors(self):
        s = self.session(FakeResponse(503), FakeResponse(504), FakeResponse(200, [{"id": 1}]))
        with mock.patch.object(igdb.httputil, "http", return_value=s), mock.patch.object(igdb.time, "sleep"):
            self.assertEqual(igdb.post("fields id;", "tok"), [{"id": 1}])
        self.assertEqual(s.post.call_count, 3)

    def test_igdb_retries_dropped_connections(self):
        s = self.session(requests.ConnectionError("reset"), FakeResponse(200, [{"id": 2}]))
        with mock.patch.object(igdb.httputil, "http", return_value=s), mock.patch.object(igdb.time, "sleep"):
            self.assertEqual(igdb.post("fields id;", "tok"), [{"id": 2}])

    def test_igdb_does_not_retry_bad_requests(self):
        s = self.session(FakeResponse(400, text="syntax error"))
        with mock.patch.object(igdb.httputil, "http", return_value=s), mock.patch.object(igdb.time, "sleep"):
            with self.assertRaises(requests.HTTPError):
                igdb.post("fields nonsense;", "tok")
        self.assertEqual(s.post.call_count, 1)

    def test_igdb_gives_up_eventually(self):
        s = self.session(*[FakeResponse(503)] * 4)
        with mock.patch.object(igdb.httputil, "http", return_value=s), mock.patch.object(igdb.time, "sleep"):
            with self.assertRaises(Exception):
                igdb.post("fields id;", "tok")
        self.assertEqual(s.post.call_count, 4)

    def test_expired_token_is_refreshed_once(self):
        s = self.session(FakeResponse(401, text="bad token"), FakeResponse(200, [{"id": 3}]))
        with mock.patch.object(igdb.httputil, "http", return_value=s), mock.patch.object(igdb.time, "sleep"), \
                mock.patch.object(igdb, "get_token", return_value="new") as tok:
            self.assertEqual(igdb.post("fields id;", "old"), [{"id": 3}])
        tok.assert_called_once_with(force=True)
        self.assertEqual(s.post.call_args.kwargs["headers"]["Authorization"], "Bearer new")


class SteamEdgeCases(GameSyncTestCase):
    def fetch(self, payload=None, status=200, exc=None):
        s = mock.Mock()
        if exc:
            s.get.side_effect = exc
        else:
            s.get.return_value = FakeResponse(status, payload)
        with mock.patch.object(steam.httputil, "http", return_value=s):
            return steam.fetch_reviews(220)

    def test_normal_response(self):
        r = self.fetch({"success": 1, "query_summary": {"total_positive": 9, "total_negative": 1, "total_reviews": 10}})
        self.assertEqual(r, {"positive": 9, "negative": 1, "total": 10})

    def test_zero_reviews_is_a_real_answer(self):
        r = self.fetch({"success": 1, "query_summary": {"total_positive": 0, "total_negative": 0, "total_reviews": 0}})
        self.assertEqual(r, {"positive": 0, "negative": 0, "total": 0})

    def test_unknown_app_is_reported_as_missing(self):
        self.assertIs(self.fetch({"success": 0}), steam.MISSING)
        self.assertIs(self.fetch({"success": 1, "query_summary": {}}), steam.MISSING)

    def test_transient_errors_are_none(self):
        self.assertIsNone(self.fetch(status=503))
        self.assertIsNone(self.fetch(exc=requests.ConnectionError("x")))

    def test_get_reviews_treats_missing_as_no_data(self):
        with mock.patch.object(steam, "fetch_reviews", return_value=steam.MISSING):
            self.assertIsNone(steam.get_reviews(make_game(1, "X", external_games=[
                {"url": "https://store.steampowered.com/app/5"}])))

    def test_refresh_marks_missing_app_as_no_steam_page_not_failure(self):
        from gamesync import refresh
        from tests.factories import number
        page = make_page("Ghost", **{"Steam App ID": number(999999)})
        with mock.patch.object(steam, "fetch_reviews", return_value=steam.MISSING):
            self.assertEqual(refresh.refresh_page(page, "tok")["status"], "nosteam")


class OutputEscapingTests(GameSyncTestCase):
    def test_html_comment_openers_cannot_reach_the_page_source(self):
        evil = make_game(1, "<!--<script>alert(1)")
        html = picker.render_page(picker.build_data([{"raw": "<!-- x", "candidates": [evil]}]), "t")
        self.assertNotIn("<!--", html)
        self.assertEqual(html.count("<script"), 1)

    def test_display_helpers_handle_url_properties(self):
        self.assertEqual(notion.display_new({"url": "https://www.igdb.com/games/hades"}),
                         "https://www.igdb.com/games/hades")
        self.assertEqual(notion.display_existing(url_prop("https://x")), "https://x")
        self.assertEqual(notion.display_existing(url_prop(None)), "")


class RunnerRobustnessTests(GameSyncTestCase):
    def test_mistyped_flag_is_an_error_not_a_silent_live_run(self):
        with mock.patch.object(runner, "run") as run, self.assertRaises(SystemExit):
            runner.main(["--dryrun"])
        run.assert_not_called()
        self.assertFalse(cfg.DRY_RUN)

    def test_crash_is_written_to_the_log_file_then_raised(self):
        with mock.patch.object(runner, "run", side_effect=RuntimeError("notion is down")):
            with self.assertRaises(RuntimeError):
                runner.main([])
        text = (self.data_dir / "sync.log").read_text(encoding="utf-8")
        self.assertIn("FATAL", text)
        self.assertIn("notion is down", text)
        self.assertIn("Traceback", text)

    def test_picker_gives_up_after_its_timeout(self):
        item = {"raw": ";;Doom", "candidates": [make_game(1, "Doom"), make_game(2, "Doom", 2016)]}
        with mock.patch.object(cfg, "PICKER_TIMEOUT_MINUTES", 0.0005), \
                mock.patch.object(picker.webbrowser, "open", return_value=True):
            self.assertEqual(picker.run_picker([item]), {})


class FuzzTests(GameSyncTestCase):
    ALPHABET = list("abcXYZ019 \t\n(){}[];:@-_'\"\\/.,&!?éñ中\U0001f3ae") + [";;", "{{", "}}", "@@",
                                                                                         "DLC -", "igdb.com/games/"]

    def strings(self, n=1500, seed=1234):
        rnd = random.Random(seed)
        for _ in range(n):
            yield "".join(rnd.choice(self.ALPHABET) for _ in range(rnd.randint(0, 25)))

    def test_parse_title_never_raises_and_always_has_the_right_shape(self):
        for s in self.strings():
            p = titles.parse_title(s)
            self.assertIn(p["type"], ("url", "dlc", "game"), repr(s))
            if p["type"] == "game":
                self.assertIsInstance(p["query"], str)
                self.assertTrue(p["year"] is None or 1940 <= p["year"] <= 2100, repr(s))
            if p["type"] == "url":
                self.assertRegex(p["slug"], r"^[a-z0-9][a-z0-9_\-]*$")

    def test_helpers_never_raise_on_odd_text(self):
        for s in self.strings(seed=99):
            tx.compare_key(s)
            tx.query_variants(s)
            titles.strip_trigger(s)
            tx.similarity(tx.compare_key(s), tx.compare_key(s[::-1]))
            notion.should_sync(make_page(s))

    def test_igdb_queries_round_trip_any_text(self):
        for s in self.strings(seed=7):
            body = igdb.search_inner(s, random.choice([None, 1985, 2024]))
            m = re.search(r'search "((?:[^"\\]|\\.)*)";', body)
            self.assertIsNotNone(m, repr(s))
            self.assertEqual(json.loads(f'"{m.group(1)}"'), re.sub(r"[\x00-\x1f]", " ", s), repr(s))

    def test_whole_pipeline_survives_odd_names(self):
        calls = []

        def post(body, token, endpoint="games"):
            calls.append(body)
            return [] if endpoint == "games" else [{"name": f"q{i}", "result": []} for i in range(10)]

        pages = [make_page(";;" + s, page_id=f"p{i}") for i, s in enumerate(self.strings(60, seed=5))]
        with mock.patch.object(igdb, "post", post), mock.patch.object(igdb, "get_token", return_value="t"), \
                mock.patch.object(notion, "get_pages", return_value=pages), \
                mock.patch.object(notion, "notion_request", return_value=FakeResponse(200, {})), \
                mock.patch.object(runner.webbrowser, "open"):
            runner.run()          # must finish: bad names become "no match", never a crash


class ConcurrencyTests(GameSyncTestCase):
    def test_cache_survives_many_writer_threads(self):
        def work(n):
            for i in range(200):
                storage.cache_set(f"t{n}-{i}", {"n": n, "i": i})
                storage.cache_get(f"t{n}-{i // 2}")

        threads = [threading.Thread(target=work, args=(n,)) for n in range(8)]
        [t.start() for t in threads]
        [t.join() for t in threads]
        storage.flush_cache()
        storage.reset()
        data = json.loads((self.data_dir / "cache.json").read_text())
        self.assertEqual(len(data), 1600)
