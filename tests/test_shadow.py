from datetime import UTC, date, datetime

import pandas as pd
import pytest

from tests.conftest import FakeHLInfo, FakeWeights
from yolo import cli
from yolo.config import Config
from yolo.shadow import (
    LOG_KEY,
    compare_trades,
    consecutive_agreement_days,
    disagreement,
    read_log,
    record,
    run_shadow,
    shadow_status,
)
from yolo.store import Store

DATE = datetime(2026, 8, 1, tzinfo=UTC)


def _trade(price=100.0, position=0.0, trade_val=0.0):
    return {
        "arrival_price": price,
        "position": position,
        "trade": trade_val / price,
        "trade_val": trade_val,
    }


class TestDisagreement:
    @pytest.mark.parametrize(
        ("sheet_val", "api_val", "expected"),
        [
            (0.0, 0.0, ""),
            (5.0, -8.0, ""),  # both under the minimum trade
            (500.0, 510.0, ""),  # inside the absolute tolerance
            (1000.0, 1080.0, ""),  # outside it, inside the relative one
            (500.0, -500.0, "opposite sides"),
            (0.0, 400.0, "only api trades"),
            (400.0, 0.0, "only sheet trades"),
            (500.0, 800.0, "size differs"),
        ],
    )
    def test_cases(self, sheet_val, api_val, expected):
        assert disagreement(sheet_val, api_val, 10.0, 25.0, 0.10) == expected


class TestCompareTrades:
    def test_agreeing_sources(self):
        sheet = {"BTC": _trade(trade_val=500.0), "ETH": _trade(trade_val=0.0)}
        api = {"BTC": _trade(trade_val=505.0), "ETH": _trade(trade_val=0.0)}

        report = compare_trades(sheet, api, Config())

        assert report["agree"].all()
        assert report.loc["BTC", "diff_usd"] == pytest.approx(5.0)

    def test_disagreement_is_reported_per_coin_with_price_difference(self):
        sheet = {"BTC": _trade(price=100.0, trade_val=500.0)}
        api = {"BTC": _trade(price=101.0, trade_val=900.0)}

        report = compare_trades(sheet, api, Config())

        assert report.loc["BTC", "reason"] == "size differs"
        assert report.loc["BTC", "price_diff_pct"] == pytest.approx(1.0)
        assert not report["agree"].any()

    def test_coin_missing_from_one_source_disagrees(self):
        report = compare_trades({"BTC": _trade()}, {}, Config())

        assert report.loc["BTC", "reason"] == "missing from api"
        assert not report.loc["BTC", "agree"]

    def test_api_intermediates_are_joined_by_coin(self):
        detail = pd.DataFrame(
            {"vol": [0.4], "combo": [0.1], "uct_weight": [0.12], "vst_weight": [0.2]},
            index=["BTCUSDT"],
        )

        report = compare_trades(
            {"BTC": _trade()}, {"BTC": _trade()}, Config(), api_detail=detail
        )

        assert report.loc["BTC", "api_uct_weight"] == 0.12
        assert report.loc["BTC", "api_combo"] == 0.1


class TestLog:
    def _report(self, agree=True):
        sheet = {"BTC": _trade(trade_val=500.0)}
        api = {"BTC": _trade(trade_val=500.0 if agree else 900.0)}
        return compare_trades(sheet, api, Config())

    def test_record_writes_report_and_upserts_the_days_row(self, tmp_path):
        store = Store(str(tmp_path))

        record(store, self._report(agree=False), date(2026, 8, 1))
        log = record(store, self._report(agree=True), date(2026, 8, 1))

        assert len(log) == 1
        assert bool(log.loc[0, "agree"]) is True
        assert (tmp_path / "data" / "yolo_shadow_2026-08-01.csv").exists()
        assert store.exists(LOG_KEY)

    def test_disagreeing_coins_are_listed(self, tmp_path):
        log = record(Store(str(tmp_path)), self._report(False), date(2026, 8, 1))

        assert log.loc[0, "disagreeing"] == "BTC"
        assert log.loc[0, "n_disagree"] == 1

    def test_missing_log_reads_as_empty(self, tmp_path):
        assert read_log(Store(str(tmp_path))).empty


