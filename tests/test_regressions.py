from datetime import UTC, datetime, timedelta

import pytest
import requests

from tests.conftest import FakeHLExchange, FakeHLInfo, FakeSheets, FakeWeights
from yolo.domain import ROW_MAP
from yolo.model import Yolo
from yolo.sheet import SheetWeights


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
    return {
        c: {
            "arrival_price": 1.0,
            "position": 0.0,
            "trade": trade if c == "BTC" else 0.0,
            "trade_val": trade_val if c == "BTC" else 0.0,
        }
        for c in ROW_MAP
    }


def test_trade_above_minimum_value_but_rounding_to_zero_size_sends_no_order(
    yolo_instance,
):
    yolo_instance.weights = FakeWeights(_btc_only_trades(50.0, 0.00001))
    error_result = {
        "status": "ok",
        "response": {"data": {"statuses": [{"error": "Order has zero size."}]}},
    }
    yolo_instance.hl.info = FakeHLInfo(all_mids={"BTC": "60000"})
    yolo_instance.hl.exchange = LimitedExchange(default_order_result=error_result)

    yolo_instance.create_orders(skip=[c for c in ROW_MAP if c != "BTC"])

    assert yolo_instance.hl.exchange.order_calls == []
    assert yolo_instance.untradeable == {"BTC"}


def test_create_orders_batch_propagates_unexpected_errors(yolo_instance, monkeypatch):
    monkeypatch.setattr("yolo.model.time.sleep", lambda *a, **k: None)

    def _boom(self, order_map=None, skip=None, all_gtc=False):
        raise ValueError("boom")

    monkeypatch.setattr(Yolo, "create_orders", _boom)

    with pytest.raises(ValueError, match="boom"):
        yolo_instance.create_orders_batch(skip=[])


class TestWaitForReady:
    def _stale_sheet(self, sheet_weights):
        stale = (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%d")
        sheet_weights.sheets = FakeSheets(data={"Trades!Q2:Q5": [[stale]]})

    def test_returns_immediately_when_sheet_refreshed_today(self, sheet_weights):
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        sheet_weights.sheets = FakeSheets(data={"Trades!Q2:Q5": [[today]]})

        sheet_weights.wait_for_ready()

    def test_triggers_refresh_until_sheet_is_current(self, sheet_weights, monkeypatch):
        self._stale_sheet(sheet_weights)
        today = datetime.now(UTC).strftime("%Y-%m-%d")
        triggers = []

        def _trigger(self):
            triggers.append(1)
            self.sheets.data["Trades!Q2:Q5"] = [[today]]

        monkeypatch.setattr(SheetWeights, "trigger_refresh", _trigger)

        sheet_weights.wait_for_ready()

        assert len(triggers) == 1

    def test_gives_up_when_sheet_never_refreshes(self, sheet_weights, monkeypatch):
        self._stale_sheet(sheet_weights)
        triggers = []

        def _trigger(self):
            triggers.append(1)
            if len(triggers) > 50:
                raise RunawayLoop("sheet refresh retried without end")

        monkeypatch.setattr(SheetWeights, "trigger_refresh", _trigger)

        with pytest.raises(TimeoutError):
            sheet_weights.wait_for_ready()


class TestApiErrorStatus:
    def test_save_api_data_raises_on_http_error_without_leaking_key(
        self, api_weights, monkeypatch, tmp_path
    ):
        monkeypatch.setenv("RW_API_KEY", "test-key")
        monkeypatch.chdir(tmp_path)

        class ErrorResponse:
            ok = False
            status_code = 500
            text = '{"error": "server error"}'

        monkeypatch.setattr(
            api_weights.session, "get", lambda url, **kw: ErrorResponse()
        )

        with pytest.raises(requests.HTTPError, match="HTTP 500") as exc:
            api_weights.save_api_data("weights")
        assert "test-key" not in str(exc.value)

    def test_connection_error_does_not_leak_key(
        self, api_weights, monkeypatch, tmp_path
    ):
        monkeypatch.setenv("RW_API_KEY", "test-key")
        monkeypatch.chdir(tmp_path)

        def fail(url, **kwargs):
            raise requests.ConnectionError(f"Max retries exceeded with url: {url}")

        monkeypatch.setattr(api_weights.session, "get", fail)

        with pytest.raises(requests.RequestException, match="ConnectionError") as exc:
            api_weights.save_api_data("weights")
        assert "test-key" not in str(exc.value)
        assert exc.value.__cause__ is None
        assert exc.value.__suppress_context__

    @pytest.mark.parametrize(
        "body", ['{"success": false, "data": []}', '{"success": true, "data": []}']
    )
    def test_unusable_payload_raises(self, api_weights, monkeypatch, tmp_path, body):
        monkeypatch.setenv("RW_API_KEY", "test-key")
        monkeypatch.chdir(tmp_path)

        class BadPayload:
            ok = True
            status_code = 200
            text = body

        monkeypatch.setattr(api_weights.session, "get", lambda url, **kw: BadPayload())

        with pytest.raises(RuntimeError, match="no usable data"):
            api_weights.save_api_data("weights")
