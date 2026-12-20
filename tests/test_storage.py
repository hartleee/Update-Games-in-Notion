import json
import os
import time

from gamesync import storage
from tests.base import GameSyncTestCase


class CacheTests(GameSyncTestCase):
    def test_roundtrip_survives_reload(self):
        storage.cache_set("k", {"a": 1})
        storage.flush_cache()
        storage.reset()
        self.assertEqual(storage.cache_get("k"), {"a": 1})

    def test_writes_are_batched(self):
        path = self.data_dir / "cache.json"
        for i in range(24):
            storage.cache_set(f"k{i}", i)
        self.assertFalse(path.exists())
        storage.cache_set("k24", 24)       # 25th write triggers a save
        self.assertTrue(path.exists())
        self.assertEqual(len(json.loads(path.read_text())), 25)

    def test_flush_with_nothing_dirty_writes_nothing(self):
        storage.flush_cache()
        self.assertFalse((self.data_dir / "cache.json").exists())

    def test_clear_prefix(self):
        storage.cache_set("igdb4::a", 1)
        storage.cache_set("hltb2::b", 2)
        storage.clear_prefix("igdb")
        self.assertIsNone(storage.cache_get("igdb4::a"))
        self.assertEqual(storage.cache_get("hltb2::b"), 2)

    def test_corrupt_cache_file_is_ignored(self):
        (self.data_dir / "cache.json").write_text("{not json")
        self.assertIsNone(storage.cache_get("anything"))
        storage.cache_set("k", 1)           # still usable afterwards
        self.assertEqual(storage.cache_get("k"), 1)


class StateTests(GameSyncTestCase):
    def test_default_shape(self):
        s = storage.load_state()
        self.assertEqual(s, {"failed": {}, "refresh": {}, "no_steam": {}})

    def test_roundtrip(self):
        s = storage.load_state()
        s["failed"]["p1"] = {"raw": "x", "status": "nomatch", "ts": 1}
        storage.save_state(s)
        self.assertEqual(storage.load_state()["failed"]["p1"]["raw"], "x")

    def test_malformed_sections_are_repaired(self):
        (self.data_dir / "state.json").write_text(json.dumps({"failed": [], "refresh": "oops"}))
        s = storage.load_state()
        self.assertEqual(s["failed"], {})
        self.assertEqual(s["refresh"], {})
        self.assertEqual(s["no_steam"], {})


class LockTests(GameSyncTestCase):
    def test_second_acquire_fails_until_released(self):
        self.assertTrue(storage.acquire_lock())
        self.assertFalse(storage.acquire_lock())
        storage.release_lock()
        self.assertTrue(storage.acquire_lock())
        storage.release_lock()

    def test_stale_lock_is_taken_over(self):
        self.assertTrue(storage.acquire_lock())
        lock = self.data_dir / ".sync.lock"
        old = time.time() - 3 * 3600
        os.utime(lock, (old, old))
        self.assertTrue(storage.acquire_lock())
        storage.release_lock()

    def test_release_without_lock_is_harmless(self):
        storage.release_lock()
