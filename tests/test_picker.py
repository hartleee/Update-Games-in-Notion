import json
import re
import urllib.error
import urllib.request
from unittest import mock

from gamesync import picker
from tests.base import GameSyncTestCase
from tests.factories import make_game


def pending_item(raw=";;Doom", games=None):
    return {"raw": raw, "candidates": games or [make_game(1, "Doom", 1993), make_game(2, "Doom", 2016)]}


class BuildDataTests(GameSyncTestCase):
    def test_card_details(self):
        game = make_game(
            5, "Doom", 2016, total_rating_count=4321, game_type=8,
            genres=[{"name": "Shooter"}, {"name": "Shooter"}, {"name": "Adventure"}],
            player_perspectives=[{"name": "First person"}],
            game_modes=[{"name": "Single player"}, {"name": "Multiplayer"}],
            themes=[{"name": "Horror"}],
            involved_companies=[
                {"developer": True, "publisher": False, "company": {"name": "id Software"}},
                {"developer": False, "publisher": True, "company": {"name": "Bethesda"}}])
        card = picker.build_data([pending_item(games=[game])])[0]["candidates"][0]
        self.assertEqual(card["id"], 5)
        self.assertEqual(card["year"], 2016)
        self.assertEqual(card["type"], "Remake")
        self.assertEqual(card["ratings"], 4321)
        self.assertEqual(card["developer"], "id Software")
        self.assertEqual(card["publisher"], "Bethesda")
        self.assertEqual(card["genres"], ["Shooter", "Adventure"])          # de-duplicated
        self.assertEqual(card["perspectives"], ["First person"])
        self.assertEqual(card["modes"], ["Single player", "Multiplayer"])
        self.assertEqual(card["themes"], ["Horror"])
        self.assertIn("PC (Microsoft Windows)", card["platforms"])
        self.assertTrue(card["cover"].endswith("t_cover_small/co1abc.jpg") or "t_cover_small" in card["cover"])

    def test_main_game_gets_no_type_pill(self):
        card = picker.build_data([pending_item(games=[make_game(1, "Doom", game_type=0)])])[0]["candidates"][0]
        self.assertEqual(card["type"], "")

    def test_missing_details_are_empty_not_errors(self):
        bare = {"id": 9, "name": "Bare Game"}
        card = picker.build_data([pending_item(games=[bare])])[0]["candidates"][0]
        self.assertEqual((card["genres"], card["modes"], card["developer"], card["cover"], card["year"]),
                         ([], [], "", "", None))

    def test_tag_lists_are_capped(self):
        many = [{"name": f"G{i}"} for i in range(20)]
        card = picker.build_data([pending_item(games=[make_game(1, "X", genres=many)])])[0]["candidates"][0]
        self.assertEqual(len(card["genres"]), picker.MAX_TAGS)

    def test_order_and_indices_are_preserved(self):
        data = picker.build_data([pending_item(";;A", [make_game(2, "A2"), make_game(1, "A1")]),
                                  pending_item(";;B")])
        self.assertEqual([d["index"] for d in data], [0, 1])
        self.assertEqual([c["id"] for c in data[0]["candidates"]], [2, 1])


class RenderTests(GameSyncTestCase):
    def test_script_breaking_names_are_neutralised(self):
        evil = make_game(1, "</script><script>alert(1)</script>")
        html = picker.render_page(picker.build_data([pending_item(games=[evil])]), "tok")
        self.assertNotIn("</script><script>alert(1)", html)
        self.assertEqual(html.count("</script>"), 1)       # only the page's own closing tag

    def test_token_and_data_are_injected(self):
        html = picker.render_page(picker.build_data([pending_item()]), "abc123")
        self.assertIn("/submit/abc123", html)
        self.assertNotIn("__DATA__", html)
        self.assertNotIn("__TOKEN__", html)

    def test_markup_for_tags_and_responsive_rules(self):
        html = picker.render_page([], "t")
        for css in (".tag.g", ".tag.p", ".tag.m", ".tag.t", "@media (max-width: 760px)", ".tags.extra"):
            self.assertIn(css, html)

    def test_embedded_json_is_valid(self):
        data = picker.build_data([pending_item()])
        html = picker.render_page(data, "t")
        raw = re.search(r"const DATA = (.*?);\nconst root", html, re.S).group(1)
        self.assertEqual(json.loads(raw.replace("<\\/", "</")), data)


class ServerTests(GameSyncTestCase):
    def test_full_round_trip(self):
        pending = [pending_item(";;Doom"), pending_item(";;Quake", [make_game(7, "Quake")])]
        seen = {}

        def fake_browser(url):
            page = urllib.request.urlopen(url).read().decode()
            token = re.search(r"/submit/([\w\-]+)'", page).group(1)
            seen["page"] = page
            # a wrong token is rejected
            req = urllib.request.Request(url + "submit/wrong", data=b"{}", method="POST")
            with self.assertRaises(urllib.error.HTTPError) as cm:
                urllib.request.urlopen(req)
            seen["status"] = cm.exception.code
            # the right token is accepted
            body = json.dumps({"0": 2, "1": None}).encode()
            urllib.request.urlopen(urllib.request.Request(url + "submit/" + token, data=body, method="POST"))
            return True

        with mock.patch.object(picker.webbrowser, "open", side_effect=fake_browser):
            result = picker.run_picker(pending)

        self.assertEqual(result, {0: 2, 1: None})
        self.assertEqual(seen["status"], 403)
        self.assertIn("Doom", seen["page"])
        self.assertIn("Quake", seen["page"])
