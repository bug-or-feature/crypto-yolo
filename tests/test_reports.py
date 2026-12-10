from datetime import UTC, datetime

import pandas as pd

from tests.conftest import FakeHLInfo
from yolo import daily_files
from yolo.store import Store


def _ts_ms(dt: datetime) -> int:
    return int(dt.timestamp() * 1000)


class TestGetHistoricOrders:
    def test_filters_by_date_status_and_zero_size(self, yolo_instance):
        in_date_resting = {
            "order": {
                "oid": 1,
                "coin": "BTC",
                "side": "B",
                "sz": "1.5",
                "limitPx": "60000",
                "tif": "Alo",
                "timestamp": _ts_ms(datetime(2026, 8, 1, 12, 0, tzinfo=UTC)),
                "cloid": "0x594f4c4f000000000000000000000001",
            },
            "status": "resting",
        }
        in_date_canceled = {
            "order": {
                "oid": 2,
                "coin": "ETH",
                "side": "A",
                "sz": "1.0",
                "limitPx": "3000",
                "tif": "Alo",
                "timestamp": _ts_ms(datetime(2026, 8, 1, 13, 0, tzinfo=UTC)),
            },
            "status": "canceled",
        }
        in_date_zero_size = {
            "order": {
                "oid": 3,
                "coin": "SOL",
                "side": "B",
                "sz": "0.0",
                "limitPx": "150",
                "tif": "Alo",
                "timestamp": _ts_ms(datetime(2026, 8, 1, 14, 0, tzinfo=UTC)),
            },
            "status": "filled",
        }
        out_of_date = {
            "order": {
                "oid": 4,
                "coin": "XRP",
                "side": "B",
                "sz": "10",
                "limitPx": "1",
                "tif": "Alo",
                "timestamp": _ts_ms(datetime(2026, 8, 2, 9, 0, tzinfo=UTC)),
            },
            "status": "resting",
        }

        yolo_instance.hl.info = FakeHLInfo(
            historical_orders_result=[
                in_date_resting,
                in_date_canceled,
                in_date_zero_size,
                out_of_date,
            ]
        )

        orders = yolo_instance.reporter.get_historic_orders("2026-08-01")

        assert len(orders) == 1
        assert orders[0].coin == "BTC"
        assert orders[0].oid == 1
        assert orders[0].cloid == "0x594f4c4f000000000000000000000001"

    def test_accepts_datetime_as_well_as_string(self, yolo_instance):
        in_date = {
            "order": {
                "oid": 1,
                "coin": "BTC",
                "side": "B",
                "sz": "1.5",
                "limitPx": "60000",
                "tif": "Alo",
                "timestamp": _ts_ms(datetime(2026, 8, 1, 12, 0, tzinfo=UTC)),
            },
            "status": "resting",
        }
        yolo_instance.hl.info = FakeHLInfo(historical_orders_result=[in_date])

        orders = yolo_instance.reporter.get_historic_orders(
            datetime(2026, 8, 1, tzinfo=UTC)
        )

        assert len(orders) == 1
        assert orders[0].oid == 1


class TestReport:
    def test_writes_orders_and_fills_csvs(self, yolo_instance, monkeypatch, tmp_path):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "data").mkdir()

        today = datetime.now(UTC)
        order_time = today.replace(hour=10, minute=0, second=0, microsecond=0)

        historic_order = {
            "order": {
                "oid": 1,
                "coin": "BTC",
                "side": "B",
                "sz": "0.005",
                "limitPx": "60000",
                "tif": "Alo",
                "timestamp": _ts_ms(order_time),
            },
            "status": "resting",
        }
        fill = {
            "coin": "BTC",
            "px": "60005",
            "sz": "0.005",
            "side": "B",
            "time": _ts_ms(order_time.replace(hour=10, minute=5)),
            "dir": "Open Long",
            "closedPnl": "0.0",
            "crossed": False,
            "fee": "0.03",
            "oid": 1,
        }

        yolo_instance.hl.info = FakeHLInfo(
            historical_orders_result=[historic_order], user_fills_result=[fill]
        )

        yolo_instance.reporter.report(write_csv=True)

        datestamp = today.strftime("%Y-%m-%d")
        assert not list((tmp_path / "data").glob("yolo_orders_*.csv"))
        orders_df = pd.read_csv(tmp_path / "data" / "yolo_orders.csv")
        assert orders_df.loc[0, "date"] == datestamp
        assert orders_df.loc[0, "coin"] == "BTC"
        assert orders_df.loc[0, "order_size"] == 0.005

        fills_df = pd.read_csv(tmp_path / "data" / "yolo_fills.csv")
        assert fills_df.loc[0, "date"] == datestamp
        assert fills_df.loc[0, "coin"] == "BTC"
        assert fills_df.loc[0, "fill_price"] == 60005.0

    def test_rerunning_the_report_replaces_the_days_rows(
        self, yolo_instance, monkeypatch, tmp_path
    ):
        monkeypatch.chdir(tmp_path)
        yolo_instance.hl.info = FakeHLInfo(
            historical_orders_result=[
                {
                    "order": {
                        "oid": 1,
                        "coin": "BTC",
                        "side": "B",
                        "sz": "0.005",
                        "limitPx": "60000",
                        "tif": "Alo",
                        "timestamp": _ts_ms(yolo_instance.reporter.clock()),
                    },
                    "status": "resting",
                }
            ]
        )

        yolo_instance.reporter.report(write_csv=True)
        yolo_instance.reporter.report(write_csv=True)

        assert len(pd.read_csv(tmp_path / "data" / "yolo_orders.csv")) == 1


class TestReportStats:
    def test_merges_initial_state_orders_and_fills(
        self, yolo_instance, monkeypatch, tmp_path
    ):
        monkeypatch.chdir(tmp_path)
        (tmp_path / "data").mkdir()
        datestamp = "2026-08-01"

        initial_state_df = pd.DataFrame(
            {
                "coin": ["BTC"],
                "arrival_price": [60000.0],
                "position": [0.0],
                "trade": [0.005],
                "trade_val": [300.0],
            }
        ).set_index("coin")
        store = Store(".")
        daily_files.write_day(store, "initial_state", initial_state_df, datestamp)

        orders_df = pd.DataFrame(
            {
                "oid": [1],
                "coin": ["BTC"],
                "side": ["B"],
                "order_size": [0.005],
                "limit_price": [60000.0],
                "tif": ["Alo"],
                "status": ["resting"],
                "order_time": ["2026-08-01T10:00:00+00:00"],
            }
        ).set_index("oid")
        daily_files.write_day(store, "orders", orders_df, datestamp)

        fills_df = pd.DataFrame(
            {
                "oid": [1],
                "coin": ["BTC"],
                "side": ["B"],
                "fill_price": [60005.0],
                "fill_size": [0.005],
                "dir": ["Open Long"],
                "pnl": [0.0],
                "crossed": [False],
                "fee": [0.03],
                "fill_time": ["2026-08-01T10:05:00+00:00"],
            }
        ).set_index("oid")
        daily_files.write_day(store, "fills", fills_df, datestamp)

        yolo_instance.reporter.report_stats(datestamp=datestamp, write_csv=True)

        summary_df = daily_files.read_day(store, "summary", datestamp)
        row = summary_df.loc["BTC"]
        assert row["side"] == "B"
        assert row["arrival_price"] == 60000.0
        assert row["trade_val"] == 300.0
        assert row["fill_price"] == 60005.0
        assert row["order_size"] == 0.005
