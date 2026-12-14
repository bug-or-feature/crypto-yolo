import signal
import sys
from collections.abc import Sequence
from contextlib import contextmanager
from dataclasses import replace
from datetime import datetime, timedelta
from typing import cast

import click
import pandas as pd
from dotenv import load_dotenv
from googleapiclient.errors import HttpError

from yolo import daily_files, logger
from yolo.alerts import failure_text, send_alert, summarise_day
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

DATE = click.DateTime(formats=["%Y-%m-%d"])
DATETIME = click.DateTime(
    formats=["%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"]
)
SOURCE = click.Choice(WEIGHT_SOURCES)

pass_config = click.make_pass_decorator(Config)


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
        run_shadow(
            cast(SheetWeights, yolo.weights),
            cast(ApiWeights, api),
            config,
            yolo.store,
            yolo.clock(),
        )
    except EXPECTED_FAILURES:
        logger.exception("Shadow comparison failed, continuing with the live run")
    finally:
        if api is not None:
            api.close()


def _rebalance(config: Config, source: str | None, skip: Sequence[str]):
    with yolo_session(config, source=source) as yolo:
        yolo.start()
        if config.shadow_compare and isinstance(yolo.weights, SheetWeights):
            _shadow_compare(config, yolo)
        yolo.do_yolo_orders(skip=list(skip))


def _api_weights(yolo: Yolo) -> ApiWeights:
    assert isinstance(yolo.weights, ApiWeights)
    return yolo.weights


ALERTING_COMMANDS = ("run",)


def _alert_failure(ctx: click.Context, error: BaseException):
    config = ctx.obj
    if isinstance(config, Config) and ctx.invoked_subcommand in ALERTING_COMMANDS:
        text = failure_text(ctx.invoked_subcommand, error, build_clock(config)())
        send_alert(config.alert_webhook_url, text)


class YoloGroup(click.Group):
    """Logs command failures, alerts on them and maps expected ones to exit code 1."""

    def invoke(self, ctx: click.Context):
        try:
            return super().invoke(ctx)
        except click.ClickException, click.exceptions.Exit, click.Abort:
            raise
        except EXPECTED_FAILURES as e:
            logger.exception(f"yolo {ctx.invoked_subcommand} failed")
            _alert_failure(ctx, e)
            ctx.exit(1)
        except SystemExit as e:
            if e.code:
                _alert_failure(ctx, e)
            raise
        except Exception as e:
            logger.critical(
                f"yolo {ctx.invoked_subcommand} hit an unexpected error", exc_info=True
            )
            _alert_failure(ctx, e)
            raise


@click.group(cls=YoloGroup)
@click.pass_context
def cli(ctx: click.Context):
    """YOLO trading bot."""
    load_dotenv()
    config = Config.from_env()
    configure_logging(config.log_level)
    ctx.obj = config


@cli.command("run")
@click.option("--source", type=SOURCE, help="Override WEIGHT_SOURCE.")
@click.option(
    "--skip",
    multiple=True,
    metavar="COIN",
    help="Coin to leave untouched (repeatable).",
)
@click.option("--dry-run", is_flag=True, help="Log orders, send none.")
@click.option("--force", is_flag=True, help="Run even if done today.")
@pass_config
def run_command(
    config: Config,
    source: str | None,
    skip: tuple[str, ...],
    dry_run: bool,
    force: bool,
):
    """Run a full rebalance cycle."""
    if dry_run:
        config = replace(config, dry_run=True)
    if config.dry_run:
        logger.info("DRY RUN: no orders will be sent or cancelled, no run marker kept")
        _rebalance(config, source, skip)
        return

    guard = RunGuard(
        Store(config.data_dir),
        lock_ttl=timedelta(minutes=config.lock_ttl_minutes),
        clock=build_clock(config),
    )
    if guard.completed() and not force:
        logger.info("Today's run already completed, nothing to do (--force to rerun)")
        return
    with guard.running(), terminate_as_exit():
        _rebalance(config, source, skip)
        guard.mark_completed()
    _alert_summary(config, guard)


