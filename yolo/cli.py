import json
import logging
import sys
from datetime import datetime, timezone

import pandas as pd
from dotenv import load_dotenv

from yolo import logger
from yolo.model import Yolo, Order, direction_category
from yolo.util import print_full

LOG_DIR = "/Users/ageach/Documents/logs/yolo"

now = datetime.now(timezone.utc)
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
    handlers=[
        logging.FileHandler(f"{LOG_DIR}/yolo_{now.strftime('%Y-%m-%d')}.log"),
        logging.StreamHandler(sys.stdout),
    ],
)

load_dotenv()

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

def do_yolo():
    #yolo = Yolo()
    yolo = Yolo(ensure_update=False)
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


# def build_order_list_by_id(id_list: list[int]):
#     yolo = Yolo(ensure_update=False)
#     orders = []
#     for oid in id_list:
#         order_resp = yolo.hl_info.query_order_by_oid(yolo.hl_address, oid)
#         order_obj = order_resp["order"]["order"]
#         # order = Order(**order_obj)
#         order = Order(
#             oid=oid,
#             coin=order_obj["coin"],
#             side=order_obj["side"],
#             size=order_obj["sz"],
#             limit_price=order_obj["limitPx"],
#             tif=order_obj["tif"],
#             time=datetime.fromtimestamp(
#                 order_obj["timestamp"] / 1000, timezone.utc
#             ),
#         )
#         orders.append(order)
#     print(f"Orders by ID: {orders}")
#     return orders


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
    # do_report_stats(datestamp=datetime(2026, 1, 15).strftime("%Y-%m-%d"))
    # recent_fills()
    # recent_fills(
    #     start_time=datetime(2026, 1, 15, hour=9),
    #     end_time=datetime(2026, 1, 15, hour=12)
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
