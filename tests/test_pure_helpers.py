from datetime import datetime, timezone

from yolo.model import MAX_SIDE_REVERSALS, Order, OscillationDetected, Yolo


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
        assert order.time == datetime.fromtimestamp(1700000000000 / 1000, timezone.utc)

    def test_missing_key_falls_back_to_now(self):
        order = Order(coin="BTC")
        before = datetime.now(timezone.utc)
        Yolo.set_time_for_order(order, {})
        after = datetime.now(timezone.utc)
        assert before <= order.time <= after

    def test_malformed_timestamp_falls_back_to_now(self):
        order = Order(coin="BTC")
        before = datetime.now(timezone.utc)
        Yolo.set_time_for_order(order, {"order": {"statusTimestamp": "not-a-number"}})
        after = datetime.now(timezone.utc)
        assert before <= order.time <= after


class TestBuildOrdersDf:
    def test_shape_and_sort_order(self, yolo_instance):
        orders = [
            Order(
                coin="BTC",
                size=0.01,
                side="B",
                limit_price=60000.0,
                tif="Alo",
                oid=2,
                time=datetime(2026, 8, 1, 10, 0, tzinfo=timezone.utc),
                status="resting",
            ),
            Order(
                coin="ETH",
                size=1.5,
                side="A",
                limit_price=3000.0,
                tif="Gtc",
                oid=1,
                time=datetime(2026, 8, 1, 9, 0, tzinfo=timezone.utc),
                status="filled",
            ),
        ]

        orders_df = yolo_instance.build_orders_df(orders)

        assert orders_df.index.name == "oid"
        assert list(orders_df.index) == [1, 2]
        assert list(orders_df["coin"]) == ["ETH", "BTC"]
        assert "order_size" in orders_df.columns
        assert "order_time" in orders_df.columns
        assert "size" not in orders_df.columns
        assert "time" not in orders_df.columns


class TestOscillationDetected:
    def test_attributes_and_message(self):
        history = ["B", "A", "B", "A"]
        exc = OscillationDetected("XRP", history)
        assert exc.coin == "XRP"
        assert exc.history == history
        assert "XRP" in str(exc)
        assert "Oscillation detected" in str(exc)


class TestOscillationTracking:
    def test_multiple_coins_tracked_independently(self, yolo_instance):
        # SOL alternates enough to approach the threshold, ETH stays one-directional
        for side in ["B", "A", "B"]:
            yolo_instance._mark_coin_traded_and_check_oscillation("SOL", side)
        for side in ["B", "B", "B"]:
            yolo_instance._mark_coin_traded_and_check_oscillation("ETH", side)

        assert yolo_instance.reversal_counts["SOL"] == MAX_SIDE_REVERSALS - 1
        assert yolo_instance.reversal_counts["ETH"] == 0

    def test_exact_threshold_boundary_raises_on_nth_reversal(self, yolo_instance):
        sides = ["B"] + ["A", "B"] * MAX_SIDE_REVERSALS
        raised = False
        for side in sides:
            try:
                yolo_instance._mark_coin_traded_and_check_oscillation("DOGE", side)
            except OscillationDetected:
                raised = True
                break
        assert raised
        assert yolo_instance.reversal_counts["DOGE"] == MAX_SIDE_REVERSALS
