import pandas as pd
import pytest
import requests

from yolo.api_weights import ApiWeights
from yolo.config import Config
from yolo.hl_account import HLAccount
from yolo.model import Yolo
from yolo.reporting import Reporter
from yolo.sheet import SheetWeights
from yolo.store import Store

AMBIENT_SETTINGS = (
    "HL_ENV",
    "WEIGHT_SOURCE",
    "DATA_DIR",
    "TIMEZONE",
    "DRY_RUN",
    "SHADOW_COMPARE",
    "ALERT_WEBHOOK_URL",
    "MAX_TRADE_USD",
    "MAX_TOTAL_USD",
)


@pytest.fixture(autouse=True)
def isolated_env(monkeypatch):
    """Keep a developer's .env and shell settings from leaking into tests."""
    monkeypatch.setattr("yolo.cli.load_dotenv", lambda *args, **kwargs: False)
    for name in AMBIENT_SETTINGS:
        monkeypatch.delenv(name, raising=False)


@pytest.fixture
def history_df():
    rows = [
        ("ADAUSDT", 0.10, 0.05, -0.02, 0.60, 0.80),
        ("BTCUSDT", -0.05, 0.01, 0.04, 0.40, 60000.0),
        ("ETHUSDT", 0.02, 0.03, -0.01, 0.50, 3000.0),
    ]
    index = pd.MultiIndex.from_tuples(
        [(pd.Timestamp("2026-08-01"), r[0]) for r in rows], names=["date", "ticker"]
    )
    return pd.DataFrame(
        {
            "price": [r[5] for r in rows],
            "momentum": [r[1] for r in rows],
            "trend": [r[2] for r in rows],
            "carry": [r[3] for r in rows],
            "vol": [r[4] for r in rows],
            "combo": [0.1] * len(rows),
        },
        index=index,
    )


SIZE_MAP = {
    "ADA": 0,
    "BNB": 3,
    "BTC": 4,
    "DOGE": 0,
    "ETH": 3,
    "HYPE": 2,
    "SOL": 2,
    "TRX": 0,
    "XRP": 1,
    "ZEC": 2,
}


class FakeWeights:
    """In-memory WeightSource with scriptable trades."""

    def __init__(self, trades=None, more_trades=False):
        self.trades = trades or {}
        self.more_trades = more_trades
        self.calls = []

    def prepare(self):
        self.calls.append("prepare")

    def sync(self):
        self.calls.append("sync")

    def get_trades(self):
        self.calls.append("get_trades")
        return self.trades

    def more_trades_to_be_done(self, min_trade_usd):
        return self.more_trades

    def close(self):
        self.calls.append("close")


@pytest.fixture
def hl():
    return HLAccount(
        address="0xTestAddress", info=FakeHLInfo(), exchange=FakeHLExchange()
    )


@pytest.fixture
def yolo_instance(hl):
    store = Store(".")
    return Yolo(
        hl=hl,
        config=Config(target_check=False),
        store=store,
        reporter=Reporter(hl, store),
        weights=FakeWeights(),
        size_map=dict(SIZE_MAP),
    )


@pytest.fixture
def sheet_weights(hl):
    return SheetWeights(
        sheets=FakeSheets(), ss_id="test-sheet-id", hl=hl, refresh_wait_seconds=0
    )


@pytest.fixture
def api_weights(hl):
    return ApiWeights(
        hl=hl,
        session=requests.Session(),
        store=Store("."),
        config=Config(
            momentum_multiplier=1.1,
            trend_multiplier=1.1,
            carry_multiplier=0.8,
            weights_refresh_wait_seconds=0,
        ),
    )


