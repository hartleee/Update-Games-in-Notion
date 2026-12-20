from unittest import mock

from gamesync import config as cfg
from gamesync import duplicates, notion, report
from tests.base import GameSyncTestCase
from tests.factories import date, make_game, make_page, number, url as url_prop


def pages(*specs):
    """specs: (title, page_id, overrides)"""
    return [make_page(t, page_id=i, **o) for t, i, o in specs]


def titles_of(group):
    return sorted(r["title"] for r in group["rows"])


class GroupingTests(GameSyncTestCase):
    def test_same_igdb_id_is_certain(self):
        groups = duplicates.find_duplicates(pages(
            ("Hades", "a", {"IGDB ID": number(113112)}),
            ("Hades (copy)", "b", {"IGDB ID": number(113112)}),
            ("Doom", "c", {"IGDB ID": number(2)})))
        self.assertEqual(len(groups), 1)
        self.assertEqual(groups[0]["reason"], "same IGDB game")
        self.assertEqual(titles_of(groups[0]), ["Hades", "Hades (copy)"])

    def test_same_igdb_link_in_the_igdb_column_or_the_name(self):
        groups = duplicates.find_duplicates(pages(
            ("Hades", "a", {"IGDB": url_prop("https://www.igdb.com/games/hades")}),
            ("https://www.igdb.com/games/hades", "b", {}),
            ("Other", "c", {"IGDB": url_prop("https://www.igdb.com/games/other")})))
        self.assertEqual([g["reason"] for g in groups], ["same IGDB game"])
        self.assertEqual(len(groups[0]["rows"]), 2)

    def test_same_name_without_ids_is_a_probable_duplicate(self):
        groups = duplicates.find_duplicates(pages(("Hades", "a", {}), ("hades", "b", {}), ("Doom", "c", {})))
        self.assertEqual([g["reason"] for g in groups], ["same name"])

    def test_names_compare_loosely(self):
        groups = duplicates.find_duplicates(pages(
            ("Pokémon Legends: Arceus", "a", {}), ("Pokemon Legends Arceus", "b", {}),
            ("Marvel's Spider-Man", "c", {}), ("Marvels Spider Man", "d", {})))
        self.assertEqual(len(groups), 2)

    def test_different_igdb_ids_are_different_games_even_with_the_same_name(self):
        self.assertEqual(duplicates.find_duplicates(pages(
            ("Doom", "a", {"IGDB ID": number(1)}), ("Doom", "b", {"IGDB ID": number(2)}))), [])

    def test_different_release_years_are_different_games(self):
        self.assertEqual(duplicates.find_duplicates(pages(
            ("Doom", "a", {"Release date": date("1993-12-10")}),
            ("Doom", "b", {"Release date": date("2016-05-13")}))), [])

    def test_typed_years_count_too(self):
        self.assertEqual(duplicates.find_duplicates(pages(
            (";;Doom (1993)", "a", {}), (";;Doom (2016)", "b", {}))), [])
        self.assertEqual(len(duplicates.find_duplicates(pages(
            (";;Doom (2016)", "a", {}), ("Doom", "b", {"Release date": date("2016-05-13")})))), 1)

    def test_a_freshly_typed_trigger_matches_an_existing_row(self):
        groups = duplicates.find_duplicates(pages((";;Hades", "new", {}), ("Hades", "old", {})))
        self.assertEqual(len(groups), 1)

    def test_a_loose_row_joins_the_only_matching_game(self):
        groups = duplicates.find_duplicates(pages(
            ("Hades", "a", {"IGDB ID": number(1)}), ("Hades", "b", {"IGDB ID": number(1)}),
            ("Hades", "c", {})))
        self.assertEqual(len(groups), 1)
        self.assertEqual(len(groups[0]["rows"]), 3)
        self.assertEqual(groups[0]["reason"], "same IGDB game")

    def test_a_loose_row_does_not_pick_sides_between_two_games(self):
        self.assertEqual(duplicates.find_duplicates(pages(
            ("Doom", "a", {"IGDB ID": number(1)}), ("Doom", "b", {"IGDB ID": number(2)}),
            ("Doom", "c", {}))), [])

    def test_empty_titles_and_single_rows_are_ignored(self):
        self.assertEqual(duplicates.find_duplicates(pages(("", "a", {}), ("", "b", {}), ("Solo", "c", {}))), [])
        self.assertEqual(duplicates.find_duplicates([]), [])

    def test_igdb_link_rows_without_a_name_are_not_grouped_by_name(self):
        self.assertEqual(duplicates.find_duplicates(pages(
            ("https://www.igdb.com/games/a", "a", {}), ("https://www.igdb.com/games/b", "b", {}))), [])

    def test_games_override_what_the_rows_say(self):
        hades = make_game(1, "Hades")
        groups = duplicates.find_duplicates(
            pages((";;Hades", "a", {}), (";;hades (2020)", "b", {}), ("Something else", "c", {})),
            {"a": hades, "b": hades})
        self.assertEqual([g["reason"] for g in groups], ["same IGDB game"])
        self.assertEqual({r["id"] for r in groups[0]["rows"]}, {"a", "b"})

    def test_groups_carry_links_and_pages(self):
        ps = pages(("Hades", "a", {}), ("Hades", "b", {}))
        ps[0]["url"] = "https://www.notion.so/a"
        rows = duplicates.find_duplicates(ps)[0]["rows"]
        self.assertEqual(rows[0]["url"], "https://www.notion.so/a")
        self.assertIs(rows[0]["page"], ps[0])

    def test_many_rows_stay_fast_and_clean(self):
        ps = [make_page(f"Game number {i}", page_id=f"p{i}") for i in range(600)]
        self.assertEqual(duplicates.find_duplicates(ps), [])

    def test_involving(self):
        groups = duplicates.find_duplicates(pages(
            ("Hades", "a", {}), ("Hades", "b", {}), ("Doom", "c", {}), ("Doom", "d", {})))
        self.assertEqual(len(duplicates.involving(groups, {"a"})), 1)
        self.assertEqual(duplicates.involving(groups, {"zzz"}), [])


