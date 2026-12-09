import argparse
import signal
import sys
from collections.abc import Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta

import pandas as pd
from dotenv import load_dotenv
from googleapiclient.errors import HttpError

from yolo import daily_files, logger
from yolo.api_weights import ApiWeights
from yolo.config import WEIGHT_SOURCES, Config
from yolo.domain import direction_category
from yolo.factory import build_clock, build_weight_source, build_yolo
from yolo.logging_setup import configure_logging
from yolo.model import API_ERRORS, Yolo
from yolo.run_guard import RunGuard
from yolo.shadow import read_log, run_shadow, shadow_status
from yolo.sheet import SheetWeights
from yolo.store import Store
from yolo.util import print_full

# anything else is a programming error and surfaces as an uncaught traceback
EXPECTED_FAILURES = (*API_ERRORS, RuntimeError, HttpError)


@contextmanager
def yolo_session(config: Config, **kwargs):
    yolo = build_yolo(config, **kwargs)
    try:
        yield yolo
    finally:
        yolo.shutdown()


@contextmanager
def terminate_as_exit():
    """Turn SIGTERM into SystemExit so cleanup (cancelling orders) runs."""

    def handler(signum, frame):
        raise SystemExit(128 + signum)

    previous = signal.signal(signal.SIGTERM, handler)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def _shadow_compare(config: Config, yolo: Yolo):
    """Compare sheet and API targets without ever failing the live run."""
    api = None
    try:
        api = build_weight_source(config, yolo.hl, yolo.store, source="api")
        api.prepare()
        run_shadow(yolo.weights, api, config, yolo.store, yolo.clock())
    except EXPECTED_FAILURES:
        logger.exception("Shadow comparison failed, continuing with the live run")
    finally:
        if api is not None:
            api.close()


def _rebalance(config: Config, args):
    with yolo_session(config, source=args.source) as yolo:
        yolo.start()
        if config.shadow_compare and isinstance(yolo.weights, SheetWeights):
            _shadow_compare(config, yolo)
        yolo.do_yolo_orders(skip=args.skip)


def cmd_run(config: Config, args):
    if args.dry_run:
        config = replace(config, dry_run=True)
    if config.dry_run:
        logger.info("DRY RUN: no orders will be sent or cancelled, no run marker kept")
        _rebalance(config, args)
        return

    guard = RunGuard(
        Store(config.data_dir),
        lock_ttl=timedelta(minutes=config.lock_ttl_minutes),
        clock=build_clock(config),
    )
    if guard.completed() and not args.force:
        logger.info("Today's run already completed, nothing to do (--force to rerun)")
        return
    with guard.running(), terminate_as_exit():
        _rebalance(config, args)
        guard.mark_completed()


def cmd_positions(config: Config, args):
    with yolo_session(config, source="sheet", ensure_update=False) as yolo:
        if args.coin:
            yolo.weights.update_position_for_coin(args.coin)
        else:
            yolo.weights.sync()


def cmd_trades(config: Config, args):
    with yolo_session(config, source=args.source, ensure_update=False) as yolo:
        df = pd.DataFrame.from_dict(yolo.weights.get_trades(), orient="index")
        df["side"] = df["trade"].map(direction_category)
        df["trade"] = abs(df["trade"])
        df["trade_val"] = abs(df["trade_val"])
        print_full(df)


def cmd_report(config: Config, args):
    with yolo_session(config, with_weights=False) as yolo:
        yolo.reporter.report(write_csv=True)


def cmd_stats(config: Config, args):
    with yolo_session(config, with_weights=False) as yolo:
        yolo.reporter.report_stats(datestamp=args.date, write_csv=True)


def cmd_fills(config: Config, args):
    with yolo_session(config, with_weights=False) as yolo:
        df = yolo.reporter.get_recent_fills(start_time=args.start, end_time=args.end)
        print_full(df)


def cmd_historic_orders(config: Config, args):
    with yolo_session(config, with_weights=False) as yolo:
        print_full(pd.DataFrame(yolo.reporter.get_historic_orders(args.date)))


def cmd_order_status(config: Config, args):
    with yolo_session(config, with_weights=False) as yolo:
        status = yolo.hl.info.query_order_by_oid(yolo.hl.address, args.oid)
        logger.info(f"order_status for {args.oid}: {status}")


def cmd_manual_order(config: Config, args):
    with yolo_session(config, with_weights=False) as yolo:
        yolo.do_manual_order(
            coin=args.coin, raw_size=args.size, side=args.side, tif=args.tif
        )


def _api_weights(yolo: Yolo) -> ApiWeights:
    assert isinstance(yolo.weights, ApiWeights)
    return yolo.weights


def cmd_update_history(config: Config, args):
    with yolo_session(config, source="api") as yolo:
        _api_weights(yolo).update_history()


