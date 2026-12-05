from collections.abc import Callable
from dataclasses import asdict
from datetime import UTC, date, datetime

import numpy as np
import pandas as pd

from yolo import logger
from yolo.domain import Order, direction_category
from yolo.hl_account import HLAccount
from yolo.store import Store
from yolo.util import print_full, utc_now

FILL_COLUMNS = [
    "coin",
    "px",
    "sz",
    "side",
    "time",
    "dir",
    "closedPnl",
    "crossed",
    "fee",
    "oid",
]
SUMMARY_COLUMNS = [
    "arrival_price",
    "side",
    "trade_val",
    "order_time",
    "order_size",
    "limit_price",
    "tif",
    "fill_time",
    "fill_price",
    "fill_size",
    "dir",
    "crossed",
    "pnl",
    "fee",
]


def state_key(kind: str, datestamp: str) -> str:
    return f"data/yolo_{kind}_{datestamp}.csv"


class Reporter:
    def __init__(
        self,
        hl: HLAccount,
        store: Store,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.hl = hl
        self.store = store
        self.clock = clock

    def datestamp(self) -> str:
        return self.clock().strftime("%Y-%m-%d")

    def get_historic_orders(self, target: date | datetime | str | None = None):
        """Orders placed on a given UTC date (a date, datetime or "%Y-%m-%d"; default today)."""
        if target is None:
            target_date = self.clock().date()
        elif isinstance(target, str):
            target_date = datetime.strptime(target, "%Y-%m-%d").date()
        elif isinstance(target, datetime):
            target_date = target.date()
        else:
            target_date = target

        orders = []
        for entry in self.hl.info.historical_orders(self.hl.address):
            raw = entry["order"]
            placed = datetime.fromtimestamp(raw["timestamp"] / 1000, UTC)
            if placed.date() != target_date:
                continue
            order = Order(
                oid=raw["oid"],
                coin=raw["coin"],
                side=raw["side"],
                size=raw["sz"],
                limit_price=raw["limitPx"],
                tif=raw["tif"],
                time=placed,
                status=entry["status"],
            )
            if order.size != "0.0" and order.status != "canceled":
                orders.append(order)
        return orders

    def get_recent_fills(self, start_time=None, end_time=None) -> pd.DataFrame:
        if start_time is None:
            start_time = self.clock().replace(hour=9, minute=0, second=0, microsecond=0)

        args = [self.hl.address, int(start_time.timestamp() * 1000)]
        if end_time is not None:
            args.append(int(end_time.timestamp() * 1000))
        fills = self.hl.info.user_fills_by_time(*args)

        fills_df = pd.DataFrame(fills, columns=FILL_COLUMNS).astype(
            {
                "coin": "str",
                "px": "float32",
                "sz": "float32",
                "side": "str",
                "time": "int",
                "dir": "str",
                "closedPnl": "float32",
                "crossed": "bool",
                "fee": "float32",
                "oid": "int",
            }
        )
        fills_df.set_index("oid", inplace=True)
        fills_df["time"] = pd.to_datetime(fills_df["time"], unit="ms")
        fills_df = fills_df.round({"closedPnl": 2})
        fills_df = fills_df.rename(
            columns={
                "px": "fill_price",
                "sz": "fill_size",
                "closedPnl": "pnl",
                "time": "fill_time",
            }
        )
        return fills_df.sort_values("fill_time")

    @staticmethod
    def build_orders_df(orders: list[Order]) -> pd.DataFrame:
        logger.info(f"Building orders dataframe for: {[x.oid for x in orders]}")
        orders_df = pd.DataFrame([asdict(x) for x in orders])
        orders_df["time"] = pd.to_datetime(orders_df["time"], unit="ms")
        orders_df.set_index("oid", inplace=True)
        orders_df.rename(
            columns={"size": "order_size", "time": "order_time"}, inplace=True
        )
        return orders_df.sort_values("order_time")

    def report(self, write_csv: bool = True) -> None:
        datestamp = self.datestamp()

        logger.info("Getting orders from history")
        orders_df = self.build_orders_df(self.get_historic_orders())
        logger.info("Orders")
        print_full(orders_df)

        fills_df = self.get_recent_fills()
        logger.info("Fills")
        print_full(fills_df)

        if write_csv:
            self.store.write_csv(orders_df, state_key("orders", datestamp))
            self.store.write_csv(fills_df, state_key("fills", datestamp))

    def report_stats(self, datestamp: str | None = None, write_csv: bool = True):
        datestamp = datestamp or self.datestamp()

        is_df = self.store.read_csv(
            state_key("initial_state", datestamp), index_col="coin"
        )
        is_df["side"] = is_df["trade"].map(direction_category)
        is_df["trade"] = abs(is_df["trade"])
        is_df["trade_val"] = abs(is_df["trade_val"])

        orders_df = self.store.read_csv(state_key("orders", datestamp))
        orders_df.set_index("oid", inplace=True)
        orders_df.rename(
            columns={"size": "order_size", "time": "order_time"}, inplace=True
        )

        fills_df = self.store.read_csv(state_key("fills", datestamp))
        fills_df.set_index("oid", inplace=True)
        fills_df.rename(
            columns={"size": "fill_size", "time": "fill_time"}, inplace=True
        )

        summ_df = orders_df.merge(fills_df, on=["oid", "coin", "side"], how="right")
        summ_df = summ_df.merge(is_df, on=["coin", "side"], how="left")
        summ_df.set_index("coin", inplace=True)
        summ_df = summ_df.drop(["position", "trade"], axis=1)
        summ_df = summ_df.replace(np.nan, "", regex=True)
        summ_df = summ_df.loc[:, SUMMARY_COLUMNS].sort_values("coin")

        logger.info("Summary")
        print_full(summ_df)

        if write_csv:
            self.store.write_csv(summ_df, state_key("summary", datestamp))
