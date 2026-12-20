"""Duplicate warnings as seen through a full run."""

from unittest import mock

from gamesync import config as cfg
from gamesync import notion, report, runner
from tests.factories import make_page, number
from tests.test_runner import RunnerBase


def status_writes(test, page_id):
    props = test.written(page_id) or {}
    return props.get("Sync Status", {}).get("rich_text", [{}])[0].get("text", {}).get("content", "")


class DuplicateRunTests(RunnerBase):
    def existing_hades(self):
        return make_page("Hades", page_id="old", **{"IGDB ID": number(1)})

    def test_new_row_is_marked_but_old_row_is_not_touched(self):
        self.pages = [self.existing_hades(), make_page(";;Hades", page_id="new")]
        runner.run()
        self.assertIn("Possible duplicate", status_writes(self, "new"))
        self.assertIsNone(self.written("old"))

    def test_dry_run_reports_but_writes_nothing(self):
        cfg.DRY_RUN = True
        self.addCleanup(setattr, cfg, "DRY_RUN", False)
        self.pages = [self.existing_hades(), make_page(";;Hades", page_id="new")]
        cfg.UNATTENDED = True
        self.addCleanup(setattr, cfg, "UNATTENDED", False)
        runner.run()
        self.assertEqual(self.writes, [])
        html = (cfg.DATA_DIR / "dry_run_report.html").read_text(encoding="utf-8")
        self.assertIn("Possible duplicate rows", html)

    def test_check_duplicates_off_skips_the_all_rows_fetch(self):
        cfg.CHECK_DUPLICATES = False
        self.addCleanup(setattr, cfg, "CHECK_DUPLICATES", True)
        self.pages = [self.existing_hades(), make_page(";;Hades", page_id="new")]
        runner.run()
        self.assertNotIn("Possible duplicate", status_writes(self, "new"))
        self.assertFalse(any(c.kwargs.get("all_rows") for c in self.patches["get_pages"].call_args_list))

    def test_pre_existing_duplicates_not_in_this_run_are_not_reported(self):
        a = make_page("Doom", page_id="a", **{"IGDB ID": number(3)})
        b = make_page("Doom", page_id="b", **{"IGDB ID": number(3)})
        self.pages = [a, b, make_page(";;Hades", page_id="new")]
        runner.run()
        self.assertNotIn("Possible duplicate", status_writes(self, "new"))
        self.assertIsNone(self.written("a"))

    def test_find_duplicates_mode_writes_report_and_no_changes(self):
        a = make_page("Doom", page_id="a", **{"IGDB ID": number(3)})
        b = make_page("Doom (2016)", page_id="b", **{"IGDB ID": number(3)})
        self.pages = [a, b]
        cfg.UNATTENDED = False
        self.addCleanup(setattr, cfg, "UNATTENDED", False)
        groups = runner.find_duplicates_mode()
        self.assertEqual(len(groups), 1)
        self.assertEqual(self.writes, [])
        self.patches["browser"].assert_called_once()
        self.assertTrue((cfg.DATA_DIR / "duplicates_report.html").exists())
        self.patches["browser"].reset_mock()
        cfg.UNATTENDED = True
        runner.find_duplicates_mode()
        self.patches["browser"].assert_not_called()