def cmd_write_history(config: Config, args):
    with yolo_session(config, source="api") as yolo:
        print_full(_api_weights(yolo).write_unrounded_history(days=args.days).tail(20))


def cmd_save_api(config: Config, args):
    with yolo_session(config, source="api") as yolo:
        for endpoint in ("weights", "volatilities", "historical"):
            _api_weights(yolo).save_api_data(endpoint)


def cmd_weights(config: Config, args):
    with yolo_session(config, source="api") as yolo:
        print_full(_api_weights(yolo).build_weights_df())


def cmd_shadow(config: Config, args):
    sheet = build_yolo(config, source="sheet")
    api = build_yolo(config, source="api")
    try:
        sheet.weights.prepare()
        api.weights.prepare()
        run_shadow(
            sheet.weights,
            api.weights,
            config,
            sheet.store,
            sheet.clock(),
            write=not args.no_record,
        )
    finally:
        sheet.shutdown()
        api.shutdown()


def cmd_shadow_status(config: Config, args):
    store = Store(config.data_dir)
    print_full(read_log(store).tail(args.days))
    streak, ready = shadow_status(store, config.shadow_required_days)
    logger.info(
        f"{streak} consecutive days of agreement (need {config.shadow_required_days}): "
        f"{'READY to switch WEIGHT_SOURCE to api' if ready else 'not ready'}"
    )


def cmd_combine_daily(config: Config, args):
    daily_files.combine_all_legacy(Store(config.data_dir))


def _datetime(value: str) -> datetime:
    return datetime.fromisoformat(value)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="yolo", description="YOLO trading bot")
    sub = parser.add_subparsers(dest="command", required=True)

    def add(name, func, help_text):
        p = sub.add_parser(name, help=help_text)
        p.set_defaults(func=func)
        return p

    p = add("run", cmd_run, "run a full rebalance cycle")
    p.add_argument("--source", choices=WEIGHT_SOURCES, help="override WEIGHT_SOURCE")
    p.add_argument("--skip", nargs="*", default=[], help="coins to leave untouched")
    p.add_argument("--dry-run", action="store_true", help="log orders, send none")
    p.add_argument("--force", action="store_true", help="run even if done today")

    p = add("positions", cmd_positions, "push HL positions/balances to the sheet")
    p.add_argument("--coin", help="only update this coin's position")

    p = add("trades", cmd_trades, "print the current trade targets")
    p.add_argument("--source", choices=WEIGHT_SOURCES, help="override WEIGHT_SOURCE")

    add("report", cmd_report, "write today's orders and fills CSVs")

    p = add("stats", cmd_stats, "write the daily summary CSV")
    p.add_argument("--date", help="YYYY-MM-DD, default today")

    p = add("fills", cmd_fills, "print recent fills")
    p.add_argument("--start", type=_datetime)
    p.add_argument("--end", type=_datetime)

    p = add("historic-orders", cmd_historic_orders, "print a day's orders")
    p.add_argument("--date", help="YYYY-MM-DD, default today")

    p = add("order-status", cmd_order_status, "look up an order by id")
    p.add_argument("oid", type=int)

    p = add("manual-order", cmd_manual_order, "place a single limit order")
    p.add_argument("coin")
    p.add_argument("size", type=float)
    p.add_argument("--side", choices=["B", "A"], default="B")
    p.add_argument("--tif", default="Alo")

    add("update-history", cmd_update_history, "append the latest API history")

    p = add("write-history", cmd_write_history, "rebuild history from the API")
    p.add_argument("--days", type=int, default=10)

    add("save-api", cmd_save_api, "snapshot the API endpoints to JSON")
    add("weights", cmd_weights, "print the API-derived weights table")
    p = add("shadow", cmd_shadow, "compare sheet vs API trade targets, no orders")
    p.add_argument("--no-record", action="store_true", help="print only, keep no log")

    p = add("shadow-status", cmd_shadow_status, "show the sheet/API agreement log")
    p.add_argument("--days", type=int, default=14)

    add(
        "combine-daily",
        cmd_combine_daily,
        "merge the per-day initial state, orders, fills and summary CSVs",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    load_dotenv()
    args = build_parser().parse_args(argv)
    config = Config.from_env()
    configure_logging(config.log_level)
    try:
        args.func(config, args)
    except EXPECTED_FAILURES:
        logger.exception(f"yolo {args.command} failed")
        return 1
    except Exception:
        logger.critical(f"yolo {args.command} hit an unexpected error", exc_info=True)
        raise
    return 0


def run() -> None:
    sys.exit(main(["run"]))


def positions() -> None:
    sys.exit(main(["positions"]))


if __name__ == "__main__":
    sys.exit(main())
