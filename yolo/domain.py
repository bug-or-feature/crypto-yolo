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

mults = {
    "margin_required": 0.10,
    "trade_buffer": 0.05,
    "momentum_multiplier": 1.10,
    "trend_multiplier": 1.10,
    "carry_multiplier": 0.80,
}

MAX_DECIMALS = 6
# number of times a coin's trade side can reverse (buy -> sell -> buy ...)
# before we treat it as oscillating
MAX_SIDE_REVERSALS = 3

# per-coin trade targets: arrival_price, position, trade, trade_val
Trades = dict[str, dict[str, float]]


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