class FakeHLInfo:
    """Stand-in for hyperliquid.info.Info with scriptable return values."""

    def __init__(
        self,
        all_mids=None,
        user_state=None,
        spot_user_state=None,
        open_orders_result=None,
        query_order_by_oid_result=None,
        historical_orders_result=None,
        user_fills_result=None,
        meta_result=None,
        abstraction_state="unifiedAccount",
    ):
        self._all_mids = all_mids or {}
        self._user_state = user_state or {}
        self._spot_user_state = spot_user_state or {"balances": []}
        self._open_orders_result = (
            open_orders_result if open_orders_result is not None else []
        )
        self._query_order_by_oid_result = query_order_by_oid_result or {}
        self._historical_orders_result = historical_orders_result or []
        self._user_fills_result = user_fills_result or []
        self._meta_result = meta_result or {"universe": []}
        self._abstraction_state = abstraction_state
        self.calls = []

    def all_mids(self):
        self.calls.append(("all_mids",))
        return self._all_mids

    def user_state(self, address):
        self.calls.append(("user_state", address))
        return self._user_state

    def spot_user_state(self, address):
        self.calls.append(("spot_user_state", address))
        return self._spot_user_state

    def query_user_abstraction_state(self, address):
        self.calls.append(("query_user_abstraction_state", address))
        return self._abstraction_state

    def open_orders(self, address):
        self.calls.append(("open_orders", address))
        return self._open_orders_result

    def query_order_by_oid(self, address, oid):
        self.calls.append(("query_order_by_oid", address, oid))
        return self._query_order_by_oid_result

    def historical_orders(self, address):
        self.calls.append(("historical_orders", address))
        return self._historical_orders_result

    def user_fills_by_time(self, address, start_time, end_time=None):
        self.calls.append(("user_fills_by_time", address, start_time, end_time))
        return self._user_fills_result

    def meta(self):
        self.calls.append(("meta",))
        return self._meta_result


class FakeHLExchange:
    """Stand-in for hyperliquid.exchange.Exchange with scriptable order results."""

    def __init__(self, order_results=None, default_order_result=None):
        # order_results: optional dict[coin] -> list of results consumed in order
        self._order_results = order_results or {}
        self._default_order_result = default_order_result or {
            "status": "ok",
            "response": {"data": {"statuses": [{"resting": {"oid": 1}}]}},
        }
        self.order_calls = []
        self.cloids = []
        self.cancel_calls = []

    def order(self, coin, is_buy, size, limit_price, order_type, cloid=None):
        self.order_calls.append((coin, is_buy, size, limit_price, order_type))
        self.cloids.append(cloid)
        queue = self._order_results.get(coin)
        if queue:
            return queue.pop(0)
        return self._default_order_result

    def cancel(self, coin, oid):
        self.cancel_calls.append((coin, oid))
        return {"status": "ok"}


class _FakeExecutable:
    def __init__(self, result):
        self._result = result

    def execute(self, **kwargs):
        return self._result


class FakeHttpResponse:
    def __init__(self, status=500, reason="error"):
        self.status = status
        self.reason = reason


class _RaisingExecutable:
    def execute(self, **kwargs):
        from googleapiclient.errors import HttpError

        raise HttpError(
            FakeHttpResponse(status=500, reason="Internal Error"),
            b'{"error": {"message": "boom"}}',
        )


class _FakeValuesResource:
    def __init__(self, data, calls, raise_on):
        self._data = data
        self._calls = calls
        self._raise_on = raise_on or set()

    def get(self, spreadsheetId, range, **kwargs):
        self._calls.append(("get", range))
        if "get" in self._raise_on:
            return _RaisingExecutable()
        return _FakeExecutable({"values": self._data.get(range, [])})

    def update(self, spreadsheetId, range, valueInputOption, body):
        self._calls.append(("update", range, body))
        if "update" in self._raise_on:
            return _RaisingExecutable()
        self._data[range] = body["values"]
        cells = sum(len(row) for row in body["values"])
        return _FakeExecutable({"updatedCells": cells})

    def batchUpdate(self, spreadsheetId, body):
        self._calls.append(("batchUpdate", body))
        if "batchUpdate" in self._raise_on:
            return _RaisingExecutable()
        total = 0
        for item in body["data"]:
            self._data[item["range"]] = item["values"]
            total += sum(len(row) for row in item["values"])
        return _FakeExecutable({"totalUpdatedCells": total})


class FakeSheets:
    """Stand-in for the `spreadsheets()` resource, backed by an in-memory range map."""

    def __init__(self, data=None, raise_on=None):
        self.data = data or {}
        self.calls = []
        self.raise_on = raise_on

    def values(self):
        return _FakeValuesResource(self.data, self.calls, self.raise_on)
