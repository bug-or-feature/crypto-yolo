import pytest

from tests.conftest import FakeHLExchange, FakeHLInfo, FakeSheets
from yolo.model import ROW_MAP, Order, OscillationDetected, Yolo


def _skip_all_but(coin):
    return [c for c in ROW_MAP if c != coin]


def _fake_get_yth_data(trade_val, trade):
    def _get(self):
        return {
            c: {
                "arrival_price": 1.0,
                "position": 0.0,
                "trade": trade,
                "trade_val": trade_val,
            }
            for c in ROW_MAP
        }

    return _get


class TestCreateOrdersMinimumTrade:
    def test_trade_below_ten_dollars_is_skipped(self, yolo_instance, monkeypatch):
        monkeypatch.setattr(
            Yolo, "get_yth_data", _fake_get_yth_data(trade_val=5.0, trade=0.0001)
        )
        yolo_instance.hl_exchange = FakeHLExchange()
        yolo_instance.hl_info = FakeHLInfo()

        order_map = yolo_instance.create_orders(skip=_skip_all_but("BTC"))

        assert order_map == {}
        assert yolo_instance.hl_exchange.order_calls == []
        assert yolo_instance.reversal_counts.get("BTC", 0) == 0


class TestCreateOrdersStatusHandling:
    def test_resting_status_is_recorded(self, yolo_instance, monkeypatch):
        monkeypatch.setattr(
            Yolo, "get_yth_data", _fake_get_yth_data(trade_val=50.0, trade=0.005)
        )
        yolo_instance.hl_info = FakeHLInfo(
            all_mids={"BTC": "60000"},
            query_order_by_oid_result={"order": {"statusTimestamp": 1700000000000}},
        )
        yolo_instance.hl_exchange = FakeHLExchange(
            default_order_result={
                "status": "ok",
                "response": {"data": {"statuses": [{"resting": {"oid": 42}}]}},
            }
        )

        order_map = yolo_instance.create_orders(skip=_skip_all_but("BTC"))

        assert order_map == {"BTC": 42}
        assert len(yolo_instance.orders) == 1
        assert yolo_instance.orders[0].oid == 42

    def test_filled_status_is_recorded(self, yolo_instance, monkeypatch):
        monkeypatch.setattr(
            Yolo, "get_yth_data", _fake_get_yth_data(trade_val=50.0, trade=0.005)
        )
        yolo_instance.hl_info = FakeHLInfo(
            all_mids={"BTC": "60000"},
            query_order_by_oid_result={"order": {"statusTimestamp": 1700000000000}},
        )
        yolo_instance.hl_exchange = FakeHLExchange(
            default_order_result={
                "status": "ok",
                "response": {"data": {"statuses": [{"filled": {"oid": 43}}]}},
            }
        )

        order_map = yolo_instance.create_orders(skip=_skip_all_but("BTC"))

        assert order_map == {"BTC": 43}
        assert yolo_instance.orders[0].oid == 43

    def test_repeated_errors_escalate_tif_to_gtc(self, yolo_instance, monkeypatch):
        monkeypatch.setattr(
            Yolo, "get_yth_data", _fake_get_yth_data(trade_val=50.0, trade=0.005)
        )
        yolo_instance.hl_info = FakeHLInfo(
            all_mids={"BTC": "60000"},
            query_order_by_oid_result={"order": {"statusTimestamp": 1700000000000}},
        )
        error_result = {
            "status": "ok",
            "response": {"data": {"statuses": [{"error": "boom"}]}},
        }
        resting_result = {
            "status": "ok",
            "response": {"data": {"statuses": [{"resting": {"oid": 99}}]}},
        }
        exchange = FakeHLExchange(
            order_results={
                "BTC": [error_result, error_result, error_result, resting_result]
            }
        )
        yolo_instance.hl_exchange = exchange

        order_map = yolo_instance.create_orders(skip=_skip_all_but("BTC"))

        assert len(exchange.order_calls) == 4
        assert exchange.order_calls[0][4]["limit"]["tif"] == "Alo"
        assert exchange.order_calls[1][4]["limit"]["tif"] == "Alo"
        assert exchange.order_calls[2][4]["limit"]["tif"] == "Alo"
        assert exchange.order_calls[3][4]["limit"]["tif"] == "Gtc"
        assert order_map == {"BTC": 99}


class TestCreateOrdersBatchOscillationPropagation:
    def test_oscillation_detected_in_create_orders_propagates(
        self, yolo_instance, monkeypatch
    ):
        monkeypatch.setattr("yolo.model.time.sleep", lambda *a, **k: None)

        def _raise_oscillation(self, order_map=None, skip=None, all_gtc=False):
            raise OscillationDetected("BTC", ["B", "A", "B", "A"])

        monkeypatch.setattr(Yolo, "create_orders", _raise_oscillation)

        yolo_instance.hl_info = FakeHLInfo(
            open_orders_result=[],
            user_state=_fake_user_state_no_positions(),
            spot_user_state={"balances": [{"coin": "USDC", "total": "10000"}]},
            abstraction_state="unifiedAccount",
        )
        yolo_instance.sheets = FakeSheets()
        yolo_instance.ss_id = "test-sheet-id"

        with pytest.raises(OscillationDetected):
            yolo_instance.create_orders_batch(skip=[])


def _fake_user_state_no_positions():
    return {
        "marginSummary": {"accountValue": "10000"},
        "assetPositions": [],
    }


class TestDoYoloOrdersMaxBatches:
    def test_aborts_with_runtime_error_and_still_writes_reports(
        self, yolo_instance, monkeypatch
    ):
        monkeypatch.setattr(Yolo, "more_trades_to_be_done", lambda self: True)

        def _stub_batch(self, all_gtc=False, skip=None):
            self.orders.append(Order(coin="BTC", oid=1))

        monkeypatch.setattr(Yolo, "create_orders_batch", _stub_batch)

        report_calls = []
        monkeypatch.setattr(
            Yolo, "report", lambda self, write_csv=True: report_calls.append("report")
        )
        monkeypatch.setattr(
            Yolo,
            "report_stats",
            lambda self, datestamp=None, write_csv=True: report_calls.append(
                "report_stats"
            ),
        )

        with pytest.raises(RuntimeError, match="max_batches"):
            yolo_instance.do_yolo_orders(max_batches=2)

        assert report_calls == ["report", "report_stats"]
