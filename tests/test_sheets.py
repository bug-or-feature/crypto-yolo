from googleapiclient.errors import HttpError

from tests.conftest import FakeSheets


class TestGetYthData:
    def test_parses_known_coins_and_skips_unknown(self, yolo_instance):
        ada_row = [
            "ADA",
            "0.65",
            "",
            "",
            "",
            "",
            "",
            "",
            "1,234.56",
            "",
            "",
            "10.5",
            "150.25",
        ]
        unknown_row = [
            "FOO",
            "1.0",
            "",
            "",
            "",
            "",
            "",
            "",
            "100",
            "",
            "",
            "5",
            "5",
        ]
        yolo_instance.sheets = FakeSheets(
            data={"Trades!A15:M24": [ada_row, unknown_row]}
        )
        yolo_instance.ss_id = "test-sheet-id"

        data = yolo_instance.get_yth_data()

        assert "FOO" not in data
        assert data["ADA"]["arrival_price"] == 0.65
        assert data["ADA"]["position"] == 1234.56
        assert data["ADA"]["trade"] == 10.5
        assert data["ADA"]["trade_val"] == 150.25


class TestMoreTradesToBeDone:
    def test_true_when_a_trade_exceeds_minimum(self, yolo_instance):
        yolo_instance.sheets = FakeSheets(
            data={"Trades!M15:M24": [["5"], ["15"], ["-2"]]}
        )
        yolo_instance.ss_id = "test-sheet-id"
        assert yolo_instance.more_trades_to_be_done() is True

    def test_false_when_all_trades_below_minimum(self, yolo_instance):
        yolo_instance.sheets = FakeSheets(
            data={"Trades!M15:M24": [["5"], ["-9"], ["0"]]}
        )
        yolo_instance.ss_id = "test-sheet-id"
        assert yolo_instance.more_trades_to_be_done() is False


class TestGetBalances:
    def test_rounds_balances_by_coin(self, yolo_instance):
        user_state = {
            "balances": [
                {"coin": "USDC", "total": "123.456"},
                {"coin": "HYPE", "total": "10"},
            ]
        }
        balances = yolo_instance.get_balances(user_state)
        assert balances == {"USDC": 123.46, "HYPE": 10.0}


class TestUpdateSheetValues:
    def test_success_updates_store_and_returns_result(self, yolo_instance):
        yolo_instance.sheets = FakeSheets()
        yolo_instance.ss_id = "test-sheet-id"

        result = yolo_instance.update_sheet_values("B3", [[42]])

        assert result["updatedCells"] == 1
        assert yolo_instance.sheets.data["B3"] == [[42]]

    def test_http_error_is_caught_and_returned(self, yolo_instance):
        yolo_instance.sheets = FakeSheets(raise_on={"update"})
        yolo_instance.ss_id = "test-sheet-id"

        result = yolo_instance.update_sheet_values("B3", [[42]])

        assert isinstance(result, HttpError)
