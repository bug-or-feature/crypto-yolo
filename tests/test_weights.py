from datetime import UTC, datetime

import pandas as pd
import pytest

from tests.conftest import FakeHLInfo
from yolo.model import mults

DATE = datetime(2026, 8, 1, tzinfo=UTC)


def _uct_weight(momentum, trend, carry):
    return (
        momentum * mults["momentum_multiplier"]
        + trend * mults["trend_multiplier"]
        + carry * mults["carry_multiplier"]
    ) / 3


def _hl_info(positions=(), balance="10000"):
    return FakeHLInfo(
        user_state={
            "marginSummary": {"accountValue": balance},
            "assetPositions": [
                {"position": {"coin": coin, "szi": str(size)}}
                for coin, size in positions
            ],
        },
        spot_user_state={"balances": [{"coin": "USDC", "total": balance}]},
    )


def _patch_history(monkeypatch, df):
    monkeypatch.setattr(pd, "read_parquet", lambda *a, **k: df)


class TestBuildWeightsDfGolden:
    def test_trades_match_hand_computed_values(
        self, yolo_instance, history_df, monkeypatch
    ):
        _patch_history(monkeypatch, history_df)
        yolo_instance.hl_info = _hl_info()

        weights_df = yolo_instance.build_weights_df(date=DATE)

        assert weights_df.loc["ADAUSDT", "trade"] == pytest.approx(1034.7222, abs=1e-3)
        assert weights_df.loc["BTCUSDT", "trade"] == pytest.approx(-0.001667, abs=1e-6)
        assert weights_df.loc["ETHUSDT", "trade"] == pytest.approx(0.104444, abs=1e-6)
        assert weights_df.loc["ADAUSDT", "vst_weight"] == pytest.approx(
            0.082778, abs=1e-6
        )


class TestBuildWeightsDfSizing:
    def test_zero_position_trade_matches_vol_scaled_weight(
        self, yolo_instance, history_df, monkeypatch
    ):
        _patch_history(monkeypatch, history_df)
        yolo_instance.hl_info = _hl_info()

        weights_df = yolo_instance.build_weights_df(date=DATE)

        for ticker in ["ADAUSDT", "BTCUSDT", "ETHUSDT"]:
            row = history_df.loc[(pd.Timestamp("2026-08-01"), ticker)]
            uct = _uct_weight(row["momentum"], row["trend"], row["carry"])
            vst = max(min(uct / row["vol"], 0.25), -0.25)
            expected_trade = vst * 10000 / row["price"]

            assert weights_df.loc[ticker, "curr_pos"] == 0.0
            assert weights_df.loc[ticker, "trade"] == pytest.approx(
                expected_trade, abs=0.0001
            )

    def test_position_within_trade_buffer_produces_no_trade(
        self, yolo_instance, history_df, monkeypatch
    ):
        _patch_history(monkeypatch, history_df)
        uct = _uct_weight(0.10, 0.05, -0.02)
        vst = max(min(uct / 0.60, 0.25), -0.25)
        matching_pos = vst * 10000 / 0.80
        yolo_instance.hl_info = _hl_info([("ADA", matching_pos)])

        weights_df = yolo_instance.build_weights_df(date=DATE)

        assert weights_df.loc["ADAUSDT", "trade"] == 0.0

    def test_vol_scaled_weight_is_clipped_to_quarter(self, yolo_instance, monkeypatch):
        index = pd.MultiIndex.from_tuples(
            [(pd.Timestamp("2026-08-01"), "SOLUSDT")], names=["date", "ticker"]
        )
        extreme_df = pd.DataFrame(
            {
                "price": [150.0],
                "momentum": [1.0],
                "trend": [1.0],
                "carry": [1.0],
                "vol": [0.01],
                "combo": [1.0],
            },
            index=index,
        )
        _patch_history(monkeypatch, extreme_df)
        yolo_instance.hl_info = _hl_info()

        weights_df = yolo_instance.build_weights_df(date=DATE)

        assert weights_df.loc["SOLUSDT", "vol_scaled_weight"] == 0.25

    def test_normalizes_when_total_abs_weight_exceeds_one(
        self, yolo_instance, monkeypatch
    ):
        tickers = ["ADAUSDT", "BTCUSDT", "ETHUSDT", "SOLUSDT", "XRPUSDT"]
        index = pd.MultiIndex.from_tuples(
            [(pd.Timestamp("2026-08-01"), t) for t in tickers],
            names=["date", "ticker"],
        )
        clipped_df = pd.DataFrame(
            {
                "price": [1.0] * 5,
                "momentum": [1.0] * 5,
                "trend": [1.0] * 5,
                "carry": [1.0] * 5,
                "vol": [0.01] * 5,
                "combo": [1.0] * 5,
            },
            index=index,
        )
        _patch_history(monkeypatch, clipped_df)
        yolo_instance.hl_info = _hl_info()

        weights_df = yolo_instance.build_weights_df(date=DATE)

        expected_vst = 0.25 / 1.25
        for ticker in tickers:
            assert weights_df.loc[ticker, "vst_weight"] == pytest.approx(
                expected_vst, abs=0.001
            )

    def test_universe_is_limited_to_traded_coins(
        self, yolo_instance, history_df, monkeypatch
    ):
        extra = history_df.iloc[:1].copy()
        extra.index = pd.MultiIndex.from_tuples(
            [(pd.Timestamp("2026-08-01"), "FOOUSDT")], names=["date", "ticker"]
        )
        _patch_history(monkeypatch, pd.concat([history_df, extra]))
        yolo_instance.hl_info = _hl_info()

        weights_df = yolo_instance.build_weights_df(date=DATE)

        assert "FOOUSDT" not in weights_df.index
