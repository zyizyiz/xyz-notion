import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from xyz_notion import config
from xyz_notion.config import ConfigError, mask_key, save_weread_api_key, validate_weread_api_key
from xyz_notion.lock import LockBusy, sync_lock


class ConfigHelpersTest(unittest.TestCase):
    def test_save_key_sets_private_mode_and_mask(self):
        key = "wrk-1234567890abcdef"
        self.assertEqual(validate_weread_api_key(f" {key}\n"), key)
        self.assertNotIn("123456", mask_key(key))
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "nested" / "weread-api-key"
            save_weread_api_key(key, path)
            self.assertEqual(path.read_text(encoding="utf-8").strip(), key)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)

    def test_invalid_key_rejected(self):
        with self.assertRaises(ConfigError):
            validate_weread_api_key("not-a-key")
        with self.assertRaises(ConfigError):
            validate_weread_api_key("wrk-bad key")

    def test_page_id_from_file_then_env(self):
        with tempfile.TemporaryDirectory() as tmp:
            page_file = Path(tmp) / "page-id"
            with mock.patch.object(config, "PAGE_FILE", page_file), mock.patch.dict(os.environ, {"XYZ_NOTION_PAGE": ""}):
                with self.assertRaises(ConfigError):
                    config.notion_page_id()
                config.save_notion_page_id("https://www.notion.so/Test-11111111111111111111111111111111")
                self.assertEqual(config.notion_page_id(), "11111111111111111111111111111111")
                with mock.patch.dict(os.environ, {"XYZ_NOTION_PAGE": "22222222222222222222222222222222"}):
                    self.assertEqual(config.notion_page_id(), "22222222222222222222222222222222")


class LockTest(unittest.TestCase):
    def test_second_lock_busy_then_released(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp)
            with sync_lock(state_dir):
                with self.assertRaises(LockBusy):
                    with sync_lock(state_dir):
                        pass
            with sync_lock(state_dir):
                pass


if __name__ == "__main__":
    unittest.main()
