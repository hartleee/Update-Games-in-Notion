from unittest import mock

import requests

from gamesync import config as cfg
from gamesync import logutil, notion
from tests.base import FakeResponse, GameSyncTestCase
from tests.factories import (checkbox, date, make_page, multi, number, rich, select, title_prop)


class PropertyHelperTests(GameSyncTestCase):
    def test_is_empty(self):
        self.assertTrue(notion.is_empty(multi()))
        self.assertFalse(notion.is_empty(multi("RPG")))
        self.assertTrue(notion.is_empty(rich("")))
        self.assertTrue(notion.is_empty({"type": "rich_text", "rich_text": [{"plain_text": "  "}]}))
        self.assertFalse(notion.is_empty(rich("x")))
        self.assertTrue(notion.is_empty(date(None)))
        self.assertFalse(notion.is_empty(date("2020-01-01")))
        self.assertTrue(notion.is_empty(number(None)))
        self.assertFalse(notion.is_empty(number(0)))            # 0 is a real value
        self.assertTrue(notion.is_empty(select(None)))
        self.assertTrue(notion.is_empty(None))

    def test_usable_prop_warns_once_for_missing_and_wrong_type(self):
        props = {"Time": rich("")}
        with mock.patch.object(logutil, "log") as log:
            self.assertIsNone(notion.usable_prop(props, "Nope", "number"))
            self.assertIsNone(notion.usable_prop(props, "Nope", "number"))
            self.assertIsNone(notion.usable_prop(props, "Time", "number"))
        self.assertEqual(log.call_count, 2)
        self.assertIn("Number", log.call_args.args[0])

    def test_optional_prop_is_silent_when_missing(self):
        with mock.patch.object(logutil, "log") as log:
            self.assertIsNone(notion.optional_prop({}, "Whatever", "number"))
        log.assert_not_called()
        self.assertEqual(notion.optional_prop({"A": number(1)}, "A", "number")["number"], 1)

    def test_get_title_text_joins_segments(self):
        page = {"properties": {"Name": {"type": "title", "title": [{"plain_text": ";;Half "},
                                                                    {"plain_text": "Life"}]}}}
        self.assertEqual(notion.get_title_text(page), ";;Half Life")

    def test_release_year_and_last_synced(self):
        page = make_page(**{"Release date": date("2020-09-17"), "Last Synced": date("2026-10-01")})
        self.assertEqual(notion.get_release_year(page), 2020)
        self.assertIsNotNone(notion.last_synced_ts(page))
        empty = make_page()
        self.assertIsNone(notion.get_release_year(empty))
        self.assertIsNone(notion.last_synced_ts(empty))

    def test_last_synced_with_timezone(self):
        page = make_page(**{"Last Synced": date("2026-10-14T21:48:00-04:00")})
        self.assertGreater(notion.last_synced_ts(page), 0)


class IgdbSlugAndTriggerTests(GameSyncTestCase):
    def test_slug_from_plain_text(self):
        self.assertEqual(notion.find_igdb_slug(make_page("https://www.igdb.com/games/mega-man-64")),
                         "mega-man-64")

    def test_slug_from_hyperlink_on_other_text(self):
        page = make_page()
        page["properties"]["Name"] = {"type": "title", "title": [
            {"plain_text": "Mega Man 64", "href": "https://www.igdb.com/games/mega-man-64"}]}
        self.assertEqual(notion.find_igdb_slug(page), "mega-man-64")

    def test_slug_from_link_mention(self):
        page = make_page()
        page["properties"]["Name"] = {"type": "title", "title": [
            {"plain_text": "Mega Man 64 | IGDB", "mention": {
                "type": "link_mention",
                "link_mention": {"href": "https://www.igdb.com/games/mega-man-64"}}}]}
        self.assertEqual(notion.find_igdb_slug(page), "mega-man-64")

    def test_no_slug(self):
        self.assertIsNone(notion.find_igdb_slug(make_page("Hades")))

    def test_should_sync(self):
        self.assertTrue(notion.should_sync(make_page(";;Hades")))
        self.assertTrue(notion.should_sync(make_page("{{Hades}}")))
        self.assertTrue(notion.should_sync(make_page("Hades", **{"Sync": checkbox(True)})))
        self.assertTrue(notion.should_sync(make_page("https://www.igdb.com/games/hades")))
        self.assertFalse(notion.should_sync(make_page("Hades")))
        self.assertFalse(notion.should_sync(make_page("")))
        self.assertFalse(notion.should_sync(make_page("Hades", **{"Sync": None})))


class StatusTests(GameSyncTestCase):
    def test_rich_text_status(self):
        p = notion.status_payload(make_page(), "No match - fix it")
        self.assertEqual(p["Sync Status"]["rich_text"][0]["text"]["content"], "No match - fix it")

    def test_select_status_strips_commas(self):
        page = make_page(**{"Sync Status": select()})
        self.assertEqual(notion.status_payload(page, "Error, see log")["Sync Status"]["select"]["name"],
                         "Error see log")

    def test_missing_or_unsupported_status_property(self):
        self.assertIsNone(notion.status_payload(make_page(**{"Sync Status": None}), "x"))
        self.assertIsNone(notion.status_payload(make_page(**{"Sync Status": number(1)}), "x"))

    def test_mark_status_writes_unless_dry_run(self):
        page = make_page()
        with mock.patch.object(notion, "notion_request") as req:
            notion.mark_status(page, "Needs choice")
            req.assert_called_once()
            self.assertEqual(req.call_args.args[:2], ("PATCH", "https://api.notion.com/v1/pages/page-1"))
        with mock.patch.object(cfg, "DRY_RUN", True), mock.patch.object(notion, "notion_request") as req:
            notion.mark_status(page, "Needs choice")
            req.assert_not_called()

    def test_mark_status_swallows_errors(self):
        with mock.patch.object(notion, "notion_request", side_effect=RuntimeError("x")):
            notion.mark_status(make_page(), "x")