def _alert_summary(config: Config, guard: RunGuard):
    """Daily digest; a failure here must not fail a run that already traded."""
    try:
        day = guard.clock().strftime("%Y-%m-%d")
        send_alert(config.alert_webhook_url, summarise_day(guard.store, day))
    except OSError, KeyError, ValueError:
        logger.exception("Could not build the daily summary alert")


@cli.command("check-run")
@click.option(
    "--by",
    "deadline",
    required=True,
    metavar="HH:MM",
    help="Alert and exit 1 if today's run has not completed after this time.",
)
@pass_config
def check_run_command(config: Config, deadline: str):
    """Dead-man's switch: alert if today's run has not completed by a time."""
    try:
        by = datetime.strptime(deadline, "%H:%M").time()
    except ValueError as e:
        raise click.BadParameter("expected HH:MM", param_hint="--by") from e
    clock = build_clock(config)
    guard = RunGuard(Store(config.data_dir), clock=clock)
    now = clock()
    if now.time() < by:
        logger.info(f"Before the {deadline} deadline, nothing to check")
    elif guard.completed():
        logger.info("Today's run completed")
    else:
        text = f"YOLO has not completed today's run by {deadline} ({now:%Z})."
        logger.error(text)
        send_alert(config.alert_webhook_url, text)
        raise RuntimeError(text)


@cli.command("positions")
@click.option("--coin", help="Only update this coin's position.")
@pass_config
def positions_command(config: Config, coin: str | None):
    """Push HL positions and balances to the sheet."""
    with yolo_session(config, source="sheet", ensure_update=False) as yolo:
        if coin:
            yolo.weights.update_position_for_coin(coin)
        else:
            yolo.weights.sync()


@cli.command("trades")
@click.option("--source", type=SOURCE, help="Override WEIGHT_SOURCE.")
@pass_config
def trades_command(config: Config, source: str | None):
    """Print the current trade targets."""
    with yolo_session(config, source=source, ensure_update=False) as yolo:
        df = pd.DataFrame.from_dict(yolo.weights.get_trades(), orient="index")
        df["side"] = df["trade"].map(direction_category)
        df["trade"] = abs(df["trade"])
        df["trade_val"] = abs(df["trade_val"])
        print_full(df)


@cli.command("report")
@pass_config
def report_command(config: Config):
    """Write today's orders and fills."""
    with yolo_session(config, with_weights=False) as yolo:
        yolo.reporter.report(write_csv=True)


@cli.command("stats")
@click.option("--date", "day", type=DATE, help="Day to summarise (default today).")
@pass_config
def stats_command(config: Config, day: datetime | None):
    """Write the daily summary."""
    datestamp = day.strftime("%Y-%m-%d") if day else None
    with yolo_session(config, with_weights=False) as yolo:
        yolo.reporter.report_stats(datestamp=datestamp, write_csv=True)


@cli.command("fills")
@click.option("--start", type=DATETIME, help="ISO start time (default 09:00 today).")
@click.option("--end", type=DATETIME, help="ISO end time.")
@pass_config
def fills_command(config: Config, start: datetime | None, end: datetime | None):
    """Print recent fills."""
    with yolo_session(config, with_weights=False) as yolo:
        print_full(yolo.reporter.get_recent_fills(start_time=start, end_time=end))


@cli.command("historic-orders")
@click.option("--date", "day", type=DATE, help="Day to list (default today).")
@pass_config
def historic_orders_command(config: Config, day: datetime | None):
    """Print a day's orders."""
    with yolo_session(config, with_weights=False) as yolo:
        print_full(pd.DataFrame(yolo.reporter.get_historic_orders(day)))


@cli.command("order-status")
@click.argument("oid", type=int)
@pass_config
def order_status_command(config: Config, oid: int):
    """Look up an order by id."""
    with yolo_session(config, with_weights=False) as yolo:
        status = yolo.hl.info.query_order_by_oid(yolo.hl.address, oid)
        logger.info(f"order_status for {oid}: {status}")


