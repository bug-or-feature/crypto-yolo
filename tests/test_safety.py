from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest

from tests.conftest import FakeHLExchange, FakeHLInfo, FakeWeights
from yolo import cli
from yolo.config import Config
from yolo.domain import (
    ROW_MAP,
    KillSwitchTriggered,
    TargetCheckFailed,
    exposure_summary,
    target_deviation_check,
)
from yolo.factory import build_clock
from yolo.model import (
    OWN_CLOID_PREFIX,
    OrderRejected,
    Yolo,
    is_own_order,
    new_cloid,
)
from yolo.run_guard import LOCK_KEY, RunGuard, RunLocked
from yolo.store import Store

OWN = {"coin": "BTC", "oid": 1, "cloid": OWN_CLOID_PREFIX + "0" * 24}
MANUAL = {"coin": "ETH", "oid": 2, "cloid": None}
NOW = datetime(2026, 8, 1, 9, 0, tzinfo=UTC)


def _btc_trades(trade_val=50.0, trade=0.005):
    return {
        c: {
            "arrival_price": 1.0,
            "position": 0.0,
            "trade": trade if c == "BTC" else 0.0,
            "trade_val": trade_val if c == "BTC" else 0.0,
        }
        for c in ROW_MAP
    }


def _skip_all_but_btc():
    return [c for c in ROW_MAP if c != "BTC"]


def _error(msg="boom"):
    return {
        "status": "ok",
        "response": {"data": {"statuses": [{"error": msg}]}},
    }


@pytest.fixture
def btc_yolo(yolo_instance):
    yolo_instance.weights = FakeWeights(_btc_trades())
    yolo_instance.hl.info = FakeHLInfo(
        all_mids={"BTC": "60000"},
        open_orders_result=[OWN, MANUAL],
        query_order_by_oid_result={"order": {"statusTimestamp": 1700000000000}},
    )
    return yolo_instance


class TestOwnOrders:
    def test_new_cloid_carries_the_bot_prefix(self):
        raw = new_cloid().to_raw()
        assert raw.startswith(OWN_CLOID_PREFIX)
        assert len(raw) == 34

    def test_is_own_order(self):
        assert is_own_order(OWN)
        assert not is_own_order(MANUAL)
        assert not is_own_order({"coin": "SOL", "oid": 3})

    def test_placed_orders_carry_an_own_cloid(self, btc_yolo):
        btc_yolo.create_orders(skip=_skip_all_but_btc())

        assert btc_yolo.hl.exchange.cloids[0].to_raw().startswith(OWN_CLOID_PREFIX)
        assert btc_yolo.orders[0].cloid == btc_yolo.hl.exchange.cloids[0].to_raw()

    def test_cancel_own_orders_leaves_manual_orders_alone(self, btc_yolo):
        assert btc_yolo.cancel_own_orders() == 1
        assert btc_yolo.hl.exchange.cancel_calls == [("BTC", 1)]


class TestCancelOnFailure:
    def _failing_run(self, yolo, monkeypatch, error):
        yolo.weights = FakeWeights(_btc_trades(), more_trades=True)

        def boom(self, all_gtc=False, skip=None):
            raise error

        monkeypatch.setattr(Yolo, "create_orders_batch", boom)

    def test_failure_cancels_own_orders_and_reraises(self, btc_yolo, monkeypatch):
        self._failing_run(btc_yolo, monkeypatch, ValueError("boom"))

        with pytest.raises(ValueError, match="boom"):
            btc_yolo.do_yolo_orders()

        assert btc_yolo.hl.exchange.cancel_calls == [("BTC", 1)]

    def test_interrupt_cancels_own_orders(self, btc_yolo, monkeypatch):
        self._failing_run(btc_yolo, monkeypatch, KeyboardInterrupt())

        with pytest.raises(KeyboardInterrupt):
            btc_yolo.do_yolo_orders()

        assert btc_yolo.hl.exchange.cancel_calls == [("BTC", 1)]

    def test_cancel_failure_does_not_mask_original_error(self, btc_yolo, monkeypatch):
        self._failing_run(btc_yolo, monkeypatch, ValueError("original"))

        def bad_cancel(coin, oid):
            raise ConnectionError("cancel failed")

        monkeypatch.setattr(btc_yolo.hl.exchange, "cancel", bad_cancel)

        with pytest.raises(ValueError, match="original"):
            btc_yolo.do_yolo_orders()

    def test_success_leaves_orders_alone(self, btc_yolo):
        btc_yolo.weights = FakeWeights(_btc_trades(), more_trades=False)

        btc_yolo.do_yolo_orders()

        assert btc_yolo.hl.exchange.cancel_calls == []


