"""Thread-safe console + file logging."""

import os
import threading
from datetime import datetime

from . import config as cfg

_print_lock = threading.Lock()
_warn_lock = threading.Lock()
_warned = set()


def log(*args):
    msg = " ".join(str(a) for a in args)
    with _print_lock:
        if not cfg.QUIET:
            try:
                print(msg, flush=True)
            except UnicodeEncodeError:
                # e.g. a Windows console that can't show a game's accented name: keep the line
                try:
                    print(msg.encode("ascii", "replace").decode("ascii"), flush=True)
                except Exception:
                    pass
            except Exception:
                pass  # no console (e.g. pythonw)
        if cfg.LOG_TO_FILE:
            try:
                cfg.DATA_DIR.mkdir(parents=True, exist_ok=True)
                path = cfg.DATA_DIR / "sync.log"
                if path.exists() and path.stat().st_size > 1_000_000:
                    os.replace(path, path.with_name("sync.log.1"))
                with open(path, "a", encoding="utf-8") as f:
                    f.write(f"{datetime.now():%Y-%m-%d %H:%M:%S} {msg}\n")
            except Exception:
                pass


def warn_once(key, message):
    with _warn_lock:
        if key in _warned:
            return
        _warned.add(key)
    log(f"[WARN] {message}")


def reset_warnings():
    with _warn_lock:
        _warned.clear()
