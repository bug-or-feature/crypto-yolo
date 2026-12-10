import time
from collections.abc import Callable

from yolo import logger


def wait_until_fresh(
    is_fresh: Callable[[], bool],
    refresh: Callable[[], None],
    *,
    what: str,
    attempts: int,
    wait_seconds: float,
    status: Callable[[], str] = lambda: "",
    sleep: Callable[[float], None] = time.sleep,
) -> None:
    """Refresh until is_fresh(), pausing wait_seconds between attempts; raises TimeoutError."""
    for attempt in range(1, attempts + 1):
        if is_fresh():
            break
        logger.info(
            f"{what}: refresh attempt {attempt}/{attempts} ({status()}), refreshing"
        )
        refresh()
        if is_fresh():
            break
        logger.info(f"{what} still stale, waiting {wait_seconds}s")
        sleep(wait_seconds)
    if not is_fresh():
        raise TimeoutError(f"{what} still stale after {attempts} refresh attempts")
    logger.info(f"{what} are up to date for today")
