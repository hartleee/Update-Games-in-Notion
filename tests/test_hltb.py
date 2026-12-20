from unittest import mock

from gamesync import config as cfg
from gamesync import hltb, storage
from tests.base import GameSyncTestCase
from tests.factories import make_game


class Entry:
    """A HowLongToBeat search result."""

    def __init__(self, name, year=None, dev="", game_id=1, main=10.0, extra=15.0, comp=20.0,
                 gtype="game", alias=""):
        self.game_name, self.release_world, self.profile_dev, self.game_id = name, year, dev, game_id
        self.main_story, self.main_extra, self.completionist = main, extra, comp
        self.game_type, self.game_alias = gtype, alias


HADES = make_game(113112, "Hades", 2020)          # developer: Supergiant Games


class ScoringTests(GameSyncTestCase):
    def test_exact_name_and_year_beats_exact_name_alone_beats_a_near_miss(self):
        both = hltb.score_entry(Entry("Hades", 2020), HADES)
        name_only = hltb.score_entry(Entry("Hades"), HADES)
        near = hltb.score_entry(Entry("Hades Star"), HADES)
        self.assertGreater(both, name_only)
        self.assertGreater(name_only, near)
        self.assertGreaterEqual(name_only, cfg.HLTB_MIN_SCORE)
        self.assertLess(near, cfg.HLTB_MIN_SCORE)

    def test_a_sequel_is_not_the_game(self):
        sequel = hltb.score_entry(Entry("Hades II", 2024), HADES)
        self.assertLess(sequel, cfg.HLTB_MIN_SCORE)
        self.assertLess(sequel, hltb.score_entry(Entry("Hades", 2020), HADES))

    def test_sequel_numbers_must_agree(self):
        doom3 = make_game(1, "Doom 3", 2004)
        self.assertGreater(hltb.score_entry(Entry("Doom 3", 2004), doom3),
                           hltb.score_entry(Entry("Doom", 2016), doom3))
        self.assertLess(hltb.score_entry(Entry("Doom"), doom3), cfg.HLTB_MIN_SCORE)

    def test_year_picks_between_remakes(self):
        re4_2023 = make_game(1, "Resident Evil 4", 2023)
        old, new = Entry("Resident Evil 4", 2005, game_id=1), Entry("Resident Evil 4", 2023, game_id=2)
        entry, score = hltb.pick_best_match(re4_2023, [old, new])
        self.assertIs(entry, new)
        self.assertGreaterEqual(score, cfg.HLTB_MIN_SCORE)

    def test_developer_corroboration_helps(self):
        with_dev = hltb.score_entry(Entry("Hades", 2020, dev="Supergiant Games"), HADES)
        without = hltb.score_entry(Entry("Hades", 2020, dev="Someone Else"), HADES)
        self.assertGreater(with_dev, without)

    def test_dlc_and_mod_entries_are_penalised_for_a_normal_game(self):
        base = hltb.score_entry(Entry("Hades", 2020), HADES)
        self.assertLess(hltb.score_entry(Entry("Hades", 2020, gtype="dlc"), HADES), base)
        self.assertLess(hltb.score_entry(Entry("Hades", 2020, gtype="mod"), HADES), base)

    def test_dlc_entry_is_fine_for_a_dlc_game(self):
        dawnguard = make_game(5, "Dawnguard", 2012, game_type=1)
        self.assertEqual(hltb.score_entry(Entry("Dawnguard", 2012, gtype="dlc"), dawnguard),
                         hltb.score_entry(Entry("Dawnguard", 2012, gtype="game"), dawnguard))

    def test_entries_without_any_hours_lose(self):
        empty = Entry("Hades", 2020, main=0, extra=0, comp=0)
        self.assertLess(hltb.score_entry(empty, HADES), hltb.score_entry(Entry("Hades", 2020), HADES))

    def test_aliases_count_as_names(self):
        game = make_game(1, "Shin Megami Tensei V", 2021)
        entry = Entry("SMT V", 2021, alias="Shin Megami Tensei V, Shin Megami Tensei 5")
        self.assertGreaterEqual(hltb.score_entry(entry, game), cfg.HLTB_MIN_SCORE)

    def test_accents_and_apostrophes_do_not_hurt(self):
        game = make_game(1, "Marvel's Spider-Man", 2018)
        self.assertGreaterEqual(hltb.score_entry(Entry("Marvels Spider-Man", 2018), game), 1.4)

    def test_nameless_entry(self):
        self.assertEqual(hltb.score_entry(Entry(""), HADES), 0.0)

    def test_no_results(self):
        self.assertEqual(hltb.pick_best_match(HADES, None), (None, None))
        self.assertEqual(hltb.pick_best_match(HADES, []), (None, None))


class SearchTermTests(GameSyncTestCase):
    def test_plain_name_is_one_term(self):
        self.assertEqual(hltb.search_terms(HADES), ["Hades"])

    def test_subtitle_less_term_is_added(self):
        terms = hltb.search_terms(make_game(1, "Spider-Man: Miles Morales"))
        self.assertEqual(terms[0], "Spider-Man: Miles Morales")
        self.assertIn("Spider-Man", terms)
        self.assertLessEqual(len(terms), 3)

    def test_short_heads_are_not_used(self):
        self.assertNotIn("XY", hltb.search_terms(make_game(1, "XY: The Game")))


