import os
import socket
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from datetime import datetime, timedelta

from yolo import logger
from yolo.store import Store
from yolo.util import utc_now

LOCK_KEY = "state/run.lock.json"


class RunLocked(RuntimeError):
    """Another run holds an unexpired lock."""


class RunGuard:
    """Prevents concurrent runs and records the day's successful completion.

    The lock is a best-effort file marker: object stores offer no atomic create.
    """

    def __init__(
        self,
        store: Store,
        lock_ttl: timedelta = timedelta(hours=2),
        clock: Callable[[], datetime] = utc_now,
    ):
        self.store = store
        self.lock_ttl = lock_ttl
        self.clock = clock

    def completed_key(self) -> str:
        return f"state/completed_{self.clock().strftime('%Y-%m-%d')}.json"

    def completed(self) -> bool:
        return self.store.exists(self.completed_key())

    def mark_completed(self) -> None:
        self.store.write_json(
            {"completed": self.clock().isoformat()}, self.completed_key()
        )
        logger.info(f"Marked today's run complete: {self.completed_key()}")

    def acquire(self) -> None:
        if self.store.exists(LOCK_KEY):
            lock = self.store.read_json(LOCK_KEY)
            age = self.clock() - datetime.fromisoformat(lock["started"])
            if age < self.lock_ttl:
                raise RunLocked(
                    f"run lock held by {lock['holder']} since {lock['started']}"
                )
            logger.warning(f"Taking over stale run lock from {lock['holder']} ({age})")
        holder = f"{socket.gethostname()}:{os.getpid()}"
        self.store.write_json(
            {"holder": holder, "started": self.clock().isoformat()}, LOCK_KEY
        )
        logger.info(f"Acquired run lock as {holder}")

    def release(self) -> None:
        self.store.delete(LOCK_KEY)
        logger.info("Released run lock")

    @contextmanager
    def running(self) -> Iterator[None]:
        self.acquire()
        try:
            yield
        finally:
            self.release()
