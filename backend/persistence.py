import logging
import os
import re
from uuid import uuid4

from supabase import create_client

from reporting import generate_analysis_pdf

logger = logging.getLogger(__name__)

DEFAULT_STORAGE_BUCKET = "bucket1"

REPORT_URL_EXPIRY_SECONDS = 7 * 24 * 60 * 60


class SupabaseConfigurationError(Exception):
    pass


class SupabasePersistenceError(Exception):
    pass


def persist_dataset_analysis(
    filename: str,
    file_bytes: bytes,
    analysis: dict,
    content_type: str = "text/csv",
) -> str:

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
        supabase = create_client(supabase_url, secret_key)

    except Exception as exc:
        raise SupabaseConfigurationError(
            "Could not initialize Supabase. "
            "Check the backend Supabase settings."
        ) from exc

    safe_filename = re.sub(r"[^\w\.-]", "_", filename) or "upload"

    report_filename = (
        f"{safe_filename.rsplit('.', 1)[0]}-analysis.pdf"
    )

    upload_id = uuid4()

    storage_path = f"{upload_id}/{safe_filename}"
    report_storage_path = f"{upload_id}/{report_filename}"

    try:
        report_bytes = generate_analysis_pdf(filename, analysis)

    except Exception as exc:
        raise SupabasePersistenceError(
            f"Could not generate the analysis PDF: {exc}"
        ) from exc

    storage = supabase.storage.from_(storage_bucket)

    uploaded_paths = []

    # Upload the original file.
    try:
        storage.upload(
            storage_path,
            file_bytes,
            file_options={
                "content-type": content_type,
                "upsert": "false",
            },
        )

    except Exception as exc:
        raise SupabasePersistenceError(
            f"Could not save the uploaded file to Supabase Storage: {exc}"
        ) from exc

    # Upload PDF
    try:
        storage.upload(
            report_storage_path,
            report_bytes,
            file_options={
                "content-type": "application/pdf",
                "upsert": "false",
            },
        )

        uploaded_paths.append(report_storage_path)

    except Exception as exc:
        _remove_uploaded_files(storage, [storage_path])

        raise SupabasePersistenceError(
            f"Could not save the analysis PDF to Supabase Storage: {exc}"
        ) from exc

    uploaded_paths.insert(0, storage_path)

    # Generate signed URL
    try:
        signed_url_response = storage.create_signed_url(
            report_storage_path,
            REPORT_URL_EXPIRY_SECONDS,
            options={"download": report_filename},
        )

        report_url = (
            signed_url_response.get("signedURL")
            or signed_url_response.get("signedUrl")
        )

        if not report_url:
            raise RuntimeError(
                "Supabase did not return a signed download URL."
            )

    except Exception as exc:
        _remove_uploaded_files(storage, uploaded_paths)

        raise SupabasePersistenceError(
            f"Could not create a download link for the analysis PDF: {exc}"
        ) from exc

    # Save analysis in database
    try:
        supabase.table("dataset_analyses").insert(
            {
                "filename": filename,
                "storage_path": storage_path,
                "report_storage_path": report_storage_path,
                "file_size": len(file_bytes),
                "analysis": analysis,
            }
        ).execute()

    except Exception as exc:
        _remove_uploaded_files(storage, uploaded_paths)

        raise SupabasePersistenceError(
            f"Could not save the analysis to Supabase: {exc}"
        ) from exc

    return report_url


def _remove_uploaded_files(storage, paths: list[str]) -> None:

    try:
        storage.remove(paths)

    except Exception:
        logger.exception(
            "Could not remove uploaded files after persistence failed: paths=%s",
            paths,
        )
