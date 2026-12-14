from datetime import date, datetime, timedelta
from typing import Any

import pandas as pd

from yolo import logger
from yolo.api_weights import ApiWeights
from yolo.config import Config
from yolo.domain import Trades
from yolo.reporting import state_key
from yolo.sheet import SheetWeights
from yolo.store import Store
from yolo.util import print_full

LOG_KEY = "data/shadow_log.csv"
LOG_COLUMNS = [
    "date",
    "agree",
    "n_coins",
    "n_disagree",
    "max_abs_diff_usd",
    "disagreeing",
]
# API-side intermediates, to locate where the two calculations diverge
DETAIL_COLUMNS = ["vol", "combo", "uct_weight", "vst_weight"]


def disagreement(
    sheet_val: float, api_val: float, min_usd: float, tol_usd: float, tol_pct: float
) -> str:
    """Why two trade values (USD) disagree, or "" when they agree."""
    if abs(sheet_val) <= min_usd and abs(api_val) <= min_usd:
        return ""
    diff = abs(api_val - sheet_val)
    if diff <= tol_usd:
        return ""
    if sheet_val * api_val < 0:
        return "opposite sides"
    if diff <= tol_pct * max(abs(sheet_val), abs(api_val)):
        return ""
    if abs(sheet_val) <= min_usd:
        return "only api trades"
    if abs(api_val) <= min_usd:
        return "only sheet trades"
    return "size differs"


def compare_trades(
    sheet: Trades,
    api: Trades,
    config: Config,
    api_detail: pd.DataFrame | None = None,
) -> pd.DataFrame:
    """One row per coin with both sources' inputs and outputs and an agree flag."""
    rows = []
    for coin in sorted(set(sheet) | set(api)):
        s, a = sheet.get(coin), api.get(coin)
        row: dict[str, Any] = {"coin": coin}
        for suffix, trade in (("sheet", s), ("api", a)):
            for field in ("arrival_price", "position", "trade", "trade_val"):
                row[f"{field}_{suffix}"] = trade[field] if trade else float("nan")
        if s is None or a is None:
            row["reason"] = f"missing from {'sheet' if s is None else 'api'}"
            row["diff_usd"] = float("nan")
        else:
            row["diff_usd"] = a["trade_val"] - s["trade_val"]
            row["reason"] = disagreement(
                s["trade_val"],
                a["trade_val"],
                config.min_trade_usd,
                config.shadow_tolerance_usd,
                config.shadow_tolerance_pct,
            )
        row["price_diff_pct"] = (
            (a["arrival_price"] / s["arrival_price"] - 1) * 100
            if s and a and s["arrival_price"]
            else float("nan")
        )
        row["agree"] = row["reason"] == ""
        rows.append(row)

    report = pd.DataFrame(rows).set_index("coin")
    if api_detail is not None:
        detail = api_detail[DETAIL_COLUMNS].copy()
        detail.index = detail.index.str.removesuffix("USDT")
        report = report.join(detail.add_prefix("api_"))
    return report


def record(store: Store, report: pd.DataFrame, on: date) -> pd.DataFrame:
    """Persist the day's report and upsert its summary row in the shadow log."""
    store.write_csv(report, state_key("shadow", on.isoformat()))
    bad = report[~report["agree"]]
    row = {
        "date": on.isoformat(),
        "agree": bool(report["agree"].all()),
        "n_coins": len(report),
        "n_disagree": len(bad),
        "max_abs_diff_usd": round(float(report["diff_usd"].abs().max()), 2),
        "disagreeing": " ".join(bad.index),
    }
    log = read_log(store)
    log = log[log["date"] != row["date"]]
    new_row = pd.DataFrame([row], columns=LOG_COLUMNS)
    log = new_row if log.empty else pd.concat([log, new_row], ignore_index=True)
    log = log.sort_values("date").reset_index(drop=True)
    store.write_csv(log, LOG_KEY, index=False)
    return log


def read_log(store: Store) -> pd.DataFrame:
    if not store.exists(LOG_KEY):
        return pd.DataFrame(columns=LOG_COLUMNS)
    return store.read_csv(LOG_KEY, dtype={"date": str, "disagreeing": str})


def consecutive_agreement_days(log: pd.DataFrame) -> int:
    """Length of the run of consecutive calendar days, ending at the latest entry,
    on which the sources agreed."""
    streak = 0
    expected: date | None = None
    for _, row in log.sort_values("date", ascending=False).iterrows():
        day = date.fromisoformat(row["date"])
        if (expected is not None and day != expected) or not row["agree"]:
            break
        streak += 1
        expected = day - timedelta(days=1)
    return streak


def shadow_status(store: Store, required_days: int) -> tuple[int, bool]:
    streak = consecutive_agreement_days(read_log(store))
    return streak, streak >= required_days


def run_shadow(
    sheet: SheetWeights,
    api: ApiWeights,
    config: Config,
    store: Store,
    now: datetime,
    write: bool = True,
) -> pd.DataFrame:
    """Compare the sheet's and the API's trade targets for the current positions."""
    logger.info("Shadow: syncing sheet inputs, then computing both sets of targets")
    sheet.sync()
    report = compare_trades(
        sheet.get_trades(), api.get_trades(), config, api.last_weights_df
    )
    print_full(report)

    n_bad = int((~report["agree"]).sum())
    if n_bad:
        detail = report.loc[~report["agree"], "reason"].to_dict()
        logger.warning(f"Shadow: {n_bad} coins disagree: {detail}")
    else:
        logger.info("Shadow: sheet and API agree on every coin")

    if write:
        log = record(store, report, now.date())
        streak = consecutive_agreement_days(log)
        ready = streak >= config.shadow_required_days
        logger.info(
            f"Shadow: {streak} consecutive days of agreement "
            f"(need {config.shadow_required_days}): "
            f"{'READY to switch to the API' if ready else 'not ready'}"
        )
    return report
