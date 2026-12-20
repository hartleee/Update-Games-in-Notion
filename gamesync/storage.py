"""On-disk state: the lookup cache, the failure/refresh state file, and the run lock."""

import atexit
import json
import os
import threading
import time

from . import config as cfg
from .logutil import log

_lock = threading.RLock()
_cache = None
_dirty = 0


# ---- small JSON helpers -----------------------------------------------------

def _read_json(path, default):
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, json.JSONDecodeError) as e:
        log(f"Warning: could not read {path.name} ({e}). Starting empty.")
        return default


def _write_json(path, obj, indent=2):
    cfg.DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=indent)
    os.replace(tmp, path)


# ---- cache (saved in batches; flushed on exit) ------------------------------

def _cache_path():
    return cfg.DATA_DIR / "cache.json"


def _ensure_loaded():
    global _cache
    if _cache is None:
        data = _read_json(_cache_path(), {})
        _cache = data if isinstance(data, dict) else {}


def _save_unlocked():
    global _dirty
    try:
        _write_json(_cache_path(), _cache)
        _dirty = 0
    except PermissionError:
        log(f"ERROR: Permission denied saving {_cache_path()}. Is it open in another program?")
    except OSError as e:
        log(f"ERROR: Failed to save cache: {e}")


def cache_get(key):
    with _lock:
        _ensure_loaded()
        return _cache.get(key)


def cache_set(key, value):
    global _dirty
    with _lock:
        _ensure_loaded()
        _cache[key] = value
        _dirty += 1
        if _dirty >= 25:
            _save_unlocked()


def flush_cache():
    with _lock:
        if _cache is not None and _dirty:
            _save_unlocked()


def clear_prefix(prefix):
    with _lock:
        _ensure_loaded()
        for k in [k for k in _cache if k.startswith(prefix)]:
            del _cache[k]
        _save_unlocked()


def reset():
    """Forget the in-memory cache (used by tests and when DATA_DIR changes)."""
    global _cache, _dirty
    with _lock:
        _cache = None
        _dirty = 0


atexit.register(flush_cache)


# ---- state ------------------------------------------------------------------
# {"failed":  {page_id: {"raw", "status", "ts"}},   rows an unattended run should not retry yet
#  "refresh": {page_id: ts},                         when Steam reviews were last refreshed
#  "no_steam": {page_id: ts}}                        rows with no Steam page found

STATE_KEYS = ("failed", "refresh", "no_steam")


def load_state():
    state = _read_json(cfg.DATA_DIR / "state.json", {})
    if not isinstance(state, dict):
        state = {}
    for k in STATE_KEYS:
        if not isinstance(state.get(k), dict):
            state[k] = {}
    return state


def save_state(state):
    try:
        _write_json(cfg.DATA_DIR / "state.json", state)
    except OSError as e:
        log(f"[WARN] could not save state: {e}")


# ---- run lock (stops two scheduled runs from overlapping) -------------------

def _lock_path():
    return cfg.DATA_DIR / ".sync.lock"


def acquire_lock(stale_after=2 * 3600):
    path = _lock_path()
    cfg.DATA_DIR.mkdir(parents=True, exist_ok=True)
    try:
        if path.exists() and time.time() - path.stat().st_mtime > stale_after:
            path.unlink()  # stale lock from a crashed run
        fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
        return True
    except FileExistsError:
        return False


def release_lock():
    try:
        _lock_path().unlink()
    except OSError:
        pass
