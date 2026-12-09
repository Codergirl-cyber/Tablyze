"""In-memory store for the most recently uploaded dataset (single-process)."""

from __future__ import annotations

import threading
from dataclasses import dataclass

import pandas as pd


@dataclass
class StoredDataset:
    filename: str
    dataframe: pd.DataFrame
    document_context: str | None = None
    column_types: dict[str, str] | None = None


class DatasetStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._current: StoredDataset | None = None

    def set_dataset(
        self,
        dataframe: pd.DataFrame,
        filename: str,
        document_context: str | None = None,
        column_types: dict[str, str] | None = None,
    ) -> None:
        with self._lock:
            self._current = StoredDataset(
                filename=filename or "upload.csv",
                dataframe=dataframe.copy(),
                document_context=document_context,
                column_types=column_types.copy() if column_types else None,
            )

    def get_dataset(self) -> StoredDataset | None:
        with self._lock:
            if self._current is None:
                return None
            return StoredDataset(
                filename=self._current.filename,
                dataframe=self._current.dataframe.copy(),
                document_context=self._current.document_context,
                column_types=(
                    self._current.column_types.copy()
                    if self._current.column_types
                    else None
                ),
            )

    def has_dataset(self) -> bool:
        with self._lock:
            return self._current is not None


dataset_store = DatasetStore()
