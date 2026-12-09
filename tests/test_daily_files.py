import pandas as pd
import pytest

from yolo import cli, daily_files
from yolo.store import Store


def _day(index_name="coin", **rows):
    df = pd.DataFrame.from_dict(rows, orient="index")
    df.index.name = index_name
    return df


def _legacy(tmp_path, kind, datestamp, rows):
    path = tmp_path / "data" / f"yolo_{kind}_{datestamp}.csv"
    path.parent.mkdir(exist_ok=True)
    pd.DataFrame(rows).to_csv(path, index=False)


class TestCombinedFile:
    def test_days_are_written_with_a_date_column(self, tmp_path):
        store = Store(str(tmp_path))

        daily_files.write_day(
            store, "initial_state", _day(BTC={"trade": 1}), "2026-08-01"
        )
        daily_files.write_day(
            store, "initial_state", _day(BTC={"trade": 2}), "2026-08-03"
        )

        combined = pd.read_csv(tmp_path / "data" / "yolo_initial_state.csv")
        assert list(combined["date"]) == ["2026-08-01", "2026-08-03"]
        assert daily_files.has_day(store, "initial_state", "2026-08-03")
        assert not daily_files.has_day(store, "initial_state", "2026-08-02")

    def test_read_day_returns_only_that_day_indexed_by_the_id_column(self, tmp_path):
        store = Store(str(tmp_path))
        daily_files.write_day(
            store, "fills", _day("oid", **{"7": {"px": 1.0}}), "2026-08-01"
        )
        daily_files.write_day(
            store, "fills", _day("oid", **{"9": {"px": 2.0}}), "2026-08-02"
        )

        day = daily_files.read_day(store, "fills", "2026-08-02")

        assert list(day.index) == [9]
        assert day.index.name == "oid"
        assert "date" not in day.columns

    def test_missing_day_raises(self, tmp_path):
        with pytest.raises(FileNotFoundError):
            daily_files.read_day(Store(str(tmp_path)), "orders", "2026-08-01")

    def test_rewriting_a_day_replaces_its_rows_only(self, tmp_path):
        store = Store(str(tmp_path))
        daily_files.write_day(store, "summary", _day(ADA={"x": 1}), "2026-08-01")
        daily_files.write_day(store, "summary", _day(ADA={"x": 2}), "2026-08-02")

        daily_files.write_day(store, "summary", _day(ADA={"x": 9}), "2026-08-01")

        combined = pd.read_csv(tmp_path / "data" / "yolo_summary.csv")
        assert list(combined["date"]) == ["2026-08-01", "2026-08-02"]
        assert list(combined["x"]) == [9, 2]

    def test_row_order_within_a_day_is_kept(self, tmp_path):
        store = Store(str(tmp_path))
        rows = _day("oid", **{"5": {"t": 1}, "3": {"t": 2}, "4": {"t": 3}})

        daily_files.write_day(store, "orders", rows, "2026-08-01")

        assert list(daily_files.read_day(store, "orders", "2026-08-01").index) == [
            5,
            3,
            4,
        ]

    def test_duplicate_ids_within_a_day_are_kept(self, tmp_path):
        store = Store(str(tmp_path))
        df = pd.DataFrame({"coin": ["ZEC", "ZEC"], "fill_size": [0.1, 0.2]}).set_index(
            "coin"
        )

        daily_files.write_day(store, "summary", df, "2026-08-01")

        assert len(daily_files.read_day(store, "summary", "2026-08-01")) == 2

    def test_columns_added_later_are_blank_on_older_days(self, tmp_path):
        store = Store(str(tmp_path))
        daily_files.write_day(
            store, "initial_state", _day(BTC={"trade": 1.0}), "2026-08-01"
        )
        daily_files.write_day(
            store,
            "initial_state",
            _day(BTC={"trade": 1.0, "target_weight": 0.1}),
            "2026-08-02",
        )

        assert pd.isna(
            daily_files.read_day(store, "initial_state", "2026-08-01").loc[
                "BTC", "target_weight"
            ]
        )
        assert (
            daily_files.read_day(store, "initial_state", "2026-08-02").loc[
                "BTC", "target_weight"
            ]
            == 0.1
        )


class TestCombineLegacy:
    def test_merges_per_day_files_and_leaves_them_in_place(self, tmp_path):
        store = Store(str(tmp_path))
        _legacy(tmp_path, "fills", "2025-10-26", {"oid": [1, 2], "px": [1.0, 2.0]})
        _legacy(tmp_path, "fills", "2025-10-28", {"oid": [3], "px": [3.0]})

        assert daily_files.combine_legacy(store, "fills") == (2, 0)

        combined = pd.read_csv(tmp_path / "data" / "yolo_fills.csv")
        assert list(combined["date"]) == ["2025-10-26", "2025-10-26", "2025-10-28"]
        assert len(list((tmp_path / "data").glob("yolo_fills_*.csv"))) == 2

    def test_rerun_skips_days_already_combined(self, tmp_path):
        store = Store(str(tmp_path))
        _legacy(tmp_path, "orders", "2025-10-26", {"oid": [1], "size": [1.0]})
        daily_files.combine_legacy(store, "orders")
        _legacy(tmp_path, "orders", "2025-10-27", {"oid": [2], "size": [2.0]})

        assert daily_files.combine_legacy(store, "orders") == (1, 1)
        assert len(pd.read_csv(tmp_path / "data" / "yolo_orders.csv")) == 2

    def test_kinds_do_not_pick_up_each_others_files(self, tmp_path):
        store = Store(str(tmp_path))
        _legacy(
            tmp_path, "initial_state", "2025-10-26", {"coin": ["ADA"], "trade": [1.0]}
        )
        _legacy(tmp_path, "summary", "2025-10-26", {"coin": ["ADA"], "fee": [0.1]})

        daily_files.combine_legacy(store, "summary")

        assert not (tmp_path / "data" / "yolo_initial_state.csv").exists()
        assert list(daily_files.read_day(store, "summary", "2025-10-26").columns) == [
            "fee"
        ]

    def test_columns_differing_between_days_are_unioned(self, tmp_path):
        store = Store(str(tmp_path))
        _legacy(
            tmp_path, "initial_state", "2025-10-26", {"coin": ["ADA"], "trade": [1.0]}
        )
        _legacy(
            tmp_path,
            "initial_state",
            "2026-08-01",
            {"coin": ["ADA"], "trade": [1.0], "target_weight": [0.1]},
        )

        daily_files.combine_legacy(store, "initial_state")

        assert (
            daily_files.read_day(store, "initial_state", "2026-08-01").loc[
                "ADA", "target_weight"
            ]
            == 0.1
        )

    def test_cli_command_combines_every_kind(self, tmp_path, monkeypatch):
        monkeypatch.chdir(tmp_path)
        _legacy(
            tmp_path, "initial_state", "2025-10-26", {"coin": ["ADA"], "trade": [1.0]}
        )
        _legacy(tmp_path, "orders", "2025-10-26", {"oid": [1], "size": [1.0]})
        _legacy(tmp_path, "fills", "2025-10-26", {"oid": [1], "px": [1.0]})
        _legacy(tmp_path, "summary", "2025-10-26", {"coin": ["ADA"], "fee": [0.1]})

        assert cli.main(["combine-daily"]) == 0

        for kind in daily_files.INDEX_COLUMNS:
            assert (tmp_path / "data" / f"yolo_{kind}.csv").exists()