class DisplayTests(GameSyncTestCase):
    def test_display_existing(self):
        self.assertEqual(notion.display_existing(multi("A", "B")), "A, B")
        self.assertEqual(notion.display_existing(number(5)), "5")
        self.assertEqual(notion.display_existing(number(None)), "")
        self.assertEqual(notion.display_existing(date("2020-01-01")), "2020-01-01")
        self.assertEqual(notion.display_existing(None), "")
        self.assertEqual(notion.display_existing(checkbox(True)), "True")

    def test_display_new(self):
        self.assertEqual(notion.display_new({"multi_select": [{"name": "A"}, {"name": "B"}]}), "A, B")
        self.assertEqual(notion.display_new({"number": 12.5}), "12.5")
        self.assertEqual(notion.display_new({"date": {"start": "2020-01-01"}}), "2020-01-01")
        self.assertEqual(notion.display_new({"title": [{"text": {"content": "Hades"}}]}), "Hades")
        self.assertEqual(notion.display_new({"files": [{}]}), "IGDB cover image")


class RequestTests(GameSyncTestCase):
    def _session(self, responses):
        session = mock.Mock()
        session.request.side_effect = responses
        return session

    def test_retries_rate_limits_then_succeeds(self):
        session = self._session([FakeResponse(429, headers={"Retry-After": "0"}), FakeResponse(200, {"ok": 1})])
        with mock.patch.object(notion.httputil, "http", return_value=session), \
                mock.patch.object(notion.time, "sleep") as sleep:
            r = notion.notion_request("GET", "https://x")
        self.assertEqual(r.json(), {"ok": 1})
        self.assertEqual(session.request.call_count, 2)
        sleep.assert_called_once_with(0.0)

    def test_client_errors_are_not_retried(self):
        session = self._session([FakeResponse(400, text="bad")])
        with mock.patch.object(notion.httputil, "http", return_value=session), \
                mock.patch.object(notion.time, "sleep"):
            with self.assertRaises(requests.HTTPError):
                notion.notion_request("PATCH", "https://x")
        self.assertEqual(session.request.call_count, 1)

    def test_gives_up_after_five_server_errors(self):
        session = self._session([FakeResponse(503)] * 5)
        with mock.patch.object(notion.httputil, "http", return_value=session), \
                mock.patch.object(notion.time, "sleep"):
            with self.assertRaises(Exception) as cm:
                notion.notion_request("GET", "https://x")
        self.assertIn("after retries", str(cm.exception))
        self.assertEqual(session.request.call_count, 5)

    def test_uses_configured_headers(self):
        session = self._session([FakeResponse(200)])
        with mock.patch.object(notion.httputil, "http", return_value=session):
            notion.notion_request("GET", "https://x")
        headers = session.request.call_args.kwargs["headers"]
        self.assertEqual(headers["Authorization"], "Bearer secret")
        self.assertEqual(headers["Notion-Version"], "2025-09-03")


class GetPagesTests(GameSyncTestCase):
    def _fake(self, query_results, queries):
        def fake(method, url, **kw):
            if method == "GET":
                return FakeResponse(200, {"data_sources": [{"id": "ds1"}]})
            queries.append(kw.get("json"))
            r = query_results.pop(0)
            if isinstance(r, Exception):
                raise r
            return FakeResponse(200, {"results": r, "has_more": False})
        return fake

    def test_filtered_query_covers_every_trigger(self):
        queries = []
        with mock.patch.object(notion, "notion_request", self._fake([[make_page()]], queries)):
            pages = notion.get_pages()
        self.assertEqual(len(pages), 1)
        clauses = queries[0]["filter"]["or"]
        props = [(c["property"], list(c.get("title", c.get("checkbox")).items())[0]) for c in clauses]
        self.assertIn(("Sync", ("equals", True)), props)
        self.assertIn(("Name", ("contains", "igdb.com/games/")), props)
        for opener in (";;", "{{", "@@"):
            self.assertIn(("Name", ("starts_with", opener)), props)

    def test_all_rows_has_no_filter(self):
        queries = []
        with mock.patch.object(notion, "notion_request", self._fake([[make_page()]], queries)):
            notion.get_pages(all_rows=True)
        self.assertEqual(queries, [{}])

    def test_falls_back_to_unfiltered_when_filter_is_rejected(self):
        queries = []
        fake = self._fake([requests.HTTPError("400"), [make_page(), make_page(page_id="p2")]], queries)
        with mock.patch.object(notion, "notion_request", fake):
            pages = notion.get_pages()
        self.assertEqual(len(pages), 2)
        self.assertIn("filter", queries[0])
        self.assertEqual(queries[1], {})

    def test_pagination(self):
        pages_seen = []

        def fake(method, url, **kw):
            if method == "GET":
                return FakeResponse(200, {"data_sources": [{"id": "ds1"}]})
            cursor = kw["json"].get("start_cursor")
            pages_seen.append(cursor)
            if cursor is None:
                return FakeResponse(200, {"results": [make_page()], "has_more": True, "next_cursor": "c2"})
            return FakeResponse(200, {"results": [make_page(page_id="p2")], "has_more": False})

        with mock.patch.object(notion, "notion_request", fake):
            self.assertEqual(len(notion.get_pages(all_rows=True)), 2)
        self.assertEqual(pages_seen, [None, "c2"])
