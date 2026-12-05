from typing import Protocol

from yolo.domain import Trades


class WeightSource(Protocol):
    """Supplies per-coin trade targets; the order placement code is source-agnostic."""

    def prepare(self) -> None:
        """One-time setup before the first batch (e.g. wait for fresh weights)."""

    def sync(self) -> None:
        """Push the latest account state to the source before reading trades."""

    def get_trades(self) -> Trades:
        """Current required trades keyed by coin."""

    def more_trades_to_be_done(self, min_trade_usd: float) -> bool:
        """True if any coin still needs a trade larger than the minimum."""

    def close(self) -> None:
        """Release any connections."""
