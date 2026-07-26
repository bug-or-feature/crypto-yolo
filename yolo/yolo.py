import datetime
import json
import logging
import os
import sys
import time
import traceback
from dataclasses import asdict, dataclass

import numpy as np
import pandas as pd
import requests
from dotenv import load_dotenv
from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from yolo.hl_utils import setup_hl

LOG_DIR = "/Users/ageach/Documents/logs/yolo"

now = datetime.datetime.now(datetime.UTC)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(f"{LOG_DIR}/yolo_{now.strftime('%Y-%m-%d')}.log"),
        logging.StreamHandler(sys.stdout),
    ],
)

ROW_MAP = {
    "ADA": 15,
    "BNB": 16,
    "BTC": 17,
    "DOGE": 18,
    "ETH": 19,
    "HYPE": 20,
    "SOL": 21,
    "TRX": 22,
    "XRP": 23,
    "ZEC": 24,
}

BASE = "https://api.robotwealth.com/v1/yolo/"
MAX_DECIMALS = 6
POSITION_ROW = "I"
# number of consecutive batches a coin can require a trade before we treat it
# as non-converging
MAX_CONSECUTIVE_ACTIVE_BATCHES = 5

mults = {
    "trade_buffer": 0.1,
    "momentum_multiplier": 1.10,
    "trend_multiplier": 1.10,
    "carry_multiplier": 0.80,
}

logger = logging.getLogger("yolo")
load_dotenv()


class OscillationDetected(Exception):
    # Raised when a coin has required a trade in too many consecutive batches
    def __init__(self, coin: str, history: list):
        self.coin = coin
        self.history = history
        super().__init__(
            f"Oscillation detected for {coin}: traded in {len(history)} "
            f"consecutive batches (recent sides: {history})"
        )


@dataclass
class Order:
    coin: str = ""
    size: float | None = None
    side: str | None = None
    limit_price: float = 0.0
    tif: str = "Alo"
    oid: str | None = None
    time: datetime = None
    status: str | None = None