class OverrideTests(GameSyncTestCase):
    def test_by_igdb_id_and_by_name(self):
        with mock.patch.object(cfg, "HLTB_OVERRIDES", {113112: 62941, "tricky   game!": 7}):
            self.assertEqual(hltb.override_for(HADES), 62941)
            self.assertEqual(hltb.override_for(make_game(2, "Tricky Game")), 7)
            self.assertIsNone(hltb.override_for(make_game(3, "Other")))

    def test_none_by_default(self):
        self.assertIsNone(hltb.override_for(HADES))


class GetDataTests(GameSyncTestCase):
    def client(self, by_term=None, results=None, by_id=None, id_supported=True):
        """Patch HowLongToBeat: search() answers from by_term (or results); search_from_id from by_id."""
        calls = {"search": [], "id": []}
        instance = mock.Mock()

        def search(term, *a, **k):
            calls["search"].append(term)
            return (by_term or {}).get(term, results or [])

        def search_from_id(i):
            calls["id"].append(i)
            return (by_id or {}).get(i)

        instance.search.side_effect = search
        if id_supported:
            instance.search_from_id.side_effect = search_from_id
        else:
            del instance.search_from_id
        patcher = mock.patch.object(hltb, "HowLongToBeat", return_value=instance)
        patcher.start()
        self.addCleanup(patcher.stop)
        return calls

    def test_confident_match_returns_hours_and_id_and_is_cached(self):
        calls = self.client(results=[Entry("Hades II", 2024, game_id=9), Entry("Hades", 2020, game_id=62941)])
        data = hltb.get_data(HADES)
        self.assertEqual((data["id"], data["name"], data["main"], data["main_extra"], data["completionist"]),
                         (62941, "Hades", 10.0, 15.0, 20.0))
        self.assertIsNotNone(storage.cache_get("hltb3::113112::"))
        hltb.get_data(HADES)
        self.assertEqual(len(calls["search"]), 1)               # second call came from the cache

    def test_poor_match_is_rejected_recorded_and_not_cached(self):
        self.client(results=[Entry("Hades Star", 2016, game_id=3)])
        self.assertIsNone(hltb.get_data(HADES))
        self.assertEqual(len(hltb.unmatched), 1)
        name, why = hltb.unmatched[0]
        self.assertEqual(name, "Hades")
        self.assertIn("Hades Star", why)
        self.assertIsNone(storage.cache_get("hltb3::113112::"))

    def test_no_results_at_all(self):
        self.client(results=[])
        self.assertIsNone(hltb.get_data(HADES))
        self.assertIn("no results", hltb.unmatched[0][1])

    def test_a_threshold_you_can_change(self):
        self.client(results=[Entry("Hades Star", 2016)])
        with mock.patch.object(cfg, "HLTB_MIN_SCORE", 0.1):
            self.assertEqual(hltb.get_data(HADES)["name"], "Hades Star")

    def test_looser_spelling_is_tried_when_the_first_finds_nothing(self):
        game = make_game(1, "Spider-Man: Miles Morales", 2020)
        calls = self.client(by_term={"Spider Man Miles Morales": [Entry("Spider-Man: Miles Morales", 2020)]})
        self.assertIsNotNone(hltb.get_data(game))
        self.assertEqual(calls["search"][:2], ["Spider-Man: Miles Morales", "Spider Man Miles Morales"])

    def test_stops_searching_once_confident(self):
        game = make_game(1, "Spider-Man: Miles Morales", 2020)
        calls = self.client(results=[Entry("Spider-Man: Miles Morales", 2020)])
        hltb.get_data(game)
        self.assertEqual(len(calls["search"]), 1)

    def test_pinned_id_skips_scoring(self):
        calls = self.client(by_id={62941: Entry("Totally Different Title", 1999, game_id=62941)})
        with mock.patch.object(cfg, "HLTB_OVERRIDES", {113112: 62941}):
            data = hltb.get_data(HADES)
        self.assertEqual((data["id"], data["name"]), (62941, "Totally Different Title"))
        self.assertEqual((calls["search"], calls["id"]), ([], [62941]))

    def test_row_level_hltb_id_beats_config(self):
        calls = self.client(by_id={1: Entry("A", game_id=1), 2: Entry("B", game_id=2)})
        with mock.patch.object(cfg, "HLTB_OVERRIDES", {113112: 1}):
            self.assertEqual(hltb.get_data(HADES, hltb_id=2)["id"], 2)
        self.assertEqual(calls["id"], [2])

    def test_different_pins_are_cached_separately(self):
        self.client(by_id={1: Entry("A", game_id=1, main=1.0), 2: Entry("B", game_id=2, main=2.0)})
        self.assertEqual(hltb.get_data(HADES, hltb_id=1)["main"], 1.0)
        self.assertEqual(hltb.get_data(HADES, hltb_id=2)["main"], 2.0)

    def test_unknown_pinned_id_is_reported(self):
        self.client(by_id={})
        self.assertIsNone(hltb.get_data(HADES, hltb_id=5))
        self.assertIn("not found", hltb.unmatched[0][1])

    def test_old_library_without_id_lookup(self):
        self.client(id_supported=False)
        self.assertIsNone(hltb.get_data(HADES, hltb_id=5))
        self.assertEqual(len(hltb.unmatched), 1)

    def test_library_errors_do_not_escape(self):
        instance = mock.Mock()
        instance.search.side_effect = RuntimeError("site changed")
        with mock.patch.object(hltb, "HowLongToBeat", return_value=instance):
            self.assertIsNone(hltb.get_data(HADES))

    def test_missing_hours_become_none_not_zero(self):
        self.client(results=[Entry("Hades", 2020, main=12.46, extra=0, comp=None)])
        data = hltb.get_data(HADES)
        self.assertEqual((data["main"], data["main_extra"], data["completionist"]), (12.5, None, None))
