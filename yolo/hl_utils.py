import logging
import os

import eth_account
from eth_account.signers.local import LocalAccount
from hyperliquid.exchange import Exchange
from hyperliquid.info import Info
from hyperliquid.utils.constants import MAINNET_API_URL, TESTNET_API_URL

logger = logging.getLogger("hl_utils")


# from https://github.com/hyperliquid-dex/hyperliquid-python-sdk/blob/master/examples/example_utils.py
def setup_hl(use_testnet=False, skip_ws=True, perp_dexs=None):
    pk_var = "HYPERLIQUID_TESTNET_PK" if use_testnet else "HYPERLIQUID_PK"
    vault_var = "HYPERLIQUID_TESTNET_VAULT" if use_testnet else "HYPERLIQUID_VAULT"
    api_url = TESTNET_API_URL if use_testnet else MAINNET_API_URL

    account: LocalAccount = eth_account.Account.from_key(os.environ[pk_var])
    address = os.environ[vault_var]
    if address == "":
        address = account.address
    logger.info(f"Running with account address: {address}")
    if address != account.address:
        logger.info(f"Running with agent address: {account.address}")
    info = Info(api_url, skip_ws, perp_dexs=perp_dexs)
    user_state = info.user_state(address)
    spot_user_state = info.spot_user_state(address)
    margin_summary = user_state["marginSummary"]
    if (
        float(margin_summary["accountValue"]) == 0
        and len(spot_user_state["balances"]) == 0
    ):
        url = info.base_url.split(".", 1)[1]
        raise RuntimeError(
            f"Account {address} has no equity on {url}. If this is an API wallet "
            "address, set HYPERLIQUID_VAULT to the main account address."
        )
    exchange = Exchange(account, api_url, account_address=address, perp_dexs=perp_dexs)
    return address, info, exchange


def check_setup():
    hl_address, hl_info, hl_exchange = setup_hl()
    print(f"{hl_address=}")
    print(f"{hl_info=}")
    print(f"{hl_exchange=}")

    user_state = hl_info.user_state(hl_address)
    balance = round(float(user_state["marginSummary"]["accountValue"]), 2)
    print(balance)


if __name__ == "__main__":
    check_setup()