class Yolo:
    def __init__(self, perform_init=True, ensure_update=True):

        logger.info("starting")

        self._session = requests.Session()
        self._session.headers.update({"User-Agent": "Mozilla/5.0"})

        if perform_init:
            # connect to google
            creds = service_account.Credentials.from_service_account_file(
                os.environ["GOOGLE_CREDENTIALS_FILE"]
            )
            self.google_service = build("sheets", "v4", credentials=creds)
            self.sheets = self.google_service.spreadsheets()

            # google sheet ID
            self.ss_id = os.environ["SPREADSHEET_ID"]

            # connect to HL
            self.hl_address, self.hl_info, self.hl_exchange = setup_hl(skip_ws=True)

            # create a map of roundings
            self.size_map = {}
            meta = self.hl_info.meta()
            for asset_info in meta["universe"]:
                self.size_map[asset_info["name"]] = asset_info["szDecimals"]

            if ensure_update:
                self.update_yth_balances()
                self.wait_for_yth_ready()

            # write out initial state of spreadsheet
            # TODO check initial state to make sure its not all zeros
            datestamp = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d")
            initial_state_df = pd.DataFrame.from_dict(
                self.get_yth_data(), orient="index"
            )
            initial_state_df.index.name = "coin"
            is_filename = f"data/yolo_initial_state_{datestamp}.csv"
            if not os.path.exists(is_filename):
                initial_state_df.to_csv(f"data/yolo_initial_state_{datestamp}.csv")

        # remember orders
        self.orders = []

        # track per-coin trade side and consecutive active-batch counts to
        # detect non-converging rebalances
        self.side_history: dict[str, list] = {}
        self.consecutive_active_batches: dict[str, int] = {}

    def shutdown(self):
        self.google_service.close()
        # self.hl_exchange.close()

    def get_hl_data(self):
        hl_data = {}
        user_state = self.hl_info.user_state(self.hl_address)
        hl_data.update(
            {
                pos["position"]["coin"]: pos["position"]
                for pos in user_state["assetPositions"]
            }
        )
        return hl_data

    def update_sheet_values(self, range_name, values):
        try:
            body = {"values": values}
            result = (
                self.sheets.values()
                .update(
                    spreadsheetId=self.ss_id,
                    range=range_name,
                    valueInputOption="USER_ENTERED",
                    body=body,
                )
                .execute()
            )
            logger.info(f"{range_name} {result.get('updatedCells')} cells updated.")
            return result
        except HttpError as error:
            logger.error(f"An error occurred: {error}")
            return error

    def update_yth_positions(self):
        logger.info("Updating positions in YTH spreadsheet")
        hl_data = self.get_hl_data()

        data = []
        for coin, coin_data in hl_data.items():
            if coin in ROW_MAP:
                row_num = ROW_MAP[coin]
                data.append(
                    {
                        "range": f"{POSITION_ROW}{row_num}",
                        "values": [[coin_data["szi"]]],
                    }
                )

        if not data:
            return

        try:
            body = {"valueInputOption": "USER_ENTERED", "data": data}
            result = (
                self.sheets.values()
                .batchUpdate(
                    spreadsheetId=self.ss_id,
                    body=body,
                )
                .execute()
            )
            logger.info(
                f"Updated {len(data)} position cells in one batch: "
                f"{result.get('totalUpdatedCells')} cells updated."
            )
        except HttpError as error:
            logger.error(f"An error occurred updating positions: {error}")

    def update_yth_position_for_coin(self, coin):
        logger.info(f"Updating position for {coin} in YTH spreadsheet")
        hl_data = self.get_hl_data()
        data = hl_data[coin]
        size = data["szi"]
        row_num = ROW_MAP[coin]
        self.update_sheet_values(f"{POSITION_ROW}{row_num}", [[size]])

    def get_yth_data(self):
        spreadsheet_data = {}
        cells = (
            self.sheets.values()
            .get(spreadsheetId=self.ss_id, range="Trades!A15:M24")
            .execute()
        )
        cell_values = cells.get("values", [])

        for row in cell_values:
            instrument = {
                "arrival_price": float(row[1]),
                "position": float(row[8].replace(",", "")),
                "trade": float(row[11]),
                "trade_val": float(row[12]),
            }
            name = row[0]
            if name in ROW_MAP:
                spreadsheet_data[name] = instrument
            else:
                logger.info(f"Unknown instrument: {name}")

        return spreadsheet_data

    @staticmethod
    def text_side(val):
        float_val = round(float(val), 4)
        if float_val == 0.0:
            return ""
        elif float_val > 0.0:
            return "B"
        else:
            return "A"

    def trigger_yth_refresh(self):
        logger.info("Triggering YTH refresh")
        self.update_sheet_values("Q1", [["FALSE"]])
        time.sleep(5)
        self.update_sheet_values("Q1", [["TRUE"]])
        time.sleep(60)

    def update_yth_balances(self):
        logger.info("Updating YTH balances")
        abstraction_state = self.hl_info.query_user_abstraction_state(self.hl_address)
        if abstraction_state == "unifiedAccount":
            balances = self.get_balances(self.hl_info.spot_user_state(self.hl_address))
            hl_balance = balances["USDC"]
        else:
            user_state = self.hl_info.user_state(self.hl_address)
            hl_balance = round(float(user_state["marginSummary"]["accountValue"]), 2)
        self.update_sheet_values("B3", [[hl_balance]])
        self.update_sheet_values("B4", [[hl_balance]])

    def get_balances(self, user_state):
        balances = {}
        for bal in user_state["balances"]:
            logger.info(f"{bal['coin']} balance: {bal['total']}")
            balances[bal["coin"]] = round(float(bal["total"]), 2)
        return balances

    @staticmethod
    def is_buy(side: str):
        return side == "B"

    def _mark_coin_converged(self, coin: str):
        self.consecutive_active_batches[coin] = 0

    def _mark_coin_traded_and_check_oscillation(self, coin: str, side: str):
        history = self.side_history.setdefault(coin, [])
        history.append(side)

        count = self.consecutive_active_batches.get(coin, 0) + 1
        self.consecutive_active_batches[coin] = count
        if count > MAX_CONSECUTIVE_ACTIVE_BATCHES:
            raise OscillationDetected(coin, history[-count:])

    def create_orders(self, order_map=None, skip=None, all_gtc=False):

        logger.info("Beginning limit order creation")

        if order_map is None:
            order_map = {}

        error_map = {}

        spreadsheet_data = self.get_yth_data()

        orders = set()
        while len(orders) < (len(ROW_MAP.keys()) - len(skip)):
            for coin in ROW_MAP:
                if coin in orders:
                    continue

                if coin in skip:
                    logger.info(f"Skipping {coin}")
                    continue

                instr_data = spreadsheet_data[coin]

                # skip trades less than $10
                # TODO handle corner case where price has moved since API weights generation,
                # and now the required trade is too small
                abs_trade_val = abs(float(instr_data["trade_val"]))
                if abs_trade_val > 10.0:
                    logger.info(f"Processing {coin}")
                else:
                    logger.info(
                        f"Trade value for {coin} is USD {abs_trade_val} (min 10.0), "
                        f"so skipping"
                    )
                    orders.add(coin)
                    self._mark_coin_converged(coin)
                    continue

                side = self.text_side(instr_data["trade_val"])

                size = round(abs(instr_data["trade"]), self.size_map[coin])
                logger.info(f"Rounding {coin} trade to {size}")

                # get mid price
                mids = self.hl_info.all_mids()
                raw_px = float(mids[coin])
                limit_price = round(
                    float(f"{raw_px:.5g}"), MAX_DECIMALS - self.size_map[coin]
                )

                # # more accurate trade value
                # acc_abs_trade_val = abs(raw_px * size)
                # logger.info(f"Accurately processing {coin}: {raw_px} * {size} = {acc_abs_trade_val}")
                # # skip trades less than $10
                #
                # if acc_abs_trade_val > 10.0:
                #     logger.info(f"Accurately processing {coin}")
                # else:
                #     logger.info(
                #         f"Accurate trade value for {coin} is USD {acc_abs_trade_val} (min 10.0), "
                #         f"so skipping")
                #     orders.add(coin)
                #     continue

                # Time in Force
                if all_gtc or (coin in error_map and error_map[coin] >= 3):
                    tif = "Gtc"
                else:
                    tif = "Alo"

                order = Order(
                    coin=coin, side=side, size=size, limit_price=limit_price, tif=tif
                )

                order_result = self.hl_exchange.order(
                    coin,
                    self.is_buy(side),
                    size,
                    limit_price,
                    {"limit": {"tif": tif}},
                )
                logger.info(f"Order result: {order_result}")

                # Query the order status by oid
                if order_result["status"] == "ok":
                    status = order_result["response"]["data"]["statuses"][0]
                    logger.info(f"status: {status}")
                    if "resting" in status:
                        oid = status["resting"]["oid"]
                        order_status = self.hl_info.query_order_by_oid(
                            self.hl_address, oid
                        )
                        logger.info(f"Order status: {order_status}")
                        orders.add(coin)
                        order_map[coin] = oid
                        self.set_time_for_order(order, order_status)
                        order.oid = oid
                        self.orders.append(order)
                        self._mark_coin_traded_and_check_oscillation(coin, side)
                        logger.info(f"Resting order status by oid: {order_status}")
                    if "filled" in status:
                        oid = status["filled"]["oid"]
                        order_status = self.hl_info.query_order_by_oid(
                            self.hl_address, oid
                        )
                        orders.add(coin)
                        order_map[coin] = oid
                        self.set_time_for_order(order, order_status)
                        order.oid = oid
                        self.orders.append(order)
                        self._mark_coin_traded_and_check_oscillation(coin, side)
                        logger.info(f"Filled order status by oid: {order_status}")
                    if "error" in status:
                        if coin in error_map:
                            error_map[coin] = error_map[coin] + 1
                        else:
                            error_map[coin] = 1

        logger.info("Creation of limit orders complete")
        logger.info(f"Orders set:\n{orders}")
        logger.info(f"ID map:\n{order_map}")
        logger.info(f"Error map:\n{error_map}")

        return order_map

    @staticmethod
    def set_time_for_order(order: Order, order_status: dict):
        try:
            ts_raw = order_status["order"]["statusTimestamp"]
            logger.info(f"Attempting to create timestamp from {ts_raw}")
            order.time = datetime.datetime.fromtimestamp(
                order_status["order"]["statusTimestamp"] / 1000, datetime.UTC
            )
        except Exception as e:
            logger.error(f"Error setting time for order: {e}, trying manually")
            order.time = datetime.datetime.now(datetime.UTC)

    def do_manual_order(self, coin="BTC", raw_size=0.0, side="B", tif="Alo"):

        # get mid price
        mids = self.hl_info.all_mids()
        raw_px = float(mids[coin])
        size = round(abs(raw_size), self.size_map[coin])
        limit_price = round(float(f"{raw_px:.5g}"), MAX_DECIMALS - self.size_map[coin])
        direction = "buy" if self.is_buy(side) else "sell"

        logger.info(f"Creating order to {direction} {size} of {coin} at {limit_price}")
        order_result = self.hl_exchange.order(
            coin,
            self.is_buy(side),
            size,
            limit_price,
            {"limit": {"tif": tif}},
        )
        logger.info(f"Order result: {order_result}")

        # Query the order status by oid
        if order_result["status"] == "ok":
            status = order_result["response"]["data"]["statuses"][0]
            logger.info(f"status: {status}")
            if "resting" in status:
                oid = status["resting"]["oid"]
                order_status = self.hl_info.query_order_by_oid(self.hl_address, oid)
                logger.info(f"Order: {oid=}, {order_status=}")
            if "error" in status:
                logger.info(f"Status: {status['error']}")

    def more_trades_to_be_done(self):
        rwapi = (
            self.sheets.values()
            .get(spreadsheetId=self.ss_id, range="Trades!M15:M24")
            .execute()
        )
        rwapi_values = rwapi.get("values", [])

        float_values = [float(x[0]) for x in rwapi_values]
        trades = [x for x in float_values if abs(x) > 10.0]
        result = len(trades) > 0

        return result

    def no_more_open_orders(self):
        return len(self.hl_info.open_orders(self.hl_address)) == 0

    def create_orders_batch(self, order_map=None, skip=None, all_gtc=False):

        if skip is None:
            skip = []
        logger.info(f"Creating order batch with all_gtc={all_gtc}")

        # order storage
        if order_map is None:
            order_map = {}

        try:
            # cancel any open orders
            open_orders = self.hl_info.open_orders(self.hl_address)
            if len(open_orders) > 0:
                logger.info(f"Cancelling {len(open_orders)} open orders")
                for open_order in open_orders:
                    logger.info(f"cancelling order {open_order}")
                    self.hl_exchange.cancel(open_order["coin"], open_order["oid"])
                logger.info("Cancelling done")

            # update YTH sheet with new positions
            self.update_yth_positions()

            # give the sheet a moment to recalculate formulas
            time.sleep(2)

            # updating YTH spreadsheet balances
            self.update_yth_balances()

            # create orders
            order_map = self.create_orders(order_map, skip=skip, all_gtc=all_gtc)

        except OscillationDetected as e:
            logger.critical(f"{e}")
            raise
        except Exception as e:
            logger.error(f"Error creating order batch: {e}")
            traceback.print_stack()

        # wait for fills
        # TODO only wait if any open orders
        if len(order_map) > 0:
            for num in range(5, 0, -1):
                logger.info(f"Waiting for fills... {num}")
                time.sleep(10)
                if self.no_more_open_orders():
                    break

        logger.info("Done")

    def do_yolo_orders(self, skip=None, max_batches=30):
        logger.info("Starting YOLO orders")

        count = 0
        try:
            while self.more_trades_to_be_done():
                if count >= max_batches:
                    logger.critical(
                        f"Reached max_batches={max_batches} without converging "
                        f"(more_trades_to_be_done() still True). Aborting instead of "
                        f"looping indefinitely (see incidents/zec_loop_2026-07-23)."
                    )
                    raise RuntimeError(
                        f"do_yolo_orders exceeded max_batches={max_batches}"
                    )
                do_all_gtc = count >= 2
                self.create_orders_batch(all_gtc=do_all_gtc, skip=skip)
                count += 1

            logger.info("YOLO orders done.")
        finally:
            # write out whatever reports we can
            if len(self.orders) > 0:
                try:
                    self.report()
                    self.report_stats()
                except Exception as report_exc:
                    logger.error(f"Failed to write reports on exit: {report_exc}")

    def wait_for_yth_ready(self):
        logger.info("Checking YOLO weights update timestamp")
        while self.waiting_for_api():
            logger.info("Waiting for YOLO Helper spreadsheet to be updated...")
            self.trigger_yth_refresh()

    def waiting_for_api(self):
        last_refresh = self.get_api_last_refresh()
        now = datetime.datetime.now(datetime.UTC)
        return last_refresh.date() != now.date()

    def get_api_last_refresh(self):
        rwapi = (
            self.sheets.values()
            .get(spreadsheetId=self.ss_id, range="Trades!Q2:Q5")
            .execute()
        )
        rwapi_values = rwapi.get("values", [])
        last_refresh = datetime.datetime.strptime(
            rwapi_values[0][0], "%Y-%m-%d"
        ).astimezone(datetime.UTC)
        return last_refresh

    def get_recent_fills(self, start_time=None, end_time=None):
        if start_time is None:
            start_time = datetime.datetime.now(tz=datetime.UTC).replace(
                hour=9, minute=0, second=0, microsecond=0
            )

        if end_time is None:
            fills = self.hl_info.user_fills_by_time(
                self.hl_address, int(start_time.timestamp() * 1000)
            )
        else:
            fills = self.hl_info.user_fills_by_time(
                self.hl_address,
                int(start_time.timestamp() * 1000),
                int(end_time.timestamp() * 1000),
            )

        cols = [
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
        fills_df = pd.DataFrame(fills, columns=cols)
        fills_df = fills_df.astype(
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
        if "id" in fills_df.columns:
            fills_df = fills_df.drop("id", axis=1)
        fills_df = fills_df.sort_values("fill_time")

        return fills_df

    def build_orders_df(self, orders: list):  # TODO
        """
           coin     size side   limit_price  tif   oid
        0   ADA  88.0000    B       0.66854  Alo  None
        1  AVAX   2.5700    A      20.71800  Alo  None
        2   BNB   0.0860    A    1118.70000  Alo  None
        3   BTC   0.0034    B  110850.00000  Alo  None
        """
        orders_by_oid = [x.oid for x in orders]
        logger.info(f"Building orders dataframe for: {orders_by_oid}")
        orders_df = pd.DataFrame([asdict(x) for x in orders])
        # logger.info("Printing full raw df:")
        # print_full(orders_df)
        orders_df["time"] = pd.to_datetime(orders_df["time"], unit="ms")
        orders_df.set_index("oid", inplace=True)
        if "id" in orders_df.columns:
            orders_df = orders_df.drop("id", axis=1)
        orders_df.rename(
            columns={"size": "order_size", "time": "order_time"}, inplace=True
        )
        orders_df.sort_values("order_time", inplace=True)

        return orders_df

    def report(self, write_csv=True):
        datestamp = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d")

        print("Getting orders from history")
        order_list = self.get_historic_orders()
        orders_df = self.build_orders_df(order_list)

        print("\nOrders")
        print_full(orders_df)

        fills_df = self.get_recent_fills()
        print("\nFills")
        print_full(fills_df)

        if write_csv:
            orders_df.to_csv(f"data/yolo_orders_{datestamp}.csv")
            fills_df.to_csv(f"data/yolo_fills_{datestamp}.csv")

    def report_stats(self, datestamp=None, write_csv=True):

        if datestamp is None:
            datestamp = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d")

        is_df = pd.read_csv(
            f"data/yolo_initial_state_{datestamp}.csv", index_col="coin"
        )
        is_df["side"] = is_df["trade"].map(direction_category)
        is_df["trade"] = abs(is_df["trade"])
        is_df["trade_val"] = abs(is_df["trade_val"])

        orders_df = pd.read_csv(f"data/yolo_orders_{datestamp}.csv")
        orders_df.set_index("oid", inplace=True)
        orders_df.rename(
            columns={"size": "order_size", "time": "order_time"}, inplace=True
        )

        fills_df = pd.read_csv(f"data/yolo_fills_{datestamp}.csv")
        fills_df.set_index("oid", inplace=True)
        fills_df.rename(
            columns={"size": "fill_size", "time": "fill_time"}, inplace=True
        )

        summ_df = orders_df.merge(fills_df, on=["oid", "coin", "side"], how="right")
        summ_df = summ_df.merge(is_df, on=["coin", "side"], how="left")
        summ_df.set_index("coin", inplace=True)
        summ_df = summ_df.drop(["position", "trade"], axis=1)
        summ_df = summ_df.replace(np.nan, "", regex=True)
        summ_df = summ_df.loc[
            :,
            [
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
            ],
        ]
        # sort by coin
        summ_df = summ_df.sort_values("coin")

        print("\nSummary")
        print_full(summ_df)

        if write_csv:
            summ_df.to_csv(f"data/yolo_summary_{datestamp}.csv")

    def build_weights_df(
        self, date: datetime | None = None, hl_balance: float | None = None
    ) -> pd.DataFrame:
        # load history
        history_df = pd.read_parquet("data_api/history.parquet", engine="pyarrow")
        # filter by date
        if date is None:
            date = datetime.datetime.now(datetime.UTC)
            date = date.replace(hour=0, minute=0, second=0, microsecond=0)
        weights_df = history_df.loc[date.strftime("%Y-%m-%d") :]
        weights_df = weights_df.droplevel(level=0)

        weights_df = weights_df.loc[
            :, ["price", "momentum", "trend", "carry", "vol", "combo"]
        ]

        weights_df["uct_weight"] = (
            (weights_df["momentum"] * mults["momentum_multiplier"])
            + (weights_df["trend"] * mults["trend_multiplier"])
            + (weights_df["carry"] * mults["carry_multiplier"])
        ) / 3

        weights_df["abs_comb_weight"] = abs(weights_df["uct_weight"])
        weights_df["vol_scaled_weight"] = (
            weights_df["uct_weight"] / weights_df["vol"]
        ).clip(-0.25, 0.25)
        weights_df["abs_vol_scaled_weight"] = abs(weights_df["vol_scaled_weight"])

        sum_abs_vol_scaled_weight = sum(weights_df["abs_vol_scaled_weight"])

        if sum_abs_vol_scaled_weight > 1:
            weights_df["vst_weight"] = (
                weights_df["vol_scaled_weight"] / sum_abs_vol_scaled_weight
            )
        else:
            weights_df["vst_weight"] = weights_df["vol_scaled_weight"]

        weights_df["curr_pos"] = 0.0

        hl_data = self.get_hl_data()
        for coin, data in hl_data.items():
            size = data["szi"]
            weights_df.at[f"{coin}USDT", "curr_pos"] = float(size)

        weights_df["curr_pos_val"] = weights_df["price"] * weights_df["curr_pos"]

        user_state = self.hl_info.user_state(self.hl_address)
        if hl_balance is None:
            hl_balance = round(float(user_state["marginSummary"]["accountValue"]), 2)

        weights_df["curr_weight"] = (
            weights_df["curr_pos"] * weights_df["price"]
        ) / hl_balance

        for val in weights_df.index:
            price = weights_df.loc[val, "price"]
            curr_weight = weights_df.loc[val, "curr_weight"]
            vst_weight = weights_df.loc[val, "vst_weight"]
            if price == 0:
                trade = 0.0
            elif curr_weight == 0.0:
                trade = (vst_weight * hl_balance) / price
            elif abs(curr_weight - vst_weight) < mults["trade_buffer"] * abs(
                vst_weight
            ):
                trade = 0.0
            else:
                trade = (vst_weight - curr_weight) * hl_balance / price
            weights_df.at[val, "trade"] = trade

        weights_df["trade_val"] = weights_df["trade"] * weights_df["price"]
        weights_df["post_trade_pos"] = weights_df["curr_pos"] + weights_df["trade"]
        weights_df["post_trade_pos_val"] = (
            weights_df["post_trade_pos"] * weights_df["price"]
        )
        weights_df["post_trade_weight"] = weights_df["post_trade_pos_val"] / hl_balance

        weights_df = weights_df.round(
            {
                "price": 2,
                "momentum": 3,
                "trend": 3,
                "carry": 3,
                "vol": 3,
                "uct_weight": 3,
                "vst_weight": 3,
                "curr_pos": 5,
                "curr_pos_val": 2,
                "curr_weight": 3,
                "trade": 4,
                "trade_val": 2,
                "post_trade_pos": 5,
                "post_trade_pos_val": 2,
                "post_trade_weight": 3,
            }
        )

        print_full(
            weights_df[
                [
                    "price",
                    "momentum",
                    "trend",
                    "carry",
                    "vol",
                    "uct_weight",
                    "vst_weight",
                    "curr_pos",
                    "curr_pos_val",
                    "curr_weight",
                    "trade",
                    "trade_val",
                    "post_trade_pos",
                    "post_trade_pos_val",
                    "post_trade_weight",
                ]
            ]
        )

        return weights_df

    def save_api_data(self, endpoint):
        datestamp = datetime.datetime.now(datetime.UTC).strftime("%Y-%m-%d")
        url = f"{BASE}{endpoint}?api_key={os.environ['RW_API_KEY']}&days=1"
        resp = self._session.get(url)
        json_dict = json.loads(resp.text)
        with open(f"data_api/{endpoint}_{datestamp}.json", "w", encoding="utf-8") as f:
            json.dump(json_dict["data"], f, ensure_ascii=False, indent=2)
        # return json_dict

    def get_latest_historical(self, days) -> pd.DataFrame:
        url = f"{BASE}historical?api_key={os.environ['RW_API_KEY']}&days={days}"
        resp = self._session.get(url)
        json_dict = json.loads(resp.text)
        weights_df = pd.DataFrame.from_dict(json_dict["data"])
        weights_df.rename(
            columns={
                "arrival_price": "price",
                "carry_megafactor": "carry",
                "combo_weight": "combo",
                "ewma_volatility": "vol",
                "momentum_megafactor": "momentum",
                "trend_megafactor": "trend",
            },
            inplace=True,
        )
        weights_df.set_index(["date", "ticker"], inplace=True)
        weights_df = weights_df.round(
            {
                "price": 2,
                "momentum": 3,
                "trend": 3,
                "carry": 3,
                "combo": 3,
                "vol": 3,
            }
        )
        return weights_df

    def update_history(self):
        history_df = pd.read_parquet("data_api/history.parquet", engine="pyarrow")
        latest = self.get_latest_historical(days=1)
        try:
            history_df = pd.concat([history_df, latest], axis=0, verify_integrity=True)
            history_df.to_parquet(
                "data_api/history.parquet", engine="pyarrow", index=True
            )
        except ValueError:
            logger.error(
                "Problem concatenating - likely already added. Not updating history file"
            )

    def get_historic_orders(self, date=None):
        """Return a list of orders for a given date.
        Args:
            date: A datetime.date, datetime.datetime, or "%Y-%m-%d" string.
                Defaults to today.
        """
        if date is None:
            target_date = datetime.datetime.now(datetime.UTC).date()
        elif isinstance(date, str):
            target_date = datetime.datetime.strptime(date, "%Y-%m-%d").astimezone(
                datetime.UTC
            )
        elif isinstance(date, datetime.datetime):
            target_date = date.date()
        else:
            target_date = date

        historic_orders = self.hl_info.historical_orders(self.hl_address)

        # oids = [
        #     entry["order"]["oid"]
        #     for entry in historic_orders
        #     if datetime.datetime.fromtimestamp(
        #         entry["order"]["timestamp"] / 1000).date() == target_date
        # ]

        orders_for_date = [
            entry
            for entry in historic_orders
            if datetime.datetime.fromtimestamp(
                entry["order"]["timestamp"] / 1000, datetime.UTC
            ).date()
            == target_date
        ]

        orders = []
        for order_obj in orders_for_date:
            order = Order(
                oid=int(order_obj["order"]["oid"]),
                coin=order_obj["order"]["coin"],
                side=order_obj["order"]["side"],
                size=order_obj["order"]["sz"],
                # size=order_obj['origSz'],
                limit_price=order_obj["order"]["limitPx"],
                tif=order_obj["order"]["tif"],
                time=datetime.datetime.fromtimestamp(
                    order_obj["order"]["timestamp"] / 1000, datetime.UTC
                ),
                status=order_obj["status"],
            )
            if order.size != "0.0" and order.status != "canceled":
                orders.append(order)

        return orders


def print_full(x):
    pd.set_option("display.max_rows", None)
    pd.set_option("display.max_columns", None)
    pd.set_option("display.width", 2000)
    pd.set_option("display.max_colwidth", None)
    logger.info(f"\n{x}")
    pd.reset_option("display.max_rows")
    pd.reset_option("display.max_columns")
    pd.reset_option("display.width")
    pd.reset_option("display.float_format")
    pd.reset_option("display.max_colwidth")


def manual_order(coin="BTC", size=0.0001, side="B", tif="Alo"):
    yolo = Yolo()
    yolo.do_manual_order(coin=coin, raw_size=size, side=side, tif=tif)


def update_sheet_positions():
    yolo = Yolo()
    yolo.update_yth_balances()
    yolo.update_yth_positions()


def update_sheet_position_for_coin(coin):
    yolo = Yolo(ensure_update=False)
    yolo.update_yth_position_for_coin(coin)


def pre_report():
    yolo = Yolo(ensure_update=False)
    df = pd.DataFrame.from_dict(yolo.get_yth_data(), orient="index")
    # df["side"] = df.where(df['trade'] < 0.0, 'B', 'A')
    df["side"] = df["trade"].map(direction_category)
    df["trade"] = abs(df["trade"])
    df["trade_val"] = abs(df["trade_val"])
    print_full(df)
    yolo.shutdown()


def direction_category(value):
    if value > 0.0:
        return "B"
    elif value < 0.0:
        return "A"
    else:
        return ""


def do_yolo():
    yolo = Yolo(ensure_update=True)
    yolo.do_yolo_orders()
    # yolo.do_yolo_orders(skip=["DOGE"])
    # yolo.do_yolo_orders(skip=["ADA","AVAX", "BNB", "BTC", "DOGE", "ETH", "LINK", "SOL", "TRX", "XRP"])
    yolo.shutdown()


def do_balances():
    yolo = Yolo()
    yolo.shutdown()


def recent_fills(start_time=None, end_time=None):
    yolo = Yolo(ensure_update=False)
    df = yolo.get_recent_fills(start_time=start_time, end_time=end_time)
    print_full(df)
    df.to_csv("data/yolo_fills_TEST.csv")
    yolo.shutdown()


def order_status_by_oid(oid):
    yolo = Yolo(ensure_update=False)
    order_status = yolo.hl_info.query_order_by_oid(yolo.hl_address, oid)
    logger.info(f"order_status for {oid}: {order_status}")
    yolo.shutdown()


def test_build_df_from_orders():
    yolo = Yolo(ensure_update=False)
    orders = []
    orders.append(
        Order(coin="ADA", side="B", size=88.0, limit_price=0.66854, tif="Alo", oid="1")
    )
    orders.append(
        Order(coin="AVAX", size=2.57, side="A", limit_price=20.718, tif="Alo", oid="2")
    )
    orders.append(
        Order(coin="BNB", size=0.086, side="A", limit_price=1118.7, tif="Alo", oid="3")
    )
    orders.append(
        Order(
            coin="BTC", size=0.0034, side="B", limit_price=110850.0, tif="Alo", oid="4"
        )
    )
    df = yolo.build_orders_df(orders)
    print_full(df)
    # df.to_csv(f"data/yolo_orders_TEST.csv")


def do_reports():
    yolo = Yolo(ensure_update=False)
    yolo.report(write_csv=True)
    yolo.shutdown()


def do_report_stats(datestamp=None):
    yolo = Yolo(ensure_update=False)
    yolo.report_stats(datestamp=datestamp, write_csv=True)
    yolo.shutdown()
    yolo.shutdown()


def test_initial_state():
    yolo = Yolo(ensure_update=False)
    initial_state_df = pd.DataFrame.from_dict(yolo.initial_state, orient="index")
    initial_state_df.index.name = "coin"
    print("Initial state")
    print_full(initial_state_df)
    # initial_state_df.to_csv(f"data/yolo_initial_state_TEST.csv")


def build_order_list_by_id(id_list: list[int]):
    yolo = Yolo(ensure_update=False)
    orders = []
    for oid in id_list:
        order_resp = yolo.hl_info.query_order_by_oid(yolo.hl_address, oid)
        order_obj = order_resp["order"]["order"]
        # order = Order(**order_obj)
        order = Order(
            oid=int(oid),
            coin=order_obj["coin"],
            side=order_obj["side"],
            size=order_obj["sz"],
            limit_price=order_obj["limitPx"],
            tif=order_obj["tif"],
            time=datetime.datetime.fromtimestamp(
                order_obj["timestamp"] / 1000, datetime.UTC
            ),
        )
        orders.append(order)
    print(f"Orders by ID: {orders}")
    return orders


def save_api_files():
    yolo = Yolo(perform_init=False)
    yolo.save_api_data("weights")
    yolo.save_api_data("volatilities")
    yolo.save_api_data("historical")


def check_historical_date():
    yolo = Yolo(perform_init=False)
    hist = yolo.save_api_data("historical")
    print(hist["data"][0]["date"])


def check_weights_df(hl_balance: float | None = None):
    yolo = Yolo(ensure_update=False)
    # yolo = Yolo(perform_init=False)
    yolo.build_weights_df(hl_balance=hl_balance)


def write_yolo_history():
    history = {}
    with open("data_api/historical_2026-02-14.json") as file:
        history = json.load(file)
    history_df = pd.DataFrame.from_dict(history)
    history_df.set_index(["date", "ticker"], inplace=True)
    history_df.rename(
        columns={
            "arrival_price": "price",
            "carry_megafactor": "carry",
            "combo_weight": "combo",
            "ewma_volatility": "vol",
            "momentum_megafactor": "momentum",
            "trend_megafactor": "trend",
        },
        inplace=True,
    )
    history_df = history_df.round(
        {
            "price": 2,
            "momentum": 3,
            "trend": 3,
            "carry": 3,
            "combo": 3,
            "vol": 3,
        }
    )
    history_df = history_df.loc[
        :, ["price", "momentum", "trend", "carry", "vol", "combo"]
    ]
    history_df = history_df.sort_values(["date", "ticker"])
    history_df.to_parquet("data_api/history.parquet", engine="pyarrow", index=True)
    # print_full(history_df.head(20))
    # print_full(history_df.tail(20))


def read_yolo_history():
    history_df = pd.read_parquet("data_api/history.parquet", engine="pyarrow")
    print_full(history_df.head(20))
    print_full(history_df.tail(20))


def update_yolo_history():
    yolo = Yolo(perform_init=False)
    yolo.update_history()


def get_historic():
    yolo = Yolo(ensure_update=False)
    historic_orders = yolo.get_historic_orders()
    print(historic_orders)


# def read_spreadsheet():
#     yolo = Yolo(ensure_update=False)


if __name__ == "__main__":
    # manual_order(coin="BTC", size=0.0019, side="B")
    # manual_order(coin="ADA", size=55.0, side="B", tif="Gtc")
    # update_sheet_positions()
    # update_sheet_position_for_coin("SOL")
    # do_balances()
    do_yolo()
    # do_reports()
    # do_report_stats()
    # do_report_stats(datestamp=datetime.datetime(2026, 1, 15).strftime("%Y-%m-%d"))
    # recent_fills()
    # recent_fills(
    #     start_time=datetime.datetime(2026, 1, 15, hour=9),
    #     end_time=datetime.datetime(2026, 1, 15, hour=12)
    # )
    # test_build_df_from_orders()
    # pre_report()
    # test_report_stats()
    # test_initial_state()
    # test_build_df_from_orders()
    # order_status_by_oid(238394154478)
    # build_order_list_by_id([256653814187])
    # check_weights_df()
    # check_weights_df(hl_balance=5000.00)
    # save_api_files()
    # write_yolo_history()
    # read_yolo_history()
    # update_yolo_history()
    # check_historical_date()
    # get_historic()
