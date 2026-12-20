"""Shared test case: isolated data folder, quiet logging, no rate-limit sleeps."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from gamesync import config as cfg
from gamesync import hltb, httputil, igdb, logutil, report, storage


class FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None, text=""):
        self.status_code = status_code
        self._payload = payload if payload is not None else {}
        self.headers = headers or {}
        self.text = text

    @property
    def ok(self):
        return self.status_code < 400

    def json(self):
        return self._payload

    def raise_for_status(self):
        if not self.ok:
            import requests
            raise requests.HTTPError(f"HTTP {self.status_code}")


class GameSyncTestCase(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.data_dir = Path(tmp.name)

        patches = [
            mock.patch.object(cfg, "DATA_DIR", self.data_dir),
            mock.patch.object(cfg, "QUIET", True),
            mock.patch.object(cfg, "DRY_RUN", False),
            mock.patch.object(cfg, "UNATTENDED", False),
            mock.patch.object(cfg, "REFRESH_STEAM", False),
            mock.patch.object(cfg, "REFRESH_ONLY", False),
            mock.patch.object(cfg, "FORCE_REFRESH", False),
            mock.patch.dict(os.environ, {
                "NOTION_TOKEN": "secret", "NOTION_VERSION": "2025-09-03", "DATABASE_ID": "db1",
                "IGDB_CLIENT_ID": "id", "TWITCH_CLIENT_SECRET": "secret"}),
            mock.patch.object(httputil.igdb_limiter, "wait", lambda: None),
            mock.patch.object(httputil.notion_limiter, "wait", lambda: None),
            mock.patch.object(httputil.hltb_limiter, "wait", lambda: None),
            mock.patch.object(httputil.steam_limiter, "wait", lambda: None),
        ]
        for p in patches:
            p.start()
            self.addCleanup(p.stop)

        storage.reset()
        self.addCleanup(storage.reset)
        logutil.reset_warnings()
        igdb.search_memo.clear()
        igdb._token = None
        report.reset()
        self.addCleanup(report.reset)
        hltb.unmatched.clear()
        self.addCleanup(hltb.unmatched.clear)
