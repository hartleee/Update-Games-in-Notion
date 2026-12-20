from datetime import datetime

from gamesync import textutil as tx
from tests.base import GameSyncTestCase
from tests.factories import make_game


class TextUtilTests(GameSyncTestCase):
    def test_clean_title_collapses_whitespace(self):
        self.assertEqual(tx.clean_title("  Half \n Life\t 2 "), "Half Life 2")
        self.assertEqual(tx.clean_title(None), "")

    def test_replacements_are_case_insensitive_whole_phrase(self):
        self.assertEqual(tx.apply_replacements("Warhammer 40K Space Marine"),
                         "warhammer 40,000 Space Marine")
        self.assertEqual(tx.apply_replacements("WARHAMMER 40K"), "warhammer 40,000")
        # not inside a longer word
        self.assertEqual(tx.apply_replacements("warhammer 40kk"), "warhammer 40kk")

    def test_compare_key_treats_40k_and_40000_the_same(self):
        self.assertEqual(tx.compare_key("Warhammer 40K: Space Marine"),
                         tx.compare_key("Warhammer 40,000: Space Marine"))

    def test_compare_key_ignores_punctuation_leading_the_and_ampersand(self):
        self.assertEqual(tx.compare_key("The Witcher 3: Wild Hunt"), tx.compare_key("Witcher 3 Wild Hunt"))
        self.assertEqual(tx.compare_key("Ratchet & Clank"), tx.compare_key("Ratchet and Clank"))

    def test_query_variants_adds_punctuation_stripped_and_dedupes(self):
        v = tx.query_variants("Hades")
        self.assertEqual(v, ["Hades"])
        v = tx.query_variants("Spider-Man: Miles Morales")
        self.assertEqual(v[0], "Spider-Man: Miles Morales")
        self.assertIn("Spider Man Miles Morales", v)

    def test_query_variants_swaps_and_ampersand(self):
        self.assertIn("Ratchet and Clank", tx.query_variants("Ratchet & Clank"))
        self.assertIn("Ratchet & Clank", tx.query_variants("Ratchet and Clank"))

    def test_similarity(self):
        self.assertEqual(tx.similarity("hades", "hades"), 1.0)
        self.assertEqual(tx.similarity("", "hades"), 0.0)
        self.assertLess(tx.similarity("hades", "doom eternal"), 0.5)
        # word order shouldn't matter much
        self.assertGreater(tx.similarity("space marine warhammer", "warhammer space marine"), 0.9)

    def test_hours(self):
        self.assertEqual(tx.hours(12.46), 12.5)
        self.assertEqual(tx.hours("8"), 8.0)
        for bad in (None, 0, -1, "abc"):
            self.assertIsNone(tx.hours(bad))

    def test_clean_option_strips_commas_and_truncates(self):
        self.assertEqual(tx.clean_option("Hades, series"), "Hades series")
        self.assertEqual(len(tx.clean_option("x" * 300)), 100)

    def test_year_of(self):
        self.assertEqual(tx.year_of(make_game(year=1999)), 1999)
        self.assertIsNone(tx.year_of(make_game(year=None)))

    def test_now_iso_has_offset(self):
        self.assertIsNotNone(datetime.fromisoformat(tx.now_iso()).tzinfo)