def _log(*rows):
    return pd.DataFrame(rows, columns=["date", "agree"])


class TestStreak:
    def test_counts_consecutive_agreeing_days_ending_at_latest(self):
        log = _log(("2026-08-01", True), ("2026-08-02", True), ("2026-08-03", True))
        assert consecutive_agreement_days(log) == 3

    def test_a_disagreeing_day_resets_the_streak(self):
        log = _log(("2026-08-01", True), ("2026-08-02", False), ("2026-08-03", True))
        assert consecutive_agreement_days(log) == 1

    def test_a_missing_day_breaks_the_streak(self):
        log = _log(("2026-08-01", True), ("2026-08-03", True))
        assert consecutive_agreement_days(log) == 1

    def test_empty_log(self):
        assert consecutive_agreement_days(_log()) == 0

    def test_status_is_ready_after_required_days(self, tmp_path):
        store = Store(str(tmp_path))
        report = compare_trades({"BTC": _trade()}, {"BTC": _trade()}, Config())
        for day in (1, 2, 3):
            record(store, report, date(2026, 8, day))

        assert shadow_status(store, 3) == (3, True)
        assert shadow_status(store, 4) == (3, False)


class FakeApi(FakeWeights):
    last_weights_df = None


class TestRunShadow:
    def test_syncs_sheet_compares_and_records(self, tmp_path):
        store = Store(str(tmp_path))
        sheet = FakeWeights({"BTC": _trade(trade_val=500.0)})
        api = FakeApi({"BTC": _trade(trade_val=502.0)})

        report = run_shadow(sheet, api, Config(), store, DATE)

        assert report["agree"].all()
        assert "sync" in sheet.calls
        assert len(read_log(store)) == 1

    def test_no_record_keeps_no_files(self, tmp_path):
        store = Store(str(tmp_path))

        run_shadow(
            FakeWeights({"BTC": _trade()}),
            FakeApi({"BTC": _trade()}),
            Config(),
            store,
            DATE,
            write=False,
        )

        assert not store.exists(LOG_KEY)


class TestCliShadow:
    def test_shadow_failure_never_fails_the_live_run(self, yolo_instance, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError("api down")

        monkeypatch.setattr(cli, "build_weight_source", boom)

        cli._shadow_compare(Config(shadow_compare=True), yolo_instance)

    def test_api_source_is_closed_after_comparing(self, yolo_instance, monkeypatch):
        api = FakeApi()
        seen = {}
        monkeypatch.setattr(cli, "build_weight_source", lambda *a, **k: api)
        monkeypatch.setattr(cli, "run_shadow", lambda *a, **k: seen.update(ran=True))

        cli._shadow_compare(Config(shadow_compare=True), yolo_instance)

        assert seen == {"ran": True}
        assert api.calls == ["prepare", "close"]


class TestApiWeightsRobustness:
    @pytest.fixture
    def patched(self, api_weights, history_df, monkeypatch):
        monkeypatch.setattr(api_weights.hl, "balance", lambda: 10_000.0)
        return api_weights

    def test_duplicate_ticker_rows_raise(self, patched, history_df, monkeypatch):
        later = history_df.copy()
        later.index = later.index.set_levels(
            [pd.to_datetime(["2026-08-02"]), later.index.levels[1]]
        )
        both = pd.concat([history_df, later]).sort_index()
        monkeypatch.setattr(pd, "read_parquet", lambda *a, **k: both)
        patched.hl.info = FakeHLInfo()

        with pytest.raises(RuntimeError, match="Multiple history rows"):
            patched.build_weights_df(date=DATE)

    def test_position_in_an_untraded_coin_is_ignored(
        self, patched, history_df, monkeypatch
    ):
        monkeypatch.setattr(pd, "read_parquet", lambda *a, **k: history_df)
        patched.hl.info = FakeHLInfo(
            user_state={
                "assetPositions": [
                    {"position": {"coin": "FOO", "szi": "9"}},
                    {"position": {"coin": "BTC", "szi": "0.1"}},
                ]
            }
        )

        weights_df = patched.build_weights_df(date=DATE)

        assert "FOOUSDT" not in weights_df.index
        assert weights_df.loc["BTCUSDT", "curr_pos"] == 0.1
        assert not weights_df["trade"].isna().any()
