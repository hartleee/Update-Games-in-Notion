from unittest import mock

from gamesync import config as cfg
from gamesync import logutil
from tests.base import GameSyncTestCase


class LogTests(GameSyncTestCase):
    def test_lines_go_to_the_log_file_with_a_timestamp(self):
        logutil.log("hello", 42)
        text = (self.data_dir / "sync.log").read_text(encoding="utf-8")
        self.assertRegex(text, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d hello 42\n$")

    def test_file_logging_can_be_turned_off(self):
        with mock.patch.object(cfg, "LOG_TO_FILE", False):
            logutil.log("quiet")
        self.assertFalse((self.data_dir / "sync.log").exists())

    def test_unicode_names_survive_a_console_that_cannot_show_them(self):
        printed = []

        def fake_print(msg, flush=False):
            if any(ord(c) > 127 for c in msg):
                raise UnicodeEncodeError("cp1252", msg, 0, 1, "nope")
            printed.append(msg)

        with mock.patch.object(cfg, "QUIET", False), mock.patch("builtins.print", fake_print):
            logutil.log("Pok\u00e9mon Legends")
        self.assertEqual(printed, ["Pok?mon Legends"])
        self.assertIn("Pok\u00e9mon", (self.data_dir / "sync.log").read_text(encoding="utf-8"))

    def test_missing_console_is_not_fatal(self):
        with mock.patch.object(cfg, "QUIET", False), mock.patch("builtins.print", side_effect=OSError):
            logutil.log("no console")

    def test_old_log_is_rotated_when_large(self):
        path = self.data_dir / "sync.log"
        path.write_text("x" * 1_100_000)
        logutil.log("fresh")
        self.assertTrue((self.data_dir / "sync.log.1").exists())
        self.assertIn("fresh", path.read_text())

    def test_warn_once(self):
        with mock.patch.object(logutil, "log") as log:
            logutil.warn_once("k", "careful")
            logutil.warn_once("k", "careful")
        log.assert_called_once_with("[WARN] careful")
