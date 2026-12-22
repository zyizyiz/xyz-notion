"""Single-run file lock so scheduled and manual syncs cannot overlap."""
from __future__ import annotations

import fcntl
import os
import time
from contextlib import contextmanager
from pathlib import Path

from .config import XyzNotionError


class LockBusy(XyzNotionError):
    pass


@contextmanager
def sync_lock(state_dir: Path, wait: float = 0.0):
    """Acquire an exclusive lock in state_dir. Optionally wait up to `wait` seconds."""
    state_dir.mkdir(parents=True, exist_ok=True)
    lock_path = state_dir / "sync.lock"
    fh = open(lock_path, "a+", encoding="utf-8")
    acquired = False
    try:
        deadline = time.monotonic() + max(0.0, float(wait or 0.0))
        while True:
            try:
                fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                acquired = True
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise LockBusy(
                        f"另一个 xyz-notion 同步正在运行（锁文件 {lock_path}）；稍后再试或使用 --lock-wait"
                    ) from None
                time.sleep(0.2)
        fh.seek(0)
        fh.truncate()
        fh.write(f"{os.getpid()}\n")
        fh.flush()
        yield
    finally:
        if acquired:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        fh.close()
