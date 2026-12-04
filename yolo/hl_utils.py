import logging
import os

import eth_account
from dotenv import load_dotenv
from eth_account.signers.local import LocalAccount
from hyperliquid.exchange import Exchange
from hyperliquid.info import Info
from hyperliquid.utils.constants import MAINNET_API_URL, TESTNET_API_URL

load_dotenv()
logger = logging.getLogger("hl_utils")
# logging.basicConfig(
#     level=logging.DEBUG,
#     format='%(asctime)s %(levelname)s %(name)s %(message)s',
#     datefmt='%Y-%m-%d %H:%M:%S',
#     handlers=[
#         logging.StreamHandler(sys.stdout)
#     ]
# )

USE_TESTNET = False


# from https://github.com/hyperliquid-dex/hyperliquid-python-sdk/blob/master/examples/example_utils.py
def setup_hl(skip_ws=False, perp_dexs=None):
    pk_var = "HYPERLIQUID_TESTNET_PK" if USE_TESTNET else "HYPERLIQUID_PK"
    vault_var = "HYPERLIQUID_TESTNET_VAULT" if USE_TESTNET else "HYPERLIQUID_VAULT"
    api_url = TESTNET_API_URL if USE_TESTNET else MAINNET_API_URL

    debug_key = os.environ[pk_var]
    logger.info(f"Account from key: {debug_key}")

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
        logger.info(
            "Not running the example because the provided account has no equity"
        )
        url = info.base_url.split(".", 1)[1]
        error_string = f"No accountValue:\nIf you think this is a mistake, make sure that {address} has a balance on {url}.\nIf address shown is your API wallet address, update the config to specify the address of your account, not the address of the API wallet."
        raise Exception(error_string)
    exchange = Exchange(account, api_url, account_address=address, perp_dexs=perp_dexs)
    return address, info, exchange


def check_setup():
    hl_address, hl_info, hl_exchange = setup_hl(skip_ws=True)
    print(f"{hl_address=}")
    print(f"{hl_info=}")
    print(f"{hl_exchange=}")

    user_state = hl_info.user_state(hl_address)
    balance = round(float(user_state["marginSummary"]["accountValue"]), 2)
    print(balance)


if __name__ == "__main__":
    check_setup()
