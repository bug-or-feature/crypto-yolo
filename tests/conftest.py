import pytest

from yolo.model import Yolo


@pytest.fixture
def yolo_instance():
    yolo = Yolo(perform_init=False)
    yolo.hl_address = "0xTestAddress"
    yolo.size_map = {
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
    return yolo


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
        self.cancel_calls = []

    def order(self, coin, is_buy, size, limit_price, order_type):
        self.order_calls.append((coin, is_buy, size, limit_price, order_type))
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

    def execute(self):
        return self._result


class FakeHttpResponse:
    def __init__(self, status=500, reason="error"):
        self.status = status
        self.reason = reason


class _RaisingExecutable:
    def execute(self):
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

    def get(self, spreadsheetId, range):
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
