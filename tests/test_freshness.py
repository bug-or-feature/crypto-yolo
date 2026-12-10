import pytest

from yolo.freshness import wait_until_fresh


def _wait(is_fresh, refresh, attempts=3, sleeps=None):
    wait_until_fresh(
        is_fresh,
        refresh,
        what="Weights",
        attempts=attempts,
        wait_seconds=60,
        sleep=(sleeps if sleeps is not None else []).append,
    )


def test_fresh_weights_do_not_refresh_or_sleep():
    refreshed, sleeps = [], []

    _wait(lambda: True, lambda: refreshed.append(1), sleeps=sleeps)

    assert refreshed == [] and sleeps == []


def test_returns_without_sleeping_when_the_refresh_is_enough():
    state = {"fresh": False}
    sleeps = []

    _wait(lambda: state["fresh"], lambda: state.update(fresh=True), sleeps=sleeps)

    assert sleeps == []


def test_waits_once_for_a_refresh_that_takes_effect_later():
    state = {"fresh": False, "refreshes": 0}
    sleeps = []

    def refresh():
        state["refreshes"] += 1

    def sleep_then_fresh(seconds):
        sleeps.append(seconds)
        state["fresh"] = True

    wait_until_fresh(
        lambda: state["fresh"],
        refresh,
        what="Weights",
        attempts=3,
        wait_seconds=60,
        sleep=sleep_then_fresh,
    )

    assert state["refreshes"] == 1
    assert sleeps == [60]


def test_gives_up_after_the_attempts_with_one_wait_per_attempt():
    refreshed, sleeps = [], []

    with pytest.raises(TimeoutError):
        _wait(lambda: False, lambda: refreshed.append(1), sleeps=sleeps)

    assert len(refreshed) == 3
    assert sleeps == [60, 60, 60]