@cli.command("manual-order")
@click.argument("coin")
@click.argument("size", type=float)
@click.option("--side", type=click.Choice(["B", "A"]), default="B", show_default=True)
@click.option("--tif", default="Alo", show_default=True)
@pass_config
def manual_order_command(config: Config, coin: str, size: float, side: str, tif: str):
    """Place a single limit order."""
    with yolo_session(config, with_weights=False) as yolo:
        yolo.do_manual_order(coin=coin, raw_size=size, side=side, tif=tif)


@cli.command("update-history")
@pass_config
def update_history_command(config: Config):
    """Append the latest API history."""
    with yolo_session(config, source="api") as yolo:
        _api_weights(yolo).update_history()


@cli.command("write-history")
@click.option("--days", type=int, default=10, show_default=True)
@pass_config
def write_history_command(config: Config, days: int):
    """Rebuild history from the API."""
    with yolo_session(config, source="api") as yolo:
        print_full(_api_weights(yolo).write_unrounded_history(days=days).tail(20))


@cli.command("save-api")
@pass_config
def save_api_command(config: Config):
    """Snapshot the API endpoints to JSON."""
    with yolo_session(config, source="api") as yolo:
        for endpoint in ("weights", "volatilities", "historical"):
            _api_weights(yolo).save_api_data(endpoint)


@cli.command("weights")
@pass_config
def weights_command(config: Config):
    """Print the API-derived weights table."""
    with yolo_session(config, source="api") as yolo:
        print_full(_api_weights(yolo).build_weights_df())


@cli.command("shadow")
@click.option("--no-record", is_flag=True, help="Print only, keep no log.")
@pass_config
def shadow_command(config: Config, no_record: bool):
    """Compare sheet and API trade targets, no orders."""
    sheet = build_yolo(config, source="sheet")
    api = build_yolo(config, source="api")
    try:
        assert isinstance(sheet.weights, SheetWeights)
        assert isinstance(api.weights, ApiWeights)
        sheet.weights.prepare()
        api.weights.prepare()
        run_shadow(
            sheet.weights,
            api.weights,
            config,
            sheet.store,
            sheet.clock(),
            write=not no_record,
        )
    finally:
        sheet.shutdown()
        api.shutdown()


@cli.command("shadow-status")
@click.option("--days", type=int, default=14, show_default=True)
@pass_config
def shadow_status_command(config: Config, days: int):
    """Show the sheet/API agreement log."""
    store = Store(config.data_dir)
    print_full(read_log(store).tail(days))
    streak, ready = shadow_status(store, config.shadow_required_days)
    logger.info(
        f"{streak} consecutive days of agreement (need {config.shadow_required_days}): "
        f"{'READY to switch WEIGHT_SOURCE to api' if ready else 'not ready'}"
    )


@cli.command("combine-daily")
@pass_config
def combine_daily_command(config: Config):
    """Merge the per-day initial state, orders, fills and summary CSVs."""
    daily_files.combine_all_legacy(Store(config.data_dir))


@cli.command("test-alert")
@pass_config
def test_alert(config: Config):
    send_alert(config.alert_webhook_url, "Testing alerts")


def main(argv: Sequence[str] | None = None) -> int:
    """Run the CLI and return the exit code; usage errors exit via SystemExit."""
    try:
        result = cli.main(args=argv, prog_name="yolo", standalone_mode=False)
    except click.ClickException as exc:
        exc.show()
        raise SystemExit(exc.exit_code) from exc
    except click.Abort as exc:
        click.echo("Aborted!", err=True)
        raise SystemExit(1) from exc
    return result if isinstance(result, int) else 0


def entrypoint() -> None:
    sys.exit(main())


def run() -> None:
    sys.exit(main(["run"]))


def positions() -> None:
    sys.exit(main(["positions"]))


if __name__ == "__main__":
    entrypoint()
