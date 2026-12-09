import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime

import pandas as pd
from hyperliquid.utils.error import Error as HyperliquidError
from hyperliquid.utils.types import Cloid

from yolo import daily_files, logger
from yolo.config import Config
from yolo.domain import (
    MAX_DECIMALS,
    MAX_SIDE_REVERSALS,
    ROW_MAP,
    KillSwitchTriggered,
    Order,
    OscillationDetected,
    TargetCheckFailed,
    exposure_summary,
    target_deviation_check,
)
from yolo.hl_account import HLAccount
from yolo.reporting import Reporter
from yolo.store import Store
from yolo.util import utc_now
from yolo.weights import WeightSource

# failures talking to Hyperliquid or reading its responses; network errors are OSError
API_ERRORS = (OSError, KeyError, ValueError, HyperliquidError)

# every order the bot places carries a client order id starting with "YOLO" in hex,
# so its own resting orders can be told apart from manual ones
OWN_CLOID_PREFIX = "0x594f4c4f"


class OrderRejected(RuntimeError):
    """The exchange kept rejecting a coin's order past the error cap."""


def new_cloid() -> Cloid:
    return Cloid.from_str(OWN_CLOID_PREFIX + uuid.uuid4().hex[:24])


def is_own_order(open_order: dict) -> bool:
    return str(open_order.get("cloid") or "").startswith(OWN_CLOID_PREFIX)


