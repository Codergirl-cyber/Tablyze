from __future__ import annotations

from dataclasses import dataclass
import io
import logging
import os
from pathlib import Path
import re
from typing import Any
from uuid import uuid4

import pandas as pd
from supabase import create_client

from agent.state import DatasetAccessDenied, DatasetRevisionConflict, StoredDataset
from analysis import normalize_missing_values
from persistence import (
    DEFAULT_STORAGE_BUCKET,
    REPORT_URL_EXPIRY_SECONDS,
    SupabaseConfigurationError,
    SupabasePersistenceError,
)
from reporting import generate_analysis_pdf

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class PersistedDatasetResult:
    dataset_id: str
    report_url: str


def _get_supabase_client():
    supabase_url = os.getenv("SUPABASE_URL", "").strip()
    secret_key = os.getenv("SUPABASE_SECRET_KEY", "").strip()
    storage_bucket = (
        os.getenv("SUPABASE_STORAGE_BUCKET", DEFAULT_STORAGE_BUCKET).strip()
        or DEFAULT_STORAGE_BUCKET
    )

    if not supabase_url or not secret_key:
        raise SupabaseConfigurationError(
            "Supabase persistence is not configured. "
            "Set SUPABASE_URL and SUPABASE_SECRET_KEY in the backend environment."
        )

    try:
        return create_client(supabase_url, secret_key), storage_bucket
    except Exception as exc:
        raise SupabaseConfigurationError(
            "Could not initialize Supabase. Check the backend Supabase settings."
        ) from exc


def serialize_dataframe(dataframe: pd.DataFrame) -> tuple[bytes, str, str]:
    """Serialize a DataFrame, preferring Parquet and falling back to CSV."""
    buffer = io.BytesIO()
    try:
        dataframe.to_parquet(buffer, index=False)
        return buffer.getvalue(), "parquet", "application/vnd.apache.parquet"
    except ImportError:
        csv_bytes = dataframe.to_csv(index=False).encode("utf-8")
        return csv_bytes, "csv", "text/csv"


def deserialize_dataframe(raw_bytes: bytes, fmt: str) -> pd.DataFrame:
    if fmt == "parquet":
        return pd.read_parquet(io.BytesIO(raw_bytes))
    dataframe = pd.read_csv(io.BytesIO(raw_bytes))
    return normalize_missing_values(dataframe)


def _safe_filename(filename: str) -> str:
    return re.sub(r"[^\w\.-]", "_", filename) or "upload"


def _file_type_from_filename(filename: str) -> str:
    suffix = Path(filename).suffix.lower().lstrip(".")
    if suffix in {"csv", "pdf", "png", "jpg", "jpeg"}:
        return suffix
    return "csv"


def _cleanup_storage(storage, paths: list[str]) -> None:
    if not paths:
        return
    try:
        storage.remove(paths)
    except Exception:
        logger.exception("Failed to remove Storage objects during rollback: paths=%s", paths)


def _cleanup_dataset_row(supabase, dataset_id: str) -> None:
    try:
        supabase.table("datasets").delete().eq("dataset_id", dataset_id).execute()
    except Exception:
        logger.exception("Failed to remove dataset row during rollback: dataset_id=%s", dataset_id)


def _cleanup_analysis_row(supabase, storage_path: str) -> None:
    try:
        supabase.table("dataset_analyses").delete().eq("storage_path", storage_path).execute()
    except Exception:
        logger.exception(
            "Failed to remove dataset_analyses row during rollback: storage_path=%s",
            storage_path,
        )


def _rows_from_response(response: Any) -> list[dict[str, Any]]:
    data = getattr(response, "data", None)
    if isinstance(data, list):
        return data
    if isinstance(data, dict):
        return [data]
    return []


