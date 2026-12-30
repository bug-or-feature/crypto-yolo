import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from yolo import logger
from yolo.domain import ROW_MAP, Trades
from yolo.freshness import wait_until_fresh
from yolo.hl_account import HLAccount
from yolo.util import utc_now

try:
    from googleapiclient.errors import HttpError
except ImportError:  # the 'sheets' extra is not installed

    class HttpError(Exception):  # type: ignore[no-redef]
        pass


POSITION_ROW = "I"


class SheetWeights:
    """Weight source backed by the YOLO Trading Helper (YTH) Google Sheet."""

    def __init__(
        self,
        sheets: Any,
        ss_id: str,
        hl: HLAccount,
        ensure_update: bool = True,
        clock: Callable[[], datetime] = utc_now,
        on_close: Callable[[], None] | None = None,
        max_refresh_attempts: int = 5,
        refresh_wait_seconds: float = 60,
    ):
        self.sheets = sheets
        self.ss_id = ss_id
        self.hl = hl
        self.ensure_update = ensure_update
        self.clock = clock
        self._on_close = on_close
        self.max_refresh_attempts = max_refresh_attempts
        self.refresh_wait_seconds = refresh_wait_seconds

    def prepare(self) -> None:
        self.update_balances(self.hl.balance())
        if self.ensure_update:
            self.wait_for_ready()

    def sync(self) -> None:
        self.update_positions()
        # give the sheet a moment to recalculate formulas
        time.sleep(2)
        self.update_balances(self.hl.balance())

    def close(self) -> None:
        if self._on_close:
            self._on_close()

    def update_values(self, range_name, values):
        try:
            result = (
                self.sheets.values()
                .update(
                    spreadsheetId=self.ss_id,
                    range=range_name,
                    valueInputOption="USER_ENTERED",
                    body={"values": values},
                )
                .execute(num_retries=5)
            )
            logger.info(f"{range_name} {result.get('updatedCells')} cells updated.")
            return result
        except HttpError as error:
            logger.error(f"Sheet write to {range_name} failed: {error}")
            raise

    def update_positions(self):
        logger.info("Updating positions in YTH spreadsheet")
        # HL omits flat coins, so write 0 for them or the sheet keeps a stale size
        positions = self.hl.positions()
        data = [
            {
                "range": f"{POSITION_ROW}{row}",
                "values": [[positions[coin]["szi"] if coin in positions else "0"]],
            }
            for coin, row in ROW_MAP.items()
        ]

        try:
            result = (
                self.sheets.values()
                .batchUpdate(
                    spreadsheetId=self.ss_id,
                    body={"valueInputOption": "USER_ENTERED", "data": data},
                )
                .execute()
            )
            logger.info(
                f"Updated {len(data)} position cells in one batch: "
                f"{result.get('totalUpdatedCells')} cells updated."
            )
        except HttpError as error:
            logger.error(f"Sheet position update failed: {error}")
            raise

    def update_position_for_coin(self, coin):
        logger.info(f"Updating position for {coin} in YTH spreadsheet")
        size = self.hl.positions().get(coin, {}).get("szi", "0")
        self.update_values(f"{POSITION_ROW}{ROW_MAP[coin]}", [[size]])

    def update_balances(self, hl_balance: float):
        logger.info("Updating YTH balances")
        self.update_values("B3", [[hl_balance]])
        self.update_values("B4", [[hl_balance]])

    def get_trades(self) -> Trades:
        cells = (
            self.sheets.values()
            .get(
                spreadsheetId=self.ss_id,
                range="Trades!A15:M24",
                valueRenderOption="UNFORMATTED_VALUE",
            )
            .execute()
        )
        data = {}
        for row in cells.get("values", []):
            name = row[0]
            if name not in ROW_MAP:
                logger.info(f"Unknown instrument: {name}")
                continue
            data[name] = {
                "arrival_price": float(row[1]),
                "position": float(row[8]),
                "trade": float(row[11]),
                "trade_val": float(row[12]),
            }
            if row[7] != "":
                data[name]["target_weight"] = float(row[7])
        return data

    def more_trades_to_be_done(self, min_trade_usd: float) -> bool:
        cells = (
            self.sheets.values()
            .get(spreadsheetId=self.ss_id, range="Trades!M15:M24")
            .execute()
        )
        trade_vals = [float(x[0]) for x in cells.get("values", [])]
        more = any(abs(v) > min_trade_usd for v in trade_vals)
        logger.info(f"Sheet trade values {trade_vals}: more trades to do = {more}")
        return more

    def trigger_refresh(self):
        logger.info("Triggering YTH refresh")
        self.update_values("Q1", [["FALSE"]])
        time.sleep(5)
        self.update_values("Q1", [["TRUE"]])

    def get_last_refresh(self) -> datetime:
        cells = (
            self.sheets.values()
            .get(spreadsheetId=self.ss_id, range="Trades!Q2:Q5")
            .execute()
        )
        raw = cells.get("values", [])[0][0]
        return datetime.strptime(raw, "%Y-%m-%d").replace(tzinfo=self.clock().tzinfo)

    def waiting_for_api(self) -> bool:
        return self.get_last_refresh().date() != self.clock().date()

    def wait_for_ready(self):
        logger.info("Checking YOLO weights update timestamp")
        wait_until_fresh(
            lambda: not self.waiting_for_api(),
            self.trigger_refresh,
            what="Sheet weights",
            attempts=self.max_refresh_attempts,
            wait_seconds=self.refresh_wait_seconds,
            status=lambda: (
                f"last refreshed {self.get_last_refresh().date()}, "
                f"today is {self.clock().date()}"
            ),
        )
