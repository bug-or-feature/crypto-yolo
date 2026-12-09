import pytest
from googleapiclient.errors import HttpError

from tests.conftest import FakeSheets
from yolo.domain import ROW_MAP
from yolo.hl_account import HLAccount

ADA_ROW = [
    "ADA",
    "0.65",
    "",
    "",
    "",
    "",
    "",
    "",
    1234.56,
    "",
    "",
    "10.5",
    "150.25",
]
UNKNOWN_ROW = ["FOO", "1.0", "", "", "", "", "", "", "100", "", "", "5", "5"]


class TestGetTrades:
    def test_parses_known_coins_and_skips_unknown(self, sheet_weights):
        sheet_weights.sheets = FakeSheets(
            data={"Trades!A15:M24": [ADA_ROW, UNKNOWN_ROW]}
        )

        data = sheet_weights.get_trades()

        assert "FOO" not in data
        assert data["ADA"]["arrival_price"] == 0.65
        assert data["ADA"]["position"] == 1234.56
        assert data["ADA"]["trade"] == 10.5
        assert data["ADA"]["trade_val"] == 150.25
        assert "target_weight" not in data["ADA"]

    def test_reads_the_vol_scaled_target_weight_from_column_h(self, sheet_weights):
        row = [*ADA_ROW]
        row[7] = 0.12
        sheet_weights.sheets = FakeSheets(data={"Trades!A15:M24": [row]})

        assert sheet_weights.get_trades()["ADA"]["target_weight"] == 0.12


class TestMoreTradesToBeDone:
    def test_true_when_a_trade_exceeds_minimum(self, sheet_weights):
        sheet_weights.sheets = FakeSheets(
            data={"Trades!M15:M24": [["5"], ["15"], ["-2"]]}
        )
        assert sheet_weights.more_trades_to_be_done(10.0) is True

    def test_false_when_all_trades_below_minimum(self, sheet_weights):
        sheet_weights.sheets = FakeSheets(
            data={"Trades!M15:M24": [["5"], ["-9"], ["0"]]}
        )
        assert sheet_weights.more_trades_to_be_done(10.0) is False


class TestGetBalances:
    def test_rounds_balances_by_coin(self):
        user_state = {
            "balances": [
                {"coin": "USDC", "total": "123.456"},
                {"coin": "HYPE", "total": "10"},
            ]
        }
        assert HLAccount.balances(user_state) == {"USDC": 123.46, "HYPE": 10.0}


class TestUpdateValues:
    def test_success_updates_store_and_returns_result(self, sheet_weights):
        sheet_weights.sheets = FakeSheets()

        result = sheet_weights.update_values("B3", [[42]])

        assert result["updatedCells"] == 1
        assert sheet_weights.sheets.data["B3"] == [[42]]

    def test_http_error_propagates(self, sheet_weights):
        sheet_weights.sheets = FakeSheets(raise_on={"update"})

        with pytest.raises(HttpError):
            sheet_weights.update_values("B3", [[42]])

    def test_position_update_http_error_propagates(self, sheet_weights, hl):
        hl.info._user_state = {
            "assetPositions": [{"position": {"coin": "BTC", "szi": "0.5"}}]
        }
        sheet_weights.sheets = FakeSheets(raise_on={"batchUpdate"})

        with pytest.raises(HttpError):
            sheet_weights.update_positions()


class TestUpdatePositions:
    def test_writes_every_traded_coin_in_one_batch_ignoring_others(
        self, sheet_weights, hl
    ):
        hl.info._user_state = {
            "assetPositions": [
                {"position": {"coin": "BTC", "szi": "0.5"}},
                {"position": {"coin": "FOO", "szi": "9"}},
            ]
        }
        sheet_weights.sheets = FakeSheets()

        sheet_weights.update_positions()

        written = sheet_weights.sheets.data
        assert set(written) == {f"I{row}" for row in ROW_MAP.values()}
        assert written["I17"] == [["0.5"]]
        assert [c[0] for c in sheet_weights.sheets.calls] == ["batchUpdate"]

    def test_closed_position_is_zeroed_in_the_sheet(self, sheet_weights, hl):
        # ZEC was +0.11 in the sheet, then HL stopped listing it once flat
        sheet_weights.sheets = FakeSheets(data={f"I{ROW_MAP['ZEC']}": [["0.11"]]})
        hl.info._user_state = {
            "assetPositions": [{"position": {"coin": "BTC", "szi": "0.5"}}]
        }

        sheet_weights.update_positions()

        assert sheet_weights.sheets.data[f"I{ROW_MAP['ZEC']}"] == [["0"]]

    def test_single_coin_update_zeroes_a_flat_coin(self, sheet_weights, hl):
        hl.info._user_state = {"assetPositions": []}
        sheet_weights.sheets = FakeSheets()

        sheet_weights.update_position_for_coin("ZEC")

        assert sheet_weights.sheets.data[f"I{ROW_MAP['ZEC']}"] == [["0"]]

    def test_flat_account_zeroes_every_cell(self, sheet_weights, hl):
        hl.info._user_state = {"assetPositions": []}
        sheet_weights.sheets = FakeSheets()

        sheet_weights.update_positions()

        assert all(v == [["0"]] for v in sheet_weights.sheets.data.values())
