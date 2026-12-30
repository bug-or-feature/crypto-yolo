import json
import os
from collections.abc import Callable
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

import requests

from yolo.api_weights import ApiWeights
from yolo.config import Config
from yolo.hl_account import HLAccount
from yolo.hl_utils import setup_hl
from yolo.model import Yolo
from yolo.reporting import Reporter
from yolo.sheet import SheetWeights
from yolo.store import Store
from yolo.weights import WeightSource


def build_hl_account(config: Config) -> HLAccount:
    address, info, exchange = setup_hl(use_testnet=config.use_testnet, skip_ws=True)
    return HLAccount(address=address, info=info, exchange=exchange)


def build_session() -> requests.Session:
    session = requests.Session()
    session.headers.update({"User-Agent": "Mozilla/5.0"})
    return session


def build_clock(config: Config) -> Callable[[], datetime]:
    tz = ZoneInfo(config.timezone)
    return lambda: datetime.now(tz)


def load_google_credentials() -> Any:
    """Service account from the GOOGLE_CREDENTIALS_JSON secret, else the key file."""
    from google.oauth2 import service_account

    raw = os.environ.get("GOOGLE_CREDENTIALS_JSON")
    if raw:
        return service_account.Credentials.from_service_account_info(json.loads(raw))
    return service_account.Credentials.from_service_account_file(
        os.environ["GOOGLE_CREDENTIALS_FILE"]
    )


def build_sheet_weights(
    hl: HLAccount,
    config: Config,
    ensure_update: bool = True,
    clock: Callable[[], datetime] | None = None,
) -> SheetWeights:
    try:
        from googleapiclient.discovery import build
    except ImportError as e:
        raise RuntimeError(
            "The sheet weight source needs the 'sheets' extra: uv sync --extra sheets"
        ) from e
    service = build("sheets", "v4", credentials=load_google_credentials())
    return SheetWeights(
        sheets=service.spreadsheets(),
        ss_id=os.environ["SPREADSHEET_ID"],
        hl=hl,
        ensure_update=ensure_update,
        on_close=service.close,
        max_refresh_attempts=config.weights_refresh_attempts,
        refresh_wait_seconds=config.weights_refresh_wait_seconds,
        **({"clock": clock} if clock else {}),
    )


def build_weight_source(
    config: Config,
    hl: HLAccount,
    store: Store,
    source: str | None = None,
    ensure_update: bool = True,
) -> WeightSource:
    source = source or config.weight_source
    clock = build_clock(config)
    if source == "sheet":
        return build_sheet_weights(hl, config, ensure_update=ensure_update, clock=clock)
    return ApiWeights(
        hl=hl,
        session=build_session(),
        store=store,
        clock=clock,
        config=config,
        ensure_update=ensure_update,
    )


def build_yolo(
    config: Config,
    source: str | None = None,
    with_weights: bool = True,
    ensure_update: bool = True,
) -> Yolo:
    """Wire up the real Hyperliquid, weight source and storage clients."""
    hl = build_hl_account(config)
    store = Store(config.data_dir)
    weights = (
        build_weight_source(config, hl, store, source, ensure_update)
        if with_weights
        else None
    )
    clock = build_clock(config)
    return Yolo(
        hl=hl,
        config=config,
        store=store,
        reporter=Reporter(hl, store, clock=clock),
        weights=weights,
        clock=clock,
    )
