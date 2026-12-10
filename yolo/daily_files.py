import pandas as pd

from yolo import logger
from yolo.store import Store

# each kind's per-day table and the column that identifies its rows
INDEX_COLUMNS = {
    "initial_state": "coin",
    "orders": "oid",
    "fills": "oid",
    "summary": "coin",
}


# column names used before the per-day files were renamed, mapped to the current ones
LEGACY_COLUMNS = {
    "orders": {"size": "order_size", "time": "order_time"},
    "fills": {"price": "fill_price", "size": "fill_size", "time": "fill_time"},
}


def _normalise(kind: str, df: pd.DataFrame) -> pd.DataFrame:
    """Fold legacy column names into the current ones, keeping the current values."""
    for old, new in LEGACY_COLUMNS.get(kind, {}).items():
        if old not in df.columns:
            continue
        if new in df.columns:
            df[new] = df[new].combine_first(df[old])
            df = df.drop(columns=old)
        else:
            df = df.rename(columns={old: new})
    return df


def _coerce_ids(kind: str, df: pd.DataFrame) -> pd.DataFrame:
    """Keep numeric order ids as integers even where some rows have none."""
    column = INDEX_COLUMNS[kind]
    if kind in ("orders", "fills") and column in df.columns:
        df[column] = pd.to_numeric(df[column]).astype("Int64")
    return df


def key(kind: str) -> str:
    return f"data/yolo_{kind}.csv"


def legacy_prefix(kind: str) -> str:
    return f"data/yolo_{kind}_"


def _read(store: Store, kind: str) -> pd.DataFrame:
    if not store.exists(key(kind)):
        return pd.DataFrame(columns=["date", INDEX_COLUMNS[kind]])
    df = _normalise(kind, store.read_csv(key(kind), dtype={"date": str}))
    return _coerce_ids(kind, df)


def _write(store: Store, kind: str, df: pd.DataFrame) -> None:
    df = _coerce_ids(kind, df.sort_values("date", kind="stable"))
    store.write_csv(df, key(kind), index=False)


def has_day(store: Store, kind: str, datestamp: str) -> bool:
    return bool((_read(store, kind)["date"] == datestamp).any())


def read_day(store: Store, kind: str, datestamp: str) -> pd.DataFrame:
    """That day's rows indexed by the kind's id column; raises if the day is missing."""
    combined = _read(store, kind)
    day = combined[combined["date"] == datestamp]
    if day.empty:
        raise FileNotFoundError(f"No {kind} rows for {datestamp} in {key(kind)}")
    return day.drop(columns="date").set_index(INDEX_COLUMNS[kind])


def write_day(store: Store, kind: str, df: pd.DataFrame, datestamp: str) -> None:
    """Store a day's rows (indexed by the id column), replacing any already there."""
    new = df.reset_index()
    new.insert(0, "date", datestamp)
    combined = _read(store, kind)
    combined = combined[combined["date"] != datestamp]
    parts = [p for p in (combined, new) if not p.empty]
    _write(store, kind, pd.concat(parts, ignore_index=True) if parts else new)


def combine_legacy(store: Store, kind: str) -> tuple[int, int]:
    """Merge the per-day files of one kind into its combined file, skipping days
    already in it. Returns (days added, days skipped); the per-day files stay."""
    prefix = legacy_prefix(kind)
    existing = set(_read(store, kind)["date"])
    frames, skipped = [], 0
    for path in store.glob(f"{prefix}*.csv"):
        datestamp = path.removeprefix(prefix).removesuffix(".csv")
        if datestamp in existing:
            skipped += 1
            continue
        frame = _normalise(kind, store.read_csv(path))
        frame.insert(0, "date", datestamp)
        frames.append(frame)
    if frames or store.exists(key(kind)):
        parts = [p for p in (_read(store, kind), *frames) if not p.empty]
        _write(store, kind, pd.concat(parts, ignore_index=True))
    logger.info(f"{kind}: combined {len(frames)} days, skipped {skipped} present")
    return len(frames), skipped


def combine_all_legacy(store: Store) -> dict[str, tuple[int, int]]:
    return {kind: combine_legacy(store, kind) for kind in INDEX_COLUMNS}
