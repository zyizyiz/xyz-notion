import stat
import tempfile
import unittest
from pathlib import Path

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
