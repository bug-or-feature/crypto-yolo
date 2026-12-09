import json
from typing import Any

import pandas as pd
from fsspec.core import url_to_fs
from fsspec.implementations.local import LocalFileSystem


class Store:
    """Keyed file storage under a root that is a local directory or an fsspec URL."""

    def __init__(self, root: str = "."):
        self.root = root.rstrip("/") or "/"

    def path(self, key: str) -> str:
        return f"{self.root}/{key}"

    def exists(self, key: str) -> bool:
        fs, path = url_to_fs(self.path(key))
        return fs.exists(path)

    def _prepare(self, key: str) -> str:
        path = self.path(key)
        fs, fs_path = url_to_fs(path)
        if isinstance(fs, LocalFileSystem):
            fs.makedirs(fs._parent(fs_path), exist_ok=True)
        return path

    def read_csv(self, key: str, **kwargs: Any) -> pd.DataFrame:
        return pd.read_csv(self.path(key), **kwargs)

    def write_csv(self, df: pd.DataFrame, key: str, **kwargs: Any) -> None:
        df.to_csv(self._prepare(key), **kwargs)

    def read_parquet(self, key: str) -> pd.DataFrame:
        return pd.read_parquet(self.path(key), engine="pyarrow")

    def write_parquet(self, df: pd.DataFrame, key: str) -> None:
        df.to_parquet(self._prepare(key), engine="pyarrow", index=True)

    def write_json(self, obj: Any, key: str) -> None:
        fs, fs_path = url_to_fs(self._prepare(key))
        with fs.open(fs_path, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)

    def read_json(self, key: str) -> Any:
        fs, fs_path = url_to_fs(self.path(key))
        with fs.open(fs_path, "r", encoding="utf-8") as f:
            return json.load(f)

    def glob(self, pattern: str) -> list[str]:
        """Sorted keys matching a glob pattern relative to the root."""
        fs, root = url_to_fs(self.root)
        prefix = root.rstrip("/") + "/"
        return sorted(p.removeprefix(prefix) for p in fs.glob(self.path(pattern)))

    def delete(self, key: str) -> None:
        fs, fs_path = url_to_fs(self.path(key))
        if fs.exists(fs_path):
            fs.rm(fs_path)
