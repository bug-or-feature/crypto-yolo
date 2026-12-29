import os
from collections.abc import Mapping
from dataclasses import asdict, dataclass
from zoneinfo import ZoneInfo

HL_ENVS = ("mainnet", "testnet")
WEIGHT_SOURCES = ("sheet", "api")
TRUTHY = ("1", "true", "yes", "on")
MULTIPLIER_SUM = 3.0


@dataclass(frozen=True)
class Config:
    hl_env: str = "testnet"
    weight_source: str = "sheet"
    data_dir: str = "."
    log_level: str = "INFO"
    timezone: str = "UTC"
    min_trade_usd: float = 10.0
    max_batches: int = 30
    gtc_after_batches: int = 2
    fill_wait_attempts: int = 5
    fill_wait_seconds: int = 10
    max_order_errors: int = 6
    # how long to wait for today's weights (sheet or API) before giving up
    weights_refresh_attempts: int = 5
    weights_refresh_wait_seconds: float = 60.0
    lock_ttl_minutes: int = 120
    dry_run: bool = False
    # webhook for failure/summary/missed-run alerts, empty disables
    alert_webhook_url: str = ""
    shadow_compare: bool = False
    shadow_tolerance_usd: float = 25.0
    shadow_tolerance_pct: float = 0.10
    shadow_required_days: int = 5
    # refuse to trade if a coin ends up more than trade_buffer from its target weight
    target_check: bool = True
    # strategy parameters; the three multipliers must sum to MULTIPLIER_SUM
    margin_required: float = 0.10
    trade_buffer: float = 0.05
    momentum_multiplier: float = 1.0
    trend_multiplier: float = 1.0
    carry_multiplier: float = 1.0

    def __post_init__(self):
        total = self.momentum_multiplier + self.trend_multiplier + self.carry_multiplier
        if abs(total - MULTIPLIER_SUM) > 1e-9:
            raise ValueError(
                f"momentum, trend and carry multipliers must sum to "
                f"{MULTIPLIER_SUM}, got {total:.6f}"
            )
        if self.hl_env not in HL_ENVS:
            raise ValueError(f"hl_env must be one of {HL_ENVS}, got {self.hl_env!r}")
        if self.weight_source not in WEIGHT_SOURCES:
            raise ValueError(
                f"weight_source must be one of {WEIGHT_SOURCES}, "
                f"got {self.weight_source!r}"
            )
        try:
            ZoneInfo(self.timezone)
        except (KeyError, ValueError) as e:
            raise ValueError(f"unknown timezone {self.timezone!r}") from e

    def loggable(self) -> dict[str, object]:
        """All settings for the run log, with secret values masked."""
        values = asdict(self)
        values["alert_webhook_url"] = "set" if self.alert_webhook_url else "unset"
        return values

    @property
    def use_testnet(self) -> bool:
        return self.hl_env == "testnet"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Config:
        env = os.environ if env is None else env
        d = cls()
        return cls(
            hl_env=env.get("HL_ENV", d.hl_env),
            weight_source=env.get("WEIGHT_SOURCE", d.weight_source),
            data_dir=env.get("DATA_DIR", d.data_dir),
            log_level=env.get("LOG_LEVEL", d.log_level),
            timezone=env.get("TIMEZONE", d.timezone),
            min_trade_usd=float(env.get("MIN_TRADE_USD", d.min_trade_usd)),
            max_batches=int(env.get("MAX_BATCHES", d.max_batches)),
            gtc_after_batches=int(env.get("GTC_AFTER_BATCHES", d.gtc_after_batches)),
            fill_wait_attempts=int(env.get("FILL_WAIT_ATTEMPTS", d.fill_wait_attempts)),
            fill_wait_seconds=int(env.get("FILL_WAIT_SECONDS", d.fill_wait_seconds)),
            max_order_errors=int(env.get("MAX_ORDER_ERRORS", d.max_order_errors)),
            weights_refresh_attempts=int(
                env.get(
                    "WEIGHTS_REFRESH_ATTEMPTS",
                    env.get("SHEET_REFRESH_ATTEMPTS", d.weights_refresh_attempts),
                )
            ),
            weights_refresh_wait_seconds=float(
                env.get("WEIGHTS_REFRESH_WAIT_SECONDS", d.weights_refresh_wait_seconds)
            ),
            lock_ttl_minutes=int(env.get("LOCK_TTL_MINUTES", d.lock_ttl_minutes)),
            dry_run=env.get("DRY_RUN", "").lower() in TRUTHY,
            alert_webhook_url=env.get("ALERT_WEBHOOK_URL", d.alert_webhook_url),
            shadow_compare=env.get("SHADOW_COMPARE", "").lower() in TRUTHY,
            shadow_tolerance_usd=float(
                env.get("SHADOW_TOLERANCE_USD", d.shadow_tolerance_usd)
            ),
            shadow_tolerance_pct=float(
                env.get("SHADOW_TOLERANCE_PCT", d.shadow_tolerance_pct)
            ),
            shadow_required_days=int(
                env.get("SHADOW_REQUIRED_DAYS", d.shadow_required_days)
            ),
            target_check=env.get("TARGET_CHECK", "1").lower() in TRUTHY,
            margin_required=float(env.get("MARGIN_REQUIRED", d.margin_required)),
            trade_buffer=float(env.get("TRADE_BUFFER", d.trade_buffer)),
            momentum_multiplier=float(
                env.get("MOMENTUM_MULTIPLIER", d.momentum_multiplier)
            ),
            trend_multiplier=float(env.get("TREND_MULTIPLIER", d.trend_multiplier)),
            carry_multiplier=float(env.get("CARRY_MULTIPLIER", d.carry_multiplier)),
        )
