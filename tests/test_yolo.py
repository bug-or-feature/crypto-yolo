import pytest

from yolo.model import MAX_SIDE_REVERSALS, OscillationDetected, Yolo, direction_category

class TestYolo:

    def test_direction_category(self):
        assert direction_category(2.1) == "B"
        assert direction_category(-0.001) == "A"
        assert direction_category(0) == ""

    def test_repeated_same_side_never_raises(self):
        # BNB in the 2026-08-03 incident: recent sides were
        # ['B', 'B', 'B', 'B', 'B', 'B'] - a legitimate small residual trade
        # missing its post-only fill each batch, not oscillation.
        yolo = Yolo(perform_init=False)
        for _ in range(10):
            yolo._mark_coin_traded_and_check_oscillation("BNB", "B")

    def test_alternating_sides_raises_after_threshold(self):
        # The ZEC incident: fills rapidly alternating buy/sell.
        yolo = Yolo(perform_init=False)
        sides = ["B", "A", "B", "A", "B", "A"]

        with pytest.raises(OscillationDetected) as exc_info:
            for side in sides:
                yolo._mark_coin_traded_and_check_oscillation("ZEC", side)

        assert exc_info.value.coin == "ZEC"
        # first reversal (B->A) isn't a trigger by itself; it takes
        # MAX_SIDE_REVERSALS reversals, i.e. this many sides recorded
        assert len(exc_info.value.history) == MAX_SIDE_REVERSALS + 1

    def test_single_direction_change_is_tolerated(self):
        yolo = Yolo(perform_init=False)
        for side in ["B", "B", "A", "A"]:
            yolo._mark_coin_traded_and_check_oscillation("ETH", side)

    def test_convergence_resets_reversal_state(self):
        yolo = Yolo(perform_init=False)

        # accumulate reversals just short of the threshold
        for side in ["B", "A", "B"]:
            yolo._mark_coin_traded_and_check_oscillation("SOL", side)
        assert yolo.reversal_counts["SOL"] == MAX_SIDE_REVERSALS - 1

        yolo._mark_coin_converged("SOL")
        assert yolo.reversal_counts["SOL"] == 0
        assert yolo.side_history["SOL"] == []

        # a fresh alternating sequence should need a full set of reversals
        # again, not immediately trip on the old count
        for side in ["A", "B"]:
            yolo._mark_coin_traded_and_check_oscillation("SOL", side)
        assert yolo.reversal_counts["SOL"] == 1