class Yolo:
    def __init__(
        self,
        hl: HLAccount,
        config: Config,
        store: Store,
        reporter: Reporter,
        weights: WeightSource | None = None,
        size_map: dict[str, int] | None = None,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.hl = hl
        self.config = config
        self.store = store
        self.reporter = reporter
        self.weights = weights
        self.size_map = size_map if size_map is not None else hl.size_map()
        self.clock = clock

        self.orders: list[Order] = []
        self.notional_sent = 0.0
        self.untradeable: set[str] = set()

        # track per-coin trade side history and reversal counts to detect
        # oscillating (flip-flopping) rebalances
        self.side_history: dict[str, list] = {}
        self.reversal_counts: dict[str, int] = {}

    def start(self):
        """Prepare the weight source and snapshot the day's initial trade targets."""
        cfg = self.config
        logger.info(
            f"Run start: env={cfg.hl_env} source={type(self.weights).__name__} "
            f"address={self.hl.address} "
            f"min_trade_usd={cfg.min_trade_usd} max_batches={cfg.max_batches} "
            f"gtc_after_batches={cfg.gtc_after_batches}"
        )
        logger.info("Step: preparing weight source")
        self.weights.prepare()
        logger.info("Step: weight source ready")
        self.save_initial_state()

    def save_initial_state(self):
        datestamp = self.clock().strftime("%Y-%m-%d")
        if daily_files.has_day(self.store, "initial_state", datestamp):
            logger.info(f"Initial state for {datestamp} already exists, keeping it")
            return
        state_df = pd.DataFrame.from_dict(self.weights.get_trades(), orient="index")
        state_df.index.name = "coin"
        daily_files.write_day(self.store, "initial_state", state_df, datestamp)
        logger.info(f"Wrote initial state for {datestamp} ({len(state_df)} coins)")

    def shutdown(self):
        if self.weights is not None:
            self.weights.close()

    @staticmethod
    def text_side(val):
        float_val = round(float(val), 4)
        if float_val == 0.0:
            return ""
        elif float_val > 0.0:
            return "B"
        else:
            return "A"

    @staticmethod
    def is_buy(side: str):
        return side == "B"

    def _mark_coin_converged(self, coin: str):
        self.reversal_counts[coin] = 0
        self.side_history[coin] = []

    def _mark_coin_traded_and_check_oscillation(self, coin: str, side: str):
        history = self.side_history.setdefault(coin, [])

        if history and history[-1] != side:
            count = self.reversal_counts.get(coin, 0) + 1
        else:
            count = self.reversal_counts.get(coin, 0)
        self.reversal_counts[coin] = count

        history.append(side)
        logger.info(
            f"{coin} side history={history} reversals={count}/{MAX_SIDE_REVERSALS}"
        )

        if count >= MAX_SIDE_REVERSALS:
            raise OscillationDetected(coin, history)

    def limit_price(self, coin: str) -> float:
        raw_px = float(self.hl.info.all_mids()[coin])
        return round(float(f"{raw_px:.5g}"), MAX_DECIMALS - self.size_map[coin])

    def _balance_or_none(self) -> float | None:
        try:
            balance = self.hl.balance()
        except API_ERRORS as e:
            logger.warning(f"Balance unavailable: {e!r}")
            return None
        return balance if balance > 0 else None

    def _log_exposure(self, trades, balance: float | None):
        """Log-only; a failure here must not stop the run."""
        if balance is None:
            logger.warning("Exposure summary skipped: no usable balance")
            return
        summary = exposure_summary(trades, balance, self.config.margin_required)
        logger.info(
            "Exposure and margin:\n"
            f"{pd.Series(summary).map('{:,.4f}'.format).to_string()}"
        )

    def _check_targets(self, trades, balance: float | None, skip):
        """Refuse to trade if any coin ends up too far from its target weight."""
        tolerance = self.config.trade_buffer
        if not self.config.target_check:
            logger.info("Target deviation check disabled (TARGET_CHECK=0)")
            return
        if balance is None:
            raise TargetCheckFailed("target deviation check: no usable balance")
        missing = [
            c for c, t in trades.items() if c not in skip and "target_weight" not in t
        ]
        if missing:
            raise TargetCheckFailed(f"no target weight for {missing}")
        rows = target_deviation_check(trades, balance, tolerance, skip)
        logger.info(
            f"Target deviation check (tolerance={tolerance}):\n"
            f"{pd.DataFrame.from_dict(rows, orient='index').to_string()}"
        )
        bad = [c for c, r in rows.items() if r["ok"] == "NO"]
        if bad:
            raise TargetCheckFailed(
                f"{bad} would be more than {tolerance} from target weight after "
                f"the trades; not trading"
            )

    def create_orders(self, order_map=None, skip=None, all_gtc=False):
        logger.info("Beginning limit order creation")

        if order_map is None:
            order_map = {}
        if skip is None:
            skip = []

        error_map = {}
        min_trade_usd = self.config.min_trade_usd

        trades = self.weights.get_trades()
        logger.info(
            f"Targets (min_trade_usd={min_trade_usd}, skip={skip}, "
            f"all_gtc={all_gtc}):\n"
            f"{pd.DataFrame.from_dict(trades, orient='index').to_string()}"
        )
        balance = self._balance_or_none()
        self._log_exposure(trades, balance)
        self._check_targets(trades, balance, skip)

        orders = set()
        while len(orders) < (len(ROW_MAP.keys()) - len(skip)):
            for coin in ROW_MAP:
                if coin in orders:
                    continue

                if coin in skip:
                    logger.info(f"Skipping {coin}")
                    continue

                instr_data = trades[coin]

                abs_trade_val = abs(float(instr_data["trade_val"]))
                if abs_trade_val > min_trade_usd:
                    logger.info(
                        f"{coin}: trading, |trade_val| {abs_trade_val} > "
                        f"min {min_trade_usd}"
                    )
                else:
                    logger.info(
                        f"{coin}: no trade, |trade_val| {abs_trade_val} <= "
                        f"min {min_trade_usd}, marking converged"
                    )
                    orders.add(coin)
                    self._mark_coin_converged(coin)
                    continue

                side = self.text_side(instr_data["trade_val"])

                size = round(abs(instr_data["trade"]), self.size_map[coin])
                if size == 0:
                    logger.warning(
                        f"{coin}: trade {abs(instr_data['trade'])} rounds to zero "
                        f"at {self.size_map[coin]} decimals, cannot trade it"
                    )
                    self.untradeable.add(coin)
                    orders.add(coin)
                    continue
                self.untradeable.discard(coin)
                limit_price = self.limit_price(coin)
                self._check_limits(coin, size * limit_price)

                if all_gtc:
                    tif, tif_reason = "Gtc", "all_gtc escalation"
                elif error_map.get(coin, 0) >= 3:
                    tif, tif_reason = "Gtc", f"{error_map[coin]} prior errors"
                else:
                    tif, tif_reason = "Alo", "default post-only"
                logger.info(
                    f"{coin}: {'buy' if side == 'B' else 'sell'} raw "
                    f"{abs(instr_data['trade'])} -> size {size} at {limit_price} "
                    f"(position {instr_data['position']}, tif {tif}: {tif_reason})"
                )

                cloid = new_cloid()
                order = Order(
                    coin=coin,
                    side=side,
                    size=size,
                    limit_price=limit_price,
                    tif=tif,
                    cloid=cloid.to_raw(),
                )

                if self.config.dry_run:
                    logger.info(f"DRY RUN: not sending {order}")
                    orders.add(coin)
                    continue

                order_result = self.hl.exchange.order(
                    coin,
                    self.is_buy(side),
                    size,
                    limit_price,
                    {"limit": {"tif": tif}},
                    cloid=cloid,
                )
                logger.info(f"Order result: {order_result}")

                if order_result["status"] == "ok":
                    status = order_result["response"]["data"]["statuses"][0]
                    logger.info(f"status: {status}")
                    for kind in ("resting", "filled"):
                        if kind in status:
                            oid = status[kind]["oid"]
                            order_status = self.hl.info.query_order_by_oid(
                                self.hl.address, oid
                            )
                            orders.add(coin)
                            order_map[coin] = oid
                            self.set_time_for_order(order, order_status)
                            order.oid = oid
                            self.orders.append(order)
                            self.notional_sent += size * limit_price
                            self._mark_coin_traded_and_check_oscillation(coin, side)
                            logger.info(f"{kind} order status by oid: {order_status}")
                    if "error" in status:
                        self._record_order_error(coin, error_map, status["error"])
                else:
                    self._record_order_error(coin, error_map, order_result)

        logger.info(
            f"Limit orders complete: coins={sorted(orders)} "
            f"order_ids={order_map} errors={error_map}"
        )

        return order_map

    def _record_order_error(self, coin: str, error_map: dict, error) -> None:
        error_map[coin] = error_map.get(coin, 0) + 1
        cap = self.config.max_order_errors
        logger.warning(
            f"{coin}: order rejected ({error}), attempt {error_map[coin]}/{cap}"
        )
        if error_map[coin] >= cap:
            raise OrderRejected(f"{coin}: {cap} consecutive rejections, last: {error}")

    def _check_limits(self, coin: str, notional: float) -> None:
        cfg = self.config
        if cfg.max_trade_usd and notional > cfg.max_trade_usd:
            raise KillSwitchTriggered(
                f"{coin}: order notional {notional:.2f} exceeds "
                f"MAX_TRADE_USD {cfg.max_trade_usd}"
            )
        total = self.notional_sent + notional
        if cfg.max_total_usd and total > cfg.max_total_usd:
            raise KillSwitchTriggered(
                f"{coin}: run notional {total:.2f} would exceed "
                f"MAX_TOTAL_USD {cfg.max_total_usd}"
            )

    def cancel_own_orders(self) -> int:
        """Cancel resting orders placed by this bot, leaving other orders alone."""
        open_orders = self.hl.info.open_orders(self.hl.address)
        own = [o for o in open_orders if is_own_order(o)]
        logger.info(
            f"{len(open_orders)} open orders, {len(own)} placed by the bot, "
            f"{len(open_orders) - len(own)} left alone"
        )
        for open_order in own:
            if self.config.dry_run:
                logger.info(f"DRY RUN: not cancelling {open_order}")
                continue
            logger.info(f"cancelling order {open_order}")
            self.hl.exchange.cancel(open_order["coin"], open_order["oid"])
        return len(own)

    def _cancel_after_failure(self) -> None:
        try:
            cancelled = self.cancel_own_orders()
            logger.critical(f"Run failed: cancelled {cancelled} of the bot's orders")
        except API_ERRORS:
            logger.exception("Could not cancel own orders after failure")

    @staticmethod
    def set_time_for_order(order: Order, order_status: dict):
        try:
            ts_raw = order_status["order"]["statusTimestamp"]
            logger.info(f"Attempting to create timestamp from {ts_raw}")
            order.time = datetime.fromtimestamp(ts_raw / 1000, UTC)
        except (KeyError, TypeError, ValueError, OverflowError, OSError) as e:
            logger.error(f"Error setting time for order: {e}, trying manually")
            order.time = datetime.now(UTC)

    def do_manual_order(self, coin="BTC", raw_size=0.0, side="B", tif="Alo"):
        size = round(abs(raw_size), self.size_map[coin])
        limit_price = self.limit_price(coin)
        direction = "buy" if self.is_buy(side) else "sell"

        logger.info(f"Creating order to {direction} {size} of {coin} at {limit_price}")
        order_result = self.hl.exchange.order(
            coin,
            self.is_buy(side),
            size,
            limit_price,
            {"limit": {"tif": tif}},
        )
        logger.info(f"Order result: {order_result}")

        if order_result["status"] == "ok":
            status = order_result["response"]["data"]["statuses"][0]
            logger.info(f"status: {status}")
            if "resting" in status:
                oid = status["resting"]["oid"]
                order_status = self.hl.info.query_order_by_oid(self.hl.address, oid)
                logger.info(f"Order: {oid=}, {order_status=}")
            if "error" in status:
                logger.info(f"Status: {status['error']}")

    def no_more_open_orders(self):
        return len(self.hl.info.open_orders(self.hl.address)) == 0

    def create_orders_batch(self, order_map=None, skip=None, all_gtc=False):
        if skip is None:
            skip = []
        logger.info(f"Creating order batch with all_gtc={all_gtc}")

        if order_map is None:
            order_map = {}

        try:
            self.cancel_own_orders()

            logger.info("Step: syncing positions to weight source")
            self.weights.sync()

            order_map = self.create_orders(order_map, skip=skip, all_gtc=all_gtc)

        except OscillationDetected as e:
            logger.critical(f"{e}")
            raise
        except Exception:
            logger.exception("Error creating order batch")
            raise

        # TODO only wait if any open orders
        if len(order_map) > 0:
            for num in range(self.config.fill_wait_attempts, 0, -1):
                logger.info(
                    f"Waiting {self.config.fill_wait_seconds}s for fills "
                    f"({num} checks left)"
                )
                time.sleep(self.config.fill_wait_seconds)
                if self.no_more_open_orders():
                    logger.info("All orders filled")
                    break
            else:
                logger.info("Fill wait exhausted, orders still open")
        else:
            logger.info("No orders placed this batch")

        logger.info("Batch done")

    def do_yolo_orders(self, skip=None, max_batches=None):
        logger.info("Starting YOLO orders")
        if max_batches is None:
            max_batches = self.config.max_batches

        count = 0
        try:
            while self.weights.more_trades_to_be_done(self.config.min_trade_usd):
                if count >= max_batches:
                    logger.critical(
                        f"Reached max_batches={max_batches} without converging "
                        f"(more trades still to be done). Aborting instead of "
                        f"looping indefinitely (see incidents/zec_loop_2026-07-23)."
                    )
                    raise RuntimeError(
                        f"do_yolo_orders exceeded max_batches={max_batches}"
                    )
                do_all_gtc = count >= self.config.gtc_after_batches
                logger.info(
                    f"Batch {count + 1}/{max_batches}: trades remain above "
                    f"min, all_gtc={do_all_gtc}"
                )
                orders_before = len(self.orders)
                self.create_orders_batch(all_gtc=do_all_gtc, skip=skip)
                count += 1

                if self.config.dry_run:
                    logger.info("DRY RUN: stopping after one batch")
                    break
                if len(self.orders) == orders_before and self.untradeable:
                    logger.warning(
                        f"No orders placed and {sorted(self.untradeable)} cannot be "
                        f"traded at their size precision, stopping"
                    )
                    break
            else:
                logger.info(
                    f"YOLO orders done: no trades above min after {count} "
                    f"batches, {len(self.orders)} orders placed"
                )
        except BaseException:
            logger.critical("Run aborted, cancelling the bot's open orders")
            self._cancel_after_failure()
            raise
        finally:
            # write out whatever reports we can
            if len(self.orders) > 0:
                logger.info("Step: writing reports")
                try:
                    self.reporter.report()
                    self.reporter.report_stats()
                except API_ERRORS:
                    logger.exception("Failed to write reports on exit")
