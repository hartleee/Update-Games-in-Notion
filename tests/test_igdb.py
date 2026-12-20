import re
from unittest import mock

from gamesync import config as cfg
from gamesync import igdb, storage
from tests.base import GameSyncTestCase
from tests.factories import make_game


def fake_multiquery(results_by_term):
    """igdb.post stand-in answering multiquery batches and single searches."""
    calls = []

    def post(body, token, endpoint="games"):
        calls.append((endpoint, body))
        if endpoint == "multiquery":
            out = []
            for m in re.finditer(r'query games "(q\d+)" \{ search "((?:[^"\\]|\\.)*)";', body):
                out.append({"name": m.group(1), "result": results_by_term.get(m.group(2).lower(), [])})
            return out
        m = re.search(r'search "((?:[^"\\]|\\.)*)"', body)
        if m:
            return results_by_term.get(m.group(1).lower(), [])
        return []

    post.calls = calls
    return post


class QueryBuildingTests(GameSyncTestCase):
    def test_search_inner_has_type_filter_and_limit(self):
        body = igdb.search_inner("Hades", None)
        self.assertIn('search "Hades";', body)
        self.assertIn("game_type = (0,8,9)", body)
        self.assertIn("limit 20;", body)
        self.assertNotIn("first_release_date >=", body)

    def test_search_inner_restricts_to_year(self):
        body = igdb.search_inner("Hades", 2020)
        self.assertIn("first_release_date >= 1577836800", body)   # 2020-01-01 UTC
        self.assertIn("first_release_date <= 1609459199", body)   # 2020-12-31 23:59:59 UTC

    def test_search_inner_escapes_quotes(self):
        self.assertIn(r'search "say \"hi\"";', igdb.search_inner('say "hi"', None))

    def test_type_filter_follows_config(self):
        with mock.patch.object(cfg, "ALLOWED_GAME_TYPES", (0, 11)), \
                mock.patch.object(cfg, "IGDB_TYPE_FIELD", "category"):
            self.assertEqual(igdb.type_filter(), "category = (0,11)")
            self.assertIn("category", igdb.fields())

    def test_fields_request_picker_details(self):
        f = igdb.fields()
        for needed in ("genres.name", "player_perspectives.name", "game_modes.name", "themes.name",
                       "total_rating_count", "involved_companies.publisher", "external_games.url"):
            self.assertIn(needed, f)

    def test_type_label(self):
        self.assertEqual(igdb.type_label({"game_type": 8}), "Remake")
        self.assertEqual(igdb.type_label({"game_type": {"id": 11}}), "Port")
        self.assertEqual(igdb.type_label({}), "")


class DecideMatchTests(GameSyncTestCase):
    def test_no_results(self):
        self.assertEqual(igdb.decide_match("Hades", []), ("none", None))

    def test_single_exact_match_is_picked(self):
        g = make_game(1, "Hades")
        self.assertEqual(igdb.decide_match("hades", [g, make_game(2, "Hades II")]), ("pick", g))

    def test_several_exact_matches_are_ambiguous(self):
        a, b = make_game(1, "Doom", 1993), make_game(2, "Doom", 2016)
        status, cands = igdb.decide_match("Doom", [a, b])
        self.assertEqual(status, "ambiguous")
        self.assertEqual({g["id"] for g in cands}, {1, 2})

    def test_clear_winner_without_exact_match_is_picked(self):
        winner = make_game(1, "Hades Star")
        status, g = igdb.decide_match("Hades Sta", [winner, make_game(2, "Completely Different")])
        self.assertEqual((status, g), ("pick", winner))

    def test_close_scores_are_ambiguous(self):
        a, b = make_game(1, "Mega Man Legends"), make_game(2, "Mega Man Legends 2")
        status, cands = igdb.decide_match("Mega Man Legend", [a, b])
        self.assertEqual(status, "ambiguous")

    def test_single_poor_match_is_ambiguous_not_picked(self):
        status, cands = igdb.decide_match("Hades", [make_game(1, "Zzzzzz Qqqq")])
        self.assertEqual(status, "ambiguous")

    def test_candidates_capped(self):
        results = [make_game(i, f"Doom {i}") for i in range(20)]
        with mock.patch.object(cfg, "MAX_CANDIDATES", 5):
            status, cands = igdb.decide_match("Doom", results)
        self.assertEqual((status, len(cands)), ("ambiguous", 5))


