"""The --check setup report and the schema comparison behind it."""

import os
from unittest import mock

import requests

from gamesync import checks, igdb, notion, runner, schema, steam
from tests.base import FakeResponse, GameSyncTestCase

GOOD_ENV = {"NOTION_TOKEN": "t", "NOTION_VERSION": "2025-09-03", "DATABASE_ID": "d",
            "IGDB_CLIENT_ID": "c", "TWITCH_CLIENT_SECRET": "s"}


def full_schema():
    out = {}
    for s in schema.expected():
        out[s.name] = s.types[0]
    return out


def levels(results, text):
    return [lvl for lvl, t in results if text in t]


class SchemaTests(GameSyncTestCase):
    def test_complete_schema_has_no_failures(self):
        res = schema.compare(full_schema())
        self.assertFalse([r for r in res if r[0] == schema.FAIL])

    def test_missing_required_property_fails_with_suggestion(self):
        s = full_schema()
        s["Developers"] = s.pop("Developer")
        res = schema.compare(s)
        self.assertEqual(levels(res, "'Developer' is missing"), [schema.FAIL])
        self.assertTrue(any("Found 'Developers'" in t for _, t in res))

    def test_wrong_type_of_required_fails_optional_warns(self):
        s = full_schema()
        s["Steam Total Reviews"] = "rich_text"
        s["IGDB"] = "rich_text"     # url expected, but the script also reads text, still a warn
        s["HLTB ID"] = "rich_text"
        res = schema.compare(s)
        self.assertEqual(levels(res, "'Steam Total Reviews' is Text"), [schema.FAIL])
        self.assertEqual(levels(res, "'HLTB ID' is Text"), [schema.WARN])

    def test_missing_optional_is_info_only(self):
        s = full_schema()
        del s["IGDB"]
        res = schema.compare(s)
        self.assertEqual(levels(res, "'IGDB' (URL) not present"), [schema.INFO])

    def test_empty_schema_fails_every_required(self):
        res = schema.compare({})
        n_req = sum(1 for s in schema.expected() if s.required)
        self.assertEqual(sum(1 for r in res if r[0] == schema.FAIL), n_req)


class CollectTests(GameSyncTestCase):
    def env(self, **kw):
        e = dict(GOOD_ENV)
        e.update(kw)
        p = mock.patch.dict(os.environ, e, clear=True)
        p.start()
        self.addCleanup(p.stop)

    def test_offline_collect_reports_missing_env(self):
        self.env()
        with mock.patch.dict(os.environ, {}, clear=True):
            res = checks.collect(live=False)
        self.assertEqual(sum(1 for r in res if r[0] == schema.FAIL and "is missing" in r[1]
                             and r[1].split()[0].isupper()), 5)

    def test_old_notion_version_and_bad_format_fail(self):
        self.env(NOTION_VERSION="2022-06-28")
        res = checks.collect(live=False)
        self.assertTrue(levels(res, "too old"))
        self.env(NOTION_VERSION="latest")
        self.assertTrue(levels(checks.collect(live=False), "does not look like a date"))

    def _live(self, schema_value=None, notion_exc=None):
        self.env()
        p1 = mock.patch.object(notion, "get_schema", side_effect=notion_exc,
                               return_value=schema_value)
        p2 = mock.patch.object(notion, "get_pages", return_value=[])
        p3 = mock.patch.object(igdb, "get_token", return_value="tok")
        p4 = mock.patch.object(igdb, "post", return_value=[])
        p5 = mock.patch.object(steam, "fetch_reviews", return_value={"total": 1})
        p6 = mock.patch.object(checks, "check_hltb", lambda add: add(schema.OK, "hltb stub"))
        for p in (p1, p2, p3, p4, p5, p6):
            p.start()
            self.addCleanup(p.stop)
        return checks.collect(live=True)

    def test_live_all_good_has_no_failures(self):
        res = self._live(full_schema())
        self.assertFalse([r for r in res if r[0] == schema.FAIL and "package" not in r[1]], res)

    def test_notion_errors_are_explained(self):
        for code, text in ((401, "rejected NOTION_TOKEN"), (404, "Connections")):
            err = requests.HTTPError("x", response=FakeResponse(code))
            res = self._live(notion_exc=err)
            self.assertTrue(levels(res, text), (code, res))

    def test_igdb_probe_failure_is_reported(self):
        self.env()
        with mock.patch.object(notion, "get_schema", return_value=full_schema()), \
                mock.patch.object(notion, "get_pages", return_value=[]), \
                mock.patch.object(igdb, "get_token", return_value="t"), \
                mock.patch.object(igdb, "post", side_effect=RuntimeError("boom")), \
                mock.patch.object(steam, "fetch_reviews", return_value=steam.MISSING), \
                mock.patch.object(checks, "check_hltb", lambda add: None):
            res = checks.collect(live=True)
        self.assertEqual(len(levels(res, "IGDB: the game-type filter failed")), 1)
        self.assertTrue(levels(res, "Steam: could not read"))


class ExitCodeTests(GameSyncTestCase):
    def test_exit_code_follows_failures(self):
        with mock.patch.object(checks, "collect", return_value=[(schema.OK, "a"), (schema.WARN, "b")]):
            self.assertEqual(checks.run_checks(), 0)
        with mock.patch.object(checks, "collect", return_value=[(schema.FAIL, "a")]):
            self.assertEqual(checks.run_checks(), 1)

    def test_main_check_needs_no_env_and_takes_no_lock(self):
        with mock.patch.object(checks, "run_checks", return_value=1) as rc, \
                mock.patch.object(runner.cfg, "validate_env", side_effect=AssertionError), \
                mock.patch.object(runner.storage, "acquire_lock", side_effect=AssertionError):
            self.assertEqual(runner.main(["--check"]), 1)
        rc.assert_called_once()