class NotificationTests(GameSyncTestCase):
    def groups(self):
        return duplicates.find_duplicates(pages(("Hades", "a", {}), ("Hades", "b", {}), ("Hades", "c", {})))

    def test_describe_and_status_text(self):
        g = self.groups()[0]
        self.assertTrue(duplicates.describe(g).startswith("same name: Hades | Hades"))
        self.assertEqual(duplicates.status_text(g, "a"), "Possible duplicate of 'Hades' / 'Hades'")

    def test_only_rows_synced_this_run_are_marked(self):
        with mock.patch.object(notion, "mark_status") as ms:
            duplicates.mark(self.groups(), {"b"})
        self.assertEqual([c.args[0]["id"] for c in ms.call_args_list], ["b"])
        self.assertIn("Possible duplicate", ms.call_args.args[1])

    def test_log_lines(self):
        with mock.patch.object(duplicates, "log") as log:
            duplicates.log_groups(self.groups())
        self.assertTrue(log.call_args.args[0].startswith("[DUPLICATE] same name"))


class ReportTests(GameSyncTestCase):
    def test_standalone_report_links_rows_safely(self):
        groups = [{"reason": "same name", "rows": [
            {"id": "a", "title": "Hades <b>", "url": "https://www.notion.so/a", "page": {}},
            {"id": "b", "title": "Hades", "url": "javascript:alert(1)", "page": {}}]}]
        html = report.write_duplicates_report(groups).read_text(encoding="utf-8")
        self.assertIn("href='https://www.notion.so/a'", html)
        self.assertIn("Hades &lt;b&gt;", html)
        self.assertNotIn("javascript:", html)
        self.assertEqual(report.write_duplicates_report(groups), self.data_dir / "duplicates_report.html")

    def test_empty_standalone_report(self):
        self.assertIn("No duplicates found", report.write_duplicates_report([]).read_text(encoding="utf-8"))

    def test_dry_run_report_section(self):
        group = {"reason": "same IGDB game", "rows": [
            {"id": "a", "title": "Hades", "url": None, "page": {}},
            {"id": "b", "title": "Hades", "url": None, "page": {}}]}
        report.add_row({"kind": "duplicate", "group": group})
        html = report.write_report().read_text(encoding="utf-8")
        self.assertIn("Possible duplicate rows (1)", html)
        self.assertIn("same IGDB game", html)