class RankingTests(GameSyncTestCase):
    def test_more_widely_rated_game_comes_first_among_equal_names(self):
        obscure = make_game(1, "Doom", 1995, total_rating_count=3)
        famous = make_game(2, "Doom", 2016, total_rating_count=5000)
        ranked = igdb.rank_candidates("Doom", [obscure, famous])
        self.assertEqual([g["id"] for g in ranked], [2, 1])

    def test_name_similarity_still_matters(self):
        close = make_game(1, "Doom Eternal", total_rating_count=10)
        far = make_game(2, "Quake Champions", total_rating_count=10)
        self.assertEqual(igdb.rank_candidates("Doom Eternal", [far, close])[0]["id"], 1)

    def test_zero_ratings_everywhere_does_not_crash(self):
        gs = [make_game(1, "A", total_rating_count=0), make_game(2, "B", total_rating_count=None)]
        self.assertEqual(len(igdb.rank_candidates("A", gs)), 2)

    def test_popularity_weight_zero_ignores_ratings(self):
        a = make_game(1, "Doom Eternal", total_rating_count=1)
        b = make_game(2, "Doom Eternals", total_rating_count=99999)
        with mock.patch.object(cfg, "POPULARITY_WEIGHT", 0):
            self.assertEqual(igdb.rank_candidates("Doom Eternal", [b, a])[0]["id"], 1)

    def test_empty(self):
        self.assertEqual(igdb.rank_candidates("x", []), [])


class PrefetchTests(GameSyncTestCase):
    def test_batches_of_ten(self):
        post = fake_multiquery({})
        with mock.patch.object(igdb, "post", post):
            igdb.prefetch_searches([(f"game {i}", None) for i in range(23)], "tok")
        self.assertEqual([c[0] for c in post.calls], ["multiquery"] * 3)
        self.assertEqual(post.calls[0][1].count("query games"), 10)
        self.assertEqual(post.calls[2][1].count("query games"), 3)

    def test_duplicates_are_collapsed(self):
        post = fake_multiquery({})
        with mock.patch.object(igdb, "post", post):
            igdb.prefetch_searches([("Hades", None), ("hades", None), ("Hades", 2020)], "tok")
        self.assertEqual(post.calls[0][1].count("query games"), 2)

    def test_results_are_memoized_even_when_empty_but_cached_only_when_found(self):
        hades = make_game(1, "Hades")
        post = fake_multiquery({"hades": [hades]})
        with mock.patch.object(igdb, "post", post):
            igdb.prefetch_searches([("Hades", None), ("Nothing", None)], "tok")
            self.assertEqual(igdb.search("Hades", "tok"), [hades])
            self.assertEqual(igdb.search("Nothing", "tok"), [])
        self.assertEqual(len(post.calls), 1)                       # search() reused the batch
        self.assertIsNotNone(storage.cache_get("igdb4::hades::None"))
        self.assertIsNone(storage.cache_get("igdb4::nothing::None"))   # misses retry next run

    def test_cached_results_skip_the_network(self):
        storage.cache_set("igdb4::hades::None", [make_game(1, "Hades")])
        post = fake_multiquery({})
        with mock.patch.object(igdb, "post", post):
            igdb.prefetch_searches([("Hades", None)], "tok")
            self.assertEqual(igdb.search("Hades", "tok")[0]["name"], "Hades")
        self.assertEqual(post.calls, [])

    def test_failed_batch_falls_back_to_single_searches(self):
        calls = []

        def post(body, token, endpoint="games"):
            calls.append(endpoint)
            if endpoint == "multiquery":
                raise RuntimeError("boom")
            return [make_game(1, "Hades")]

        with mock.patch.object(igdb, "post", post):
            igdb.prefetch_searches([("Hades", None)], "tok")
            result = igdb.search("Hades", "tok")
        self.assertEqual(calls, ["multiquery", "games"])
        self.assertEqual(result[0]["name"], "Hades")

    def test_year_is_part_of_the_key(self):
        post = fake_multiquery({})
        with mock.patch.object(igdb, "post", post):
            igdb.prefetch_searches([("Doom", 1993), ("Doom", 2016)], "tok")
        body = post.calls[0][1]
        self.assertEqual(body.count("query games"), 2)
        self.assertEqual(body.count("first_release_date >="), 2)       # one restricted query per year


