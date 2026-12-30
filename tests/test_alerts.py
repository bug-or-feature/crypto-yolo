import json
from datetime import UTC, datetime

import pandas as pd
import pytest
import requests

from tests.conftest import FakeWeights
from yolo import alerts, cli, daily_files
from yolo.run_guard import RunGuard
from yolo.store import Store

URL = "https://hooks.example.com/secret-token"


class FakeResponse:
    def __init__(self, ok=True, status_code=200):
        self.ok = ok
        self.status_code = status_code


class FakeSession:
    def __init__(self, response=None, error=None):
        self.response = response or FakeResponse()
        self.error = error
        self.posts = []

    def post(self, url, json=None, timeout=None):
        self.posts.append((url, json, timeout))
        if self.error:
            raise self.error
        return self.response


class TestSendAlert:
    def test_posts_text_to_webhook(self):
        session = FakeSession()
        assert alerts.send_alert(URL, "hello", session) is True
        url, payload, timeout = session.posts[0]
        assert url == URL
        assert payload == {"text": "hello", "content": "hello"}
        assert timeout == alerts.TIMEOUT_SECONDS

    def test_empty_url_sends_nothing(self):
        session = FakeSession()
        assert alerts.send_alert("", "hello", session) is False
        assert session.posts == []

    def test_http_error_is_swallowed(self):
        session = FakeSession(FakeResponse(ok=False, status_code=500))
        assert alerts.send_alert(URL, "hello", session) is False

    def test_request_error_is_swallowed_and_url_not_logged(self, caplog):
        session = FakeSession(error=requests.ConnectionError(f"failed for {URL}"))
        assert alerts.send_alert(URL, "hello", session) is False
        assert "secret-token" not in caplog.text


class TestSummariseDay:
    def test_no_summary_rows(self, tmp_path):
        text = alerts.summarise_day(Store(str(tmp_path)), "2026-12-14")
        assert "no fills" in text

    def test_totals_fills_and_fees(self, tmp_path):
        store = Store(str(tmp_path))
        df = pd.DataFrame(
            {
                "fill_price": [100.0, 10.0],
                "fill_size": [2.0, 5.0],
                "fee": [0.1, 0.05],
            },
            index=pd.Index(["BTC", "ETH"], name="coin"),
        )
        daily_files.write_day(store, "summary", df, "2026-12-14")
        text = alerts.summarise_day(store, "2026-12-14")
        assert "2 fills" in text
        assert "$250 notional" in text
        assert "$0.15 fees" in text
        assert "BTC, ETH" in text


class TestCliAlerts:
    @pytest.fixture
    def patched(self, yolo_instance, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("ALERT_WEBHOOK_URL", URL)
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
        sent = []
        monkeypatch.setattr(
            cli, "send_alert", lambda url, text, *a, **kw: sent.append((url, text))
        )
        return yolo_instance, sent

    def test_successful_run_sends_summary(self, patched):
        _, sent = patched
        assert cli.main(["run"]) == 0
        assert len(sent) == 1
        assert sent[0][0] == URL
        assert "run completed" in sent[0][1]

    def test_dry_run_sends_nothing(self, patched):
        _, sent = patched
        assert cli.main(["run", "--dry-run"]) == 0
        assert sent == []

    def test_failed_run_sends_failure_alert(self, patched, monkeypatch):
        yolo, sent = patched

        def boom(skip=None, max_batches=None):
            raise RuntimeError("boom")

        monkeypatch.setattr(yolo, "do_yolo_orders", boom)
        assert cli.main(["run"]) == 1
        assert len(sent) == 1
        assert "FAILED" in sent[0][1]
        assert "boom" in sent[0][1]

    def test_unexpected_error_sends_failure_alert(self, patched, monkeypatch):
        yolo, sent = patched

        def bug(skip=None, max_batches=None):
            raise TypeError("bug")

        monkeypatch.setattr(yolo, "do_yolo_orders", bug)
        with pytest.raises(TypeError):
            cli.main(["run"])
        assert "FAILED" in sent[0][1]

    def test_sigterm_exit_sends_failure_alert(self, patched, monkeypatch):
        yolo, sent = patched

        def terminated(skip=None, max_batches=None):
            raise SystemExit(143)

        monkeypatch.setattr(yolo, "do_yolo_orders", terminated)
        with pytest.raises(SystemExit):
            cli.main(["run"])
        assert "FAILED" in sent[0][1]

    def test_non_run_commands_do_not_alert(self, patched, monkeypatch):
        yolo, sent = patched

        def boom():
            raise RuntimeError("boom")

        monkeypatch.setattr(yolo.weights, "get_trades", boom)
        assert cli.main(["trades"]) == 1
        assert sent == []


class TestCheckRun:
    @pytest.fixture
    def sent(self, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        monkeypatch.setenv("ALERT_WEBHOOK_URL", URL)
        now = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
        monkeypatch.setattr(cli, "build_clock", lambda config: lambda: now)
        sent = []
        monkeypatch.setattr(
            cli, "send_alert", lambda url, text, *a, **kw: sent.append(text)
        )
        return sent

    def test_alerts_when_not_completed_after_deadline(self, sent):
        assert cli.main(["check-run", "--by", "09:30"]) == 1
        assert "has not completed" in sent[0]

    def test_quiet_before_deadline(self, sent):
        assert cli.main(["check-run", "--by", "10:30"]) == 0
        assert sent == []

    def test_quiet_when_completed(self, sent):
        now = datetime(2026, 12, 14, 10, 0, tzinfo=UTC)
        RunGuard(Store("."), clock=lambda: now).mark_completed()
        assert cli.main(["check-run", "--by", "09:30"]) == 0
        assert sent == []

    def test_bad_time_is_a_usage_error(self, sent):
        with pytest.raises(SystemExit):
            cli.main(["check-run", "--by", "9am"])


def test_google_credentials_json_is_preferred(monkeypatch):
    from google.oauth2 import service_account

    from yolo import factory

    info = {"type": "service_account"}
    seen = {}
    monkeypatch.setenv("GOOGLE_CREDENTIALS_JSON", json.dumps(info))
    monkeypatch.setattr(
        service_account.Credentials,
        "from_service_account_info",
        lambda i: seen.setdefault("info", i),
    )
    factory.load_google_credentials()
    assert seen["info"] == info
