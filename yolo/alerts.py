from datetime import datetime

import pandas as pd
import requests

from yolo import daily_files, logger
from yolo.store import Store

TIMEOUT_SECONDS = 10


def send_alert(url: str, text: str, session: requests.Session | None = None) -> bool:
    """POST a message to a Slack/Discord-style webhook; never raises."""
    if not url:
        return False
    post = (session or requests).post
    try:
        # both keys so Slack ("text") and Discord ("content") accept it
        resp = post(url, json={"text": text, "content": text}, timeout=TIMEOUT_SECONDS)
        if not resp.ok:
            logger.error(f"Alert webhook returned HTTP {resp.status_code}")
            return False
    except requests.RequestException as e:
        # the webhook URL is a secret, so log only the error class
        logger.error(f"Alert webhook failed: {type(e).__name__}")
        return False
    return True


def summarise_day(store: Store, datestamp: str) -> str:
    """One-paragraph digest of the day's fills from the summary file."""
    try:
        df = daily_files.read_day(store, "summary", datestamp)
    except FileNotFoundError:
        return f"YOLO {datestamp}: run completed, no fills."
    price = pd.to_numeric(df["fill_price"], errors="coerce")
    size = pd.to_numeric(df["fill_size"], errors="coerce")
    fee = pd.to_numeric(df["fee"], errors="coerce").sum()
    notional = (price * size).sum()
    coins = ", ".join(sorted(set(df.index.astype(str))))
    return (
        f"YOLO {datestamp}: run completed, {len(df)} fills "
        f"(${notional:,.0f} notional, ${fee:,.2f} fees) in {coins}."
    )


def failure_text(command: str, error: BaseException, now: datetime) -> str:
    return (
        f"YOLO `{command}` FAILED at {now:%Y-%m-%d %H:%M %Z}: "
        f"{type(error).__name__}: {error}"
    )
