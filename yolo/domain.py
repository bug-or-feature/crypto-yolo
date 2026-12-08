from collections.abc import Collection
from dataclasses import dataclass
from datetime import datetime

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

MAX_DECIMALS = 6
# number of times a coin's trade side can reverse (buy -> sell -> buy ...)
# before we treat it as oscillating
MAX_SIDE_REVERSALS = 3

# per-coin trade targets: arrival_price, position, trade, trade_val
Trades = dict[str, dict[str, float]]


def exposure_summary(
    trades: Trades, balance: float, margin_required: float
) -> dict[str, float]:
    """Net/gross USD exposure, margin ratio and leverage before and after the trades."""
    pre = [t["position"] * t["arrival_price"] for t in trades.values()]
    post = [(t["position"] + t["trade"]) * t["arrival_price"] for t in trades.values()]
    summary = {}
    for label, values in (("Pre-Trade", pre), ("Post-Trade", post)):
        gross = sum(abs(v) for v in values)
        summary[f"{label} Net USD Exposure"] = sum(values)
        summary[f"{label} Gross USD Exposure"] = gross
        summary[f"{label} Margin Ratio"] = margin_required * gross / balance
        summary[f"{label} Leverage"] = gross / balance
    return summary


def _relative_gap(target: float, weight: float) -> float:
    gap = target - weight
    return round(gap if target == 0 else gap / target, 2)


def target_deviation_check(
    trades: Trades, balance: float, tolerance: float, skip: Collection[str] = ()
) -> dict[str, dict[str, float | str]]:
    """Per coin, how far the weight before and after the trade is from the target."""
    rows: dict[str, dict[str, float | str]] = {}
    for coin, t in trades.items():
        if coin in skip:
            continue
        target = t["target_weight"]
        current = t["position"] * t["arrival_price"] / balance
        post = (t["position"] + t["trade"]) * t["arrival_price"] / balance
        diff_after = _relative_gap(target, post)
        rows[coin] = {
            "target_weight": target,
            "current_weight": current,
            "post_trade_weight": post,
            "diff_before": _relative_gap(target, current),
            "diff_after": diff_after,
            "ok": "YES" if abs(diff_after) <= tolerance else "NO",
        }
    return rows


def direction_category(value):
    if value > 0.0:
        return "B"
    elif value < 0.0:
        return "A"
    else:
        return ""


class OscillationDetected(RuntimeError):
    # Raised when a coin's trade side has reversed too many times
    def __init__(self, coin: str, history: list):
        self.coin = coin
        self.history = history
        super().__init__(
            f"Oscillation detected for {coin}: side reversed "
            f"{MAX_SIDE_REVERSALS} times (recent sides: {history})"
        )


class TargetCheckFailed(RuntimeError):
    """The trades would leave a coin too far from its target weight, or the check
    could not be done; nothing is traded."""


class KillSwitchTriggered(RuntimeError):
    """A configured trading limit would be exceeded; the run must stop."""


@dataclass
class Order:
    coin: str = ""
    cloid: str | None = None
    size: float | None = None
    side: str | None = None
    limit_price: float = 0.0
    tif: str = "Alo"
    oid: str | None = None
    time: datetime | None = None
    status: str | None = None
