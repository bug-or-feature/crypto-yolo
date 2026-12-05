from dataclasses import dataclass
from typing import Any

from yolo import logger


@dataclass
class HLAccount:
    address: str
    info: Any
    exchange: Any

    def size_map(self) -> dict[str, int]:
        return {a["name"]: a["szDecimals"] for a in self.info.meta()["universe"]}

    def positions(self) -> dict[str, dict]:
        user_state = self.info.user_state(self.address)
        return {
            pos["position"]["coin"]: pos["position"]
            for pos in user_state["assetPositions"]
        }

    @staticmethod
    def balances(user_state: dict) -> dict[str, float]:
        balances = {}
        for bal in user_state["balances"]:
            logger.info(f"{bal['coin']} balance: {bal['total']}")
            balances[bal["coin"]] = round(float(bal["total"]), 2)
        return balances

    def balance(self) -> float:
        logger.info("Getting HL balance")
        abstraction_state = self.info.query_user_abstraction_state(self.address)
        if abstraction_state == "unifiedAccount":
            return self.balances(self.info.spot_user_state(self.address))["USDC"]
        user_state = self.info.user_state(self.address)
        return round(float(user_state["marginSummary"]["accountValue"]), 2)
