import time
import datetime
import logging
import polars as pl

from google.oauth2 import service_account
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

from hyperliquid.utils import constants
from hl_utils import setup_hl
from hyperliquid.utils.types import (
    AllMidsMsg, UserFillsMsg, UserEventsMsg
)
from dotenv import dotenv_values

ROW_MAP = dict(
    ADA=15,
    AVAX=16,
    BNB=17,
    BTC=18,
    DOGE=19,
    ETH=20,
    LINK=21,
    SOL=22,
    TRX=23,
    XRP=24,
)

BASE = "https://api.robotwealth.com/v1"
MAX_DECIMALS = 6
POSITION_ROW ="I"

logger = logging.getLogger("yolo")

class Yolo:
    def __init__(self, ensure_update=True):

        logger.info("starting")

        config = dotenv_values(".env")
        self.ss_id = config["SPREADSHEET_ID"]

        # connect to google
        creds = service_account.Credentials.from_service_account_file(
            'strong-matrix-462911-g5-203c1a853308.json'
        )
        google_service = build('sheets', 'v4', credentials=creds)
        self.sheets = google_service.spreadsheets()

        # connect to HL
        self.hl_address, self.hl_info, self.hl_exchange = setup_hl(
            constants.MAINNET_API_URL
        )

        self.mids_ready = False

        # create a map of roundings
        self.size_map = dict()
        meta = self.hl_info.meta()
        for asset_info in meta["universe"]:
            self.size_map[asset_info["name"]] = asset_info["szDecimals"]

        self.trades = self.get_yth_data()

        self.start_subscriptions()

        if ensure_update:
            self.update_yth_balances()
            self.wait_for_ss_ready()

    def __del__(self):
        # self.end_subscriptions()
        pass


    def start_subscriptions(self):
        # subscribe to ws updates
        self.hl_info.subscribe({"type": "allMids"}, self.handle_mids)
        self.hl_info.subscribe(
            {"type": "userFills", "user": self.hl_address}, self.handle_fills
        )
        self.hl_info.subscribe(
            {"type": "orderUpdates", "user": self.hl_address}, self.handle_user_updates
        )

        while not self.mids_ready:
            logger.info("Waiting for mid prices...")
            time.sleep(1)

    def end_subscriptions(self):
        logger.info("Disconnecting HL")
        self.hl_info.disconnect_websocket()
        logger.info("end")

    def handle_mids(self, msg: AllMidsMsg):
        mids = msg["data"]["mids"]
        # {'ADA': '0.81382', 'AI': '0.12555', 'AI16Z': '0.14853', 'AIXBT': '0.14558', 'ALGO': '0.264355', 'ALT': '0.034063', 'ANIME': '0.018932', 'APE': '0.65444', 'APT': '4.734', 'AR': '7.5877', 'ARB': '0.44189', 'ARK': '0.46999', 'ATOM': '4.7076', 'AVAX': '23.832', 'BABY': '0.056038', 'BADGER': '0.88823', 'BANANA': '28.696', 'BCH': '559.305', 'BERA': '2.18505', 'BIGTIME': '0.062599', 'BIO': '0.062187', 'BLAST': '0.002818', 'BLUR': '0.10312', 'BLZ': '0.070043', 'BNB': '771.26', 'BNT': '0.38287', 'BOME': '0.002068', 'BRETT': '0.055665', 'BSV': '29.04', 'BTC': '116730.5', 'CAKE': '2.669', 'CANTO': '0.066', 'CATI': '0.082821', 'CELO': '0.354745', 'CFX': '0.186375', 'CHILLGUY': '0.068462', 'COMP': '48.763', 'CRV': '1.07105', 'CYBER': '1.0415', 'DOGE': '0.23241', 'DOOD': '0.003966', 'DOT': '4.04955', 'DYDX': '0.62745', 'DYM': '0.27965', 'EIGEN': '1.373', 'ENA': '0.578185', 'ENS': '28.7325', 'ETC': '22.6345', 'ETH': '3737.85', 'ETHFI': '1.1666', 'FARTCOIN': '1.38185', 'FET': '0.73979', 'FIL': '2.61355', 'FRIEND': '4.72', 'FTM': '0.71688', 'FTT': '0.95424', 'FXS': '3.34065', 'GALA': '0.017367', 'GAS': '3.29395', 'GMT': '0.050084', 'GMX': '13.1525', 'GOAT': '0.12074', 'GRASS': '0.95097', 'GRIFFAIN': '0.042846', 'HBAR': '0.24595', 'HMSTR': '0.000815', 'HPOS': '0.041873', 'HYPE': '43.2325', 'HYPER': '0.51789', 'ILV': '12.118', 'IMX': '0.55787', 'INIT': '0.42422', 'INJ': '13.8585', 'IO': '0.71604', 'IOTA': '0.20538', 'IP': '5.3799', 'JELLY': '0.037555', 'JTO': '1.96245', 'JUP': '0.542275', 'KAITO': '1.34225', 'KAS': '0.100105', 'LAUNCHCOIN': '0.069417', 'LAYER': '0.689915', 'LDO': '1.10585', 'LINK': '18.3585', 'LISTA': '0.12466', 'LOOM': '0.071161', 'LTC': '115.715', 'MANTA': '0.22733', 'MATIC': '0.37621', 'MAV': '0.045887', 'MAVIA': '0.16969', 'ME': '0.86153', 'MELANIA': '0.23741', 'MEME': '0.001818', 'MERL': '0.11886', 'MEW': '0.003496', 'MINA': '0.211365', 'MKR': '2141.15', 'MNT': '0.74804', 'MOODENG': '0.20521', 'MORPHO': '1.9607', 'MOVE': '0.13758', 'MYRO': '0.015813', 'NEAR': '2.78425', 'NEIROETH': '0.118595', 'NEO': '6.5572', 'NFTI': '6.5609', 'NIL': '0.34837', 'NOT': '0.002076', 'NTRN': '0.1238', 'NXPC': '1.0898', 'OGN': '0.061369', 'OM': '0.26837', 'OMNI': '2.4487', 'ONDO': '1.03565', 'OP': '0.71434', 'ORBS': '0.01939', 'ORDI': '9.9209', 'OX': '0.007459', 'PANDORA': '3026.3', 'PAXG': '3349.15', 'PENDLE': '4.63005', 'PENGU': '0.038558', 'PEOPLE': '0.020935', 'PIXEL': '0.024027', 'PNUT': '0.27295', 'POL': '0.233775', 'POLYX': '0.151865', 'POPCAT': '0.367715', 'PROMPT': '0.130345', 'PUMP': '0.002616', 'PURR': '0.18504', 'PURR/USDC': '0.18469', 'PYTH': '0.12661', 'RDNT': '0.018328', 'RENDER': '4.1419', 'REQ': '0.149005', 'RESOLV': '0.21478', 'REZ': '0.012911', 'RLB': '0.071', 'RNDR': '6.8952', 'RSR': '0.008611', 'RUNE': '1.4618', 'S': '0.33502', 'SAGA': '0.28193', 'SAND': '0.302225', 'SCR': '0.31605', 'SEI': '0.326925', 'SHIA': '0.000621', 'SNX': '0.64409', 'SOL': '181.645', 'SOPH': '0.040842', 'SPX': '1.80745', 'STG': '0.171725', 'STRAX': '1.5829', 'STRK': '0.13181', 'STX': '0.78615', 'SUI': '3.77765', 'SUPER': '0.78438', 'SUSHI': '0.90147', 'SYRUP': '0.58106', 'TAO': '420.335', 'TIA': '1.8865', 'TNSR': '0.14191', 'TON': '3.15335', 'TRB': '41.064', 'TRUMP': '10.0065', 'TRX': '0.313055', 'TST': '0.039313', 'TURBO': '0.005214', 'UMA': '1.3908', 'UNI': '10.599', 'UNIBOT': '7.636', 'USTC': '0.01429', 'USUAL': '0.09038', 'VINE': '0.054261', 'VIRTUAL': '1.5595', 'VVV': '2.8927', 'W': '0.08335', 'WCT': '0.3709', 'WIF': '1.06145', 'WLD': '1.15005', 'XAI': '0.05622', 'XLM': '0.42649', 'XRP': '3.14565', 'YGG': '0.176345', 'ZEN': '8.7323', 'ZEREBRO': '0.028918', 'ZETA': '0.21579', 'ZK': '0.056376', 'ZORA': '0.041859', 'ZRO': '1.96785', 'kBONK': '0.034443', 'kDOGS': '0.1441', 'kFLOKI': '0.129215', 'kLUNC': '0.062656', 'kNEIRO': '0.45955', 'kPEPE': '0.012344', 'kSHIB': '0.013716'}

        mids_df = pl.DataFrame({
            "coin": mids.keys(),
            "raw_mid": mids.values()
        }, schema_overrides={"raw_mid": pl.Float64}, strict=False)
        #logger.info("Updating mid prices")
        self.trades = self.trades.update(mids_df, on="coin", how="left")
        self.mids_ready = True

    def handle_fills(self, msg: UserFillsMsg):
        if "isSnapshot" in msg["data"]:
            logger.info("Ignoring snapshot")
            return
        else:
            # 2025-07-25 10:52:59 INFO yolo Fills: [{'coin': 'BTC', 'px': '115580.0', 'sz': '0.0086', 'side': 'A', 'time': 1753437178930, 'startPosition': '-0.00085', 'dir': 'Open Short', 'closedPnl': '0.0', 'hash': '0x3adebba1c852bf839555042832b73802040a00d074c44bdcbcf3c851bfb3c317', 'oid': 120677844841, 'crossed': False, 'fee': '0.143134', 'tid': 96332644859401, 'feeToken': 'USDC'}]
            # 2025-07-25 10:54:04 INFO yolo Fills: [{'coin': 'TRX', 'px': '0.31648', 'sz': '194.0', 'side': 'B', 'time': 1753437244113, 'startPosition': '125.0', 'dir': 'Open Long', 'closedPnl': '0.0', 'hash': '0x6ff611367554067e4154042832ba5d0201df00e65db0ea79857f4c27d1611d93', 'oid': 120678737716, 'crossed': True, 'fee': '0.026522', 'tid': 46693226394578, 'feeToken': 'USDC'}]
            fills = msg["data"]["fills"]
            logger.info(f"Fills: {fills}")
            for fill in fills:
                coin = fill["coin"]
                self.update_trade_value(coin, "filled", self.get_trade_value(coin, "filled") + float(fill["sz"]))
                self.update_trade_value(coin, "status", self.get_fill_status(self.get_trade_values(coin)))
                self.update_yth_position_for_coin(coin)
            logger.info(f"YOLO trades:\n{self.trades}")

    def handle_user_updates(self, msg: UserEventsMsg):
        updates = msg["data"]
        # cancel
        # handle_user_updates: [{'order': {'coin': 'BTC', 'side': 'B', 'limitPx': '100600.0', 'sz': '0.0002', 'oid': 124112156251, 'timestamp': 1753954443300, 'origSz': '0.0002'}, 'status': 'canceled', 'statusTimestamp': 1753954466466}]
        # adjust price
        # handle_user_updates: [
        #   {'order': {'coin': 'BTC', 'side': 'B', 'limitPx': '117396.0', 'sz': '0.0002', 'oid': 124114042339, 'timestamp': 1753954763161, 'origSz': '0.0002'}, 'status': 'open', 'statusTimestamp':     1753954763161},
        #   {'order': {'coin': 'BTC', 'side': 'B', 'limitPx': '117000.0', 'sz': '0.0002', 'oid': 124113694736, 'timestamp': 1753954705323, 'origSz': '0.0002'}, 'status': 'canceled', 'statusTimestamp': 1753954763161}
        # ]
        # new good order
        # [{'order': {'coin': 'ADA', 'side': 'B', 'limitPx': '0.6', 'sz': '55.0', 'oid': 127485040468, 'timestamp': 1754414109673, 'origSz': '55.0'}, 'status': 'open', 'statusTimestamp': 1754414109673}]
        # new bad order
        #
        # 2025-08-07 12:28:37 INFO yolo handle_user_updates: [
        # {'order': {'coin': 'TRX', 'side': 'B', 'limitPx': '0.23667', 'sz': '324.0', 'oid': 128501220311, 'timestamp': 1754566116949, 'origSz': '324.0'}, 'status': 'open', 'statusTimestamp': 1754566116949},
        # {'order': {'coin': 'TRX', 'side': 'B', 'limitPx': '0.2367', 'sz': '324.0', 'oid': 128501119465, 'timestamp': 1754566101305, 'origSz': '324.0'}, 'status': 'canceled', 'statusTimestamp': 1754566116949}]
        logger.info(f"handle_user_updates: {updates}")
        sorted_updates = sorted(updates, key=lambda d: d['order']['timestamp'])
        for update in sorted_updates:
            coin = update["order"]["coin"]
            status = update["status"]
            if status == "canceled":
                self.update_trade_value(coin, "status", "unsent")
                self.update_trade_value(coin, "oid", None)
                self.update_trade_value(coin, "error_count", 0)
            elif status in ["error", "badAloPxRejected"]:
                self.update_trade_value(coin, "status", "error")
                self.update_trade_value(coin, "oid", None)
                self.increment_trade_value(coin, "error_count")
            else:
                self.update_trade_value(coin, "status", update["status"])
                self.update_trade_value(coin, "oid", update["order"]["oid"])
        logger.info(f"YOLO trades:\n{self.trades}")

    @staticmethod
    def get_fill_status(current):
        rounded_size = current["rounded_size"]
        existing_fill = current["filled"]
        if existing_fill > 0.0:
            if existing_fill == rounded_size:
                fill_status = "filled"
            else:
                fill_status = "partial"
        else:
            fill_status = current["status"]
        logger.info(f"Setting fill status: {rounded_size=}, {existing_fill=}, {fill_status=}")

        return fill_status

    def get_hl_data(self):
        hl_data = dict()
        user_state = self.hl_info.user_state(self.hl_address)
        hl_data.update({pos['position']['coin']: pos['position'] for pos in
                        user_state['assetPositions']})
        return hl_data

    def wait_for_weights_generation(self):
        logger.info("Checking YOLO weights update timestamp")
        waiting_for_update = True
        while waiting_for_update:
            now = datetime.datetime.now()
            self.trigger_yth_refresh()
            rwapi = self.sheets.values().get(
                spreadsheetId=self.ss_id,
                range="Trades!R2:R5"
            ).execute()
            rwapi_values = rwapi.get('values', [])
            last_refresh = datetime.datetime.strptime(rwapi_values[0][0], "%Y-%m-%d")
            if last_refresh.date() == now.date():
                waiting_for_update = False
            else:
                logger.info("Waiting for YOLO Helper spreadsheet to be updated...")
                time.sleep(15)

    def update_sheet_values(self, range_name, values):
        try:
            body = {"values": values}
            result = (
                self.sheets.values().update(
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
        for coin, data in hl_data.items():
            size = data['szi']
            if coin in ROW_MAP:
                row_num = ROW_MAP[coin]
                self.update_sheet_values(f"{POSITION_ROW}{row_num}", [[size]])

    def update_yth_position_for_coin(self, coin):
        logger.info(f"Updating position for {coin} in YTH spreadsheet")
        hl_data = self.get_hl_data()
        data = hl_data[coin]
        size = data['szi']
        row_num = ROW_MAP[coin]
        self.update_sheet_values(f"{POSITION_ROW}{row_num}", [[size]])


    def get_yth_data(self):
        cells = self.sheets.values().get(
            spreadsheetId=self.ss_id,
            range="Trades!A15:M24"
        ).execute()
        cell_values = cells.get('values', [])

        rows = []
        for row in cell_values:
            instrument = dict(
                coin=row[0],
                arrival_price=float(row[1]),
                position=float(row[8].replace(',', '')),
                raw_size=float(row[11]),
                rounded_size=round(abs(float(row[11])), self.size_map[row[0]]),
                value=float(row[12]),
                side=self.text_side(row[11]),
                raw_mid=0.0,
                status="unsent",
                filled=0.0,
                oid=None,
                datetime=datetime.datetime.now(),
                error_count=0,
            )
            rows.append(instrument)
        spreadsheet_data = pl.DataFrame(rows)

        return spreadsheet_data

    def text_side(self, val):
        float_val = round(float(val), 4)
        if float_val == 0.0:
            return ""
        elif float_val > 0.0:
            return "B"
        else:
            return "A"

    def trigger_yth_refresh(self):
        logger.info(f"Triggering YTH refresh")
        self.update_sheet_values("R1", [['FALSE']])
        time.sleep(5)
        self.update_sheet_values("R1", [['TRUE']])
        time.sleep(30)

    def update_yth_balances(self):
        logger.info(f"Updating YTH balances")
        user_state = self.hl_info.user_state(self.hl_address)
        hl_balance = round(float(user_state['marginSummary']['accountValue']), 2)
        self.update_sheet_values("B3", [[hl_balance]])
        self.update_sheet_values("B4", [[hl_balance]])

    def is_buy(self, side):
        return side == "B"

    def create_order_for_coin(self, coin, test_mode=False):

        order_data = self.trades.filter(coin=coin).to_dicts()[0]
        logger.info(f"Beginning limit order creation for {coin}, with data {order_data}")

        # skip trades less than $10
        trade_val = abs(float(order_data["value"]))
        if trade_val < 10.0:
            logger.info(
                f"Trade value for {coin} is USD {trade_val} (min 10.0), so skipping trade")
            self.update_trade_value(coin, "status", "small")
            return

        is_buy = self.is_buy(order_data["side"])
        size = order_data["rounded_size"]

        # get limit price
        limit_price = self.get_limit_price_for_coin(coin, test_mode=test_mode)

        logger.info(f"Creating order to {'buy' if is_buy else 'sell'} {size} of {coin} at {limit_price}")
        order_result = self.hl_exchange.order(
            coin, is_buy, size, limit_price, {"limit": {"tif": "Alo"}}, # Gtc
        )
        self.update_trade_value(coin, "status", "sent")

        logger.info(f"Order result: {order_result}")

        logger.info(f"YOLO trades:\n{self.trades}")

    def get_trade_values(self, coin):
        return self.trades.filter(pl.col.coin == coin).to_dicts()[0]

    def get_trade_value(self, coin, column):
        return self.get_trade_values(coin)[column]

    def update_trade_value(self, coin, column, value):
        logger.info(f"Updating record for {coin} with '{column}'={value}")
        self.trades = self.trades.with_columns(
            pl.when(pl.col.coin == coin)
            .then(pl.lit(value))
            .otherwise(pl.col(column))
            .alias(column)
        )
        self.trades = self.trades.with_columns(
            pl.when(pl.col.coin == coin)
            .then(datetime.datetime.now())
            .otherwise(pl.col("datetime"))
            .alias("datetime")
        )

    def increment_trade_value(self, coin, column, value=1):
        updated = self.get_trade_value(coin, column) + value
        self.update_trade_value(coin, column, updated)

    def manage_order_for_coin(self, coin, test_mode=False):

        # our record of state
        order_data = self.trades.filter(coin=coin).to_dicts()[0]

        logger.info(f"Modifying order for {coin}, with data {order_data}")

        # return if this order has filled
        status = order_data["status"]
        if status == "filled":
            logger.info(f"Order for {coin} is already filled")
            return

        # return if this order is cancelled
        if status == "canceled":
            logger.info(f"Order for {coin} is canceled")
            return

        oid = order_data['oid']
        if oid is None:
            logger.info(f"Order for {coin} has no ID, cannot do anything")
            return

        side = order_data['side']

        # adjust size for fills
        size = order_data["rounded_size"] - order_data["filled"]

        limit_price = self.get_limit_price_for_coin(coin, test_mode=test_mode)

        logger.info(f"Modify order: {coin} {side} {size} @ {limit_price}, oid = {oid}")
        self.hl_exchange.modify_order(
            oid, coin, self.is_buy(side), size, limit_price, {"limit": {"tif": "Alo"}}
        )
        # our internal model will be updated by ws listeners


    def auto_manage_order(self, coin, test_mode=False):
        while self.get_trade_value(coin, "status") not in ["filled", "small"]:

            if self.get_trade_value(coin, "oid") is None:
                self.create_order_for_coin(coin, test_mode=test_mode)

            #if self.get_trade_value(coin, "status") in ["open", "resting", "error", "badAloPxRejected", "partial"]:
            else:
                self.manage_order_for_coin(coin, test_mode=test_mode)

            logger.info(f"Waiting for updates. Current status:\n{self.trades}")
            time.sleep(15)


    def do_manual_order(self, coin="BTC", raw_size=0.0, side="B", raw_px=None):

        # get mid price
        mids = self.hl_info.all_mids()
        # raw_px = float(mids[coin])
        # super low fake for testing
        # raw_px = float(mids[coin]) / 2
        buy = self.is_buy(side)
        size = round(abs(raw_size), self.size_map[coin])

        if raw_px is None:
            raw_px = float(mids[coin])
        limit_price = round(float(f"{raw_px:.5g}"), MAX_DECIMALS - self.size_map[coin])
        #limit_price = float(raw_px)

        logger.info(f"Creating order to {'buy' if buy else 'sell'} {size} of {coin} at {limit_price}")
        order_result = self.hl_exchange.order(
            coin, buy, size, limit_price, {"limit": {"tif": "Alo"}},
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
                logger.warning(f"Status: {status['error']}")

    def get_limit_price_for_coin(self, coin, test_mode=False):

        # our record of state
        order_data = self.trades.filter(coin=coin).to_dicts()[0]

        side = order_data['side']
        raw_px = order_data["raw_mid"]

        if test_mode:
            adjustment = 0.7 if side == "B" else 1.3
        else:
            adjustment = 1.0

        limit_price = round(
            float(f"{raw_px * adjustment:.5g}"),
            MAX_DECIMALS - self.size_map[coin]
        )

        return limit_price

    def wait_for_ss_ready(self):
        logger.info("Checking YOLO weights update timestamp")
        while self.waiting_for_api():
            logger.info("Waiting for YOLO Helper spreadsheet to be updated...")
            self.trigger_yth_refresh()

    def waiting_for_api(self):
        last_refresh = self.get_api_last_refresh()
        now = datetime.datetime.now()
        return last_refresh.date() != now.date()

    def get_api_last_refresh(self):
        rwapi = self.sheets.values().get(
            spreadsheetId=self.ss_id,
            range="Trades!R2:R5"
        ).execute()
        rwapi_values = rwapi.get('values', [])
        last_refresh = datetime.datetime.strptime(rwapi_values[0][0], "%Y-%m-%d")
        return last_refresh

def manual_order(coin="BTC", size=0.0001, side="B", raw_px=None):
    yolo = Yolo()
    yolo.do_manual_order(coin=coin, raw_size=size, side=side, raw_px=raw_px)
    while yolo.get_trade_value(coin, "status") not in ["filled", "small"]:
        logger.info(f"Waiting for updates... ")
        time.sleep(10)
        yolo.manage_order_for_coin(coin, test_mode=True)
    yolo.end_subscriptions()

def single_order(coin):
    yolo = Yolo()
    yolo.create_order_for_coin(coin)
    while yolo.get_trade_value(coin, "status") not in ["filled", "small", "canceled"]:
        logger.info(f"Waiting for updates... ")
        time.sleep(10)
        yolo.manage_order_for_coin(coin)
    yolo.end_subscriptions()

def manage_single_order(coin, test_mode=False):
    yolo = Yolo()
    yolo.auto_manage_order(coin, test_mode=test_mode)
    yolo.end_subscriptions()


def update_sheet_positions():
    yolo = Yolo()
    yolo.update_yth_positions()
    yolo.end_subscriptions()

def update_sheet_position_for_coin(coin):
    yolo = Yolo(ensure_update=False)
    yolo.update_yth_position_for_coin(coin)
    yolo.end_subscriptions()

def do_yolo():
    yolo = Yolo()
    #yolo.update_yth_balances()
    for count in range(20, 0, -1):
        logger.info(f"Waiting for updates... {count}")
        time.sleep(3)
        yolo.update_trade_value("ADA", "status", count)
        #with pl.Config(fmt_str_lengths=1000, tbl_width_chars=1000):
            #print(df)
        #logger.info(f"YOLO trades:\n{yolo.trades}")
    yolo.end_subscriptions()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format='%(asctime)s %(levelname)s %(name)s %(message)s',
        datefmt='%Y-%m-%d %H:%M:%S',
        #stream=sys.stdout,
        filename='yolo.log',
    )
    #logging.basicConfig(filename='myapp.log', level=logging.INFO)

    pl.Config(fmt_str_lengths=1000, tbl_width_chars=1000, tbl_cols=100)


    #get_hl_balances()
    #get_hl_prices()
    #manual_order(coin="BTC", size=0.0019, side="B")
    #manual_order(coin="ADA", size=55.0, side="B", raw_px=0.61234567)
    #update_sheet_positions()
    #update_sheet_position_for_coin("TRX")
    #do_yolo()
    #main(single_coin="DOGE")
    #single_order("BTC")
    manage_single_order("BTC")
    #manage_single_order("TRX", test_mode=True)
