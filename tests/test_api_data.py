import json
from datetime import UTC, datetime, timedelta

import pandas as pd
import pytest
import requests

from yolo.api_weights import HISTORY_KEY, ApiWeights


class FakeResponse:
    ok = True
    status_code = 200

    def __init__(self, text):
        self.text = text


class TestGetLatestHistorical:
    def test_renames_columns_and_sets_index(self, api_weights, monkeypatch):
        monkeypatch.setenv("RW_API_KEY", "test-key")
        payload = {
            "data": [
                {
                    "date": "2026-08-01",
                    "ticker": "ADAUSDT",
                    "arrival_price": 0.8,
                    "carry_megafactor": -0.02,
                    "combo_weight": 0.05,
                    "ewma_volatility": 0.6,
                    "momentum_megafactor": 0.10,
                    "trend_megafactor": 0.05,
                },
                {
                    "date": "2026-08-01",
                    "ticker": "BTCUSDT",
                    "arrival_price": 60000.0,
                    "carry_megafactor": 0.04,
                    "combo_weight": -0.01,
                    "ewma_volatility": 0.4,
                    "momentum_megafactor": -0.05,
                    "trend_megafactor": 0.01,
                },
            ]
        }
        captured_urls = []

        def fake_get(url, **kwargs):
            captured_urls.append(url)
            return FakeResponse(json.dumps(payload))

        monkeypatch.setattr(api_weights.session, "get", fake_get)

        weights_df = api_weights.get_latest_historical(days=1)

        assert list(weights_df.index.names) == ["date", "ticker"]
        row = weights_df.loc[("2026-08-01", "ADAUSDT")]
        assert row["price"] == 0.8
        assert row["momentum"] == 0.1
        assert row["trend"] == 0.05
        assert row["carry"] == -0.02
        assert row["vol"] == 0.6
        assert "days=1" in captured_urls[0]
        assert "test-key" in captured_urls[0]


class TestSaveApiData:
    def test_writes_data_payload_to_json_file(self, api_weights, monkeypatch, tmp_path):
        monkeypatch.setenv("RW_API_KEY", "test-key")
        monkeypatch.chdir(tmp_path)

        payload = {"data": [{"foo": "bar"}], "success": True, "last_updated": "x"}
        monkeypatch.setattr(
            api_weights.session,
            "get",
            lambda url, **kw: FakeResponse(json.dumps(payload)),
        )

        api_weights.save_api_data("weights")

        written_files = list((tmp_path / "data_api").glob("weights_*.json"))
        assert len(written_files) == 1
        assert json.loads(written_files[0].read_text()) == payload["data"]


class TestUpdateHistory:
    def _write_history(self, tmp_path, rows):
        (tmp_path / "data_api").mkdir(exist_ok=True)
        index = pd.MultiIndex.from_tuples(
            [(pd.Timestamp(d), t) for d, t in rows], names=["date", "ticker"]
        )
        df = pd.DataFrame(
            {
                "price": [1.0] * len(rows),
                "momentum": [0.1] * len(rows),
                "trend": [0.1] * len(rows),
                "carry": [0.1] * len(rows),
                "vol": [0.5] * len(rows),
                "combo": [0.1] * len(rows),
            },
            index=index,
        )
        df.to_parquet(tmp_path / HISTORY_KEY)
        return df

    def test_appends_new_date(self, api_weights, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        self._write_history(tmp_path, [("2026-08-01", "ADAUSDT")])

        new_index = pd.MultiIndex.from_tuples(
            [(pd.Timestamp("2026-08-02"), "ADAUSDT")], names=["date", "ticker"]
        )
        new_row = pd.DataFrame(
            {
                "price": [0.9],
                "momentum": [0.2],
                "trend": [0.2],
                "carry": [0.2],
                "vol": [0.5],
                "combo": [0.2],
            },
            index=new_index,
        )
        monkeypatch.setattr(
            ApiWeights, "get_unrounded_historical", lambda self, days: new_row
        )

        api_weights.update_history()

        assert len(pd.read_parquet(tmp_path / HISTORY_KEY)) == 2

    def test_duplicate_date_is_caught_and_history_unchanged(
        self, api_weights, monkeypatch, tmp_path
    ):
        monkeypatch.chdir(tmp_path)
        original = self._write_history(tmp_path, [("2026-08-01", "ADAUSDT")])

        monkeypatch.setattr(
            ApiWeights, "get_unrounded_historical", lambda self, days: original
        )

        api_weights.update_history()

        assert len(pd.read_parquet(tmp_path / HISTORY_KEY)) == len(original)


class TestWaitForReady:
    @pytest.fixture
    def history(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "data_api").mkdir()

        def write(day):
            index = pd.MultiIndex.from_tuples(
                [(pd.Timestamp(day), "ADAUSDT")], names=["date", "ticker"]
            )
            columns = ("price", "momentum", "trend", "carry", "vol", "combo")
            pd.DataFrame({c: [0.1] for c in columns}, index=index).to_parquet(
                tmp_path / HISTORY_KEY
            )

        return write

    @staticmethod
    def _today():
        return datetime.now(UTC).strftime("%Y-%m-%d")

    @staticmethod
    def _yesterday():
        return (datetime.now(UTC) - timedelta(days=1)).strftime("%Y-%m-%d")

    def test_does_not_fetch_when_history_is_current(
        self, api_weights, history, monkeypatch
    ):
        history(self._today())
        calls = []
        monkeypatch.setattr(ApiWeights, "update_history", lambda self: calls.append(1))

        api_weights.prepare()

        assert calls == []

    def test_refetches_until_todays_weights_are_published(
        self, api_weights, history, monkeypatch
    ):
        history(self._yesterday())
        today = self._today()
        calls = []

        def publish_on_third_try(self):
            calls.append(1)
            if len(calls) == 3:
                history(today)

        monkeypatch.setattr(ApiWeights, "update_history", publish_on_third_try)

        api_weights.prepare()

        assert len(calls) == 3

    def test_api_errors_while_waiting_are_retried(
        self, api_weights, history, monkeypatch
    ):
        history(self._yesterday())
        today = self._today()
        calls = []

        def flaky(self):
            calls.append(1)
            if len(calls) == 1:
                raise requests.ConnectionError("down")
            if len(calls) == 2:
                raise RuntimeError("RW API historical returned no usable data")
            history(today)

        monkeypatch.setattr(ApiWeights, "update_history", flaky)

        api_weights.prepare()

        assert len(calls) == 3

    def test_gives_up_after_the_configured_attempts(
        self, api_weights, history, monkeypatch
    ):
        history(self._yesterday())
        calls = []
        monkeypatch.setattr(ApiWeights, "update_history", lambda self: calls.append(1))

        with pytest.raises(TimeoutError):
            api_weights.prepare()

        assert len(calls) == api_weights.config.weights_refresh_attempts

    def test_without_ensure_update_fetches_once_and_does_not_wait(
        self, api_weights, history, monkeypatch
    ):
        history(self._yesterday())
        api_weights.ensure_update = False
        calls = []
        monkeypatch.setattr(ApiWeights, "update_history", lambda self: calls.append(1))

        api_weights.prepare()

        assert len(calls) == 1
