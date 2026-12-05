import pytest

from yolo.domain import MAX_SIDE_REVERSALS, OscillationDetected, direction_category


class TestYolo:
    def test_direction_category(self):
        assert direction_category(2.1) == "B"
        assert direction_category(-0.001) == "A"
        assert direction_category(0) == ""

    def test_repeated_same_side_never_raises(self, yolo_instance):
        # BNB in the 2026-08-03 incident: recent sides were
        # ['B', 'B', 'B', 'B', 'B', 'B'] - a legitimate small residual trade
        # missing its post-only fill each batch, not oscillation.
        for _ in range(10):
            yolo_instance._mark_coin_traded_and_check_oscillation("BNB", "B")

    def test_alternating_sides_raises_after_threshold(self, yolo_instance):
        # The ZEC incident: fills rapidly alternating buy/sell.
        sides = ["B", "A", "B", "A", "B", "A"]

        with pytest.raises(OscillationDetected) as exc_info:
            for side in sides:
                yolo_instance._mark_coin_traded_and_check_oscillation("ZEC", side)

        assert exc_info.value.coin == "ZEC"
        # first reversal (B->A) isn't a trigger by itself; it takes
        # MAX_SIDE_REVERSALS reversals, i.e. this many sides recorded
        assert len(exc_info.value.history) == MAX_SIDE_REVERSALS + 1

    def test_single_direction_change_is_tolerated(self, yolo_instance):
        for side in ["B", "B", "A", "A"]:
            yolo_instance._mark_coin_traded_and_check_oscillation("ETH", side)

    def test_convergence_resets_reversal_state(self, yolo_instance):
        # accumulate reversals just short of the threshold
        for side in ["B", "A", "B"]:
            yolo_instance._mark_coin_traded_and_check_oscillation("SOL", side)
        assert yolo_instance.reversal_counts["SOL"] == MAX_SIDE_REVERSALS - 1

        yolo_instance._mark_coin_converged("SOL")
        assert yolo_instance.reversal_counts["SOL"] == 0
        assert yolo_instance.side_history["SOL"] == []

        # a fresh alternating sequence should need a full set of reversals
        # again, not immediately trip on the old count
        for side in ["A", "B"]:
            yolo_instance._mark_coin_traded_and_check_oscillation("SOL", side)
        assert yolo_instance.reversal_counts["SOL"] == 1
