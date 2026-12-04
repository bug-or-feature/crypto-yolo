from datetime import UTC, datetime, timedelta

import pytest
import requests

from tests.conftest import FakeHLExchange, FakeHLInfo, FakeSheets
from yolo.model import ROW_MAP, Yolo


class RunawayLoop(Exception):
    """Raised by fakes so a looping bug fails the test instead of hanging it."""


class LimitedExchange(FakeHLExchange):
    def __init__(self, max_calls=20, **kwargs):
        super().__init__(**kwargs)
        self.max_calls = max_calls

    def order(self, *args, **kwargs):
        if len(self.order_calls) >= self.max_calls:
            raise RunawayLoop(f"more than {self.max_calls} order calls")
        return super().order(*args, **kwargs)


def _btc_only_trades(trade_val, trade):
    def _get(self):
        return {
            c: {
                "arrival_price": 1.0,
                "position": 0.0,
                "trade": trade if c == "BTC" else 0.0,
                "trade_val": trade_val if c == "BTC" else 0.0,
            }
            for c in ROW_MAP
        }

    return _get


@pytest.mark.xfail(
    strict=True, reason="zero-size rounding loop, incidents/zec_loop_2026-07-23"
)
def test_trade_above_minimum_value_but_rounding_to_zero_size_sends_no_order(
    yolo_instance, monkeypatch
):
    monkeypatch.setattr(
        Yolo, "get_yth_data", _btc_only_trades(trade_val=50.0, trade=0.00001)
    )
    error_result = {
        "status": "ok",
        "response": {"data": {"statuses": [{"error": "Order has zero size."}]}},
    }
    yolo_instance.hl_info = FakeHLInfo(all_mids={"BTC": "60000"})
    yolo_instance.hl_exchange = LimitedExchange(default_order_result=error_result)

    yolo_instance.create_orders(skip=[c for c in ROW_MAP if c != "BTC"])

    assert yolo_instance.hl_exchange.order_calls == []


@pytest.mark.xfail(
    strict=True, reason="create_orders_batch swallows non-oscillation errors"
)
def test_create_orders_batch_propagates_unexpected_errors(yolo_instance, monkeypatch):
    monkeypatch.setattr("yolo.model.time.sleep", lambda *a, **k: None)

    def _boom(self, order_map=None, skip=None, all_gtc=False):
        raise ValueError("boom")

    monkeypatch.setattr(Yolo, "create_orders", _boom)
    yolo_instance.hl_info = FakeHLInfo(
        open_orders_result=[],
        user_state={"marginSummary": {"accountValue": "10000"}, "assetPositions": []},
        spot_user_state={"balances": [{"coin": "USDC", "total": "10000"}]},
    )
    yolo_instance.sheets = FakeSheets()
    yolo_instance.ss_id = "test-sheet-id"

    with pytest.raises(ValueError):
        yolo_instance.create_orders_batch(skip=[])


class TestWaitForYthReady:
    def _stale_sheet(self, yolo_instance):
        stale = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%d")
        yolo_instance.sheets = FakeSheets(data={"Trades!Q2:Q5": [[stale]]})
        yolo_instance.ss_id = "test-sheet-id"

    def test_returns_immediately_when_sheet_refreshed_today(self, yolo_instance):
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        yolo_instance.sheets = FakeSheets(data={"Trades!Q2:Q5": [[today]]})
        yolo_instance.ss_id = "test-sheet-id"

        yolo_instance.wait_for_yth_ready()

    def test_triggers_refresh_until_sheet_is_current(self, yolo_instance, monkeypatch):
        self._stale_sheet(yolo_instance)
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        triggers = []

        def _trigger(self):
            triggers.append(1)
            self.sheets.data["Trades!Q2:Q5"] = [[today]]

        monkeypatch.setattr(Yolo, "trigger_yth_refresh", _trigger)

        yolo_instance.wait_for_yth_ready()

        assert len(triggers) == 1

    @pytest.mark.xfail(strict=True, reason="wait_for_yth_ready has no timeout")
    def test_gives_up_when_sheet_never_refreshes(self, yolo_instance, monkeypatch):
        self._stale_sheet(yolo_instance)
        triggers = []

        def _trigger(self):
            triggers.append(1)
            if len(triggers) > 50:
                raise RunawayLoop("sheet refresh retried without end")

        monkeypatch.setattr(Yolo, "trigger_yth_refresh", _trigger)

        with pytest.raises(TimeoutError):
            yolo_instance.wait_for_yth_ready()


class TestApiErrorStatus:
    @pytest.mark.xfail(strict=True, reason="API status codes are not checked")
    def test_save_api_data_raises_on_http_error(
        self, yolo_instance, monkeypatch, tmp_path
    ):
        monkeypatch.setenv("RW_API_KEY", "test-key")
        monkeypatch.chdir(tmp_path)
        (tmp_path / "data_api").mkdir()

        class ErrorResponse:
            status_code = 500
            text = '{"error": "server error"}'

            def raise_for_status(self):
                raise requests.HTTPError("500 Server Error")

        monkeypatch.setattr(yolo_instance._session, "get", lambda url: ErrorResponse())

        with pytest.raises(requests.HTTPError):
            yolo_instance.save_api_data("weights")