class SupabaseDatasetRepository:
    """Centralized repository for user-scoped dataset persistence in Supabase."""

    def create_dataset(
        self,
        *,
        user_id: str,
        filename: str,
        file_bytes: bytes,
        dataframe: pd.DataFrame,
        analysis: dict[str, Any],
        content_type: str = "text/csv",
        column_types: dict[str, str] | None = None,
        document_context: str | None = None,
    ) -> PersistedDatasetResult:
        if not user_id or not user_id.strip():
            raise SupabasePersistenceError("Authenticated user ID is required.")

        supabase, bucket = _get_supabase_client()
        storage = supabase.storage.from_(bucket)

        dataset_id = str(uuid4())
        safe_name = _safe_filename(filename)
        report_filename = f"{safe_name.rsplit('.', 1)[0]}-analysis.pdf"

        original_path = f"{user_id}/{dataset_id}/original/{safe_name}"
        report_path = f"{user_id}/{dataset_id}/reports/{report_filename}"

        rev0_bytes, rev0_format, rev0_mime = serialize_dataframe(dataframe)
        rev0_ext = "parquet" if rev0_format == "parquet" else "csv"
        rev0_path = f"{user_id}/{dataset_id}/versions/rev_0.{rev0_ext}"

        try:
            report_bytes = generate_analysis_pdf(filename, analysis)
        except Exception as exc:
            raise SupabasePersistenceError(
                f"Could not generate the analysis PDF: {exc}"
            ) from exc

        uploaded_paths: list[str] = []
        created_dataset = False
        created_analysis = False

        try:
            storage.upload(
                original_path,
                file_bytes,
                file_options={"content-type": content_type, "upsert": "false"},
            )
            uploaded_paths.append(original_path)

            storage.upload(
                rev0_path,
                rev0_bytes,
                file_options={"content-type": rev0_mime, "upsert": "false"},
            )
            uploaded_paths.append(rev0_path)

            storage.upload(
                report_path,
                report_bytes,
                file_options={"content-type": "application/pdf", "upsert": "false"},
            )
            uploaded_paths.append(report_path)

            signed_url_response = storage.create_signed_url(
                report_path,
                REPORT_URL_EXPIRY_SECONDS,
                options={"download": report_filename},
            )
            report_url = (
                signed_url_response.get("signedURL")
                or signed_url_response.get("signedUrl")
            )
            if not report_url:
                raise RuntimeError("Supabase did not return a signed download URL.")

            supabase.table("datasets").insert(
                {
                    "dataset_id": dataset_id,
                    "user_id": user_id,
                    "original_filename": filename,
                    "file_type": _file_type_from_filename(filename),
                    "current_revision": 0,
                }
            ).execute()
            created_dataset = True

            supabase.table("dataset_versions").insert(
                {
                    "dataset_id": dataset_id,
                    "revision": 0,
                    "storage_path": rev0_path,
                    "cleaning_history": [],
                    "metadata": {
                        "format": rev0_format,
                        "column_types": column_types or {},
                        "original_column_types": column_types or {},
                        "document_context": document_context,
                        "undo_revisions": [],
                    },
                }
            ).execute()

            supabase.table("dataset_analyses").insert(
                {
                    "user_id": user_id,
                    "dataset_id": dataset_id,
                    "filename": filename,
                    "storage_path": original_path,
                    "report_storage_path": report_path,
                    "file_size": len(file_bytes),
                    "analysis": analysis,
                }
            ).execute()
            created_analysis = True
        except Exception as exc:
            if created_analysis:
                _cleanup_analysis_row(supabase, original_path)
            if created_dataset:
                _cleanup_dataset_row(supabase, dataset_id)
            _cleanup_storage(storage, uploaded_paths)
            raise SupabasePersistenceError(
                f"Could not persist dataset to Supabase: {exc}"
            ) from exc

        return PersistedDatasetResult(dataset_id=dataset_id, report_url=report_url)

    def load_dataset(self, user_id: str, dataset_id: str) -> StoredDataset | None:
        supabase, bucket = _get_supabase_client()
        storage = supabase.storage.from_(bucket)

        try:
            ds_resp = (
                supabase.table("datasets")
                .select("*")
                .eq("dataset_id", dataset_id)
                .limit(1)
                .execute()
            )
        except Exception as exc:
            raise SupabasePersistenceError(
                f"Could not query dataset {dataset_id}: {exc}"
            ) from exc
        ds_rows = _rows_from_response(ds_resp)
        if not ds_rows:
            return None

        ds_row = ds_rows[0]
        if ds_row.get("user_id") != user_id:
            raise DatasetAccessDenied("You do not have access to this dataset.")

        versions_resp = (
            supabase.table("dataset_versions")
            .select("*")
            .eq("dataset_id", dataset_id)
            .order("revision", desc=False)
            .execute()
        )
        version_rows = _rows_from_response(versions_resp)
        if not version_rows:
            raise SupabasePersistenceError(
                f"Dataset {dataset_id} has no persisted revisions."
            )

        by_rev = {int(row["revision"]): row for row in version_rows}
        current_rev = int(ds_row.get("current_revision", 0))
        if 0 not in by_rev or current_rev not in by_rev:
            raise SupabasePersistenceError(
                f"Dataset {dataset_id} is missing revision metadata."
            )

        rev0_row = by_rev[0]
        rev0_meta = rev0_row.get("metadata") or {}
        original_df = deserialize_dataframe(
            storage.download(rev0_row["storage_path"]),
            rev0_meta.get("format", "csv"),
        )

        current_row = by_rev[current_rev]
        current_meta = current_row.get("metadata") or {}
        if current_rev == 0:
            cleaned_df = original_df.copy()
        else:
            cleaned_df = deserialize_dataframe(
                storage.download(current_row["storage_path"]),
                current_meta.get("format", "csv"),
            )

        undo_revisions = [int(r) for r in (current_meta.get("undo_revisions") or [])]
        undo_stack: list[tuple[pd.DataFrame, dict[str, str] | None]] = []
        for rev in undo_revisions:
            if rev not in by_rev:
                continue
            undo_row = by_rev[rev]
            undo_meta = undo_row.get("metadata") or {}
            undo_df = (
                original_df.copy()
                if rev == 0
                else deserialize_dataframe(
                    storage.download(undo_row["storage_path"]),
                    undo_meta.get("format", "csv"),
                )
            )
            undo_types = undo_meta.get("column_types") or None
            undo_stack.append((undo_df, undo_types))

        original_types = (
            current_meta.get("original_column_types")
            or rev0_meta.get("original_column_types")
            or rev0_meta.get("column_types")
            or None
        )
        cleaned_types = current_meta.get("column_types") or original_types
        document_context = (
            current_meta.get("document_context")
            or rev0_meta.get("document_context")
        )

        return StoredDataset(
            dataset_id=dataset_id,
            user_id=user_id,
            filename=ds_row["original_filename"],
            dataframe=original_df,
            document_context=document_context,
            column_types=dict(original_types) if original_types else None,
            cleaned_column_types=dict(cleaned_types) if cleaned_types else None,
            cleaned_dataframe=cleaned_df,
            cleaning_history=list(current_row.get("cleaning_history") or []),
            undo_stack=undo_stack,
            undo_revisions=undo_revisions,
            revision=current_rev,
        )

    def load_latest_dataset(self, user_id: str) -> StoredDataset | None:
        supabase, _ = _get_supabase_client()
        try:
            resp = (
                supabase.table("datasets")
                .select("dataset_id")
                .eq("user_id", user_id)
                .order("updated_at", desc=True)
                .limit(1)
                .execute()
            )
        except Exception as exc:
            raise SupabasePersistenceError(
                f"Could not query latest dataset: {exc}"
            ) from exc
        rows = _rows_from_response(resp)
        if not rows:
            return None
        return self.load_dataset(user_id, rows[0]["dataset_id"])

    def save_revision(
        self,
        *,
        user_id: str,
        dataset_id: str,
        expected_revision: int,
        new_revision: int,
        dataframe: pd.DataFrame,
        cleaning_history: list[dict[str, Any]],
        column_types: dict[str, str] | None,
        original_column_types: dict[str, str] | None,
        document_context: str | None,
        undo_revisions: list[int],
    ) -> None:
        supabase, bucket = _get_supabase_client()
        storage = supabase.storage.from_(bucket)

        try:
            ds_resp = (
                supabase.table("datasets")
                .select("dataset_id,user_id,current_revision")
                .eq("dataset_id", dataset_id)
                .limit(1)
                .execute()
            )
        except Exception as exc:
            raise SupabasePersistenceError(
                f"Could not verify dataset revision: {exc}"
            ) from exc
        ds_rows = _rows_from_response(ds_resp)
        if not ds_rows:
            raise SupabasePersistenceError("Dataset not found.")
        if ds_rows[0].get("user_id") != user_id:
            raise DatasetAccessDenied("You do not have access to this dataset.")
        if int(ds_rows[0].get("current_revision", -1)) != expected_revision:
            raise DatasetRevisionConflict("The dataset changed. Refresh and try again.")

        rev_bytes, rev_format, rev_mime = serialize_dataframe(dataframe)
        rev_ext = "parquet" if rev_format == "parquet" else "csv"
        rev_path = f"{user_id}/{dataset_id}/versions/rev_{new_revision}.{rev_ext}"

        storage.upload(
            rev_path,
            rev_bytes,
            file_options={"content-type": rev_mime, "upsert": "false"},
        )

        try:
            supabase.table("dataset_versions").insert(
                {
                    "dataset_id": dataset_id,
                    "revision": new_revision,
                    "storage_path": rev_path,
                    "cleaning_history": cleaning_history,
                    "metadata": {
                        "format": rev_format,
                        "column_types": column_types or {},
                        "original_column_types": original_column_types or {},
                        "document_context": document_context,
                        "undo_revisions": undo_revisions,
                    },
                }
            ).execute()

            update_resp = (
                supabase.table("datasets")
                .update({"current_revision": new_revision})
                .eq("dataset_id", dataset_id)
                .eq("user_id", user_id)
                .eq("current_revision", expected_revision)
                .execute()
            )
            if not _rows_from_response(update_resp):
                raise DatasetRevisionConflict("The dataset changed. Refresh and try again.")
        except DatasetRevisionConflict:
            _cleanup_storage(storage, [rev_path])
            raise
        except Exception as exc:
            _cleanup_storage(storage, [rev_path])
            raise SupabasePersistenceError(
                f"Could not persist revision {new_revision}: {exc}"
            ) from exc

    def delete_dataset(self, user_id: str, dataset_id: str) -> None:
        supabase, bucket = _get_supabase_client()
        storage = supabase.storage.from_(bucket)

        ds_resp = (
            supabase.table("datasets")
            .select("dataset_id,user_id")
            .eq("dataset_id", dataset_id)
            .limit(1)
            .execute()
        )
        ds_rows = _rows_from_response(ds_resp)
        if not ds_rows:
            return
        if ds_rows[0].get("user_id") != user_id:
            raise DatasetAccessDenied("You do not have access to this dataset.")

        versions_resp = (
            supabase.table("dataset_versions")
            .select("storage_path")
            .eq("dataset_id", dataset_id)
            .execute()
        )
        analyses_resp = (
            supabase.table("dataset_analyses")
            .select("storage_path,report_storage_path")
            .eq("dataset_id", dataset_id)
            .execute()
        )

        paths = [
            row["storage_path"]
            for row in _rows_from_response(versions_resp)
            if row.get("storage_path")
        ]
        for row in _rows_from_response(analyses_resp):
            if row.get("storage_path"):
                paths.append(row["storage_path"])
            if row.get("report_storage_path"):
                paths.append(row["report_storage_path"])

        supabase.table("datasets").delete().eq("dataset_id", dataset_id).eq("user_id", user_id).execute()
        _cleanup_storage(storage, list(dict.fromkeys(paths)))


dataset_repository = SupabaseDatasetRepository()