class LookupTests(GameSyncTestCase):
    def test_get_game_by_slug_ignores_type_filter_and_caches(self):
        game = make_game(7, "Mega Man 64", game_type=11)
        seen = []

        def post(body, token, endpoint="games"):
            seen.append(body)
            return [game]

        with mock.patch.object(igdb, "post", post):
            self.assertEqual(igdb.get_game_by_slug("Mega-Man-64", "tok"), game)
            self.assertEqual(igdb.get_game_by_slug("mega-man-64", "tok"), game)   # cached
        self.assertEqual(len(seen), 1)
        self.assertIn('where slug = "mega-man-64"', seen[0])
        self.assertNotIn("game_type =", seen[0])

    def test_get_game_by_slug_not_found(self):
        with mock.patch.object(igdb, "post", lambda *a, **k: []):
            self.assertIsNone(igdb.get_game_by_slug("nope", "tok"))

    def test_get_game_by_id(self):
        game = make_game(42, "Hades")
        with mock.patch.object(igdb, "post", lambda b, t, endpoint="games": [game]) as p:
            self.assertEqual(igdb.get_game_by_id(42, "tok"), game)

    def test_find_dlc_searches_children_of_base_game(self):
        base, dlc1, dlc2 = make_game(1, "Skyrim"), make_game(10, "Dawnguard"), make_game(11, "Hearthfire")
        bodies = []

        def post(body, token, endpoint="games"):
            bodies.append(body)
            if "parent_game" in body:
                return [dlc1, dlc2]
            return [base]

        with mock.patch.object(igdb, "post", post):
            self.assertEqual(igdb.find_dlc("Skyrim", "Dawnguard", "tok"), dlc1)
        self.assertTrue(any("parent_game = 1" in b for b in bodies))


class FindMainGameTests(GameSyncTestCase):
    def test_year_restricts_search(self):
        post = fake_multiquery({})
        with mock.patch.object(igdb, "post", post):
            self.assertEqual(igdb.find_main_game("Doom", "tok", 2016), ("none", None))
        self.assertTrue(all("first_release_date >=" in b for _, b in post.calls))

    def test_year_fallback_setting(self):
        doom = make_game(1, "Doom", 1993)

        def post(body, token, endpoint="games"):
            return [] if "first_release_date >=" in body else [doom]

        with mock.patch.object(igdb, "post", post):
            self.assertEqual(igdb.find_main_game("Doom", "tok", 2016), ("none", None))
            igdb.search_memo.clear()
            with mock.patch.object(cfg, "YEAR_FALLBACK_TO_ANY_YEAR", True):
                self.assertEqual(igdb.find_main_game("Doom", "tok", 2016), ("pick", doom))

    def test_second_spelling_variant_is_tried(self):
        game = make_game(1, "Spider Man Miles Morales")

        def post(body, token, endpoint="games"):
            return [game] if 'search "Spider Man Miles Morales"' in body else []

        with mock.patch.object(igdb, "post", post):
            status, g = igdb.find_main_game("Spider-Man: Miles Morales", "tok")
        self.assertEqual((status, g), ("pick", game))

    def test_name_override_goes_straight_to_the_id(self):
        game = make_game(999, "Tricky Game")
        seen = []

        def post(body, token, endpoint="games"):
            seen.append(body)
            return [game]

        with mock.patch.object(cfg, "NAME_OVERRIDES", {"tricky game": 999}), \
                mock.patch.object(igdb, "post", post):
            self.assertEqual(igdb.find_main_game("Tricky   Game!", "tok"), ("pick", game))
        self.assertIn("where id = 999", seen[0])

    def test_warhammer_replacement_reaches_the_search(self):
        post = fake_multiquery({"warhammer 40,000 space marine": [make_game(5, "Warhammer 40,000: Space Marine")]})
        with mock.patch.object(igdb, "post", post):
            status, g = igdb.find_main_game("Warhammer 40K Space Marine", "tok")
        self.assertEqual(status, "pick")
        self.assertEqual(g["id"], 5)

    def test_planned_searches(self):
        self.assertEqual(igdb.planned_searches({"type": "game", "query": "Hades", "year": 2020}),
                         [("Hades", 2020)])
        self.assertEqual(igdb.planned_searches({"type": "url", "slug": "x"}), [])
        self.assertEqual(igdb.planned_searches({"type": "dlc", "base": "Skyrim", "dlc": "Dawnguard"}),
                         [("Skyrim", None)])
        with mock.patch.object(cfg, "YEAR_FALLBACK_TO_ANY_YEAR", True):
            self.assertEqual(igdb.planned_searches({"type": "game", "query": "Hades", "year": 2020}),
                             [("Hades", 2020), ("Hades", None)])
