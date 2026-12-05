import os

import requests
from google.oauth2 import service_account
from googleapiclient.discovery import build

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


def build_sheet_weights(hl: HLAccount, ensure_update: bool = True) -> SheetWeights:
    creds = service_account.Credentials.from_service_account_file(
        os.environ["GOOGLE_CREDENTIALS_FILE"]
    )
    service = build("sheets", "v4", credentials=creds)
    return SheetWeights(
        sheets=service.spreadsheets(),
        ss_id=os.environ["SPREADSHEET_ID"],
        hl=hl,
        ensure_update=ensure_update,
        on_close=service.close,
    )


def build_weight_source(
    config: Config,
    hl: HLAccount,
    store: Store,
    source: str | None = None,
    ensure_update: bool = True,
) -> WeightSource:
    source = source or config.weight_source
    if source == "sheet":
        return build_sheet_weights(hl, ensure_update=ensure_update)
    return ApiWeights(hl=hl, session=build_session(), store=store)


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
    return Yolo(
        hl=hl,
        config=config,
        store=store,
        reporter=Reporter(hl, store),
        weights=weights,
    )
