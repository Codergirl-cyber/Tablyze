"""User-scoped, dataset-ID-keyed store for active datasets."""

from __future__ import annotations

import threading
from dataclasses import dataclass, field
from typing import Any

import pandas as pd


@dataclass
class StoredDataset:
    filename: str
    dataframe: pd.DataFrame
    document_context: str | None = None
    column_types: dict[str, str] | None = None
    cleaned_column_types: dict[str, str] | None = None
    cleaned_dataframe: pd.DataFrame | None = None
    cleaning_history: list[dict[str, Any]] = field(default_factory=list)
    undo_stack: list[tuple[pd.DataFrame, dict[str, str] | None]] = field(default_factory=list)
    undo_revisions: list[int] = field(default_factory=list)
    revision: int = 0
    dataset_id: str = "default"
    user_id: str = "default-user"


@dataclass
class CleaningSnapshot:
    filename: str
    original_dataframe: pd.DataFrame
    dataframe: pd.DataFrame
    column_types: dict[str, str] | None
    history: list[dict[str, Any]]
    revision: int
    document_context: str | None = None
    dataset_id: str = "default"
    user_id: str = "default-user"


class DatasetRevisionConflict(Exception):
    """Raised when a cleaning action was based on a stale dataset revision."""


class DatasetAccessDenied(Exception):
    """Raised when a user attempts to access a dataset they do not own."""


