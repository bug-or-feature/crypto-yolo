import pandas as pd
import pytest

from tests.conftest import FakeHLExchange, FakeHLInfo, FakeWeights
from yolo.domain import ROW_MAP, Order, OscillationDetected
from yolo.model import Yolo
from yolo.reporting import Reporter


def _skip_all_but(coin):
    return [c for c in ROW_MAP if c != coin]


def _trades(trade_val, trade):
    return {
        c: {
            "arrival_price": 1.0,
            "position": 0.0,
            "trade": trade,
            "trade_val": trade_val,
        }
        for c in ROW_MAP
    }


def _resting(oid):
    return {
        "status": "ok",
        "response": {"data": {"statuses": [{"resting": {"oid": oid}}]}},
    }


def _setup(yolo, trade_val, trade, exchange=None):
    yolo.weights = FakeWeights(_trades(trade_val, trade))
    yolo.hl.info = FakeHLInfo(
        all_mids={"BTC": "60000"},
        query_order_by_oid_result={"order": {"statusTimestamp": 1700000000000}},
    )
    yolo.hl.exchange = exchange or FakeHLExchange()


class TestCreateOrdersMinimumTrade:
    def test_trade_below_ten_dollars_is_skipped(self, yolo_instance):
        _setup(yolo_instance, trade_val=5.0, trade=0.0001)

        order_map = yolo_instance.create_orders(skip=_skip_all_but("BTC"))

        assert order_map == {}
        assert yolo_instance.hl.exchange.order_calls == []
        assert yolo_instance.reversal_counts.get("BTC", 0) == 0


class TestCreateOrdersStatusHandling:
    def test_resting_status_is_recorded(self, yolo_instance):
        _setup(
            yolo_instance,
            50.0,
            0.005,
            FakeHLExchange(default_order_result=_resting(42)),
        )

        order_map = yolo_instance.create_orders(skip=_skip_all_but("BTC"))

        assert order_map == {"BTC": 42}
        assert len(yolo_instance.orders) == 1
        assert yolo_instance.orders[0].oid == 42

    def test_filled_status_is_recorded(self, yolo_instance):
        filled = {
            "status": "ok",
            "response": {"data": {"statuses": [{"filled": {"oid": 43}}]}},
        }
        _setup(yolo_instance, 50.0, 0.005, FakeHLExchange(default_order_result=filled))

        order_map = yolo_instance.create_orders(skip=_skip_all_but("BTC"))

        assert order_map == {"BTC": 43}
        assert yolo_instance.orders[0].oid == 43

    def test_repeated_errors_escalate_tif_to_gtc(self, yolo_instance):
        error_result = {
            "status": "ok",
            "response": {"data": {"statuses": [{"error": "boom"}]}},
        }
        exchange = FakeHLExchange(
            order_results={
                "BTC": [error_result, error_result, error_result, _resting(99)]
            }
        )
        _setup(yolo_instance, 50.0, 0.005, exchange)

        order_map = yolo_instance.create_orders(skip=_skip_all_but("BTC"))

        assert len(exchange.order_calls) == 4
        assert [c[4]["limit"]["tif"] for c in exchange.order_calls] == [
            "Alo",
            "Alo",
            "Alo",
            "Gtc",
        ]
        assert order_map == {"BTC": 99}


class TestCreateOrdersBatchOscillationPropagation:
    def test_oscillation_detected_in_create_orders_propagates(
        self, yolo_instance, monkeypatch
    ):
        monkeypatch.setattr("yolo.model.time.sleep", lambda *a, **k: None)

        def _raise_oscillation(self, order_map=None, skip=None, all_gtc=False):
            raise OscillationDetected("BTC", ["B", "A", "B", "A"])

        monkeypatch.setattr(Yolo, "create_orders", _raise_oscillation)

        with pytest.raises(OscillationDetected):
            yolo_instance.create_orders_batch(skip=[])


class TestDoYoloOrdersMaxBatches:
    def test_aborts_with_runtime_error_and_still_writes_reports(
        self, yolo_instance, monkeypatch
    ):
        yolo_instance.weights = FakeWeights(more_trades=True)

        def _stub_batch(self, all_gtc=False, skip=None):
            self.orders.append(Order(coin="BTC", oid=1))

        monkeypatch.setattr(Yolo, "create_orders_batch", _stub_batch)

        report_calls = []
        monkeypatch.setattr(
            Reporter, "report", lambda self, write_csv=True: report_calls.append("r")
        )
        monkeypatch.setattr(
            Reporter,
            "report_stats",
            lambda self, datestamp=None, write_csv=True: report_calls.append("s"),
        )

        with pytest.raises(RuntimeError, match="max_batches"):
            yolo_instance.do_yolo_orders(max_batches=2)

        assert report_calls == ["r", "s"]


class TestStart:
    def test_prepares_weights_and_writes_initial_state_once(
        self, yolo_instance, tmp_path, monkeypatch
    ):
        monkeypatch.chdir(tmp_path)
        yolo_instance.weights = FakeWeights(_trades(50.0, 0.005))

        yolo_instance.start()
        yolo_instance.start()

        assert yolo_instance.weights.calls.count("prepare") == 2
        combined = pd.read_csv(tmp_path / "data" / "yolo_initial_state.csv")
        assert combined["date"].nunique() == 1
        assert "BTC" in set(combined["coin"])
        assert len(combined) == len(set(combined["coin"]))
        assert not list((tmp_path / "data").glob("yolo_initial_state_*.csv"))
