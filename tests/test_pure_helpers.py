from datetime import UTC, datetime

from yolo.domain import Order
from yolo.model import Yolo
from yolo.reporting import Reporter


class TestTextSide:
    def test_positive(self):
        assert Yolo.text_side(12.5) == "B"

    def test_negative(self):
        assert Yolo.text_side(-3.2) == "A"

    def test_zero(self):
        assert Yolo.text_side(0.0) == ""

    def test_rounds_to_zero_boundary(self):
        # rounds to 4dp before comparing to zero
        assert Yolo.text_side(0.00004) == ""
        assert Yolo.text_side(0.00006) == "B"


class TestIsBuy:
    def test_buy_side(self):
        assert Yolo.is_buy("B") is True

    def test_ask_side(self):
        assert Yolo.is_buy("A") is False

    def test_empty_side(self):
        assert Yolo.is_buy("") is False


class TestSetTimeForOrder:
    def test_well_formed_timestamp(self):
        order = Order(coin="BTC")
        order_status = {"order": {"statusTimestamp": 1700000000000}}
        Yolo.set_time_for_order(order, order_status)
        assert order.time == datetime.fromtimestamp(1700000000000 / 1000, UTC)

    def test_missing_key_falls_back_to_now(self):
        order = Order(coin="BTC")
        before = datetime.now(UTC)
        Yolo.set_time_for_order(order, {})
        after = datetime.now(UTC)
        assert before <= order.time <= after

    def test_malformed_timestamp_falls_back_to_now(self):
        order = Order(coin="BTC")
        before = datetime.now(UTC)
        Yolo.set_time_for_order(order, {"order": {"statusTimestamp": "not-a-number"}})
        after = datetime.now(UTC)
        assert before <= order.time <= after


class TestBuildOrdersDf:
    def test_shape_and_sort_order(self):
        orders = [
            Order(
                coin="BTC",
                size=0.01,
                side="B",
                limit_price=60000.0,
                tif="Alo",
                oid=2,
                time=datetime(2026, 8, 1, 10, 0, tzinfo=UTC),
                status="resting",
            ),
            Order(
                coin="ETH",
                size=1.5,
                side="A",
                limit_price=3000.0,
                tif="Gtc",
                oid=1,
                time=datetime(2026, 8, 1, 9, 0, tzinfo=UTC),
                status="filled",
            ),
        ]

        orders_df = Reporter.build_orders_df(orders)

        assert orders_df.index.name == "oid"
        assert list(orders_df.index) == [1, 2]
        assert list(orders_df["coin"]) == ["ETH", "BTC"]
        assert "order_size" in orders_df.columns
        assert "order_time" in orders_df.columns
        assert "size" not in orders_df.columns
        assert "time" not in orders_df.columns