class DatasetStore:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._datasets: dict[str, StoredDataset] = {}
        self._latest_by_user: dict[str, str] = {}

    def set_dataset(
        self,
        dataframe: pd.DataFrame,
        filename: str,
        document_context: str | None = None,
        column_types: dict[str, str] | None = None,
        *,
        dataset_id: str = "default",
        user_id: str = "default-user",
        cleaned_dataframe: pd.DataFrame | None = None,
        cleaned_column_types: dict[str, str] | None = None,
        cleaning_history: list[dict[str, Any]] | None = None,
        undo_stack: list[tuple[pd.DataFrame, dict[str, str] | None]] | None = None,
        undo_revisions: list[int] | None = None,
        revision: int = 0,
    ) -> str:
        with self._lock:
            resolved_id = (dataset_id or "default").strip() or "default"
            resolved_user = (user_id or "default-user").strip() or "default-user"
            existing = self._datasets.get(resolved_id)
            if existing is not None and existing.user_id != resolved_user:
                raise DatasetAccessDenied("You do not have access to this dataset.")

            self._datasets[resolved_id] = StoredDataset(
                dataset_id=resolved_id,
                user_id=resolved_user,
                filename=filename or "upload.csv",
                dataframe=dataframe.copy(),
                document_context=document_context,
                column_types=column_types.copy() if column_types else None,
                cleaned_column_types=(
                    cleaned_column_types.copy()
                    if cleaned_column_types is not None
                    else (column_types.copy() if column_types else None)
                ),
                cleaned_dataframe=(
                    cleaned_dataframe.copy()
                    if cleaned_dataframe is not None
                    else dataframe.copy()
                ),
                cleaning_history=[entry.copy() for entry in (cleaning_history or [])],
                undo_stack=[
                    (frame.copy(), types.copy() if types else None)
                    for frame, types in (undo_stack or [])
                ],
                undo_revisions=list(undo_revisions or []),
                revision=revision,
            )
            self._latest_by_user[resolved_user] = resolved_id
            return resolved_id

    def _resolve_entry(
        self,
        user_id: str = "default-user",
        dataset_id: str | None = None,
    ) -> StoredDataset | None:
        resolved_user = (user_id or "default-user").strip() or "default-user"
        target_id = (
            dataset_id.strip()
            if isinstance(dataset_id, str) and dataset_id.strip()
            else self._latest_by_user.get(resolved_user)
        )
        if not target_id:
            return None
        entry = self._datasets.get(target_id)
        if entry is None:
            return None
        if entry.user_id != resolved_user:
            raise DatasetAccessDenied("You do not have access to this dataset.")
        return entry

    def get_latest_dataset_id(self, user_id: str = "default-user") -> str | None:
        with self._lock:
            resolved_user = (user_id or "default-user").strip() or "default-user"
            return self._latest_by_user.get(resolved_user)

    def get_dataset(
        self,
        user_id: str = "default-user",
        dataset_id: str | None = None,
    ) -> StoredDataset | None:
        with self._lock:
            entry = self._resolve_entry(user_id=user_id, dataset_id=dataset_id)
            if entry is None:
                return None
            return StoredDataset(
                dataset_id=entry.dataset_id,
                user_id=entry.user_id,
                filename=entry.filename,
                dataframe=entry.dataframe.copy(),
                document_context=entry.document_context,
                column_types=entry.column_types.copy() if entry.column_types else None,
                cleaned_column_types=(
                    entry.cleaned_column_types.copy()
                    if entry.cleaned_column_types
                    else None
                ),
                cleaned_dataframe=(
                    entry.cleaned_dataframe.copy()
                    if entry.cleaned_dataframe is not None
                    else entry.dataframe.copy()
                ),
                cleaning_history=[item.copy() for item in entry.cleaning_history],
                undo_stack=[
                    (frame.copy(), types.copy() if types else None)
                    for frame, types in entry.undo_stack
                ],
                undo_revisions=list(entry.undo_revisions),
                revision=entry.revision,
            )

    def get_cleaning_state(
        self,
        user_id: str = "default-user",
        dataset_id: str | None = None,
    ) -> CleaningSnapshot | None:
        with self._lock:
            current = self._resolve_entry(user_id=user_id, dataset_id=dataset_id)
            if current is None:
                return None
            return CleaningSnapshot(
                dataset_id=current.dataset_id,
                user_id=current.user_id,
                filename=current.filename,
                original_dataframe=current.dataframe.copy(),
                dataframe=(
                    current.cleaned_dataframe.copy()
                    if current.cleaned_dataframe is not None
                    else current.dataframe.copy()
                ),
                column_types=(
                    current.cleaned_column_types.copy()
                    if current.cleaned_column_types
                    else None
                ),
                history=[entry.copy() for entry in current.cleaning_history],
                revision=current.revision,
                document_context=current.document_context,
            )

    def commit_cleaning(
        self,
        dataframe: pd.DataFrame,
        operation: dict[str, Any],
        expected_revision: int,
        column_types: dict[str, str] | None = None,
        *,
        user_id: str = "default-user",
        dataset_id: str | None = None,
    ) -> int:
        with self._lock:
            current = self._resolve_entry(user_id=user_id, dataset_id=dataset_id)
            if current is None:
                raise ValueError("No dataset is currently loaded.")
            if current.revision != expected_revision:
                raise DatasetRevisionConflict("The dataset changed. Refresh and preview again.")
            if current.cleaned_dataframe is None:
                current.cleaned_dataframe = current.dataframe.copy()
            current.undo_stack.append(
                (
                    current.cleaned_dataframe.copy(),
                    current.cleaned_column_types.copy()
                    if current.cleaned_column_types
                    else None,
                )
            )
            current.undo_revisions.append(current.revision)
            current.cleaned_dataframe = dataframe.copy()
            current.cleaned_column_types = (
                column_types.copy() if column_types else None
            )
            current.cleaning_history.append(operation.copy())
            current.revision += 1
            self._latest_by_user[current.user_id] = current.dataset_id
            return current.revision

    def undo_cleaning(
        self,
        expected_revision: int,
        *,
        user_id: str = "default-user",
        dataset_id: str | None = None,
    ) -> int:
        with self._lock:
            current = self._resolve_entry(user_id=user_id, dataset_id=dataset_id)
            if current is None:
                raise ValueError("No dataset is currently loaded.")
            if current.revision != expected_revision:
                raise DatasetRevisionConflict("The dataset changed. Refresh before undoing.")
            if not current.undo_stack or not current.cleaning_history:
                raise ValueError("There is no cleaning operation to undo.")
            (
                current.cleaned_dataframe,
                current.cleaned_column_types,
            ) = current.undo_stack.pop()
            if current.undo_revisions:
                current.undo_revisions.pop()
            current.cleaning_history.pop()
            current.revision += 1
            self._latest_by_user[current.user_id] = current.dataset_id
            return current.revision

    def reset_cleaning(
        self,
        expected_revision: int,
        *,
        user_id: str = "default-user",
        dataset_id: str | None = None,
    ) -> int:
        with self._lock:
            current = self._resolve_entry(user_id=user_id, dataset_id=dataset_id)
            if current is None:
                raise ValueError("No dataset is currently loaded.")
            if current.revision != expected_revision:
                raise DatasetRevisionConflict("The dataset changed. Refresh before resetting.")
            current.cleaned_dataframe = current.dataframe.copy()
            current.cleaned_column_types = (
                current.column_types.copy() if current.column_types else None
            )
            current.undo_stack.clear()
            current.undo_revisions.clear()
            current.cleaning_history.clear()
            current.revision += 1
            self._latest_by_user[current.user_id] = current.dataset_id
            return current.revision

    def delete_dataset(
        self,
        user_id: str = "default-user",
        dataset_id: str | None = None,
    ) -> bool:
        with self._lock:
            entry = self._resolve_entry(user_id=user_id, dataset_id=dataset_id)
            if entry is None:
                return False
            self._datasets.pop(entry.dataset_id, None)
            if self._latest_by_user.get(entry.user_id) == entry.dataset_id:
                self._latest_by_user.pop(entry.user_id, None)
            return True

    def has_dataset(
        self,
        user_id: str = "default-user",
        dataset_id: str | None = None,
    ) -> bool:
        with self._lock:
            return self._resolve_entry(user_id=user_id, dataset_id=dataset_id) is not None

    def clear(self) -> None:
        with self._lock:
            self._datasets.clear()
            self._latest_by_user.clear()


dataset_store = DatasetStore()
