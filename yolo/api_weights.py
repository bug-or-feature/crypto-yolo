import json
import os
from collections.abc import Callable
from datetime import date, datetime

import pandas as pd
import requests

from yolo import logger
from yolo.config import Config
from yolo.domain import MAX_DECIMALS, ROW_MAP, Trades
from yolo.freshness import wait_until_fresh
from yolo.hl_account import HLAccount
from yolo.store import Store
from yolo.util import print_full, utc_now

BASE = "https://api.robotwealth.com/v1/yolo/"
HISTORY_KEY = "data_api/history_unrounded.parquet"
REQUEST_TIMEOUT = 30
HISTORY_COLUMNS = ["price", "momentum", "trend", "carry", "vol", "combo"]
HISTORY_DECIMALS = dict.fromkeys(HISTORY_COLUMNS, 8)
API_COLUMN_NAMES = {
    "arrival_price": "price",
    "carry_megafactor": "carry",
    "combo_weight": "combo",
    "ewma_volatility": "vol",
    "momentum_megafactor": "momentum",
    "trend_megafactor": "trend",
}


class ApiWeights:
    """Weight source computed locally from the RobotWealth YOLO API."""

    def __init__(
        self,
        hl: HLAccount,
        session: requests.Session,
        store: Store,
        clock: Callable[[], datetime] = utc_now,
        config: Config | None = None,
        ensure_update: bool = True,
    ):
        self.config = config or Config()
        self.ensure_update = ensure_update
        self.hl = hl
        self.session = session
        self.store = store
        self.clock = clock
        self.last_weights_df: pd.DataFrame | None = None

    def prepare(self) -> None:
        if self.ensure_update:
            self.wait_for_ready()
        else:
            self.update_history()

    def latest_history_date(self) -> date | None:
        history_df = self.store.read_parquet(HISTORY_KEY)
        if history_df.empty:
            return None
        return pd.Timestamp(history_df.index.get_level_values(0).max()).date()

    def is_current(self) -> bool:
        latest = self.latest_history_date()
        return latest is not None and latest >= self.clock().date()

    def _refresh_history(self) -> None:
        try:
            self.update_history()
        except (requests.RequestException, RuntimeError) as e:
            # the RW job may be late, down or restarting; keep waiting
            logger.warning(f"History refresh failed, will retry: {e}")

    def wait_for_ready(self) -> None:
        logger.info("Checking YOLO API weights are published for today")
        wait_until_fresh(
            self.is_current,
            self._refresh_history,
            what="API weights",
            attempts=self.config.weights_refresh_attempts,
            wait_seconds=self.config.weights_refresh_wait_seconds,
            status=lambda: (
                f"latest history {self.latest_history_date()}, "
                f"today is {self.clock().date()}"
            ),
        )

    def sync(self) -> None:
        pass

    def close(self) -> None:
        self.session.close()

    def get_trades(self) -> Trades:
        weights_df = self.build_weights_df()
        return {
            ticker.removesuffix("USDT"): {
                "arrival_price": float(row["price"]),
                "position": float(row["curr_pos"]),
                "trade": float(row["trade"]),
                "trade_val": float(row["trade_val"]),
                "target_weight": float(row["vst_weight"]),
            }
            for ticker, row in weights_df.iterrows()
        }

    def more_trades_to_be_done(self, min_trade_usd: float) -> bool:
        more = any(
            abs(t["trade_val"]) > min_trade_usd for t in self.get_trades().values()
        )
        logger.info(f"API trades: more trades to do = {more}")
        return more

    def _url(self, endpoint: str, days: int) -> str:
        return f"{BASE}{endpoint}?api_key={os.environ['RW_API_KEY']}&days={days}"

    def _fetch(self, endpoint: str, days: int) -> dict:
        try:
            resp = self.session.get(self._url(endpoint, days), timeout=REQUEST_TIMEOUT)
        except requests.RequestException as e:
            # request errors embed the URL, which carries the API key
            raise requests.RequestException(
                f"RW API {endpoint} request failed: {type(e).__name__}"
            ) from None
        if not resp.ok:
            # raised here rather than raise_for_status, whose message embeds the API key
            raise requests.HTTPError(
                f"RW API {endpoint} returned HTTP {resp.status_code}", response=resp
            )
        json_dict = json.loads(resp.text)
        if json_dict.get("success") is False or not json_dict.get("data"):
            raise RuntimeError(f"RW API {endpoint} returned no usable data")
        return json_dict

    def save_api_data(self, endpoint: str):
        datestamp = self.clock().strftime("%Y-%m-%d")
        json_dict = self._fetch(endpoint, 1)
        self.store.write_json(
            json_dict["data"], f"data_api/{endpoint}_{datestamp}.json"
        )

    def get_latest_historical(self, days, decimals=None) -> pd.DataFrame:
        json_dict = self._fetch("historical", days)
        weights_df = pd.DataFrame.from_dict(json_dict["data"])
        weights_df.rename(columns=API_COLUMN_NAMES, inplace=True)
        weights_df.set_index(["date", "ticker"], inplace=True)
        if decimals is None:
            decimals = {
                "price": 2,
                "momentum": 3,
                "trend": 3,
                "carry": 3,
                "combo": 3,
                "vol": 3,
            }
        return weights_df.round(decimals)

    def get_unrounded_historical(self, days) -> pd.DataFrame:
        history_df = self.get_latest_historical(days=days, decimals=HISTORY_DECIMALS)
        return history_df.loc[:, HISTORY_COLUMNS].sort_index()

    def write_unrounded_history(self, days=10) -> pd.DataFrame:
        history_df = self.get_unrounded_historical(days=days)
        self.store.write_parquet(history_df, HISTORY_KEY)
        return history_df

    def update_history(self):
        history_df = self.store.read_parquet(HISTORY_KEY)
        latest = self.get_unrounded_historical(days=1)
        logger.info(
            f"Updating history: {len(history_df)} stored rows, "
            f"{len(latest)} fetched rows"
        )
        try:
            history_df = pd.concat([history_df, latest], axis=0, verify_integrity=True)
        except ValueError:
            logger.error(
                "Problem concatenating - likely already added. Not updating history file"
            )
            return
        self.store.write_parquet(history_df, HISTORY_KEY)
        logger.info(f"History updated, now {len(history_df)} rows")

    def build_weights_df(self, date: datetime | None = None) -> pd.DataFrame:
        hl_balance = self.hl.balance()

        history_df = self.store.read_parquet(HISTORY_KEY)
        if date is None:
            date = self.clock().replace(hour=0, minute=0, second=0, microsecond=0)
        weights_df = history_df.loc[date.strftime("%Y-%m-%d") :]
        if weights_df.empty:
            raise RuntimeError(
                f"No API weights on or after {date:%Y-%m-%d}; history is stale "
                f"(latest {history_df.index.get_level_values(0).max()})"
            )
        weights_df = weights_df.droplevel(level=0)

        traded_tickers = [f"{coin}USDT" for coin in ROW_MAP]
        weights_df = weights_df.loc[
            weights_df.index.isin(traded_tickers), HISTORY_COLUMNS
        ]
        if weights_df.index.has_duplicates:
            dupes = sorted(set(weights_df.index[weights_df.index.duplicated()]))
            raise RuntimeError(
                f"Multiple history rows per ticker on or after {date:%Y-%m-%d}: {dupes}"
            )

        missing = sorted(set(traded_tickers) - set(weights_df.index))
        if missing:
            logger.warning(f"No API weights for traded tickers: {missing}")

        cfg = self.config
        weights_df["uct_weight"] = (
            (weights_df["momentum"] * cfg.momentum_multiplier)
            + (weights_df["trend"] * cfg.trend_multiplier)
            + (weights_df["carry"] * cfg.carry_multiplier)
        ) / 3

        weights_df["abs_comb_weight"] = abs(weights_df["uct_weight"])
        weights_df["vol_scaled_weight"] = (
            weights_df["uct_weight"] / weights_df["vol"]
        ).clip(-0.25, 0.25)
        weights_df["abs_vol_scaled_weight"] = abs(weights_df["vol_scaled_weight"])

        sum_abs_vol_scaled_weight = sum(weights_df["abs_vol_scaled_weight"])

        if sum_abs_vol_scaled_weight > 1:
            logger.info(
                f"Gross vol-scaled weight {sum_abs_vol_scaled_weight:.4f} > 1: "
                f"scaling weights down"
            )
            weights_df["vst_weight"] = (
                weights_df["vol_scaled_weight"] / sum_abs_vol_scaled_weight
            )
        else:
            logger.info(
                f"Gross vol-scaled weight {sum_abs_vol_scaled_weight:.4f} <= 1: "
                f"no scaling"
            )
            weights_df["vst_weight"] = weights_df["vol_scaled_weight"]

        weights_df["curr_pos"] = 0.0
        for coin, data in self.hl.positions().items():
            ticker = f"{coin}USDT"
            if ticker not in weights_df.index:
                logger.info(f"Ignoring {coin} position, not a traded ticker")
                continue
            weights_df.at[ticker, "curr_pos"] = float(data["szi"])

        weights_df["curr_pos_val"] = weights_df["price"] * weights_df["curr_pos"]
        weights_df["curr_weight"] = weights_df["curr_pos_val"] / hl_balance

        for val in weights_df.index:
            price = weights_df.loc[val, "price"]
            curr_weight = weights_df.loc[val, "curr_weight"]
            vst_weight = weights_df.loc[val, "vst_weight"]
            if price == 0:
                trade, why = 0.0, "price is 0"
            elif curr_weight == 0.0:
                trade = (vst_weight * hl_balance) / price
                why = "no current position, open to target"
            elif abs(curr_weight - vst_weight) < cfg.trade_buffer * abs(vst_weight):
                trade, why = 0.0, "within trade buffer of target"
            else:
                trade = (vst_weight - curr_weight) * hl_balance / price
                why = "outside trade buffer, rebalance to target"
            weights_df.at[val, "trade"] = trade
            logger.info(
                f"{val}: curr_weight={curr_weight:.6f} target={vst_weight:.6f} "
                f"trade={trade:.8f}: {why}"
            )

        weights_df["trade_val"] = weights_df["trade"] * weights_df["price"]
        weights_df["post_trade_pos"] = weights_df["curr_pos"] + weights_df["trade"]
        weights_df["post_trade_pos_val"] = (
            weights_df["post_trade_pos"] * weights_df["price"]
        )
        weights_df["post_trade_weight"] = weights_df["post_trade_pos_val"] / hl_balance

        weights_df = weights_df.round(
            {
                "price": 8,
                "momentum": 6,
                "trend": 6,
                "carry": 6,
                "vol": 6,
                "combo": 6,
                "uct_weight": 6,
                "abs_comb_weight": 6,
                "vol_scaled_weight": 6,
                "abs_vol_scaled_weight": 6,
                "vst_weight": 6,
                "curr_pos": MAX_DECIMALS,
                "curr_pos_val": 2,
                "curr_weight": 6,
                "trade": MAX_DECIMALS,
                "trade_val": 2,
                "post_trade_pos": MAX_DECIMALS,
                "post_trade_pos_val": 2,
                "post_trade_weight": 6,
            }
        )

        # print_full(weights_df[["price", "curr_pos", "trade", "trade_val"]])

        self.last_weights_df = weights_df
        return weights_df
