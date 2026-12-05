import os
from collections.abc import Mapping
from dataclasses import dataclass

HL_ENVS = ("mainnet", "testnet")
WEIGHT_SOURCES = ("sheet", "api")


@dataclass(frozen=True)
class Config:
    hl_env: str = "mainnet"
    weight_source: str = "sheet"
    data_dir: str = "."
    log_level: str = "INFO"
    min_trade_usd: float = 10.0
    max_batches: int = 30
    gtc_after_batches: int = 2
    fill_wait_attempts: int = 5
    fill_wait_seconds: int = 10

    def __post_init__(self):
        if self.hl_env not in HL_ENVS:
            raise ValueError(f"hl_env must be one of {HL_ENVS}, got {self.hl_env!r}")
        if self.weight_source not in WEIGHT_SOURCES:
            raise ValueError(
                f"weight_source must be one of {WEIGHT_SOURCES}, "
                f"got {self.weight_source!r}"
            )

    @property
    def use_testnet(self) -> bool:
        return self.hl_env == "testnet"

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> Config:
        env = os.environ if env is None else env
        defaults = cls()
        return cls(
            hl_env=env.get("HL_ENV", defaults.hl_env),
            weight_source=env.get("WEIGHT_SOURCE", defaults.weight_source),
            data_dir=env.get("DATA_DIR", defaults.data_dir),
            log_level=env.get("LOG_LEVEL", defaults.log_level),
            min_trade_usd=float(env.get("MIN_TRADE_USD", defaults.min_trade_usd)),
            max_batches=int(env.get("MAX_BATCHES", defaults.max_batches)),
            gtc_after_batches=int(
                env.get("GTC_AFTER_BATCHES", defaults.gtc_after_batches)
            ),
            fill_wait_attempts=int(
                env.get("FILL_WAIT_ATTEMPTS", defaults.fill_wait_attempts)
            ),
            fill_wait_seconds=int(
                env.get("FILL_WAIT_SECONDS", defaults.fill_wait_seconds)
            ),
        )