class TestOrderErrorCap:
    def test_repeated_rejections_raise(self, btc_yolo):
        btc_yolo.hl.exchange = FakeHLExchange(default_order_result=_error())

        with pytest.raises(OrderRejected):
            btc_yolo.create_orders(skip=_skip_all_but_btc())

        assert len(btc_yolo.hl.exchange.order_calls) == btc_yolo.config.max_order_errors

    def test_non_ok_exchange_response_counts_as_an_error(self, btc_yolo):
        btc_yolo.hl.exchange = FakeHLExchange(
            default_order_result={"status": "err", "response": "bad"}
        )

        with pytest.raises(OrderRejected):
            btc_yolo.create_orders(skip=_skip_all_but_btc())


class TestUntradeableCoin:
    def test_run_stops_cleanly_when_only_untradeable_trades_remain(self, btc_yolo):
        btc_yolo.weights = FakeWeights(_btc_trades(50.0, 0.00001), more_trades=True)
        btc_yolo.hl.info = FakeHLInfo(all_mids={"BTC": "60000"})

        btc_yolo.do_yolo_orders(skip=_skip_all_but_btc())

        assert btc_yolo.hl.exchange.order_calls == []
        assert btc_yolo.untradeable == {"BTC"}


class TestKillSwitches:
    def test_per_order_limit(self, btc_yolo):
        btc_yolo.config = Config(max_trade_usd=100.0, target_check=False)

        with pytest.raises(KillSwitchTriggered, match="MAX_TRADE_USD"):
            btc_yolo.create_orders(skip=_skip_all_but_btc())

        assert btc_yolo.hl.exchange.order_calls == []

    def test_total_limit_counts_earlier_orders(self, btc_yolo):
        btc_yolo.config = Config(max_total_usd=1000.0, target_check=False)
        btc_yolo.notional_sent = 800.0

        with pytest.raises(KillSwitchTriggered, match="MAX_TOTAL_USD"):
            btc_yolo.create_orders(skip=_skip_all_but_btc())

        assert btc_yolo.hl.exchange.order_calls == []

    def test_within_limits_places_order_and_tracks_notional(self, btc_yolo):
        btc_yolo.config = Config(
            max_trade_usd=500.0, max_total_usd=1000.0, target_check=False
        )

        btc_yolo.create_orders(skip=_skip_all_but_btc())

        assert len(btc_yolo.hl.exchange.order_calls) == 1
        assert btc_yolo.notional_sent == pytest.approx(300.0)

    def test_limits_disabled_by_default(self, btc_yolo):
        btc_yolo.notional_sent = 1e9

        btc_yolo.create_orders(skip=_skip_all_but_btc())

        assert len(btc_yolo.hl.exchange.order_calls) == 1


class TestDryRun:
    def test_sends_and_cancels_nothing_and_stops_after_one_batch(self, btc_yolo):
        btc_yolo.config = Config(dry_run=True, target_check=False)
        btc_yolo.weights = FakeWeights(_btc_trades(), more_trades=True)

        btc_yolo.do_yolo_orders(skip=_skip_all_but_btc())

        assert btc_yolo.hl.exchange.order_calls == []
        assert btc_yolo.hl.exchange.cancel_calls == []
        assert btc_yolo.orders == []
        assert btc_yolo.weights.calls.count("sync") == 1


