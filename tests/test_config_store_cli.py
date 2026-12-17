import pandas as pd
import pytest

from tests.conftest import FakeWeights
from yolo import cli
from yolo.config import Config
from yolo.store import Store


class TestConfig:
    def test_defaults_match_current_behaviour(self):
        config = Config()
        assert config.hl_env == "mainnet"
        assert config.weight_source == "sheet"
        assert config.min_trade_usd == 10.0
        assert config.max_batches == 30
        assert config.use_testnet is False

    def test_from_env_parses_and_overrides(self):
        config = Config.from_env(
            {
                "HL_ENV": "testnet",
                "WEIGHT_SOURCE": "api",
                "DATA_DIR": "s3://bucket/yolo",
                "MIN_TRADE_USD": "12.5",
                "MAX_BATCHES": "5",
            }
        )
        assert config.use_testnet is True
        assert config.weight_source == "api"
        assert config.data_dir == "s3://bucket/yolo"
        assert config.min_trade_usd == 12.5
        assert config.max_batches == 5

    def test_from_env_empty_uses_defaults(self):
        assert Config.from_env({}) == Config()

    @pytest.mark.parametrize(
        "env", [{"HL_ENV": "staging"}, {"WEIGHT_SOURCE": "spreadsheet"}]
    )
    def test_invalid_choices_are_rejected(self, env):
        with pytest.raises(ValueError):
            Config.from_env(env)

    def test_strategy_params_have_defaults(self):
        config = Config()
        assert config.margin_required == 0.10
        assert config.trade_buffer == 0.05
        assert (
            config.momentum_multiplier,
            config.trend_multiplier,
            config.carry_multiplier,
        ) == (1.0, 1.0, 1.0)

    def test_strategy_params_come_from_env(self):
        config = Config.from_env(
            {
                "MARGIN_REQUIRED": "0.2",
                "TRADE_BUFFER": "0.1",
                "MOMENTUM_MULTIPLIER": "1.0",
                "TREND_MULTIPLIER": "1.5",
                "CARRY_MULTIPLIER": "0.5",
            }
        )
        assert config.margin_required == 0.2
        assert config.trade_buffer == 0.1
        assert config.trend_multiplier == 1.5

    @pytest.mark.parametrize(
        "env",
        [
            {"CARRY_MULTIPLIER": "0.9"},
            {"MOMENTUM_MULTIPLIER": "1.1", "TREND_MULTIPLIER": "1.1"},
        ],
    )
    def test_multipliers_not_summing_to_three_are_rejected(self, env):
        with pytest.raises(ValueError, match="sum to 3.0"):
            Config.from_env(env)


def test_loggable_masks_the_alert_webhook():
    url = "https://hooks.example.com/secret-token"
    assert Config(alert_webhook_url=url).loggable()["alert_webhook_url"] == "set"
    assert Config().loggable()["alert_webhook_url"] == "unset"
    assert "secret-token" not in str(Config(alert_webhook_url=url).loggable())


def test_start_logs_every_setting(yolo_instance, monkeypatch, tmp_path, caplog):
    monkeypatch.chdir(tmp_path)
    yolo_instance.weights = FakeWeights(
        {"BTC": {"arrival_price": 1.0, "position": 0.0, "trade": 0.0, "trade_val": 0.0}}
    )
    with caplog.at_level("INFO", logger="yolo"):
        yolo_instance.start()
    assert "carry_multiplier=1.0" in caplog.text
    assert "trade_buffer=0.05" in caplog.text


def test_debug_logging_keeps_urllib3_quiet():
    import logging

    from yolo.logging_setup import configure_logging

    configure_logging("DEBUG")

    assert logging.getLogger("urllib3").getEffectiveLevel() == logging.WARNING


class TestStore:
    def test_csv_round_trip_creates_parent_dirs(self, tmp_path):
        store = Store(str(tmp_path))
        df = pd.DataFrame({"a": [1, 2]})

        store.write_csv(df, "data/nested/x.csv", index=False)

        assert store.exists("data/nested/x.csv")
        assert store.read_csv("data/nested/x.csv")["a"].tolist() == [1, 2]

    def test_parquet_round_trip_keeps_index(self, tmp_path):
        store = Store(str(tmp_path))
        df = pd.DataFrame({"a": [1.0]}, index=pd.Index(["BTC"], name="coin"))

        store.write_parquet(df, "data_api/h.parquet")

        pd.testing.assert_frame_equal(store.read_parquet("data_api/h.parquet"), df)

    def test_json_round_trip(self, tmp_path):
        store = Store(str(tmp_path))

        store.write_json([{"foo": "bar"}], "data_api/w.json")

        assert (tmp_path / "data_api" / "w.json").read_text().strip().startswith("[")

    def test_missing_key_does_not_exist(self, tmp_path):
        assert Store(str(tmp_path)).exists("nope.csv") is False


class TestCli:
    @pytest.fixture
    def patched(self, yolo_instance, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        yolo_instance.weights = FakeWeights(
            {
                "BTC": {
                    "arrival_price": 60000.0,
                    "position": 0.0,
                    "trade": 0.0,
                    "trade_val": 0.0,
                }
            }
        )
        monkeypatch.setattr(cli, "build_yolo", lambda config, **kw: yolo_instance)
        return yolo_instance

    def test_run_starts_trades_and_shuts_down(self, patched):
        assert cli.main(["run"]) == 0
        assert patched.weights.calls[0] == "prepare"
        assert patched.weights.calls[-1] == "close"

    def test_failure_returns_nonzero_and_still_shuts_down(self, patched, monkeypatch):
        def boom(skip=None, max_batches=None):
            raise RuntimeError("boom")

        monkeypatch.setattr(patched, "do_yolo_orders", boom)

        assert cli.main(["run"]) == 1
        assert patched.weights.calls[-1] == "close"

    def test_unexpected_error_is_logged_then_reraised(
        self, patched, monkeypatch, caplog
    ):
        def bug(skip=None, max_batches=None):
            raise TypeError("programming error")

        monkeypatch.setattr(patched, "do_yolo_orders", bug)

        with pytest.raises(TypeError):
            cli.main(["run"])

        assert "unexpected error" in caplog.text
        assert patched.weights.calls[-1] == "close"

    def test_trades_prints_without_preparing(self, patched):
        assert cli.main(["trades"]) == 0
        assert "prepare" not in patched.weights.calls

    def test_unknown_command_exits(self):
        with pytest.raises(SystemExit):
            cli.main(["bogus"])

    def test_manual_order_parses_arguments(self, patched, monkeypatch):
        seen = {}
        monkeypatch.setattr(patched, "do_manual_order", lambda **kw: seen.update(kw))

        assert cli.main(["manual-order", "BTC", "0.001", "--side", "A"]) == 0
        assert seen == {"coin": "BTC", "raw_size": 0.001, "side": "A", "tif": "Alo"}