class TestRunGuard:
    @pytest.fixture
    def guard(self, tmp_path):
        return RunGuard(Store(str(tmp_path)), clock=lambda: NOW)

    def test_lock_blocks_a_second_run(self, guard):
        guard.acquire()

        with pytest.raises(RunLocked):
            guard.acquire()

    def test_release_allows_reacquire(self, guard):
        guard.acquire()
        guard.release()

        guard.acquire()

    def test_stale_lock_is_taken_over(self, guard, tmp_path):
        old = RunGuard(Store(str(tmp_path)), clock=lambda: NOW - timedelta(hours=3))
        old.acquire()

        guard.acquire()

    def test_running_releases_lock_on_error(self, guard):
        with pytest.raises(ValueError), guard.running():
            raise ValueError("boom")

        assert not guard.store.exists(LOCK_KEY)

    def test_completion_marker_is_per_day(self, guard, tmp_path):
        assert not guard.completed()

        guard.mark_completed()

        assert guard.completed()
        tomorrow = RunGuard(Store(str(tmp_path)), clock=lambda: NOW + timedelta(days=1))
        assert not tomorrow.completed()


class TestRunCommand:
    @pytest.fixture
    def patched(self, yolo_instance, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        yolo_instance.weights = FakeWeights(_btc_trades(0.0, 0.0))
        monkeypatch.setattr(cli, "build_yolo", lambda config, **kw: yolo_instance)
        return yolo_instance

    def test_second_run_the_same_day_is_a_no_op(self, patched):
        assert cli.main(["run"]) == 0
        assert cli.main(["run"]) == 0

        assert patched.weights.calls.count("prepare") == 1

    def test_force_reruns(self, patched):
        cli.main(["run"])
        cli.main(["run", "--force"])

        assert patched.weights.calls.count("prepare") == 2

    def test_failed_run_is_not_marked_complete_and_releases_the_lock(
        self, patched, monkeypatch, tmp_path
    ):
        def boom(skip=None, max_batches=None):
            raise RuntimeError("boom")

        monkeypatch.setattr(patched, "do_yolo_orders", boom)

        assert cli.main(["run"]) == 1
        assert not list((tmp_path / "state").glob("completed_*"))
        assert not (tmp_path / LOCK_KEY).exists()

    def test_held_lock_fails_the_run(self, patched):
        RunGuard(Store("."), clock=build_clock(Config())).acquire()

        assert cli.main(["run"]) == 1
        assert patched.weights.calls == []

    def test_dry_run_ignores_the_completion_marker_and_writes_none(
        self, patched, tmp_path
    ):
        RunGuard(Store("."), clock=build_clock(Config())).mark_completed()

        assert cli.main(["run", "--dry-run"]) == 0

        assert patched.weights.calls.count("prepare") == 1
        assert patched.config.dry_run is False  # CLI copies config, not mutates
        assert len(list((tmp_path / "state").glob("completed_*"))) == 1


class TestStaleApiHistory:
    def test_missing_todays_weights_raises(self, api_weights, history_df, monkeypatch):
        monkeypatch.setattr(pd, "read_parquet", lambda *a, **k: history_df)
        monkeypatch.setattr(api_weights.hl, "balance", lambda: 10_000.0)

        with pytest.raises(RuntimeError, match="stale"):
            api_weights.build_weights_df(date=datetime(2026, 9, 1, tzinfo=UTC))


class TestConfigSafetyFields:
    def test_from_env_parses_safety_settings(self):
        config = Config.from_env(
            {
                "DRY_RUN": "true",
                "MAX_TRADE_USD": "500",
                "MAX_TOTAL_USD": "2500",
                "TIMEZONE": "Australia/Sydney",
                "SHEET_REFRESH_ATTEMPTS": "2",
            }
        )
        assert config.dry_run is True
        assert config.max_trade_usd == 500.0
        assert config.max_total_usd == 2500.0
        assert config.weights_refresh_attempts == 2
        assert config.timezone == "Australia/Sydney"

    def test_weights_refresh_settings_override_the_legacy_name(self):
        config = Config.from_env(
            {
                "SHEET_REFRESH_ATTEMPTS": "2",
                "WEIGHTS_REFRESH_ATTEMPTS": "9",
                "WEIGHTS_REFRESH_WAIT_SECONDS": "30",
            }
        )
        assert config.weights_refresh_attempts == 9
        assert config.weights_refresh_wait_seconds == 30.0

    def test_dry_run_defaults_off(self):
        assert Config.from_env({}).dry_run is False

    def test_unknown_timezone_is_rejected(self):
        with pytest.raises(ValueError, match="timezone"):
            Config(timezone="Mars/Olympus")

    def test_clock_uses_configured_timezone(self):
        now = build_clock(Config(timezone="Australia/Sydney"))()
        assert now.utcoffset() in (timedelta(hours=10), timedelta(hours=11))


def _weighted_trades(target, position, trade, price=100.0):
    return {
        "BTC": {
            "arrival_price": price,
            "position": position,
            "trade": trade,
            "trade_val": trade * price,
            "target_weight": target,
        }
    }


class TestTargetDeviationCheck:
    def test_matches_the_sheet_formulas(self):
        rows = target_deviation_check(
            _weighted_trades(target=0.2, position=1.0, trade=1.0),
            balance=1000.0,
            tolerance=0.1,
        )["BTC"]

        assert rows["current_weight"] == pytest.approx(0.1)
        assert rows["post_trade_weight"] == pytest.approx(0.2)
        assert rows["diff_before"] == 0.5
        assert rows["diff_after"] == 0.0
        assert rows["ok"] == "YES"

    def test_zero_target_uses_the_absolute_gap(self):
        rows = target_deviation_check(
            _weighted_trades(target=0.0, position=1.0, trade=0.0),
            balance=1000.0,
            tolerance=0.05,
        )["BTC"]

        assert rows["diff_after"] == -0.1
        assert rows["ok"] == "NO"

    def test_skipped_coins_are_left_out(self):
        rows = target_deviation_check(
            _weighted_trades(0.2, 0.0, 0.0), 1000.0, 0.1, skip=["BTC"]
        )
        assert rows == {}

    def _yolo(self, yolo_instance, trades, check=True, balance="1000"):
        yolo_instance.config = Config(trade_buffer=0.1, target_check=check)
        yolo_instance.weights = FakeWeights(trades)
        yolo_instance.hl.info = FakeHLInfo(
            user_state={"marginSummary": {"accountValue": balance}},
            abstraction_state="default",
        )
        return yolo_instance

    def test_a_row_outside_tolerance_stops_trading(self, yolo_instance):
        yolo = self._yolo(yolo_instance, _weighted_trades(0.2, 0.0, 0.5))

        with pytest.raises(TargetCheckFailed, match="BTC"):
            yolo.create_orders(skip=[c for c in ROW_MAP if c != "BTC"])

        assert yolo.hl.exchange.order_calls == []

    def test_unavailable_balance_stops_trading(self, yolo_instance):
        yolo = self._yolo(yolo_instance, _weighted_trades(0.2, 0.0, 2.0), balance="0")

        with pytest.raises(TargetCheckFailed, match="balance"):
            yolo.create_orders(skip=[c for c in ROW_MAP if c != "BTC"])

    def test_missing_target_weight_stops_trading(self, yolo_instance):
        trades = _weighted_trades(0.2, 0.0, 2.0)
        del trades["BTC"]["target_weight"]
        yolo = self._yolo(yolo_instance, trades)

        with pytest.raises(TargetCheckFailed, match="target weight"):
            yolo.create_orders(skip=[c for c in ROW_MAP if c != "BTC"])

    def test_target_check_can_be_disabled(self, yolo_instance):
        yolo = self._yolo(yolo_instance, _weighted_trades(0.2, 0.0, 0.0), check=False)

        yolo.create_orders(skip=[c for c in ROW_MAP if c != "BTC"])


class TestExposureSummary:
    def test_matches_the_sheet_formulas(self):
        trades = {
            "BTC": {"arrival_price": 100.0, "position": 2.0, "trade": -3.0},
            "ETH": {"arrival_price": 10.0, "position": -5.0, "trade": 1.0},
        }

        s = exposure_summary(trades, balance=1000.0, margin_required=0.1)

        assert s["Pre-Trade Net USD Exposure"] == 150.0
        assert s["Pre-Trade Gross USD Exposure"] == 250.0
        assert s["Pre-Trade Margin Ratio"] == pytest.approx(0.025)
        assert s["Pre-Trade Leverage"] == pytest.approx(0.25)
        assert s["Post-Trade Net USD Exposure"] == -140.0
        assert s["Post-Trade Gross USD Exposure"] == 140.0
        assert s["Post-Trade Margin Ratio"] == pytest.approx(0.014)
        assert s["Post-Trade Leverage"] == pytest.approx(0.14)
