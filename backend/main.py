import os
import io
import json
import math
import sys
import logging
from pathlib import Path

# Ensure the backend directory is in sys.path for serverless and nested imports
BACKEND_DIR = Path(__file__).resolve().parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from dotenv import load_dotenv

load_dotenv(dotenv_path=BACKEND_DIR / ".env", override=False)

from fastapi import FastAPI, UploadFile, File, HTTPException
from fastapi.responses import JSONResponse
from fastapi.middleware.cors import CORSMiddleware
from starlette.concurrency import run_in_threadpool
import pandas as pd
from pydantic import BaseModel, Field
from cache import RedisCache
from analysis import (
    _classify_column,
    _records,
    analyze_dataframe,
    normalize_missing_values,
    to_jsonable,
)
from persistence import (
    SupabaseConfigurationError,
    SupabasePersistenceError,
    persist_dataset_analysis,
)
from agent.agent import AgentError, investigate
from agent.state import dataset_store
from pdf_processing import PDFProcessingError, extract_pdf

# Configure structured logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

_groq_key = os.getenv("GROQ_API_KEY", "")
logger.info(
    "LLM configuration: provider=%s model=%s groq_api_key_present=%s groq_api_key_length=%d",
    os.getenv("LLM_PROVIDER", "<unset>"),
    os.getenv("LLM_MODEL", "llama3.2"),
    bool(_groq_key),
    len(_groq_key),
)
del _groq_key

# ---------------------------------------------------------------------------
# Initialise the Redis cache (fails gracefully if Redis is unavailable)
# ---------------------------------------------------------------------------
cache = RedisCache()

# ---------------------------------------------------------------------------
# CORS Configuration
# Dynamically read allowed origins from env var, or use sensible defaults.
# For Vercel, set CORS_ORIGINS in the backend Dashboard to your frontend URL.
# ---------------------------------------------------------------------------
cors_origins_str = os.getenv(
    "CORS_ORIGINS",
    "http://localhost:3000,https://tablyze.vercel.app,https://tablyze-cssx.vercel.app,https://tablyze-3qkp.vercel.app"
)
allowed_origins = [origin.strip() for origin in cors_origins_str.split(",") if origin.strip()]
logger.info("CORS allowed origins: %s", allowed_origins)

app = FastAPI()
MAX_UPLOAD_BYTES = 10 * 1024 * 1024
UPLOAD_CACHE_ENABLED = False

app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class InvestigateRequest(BaseModel):
    question: str = Field(..., min_length=1, max_length=4000)


@app.get("/")
def home():
    return {"status": "backend running"}


@app.get("/debug/env")
def debug_env():
    """Diagnostic endpoint to check runtime environment (safe, no secrets leaked)."""
    if os.getenv("VERCEL_ENV") == "production" or os.getenv("NODE_ENV") == "production":
        return JSONResponse(content={"error": "Not found"}, status_code=404)

    return {
        "redis_available": cache.available,
        "redis_url_set": bool(os.getenv("REDIS_URL")),
        "cors_origins": allowed_origins,
        "python_version": os.sys.version,
        "dataset_loaded": dataset_store.has_dataset(),
        "llm_provider": os.getenv("LLM_PROVIDER", "<unset>"),
    }


@app.post("/upload")
async def upload(file: UploadFile = File(...)):
    try:
        if not file.filename:
            return JSONResponse(
                content={"error": "Please upload a CSV or PDF file."},
                status_code=400,
            )

        extension = Path(file.filename).suffix.lower()
        if extension not in {".csv", ".pdf"}:
            return JSONResponse(
                content={"error": "Please upload a CSV or PDF file."},
                status_code=400,
            )
        is_pdf = extension == ".pdf"
        file_type = "PDF" if is_pdf else "CSV"

        # Read the upload in bounded chunks so oversized files are rejected early.
        chunks = []
        total_bytes = 0
        while chunk := await file.read(1024 * 1024):
            total_bytes += len(chunk)
            if total_bytes > MAX_UPLOAD_BYTES:
                return JSONResponse(
                    content={"error": f"{file_type} files must be 10 MB or smaller."},
                    status_code=413,
                )
            chunks.append(chunk)

        file_bytes = b"".join(chunks)
        if len(file_bytes) > MAX_UPLOAD_BYTES:
            return JSONResponse(
                content={"error": f"{file_type} files must be 10 MB or smaller."},
                status_code=413,
            )

        # ------------------------------------------------------------------
        # Try fetching cached analysis results for this exact CSV content.
        # ------------------------------------------------------------------
        if UPLOAD_CACHE_ENABLED and not is_pdf:
            try:
                cached = cache.get(file_bytes)
            except Exception as exc:
                logger.warning("Cache lookup failed — proceeding with analysis: %s", exc)
                cached = None

            if cached is not None:
                logger.info("Cache HIT — returning cached analysis")
                dataset_store.set_dataset(
                    normalize_missing_values(pd.read_csv(io.BytesIO(file_bytes))),
                    file.filename,
                    column_types=cached.get("column_types"),
                )
                report_url = await run_in_threadpool(
                    persist_dataset_analysis,
                    file.filename,
                    file_bytes,
                    cached,
                )
                return {**cached, "report_url": report_url}

            logger.info("Cache MISS — performing fresh analysis")

        document_context = None
        pdf_metadata = None
        if is_pdf:
            try:
                extraction = await run_in_threadpool(extract_pdf, file_bytes)
            except PDFProcessingError as exc:
                return JSONResponse(
                    content={"error": str(exc)},
                    status_code=exc.status_code,
                )
            df = extraction.dataframe
            document_context = extraction.document_text
            pdf_metadata = {
                "pages": extraction.page_count,
                "tables_found": extraction.table_count,
                "ocr_pages": extraction.ocr_pages,
                "dataframe_source": extraction.dataframe_source,
            }
        else:
            try:
                df = pd.read_csv(io.BytesIO(file_bytes))
            except (pd.errors.EmptyDataError, pd.errors.ParserError, UnicodeDecodeError) as exc:
                return JSONResponse(
                    content={"error": f"Invalid CSV file: {exc}"},
                    status_code=400,
                )
            except Exception:
                logger.exception("CSV parsing failed unexpectedly")
                return JSONResponse(
                    content={"error": "The CSV file could not be processed."},
                    status_code=422,
                )

        normalized_dataframe = normalize_missing_values(df)
        result = analyze_dataframe(normalized_dataframe)
        if pdf_metadata is not None:
            result["pdf_metadata"] = pdf_metadata
            dataset_store.set_dataset(
                normalized_dataframe,
                file.filename,
                document_context,
                column_types=result.get("column_types"),
            )
        else:
            dataset_store.set_dataset(
                normalized_dataframe,
                file.filename,
                column_types=result.get("column_types"),
            )

        # ------------------------------------------------------------------
        # Store the analysis result in the cache for future requests
        # ------------------------------------------------------------------
        if UPLOAD_CACHE_ENABLED and not is_pdf:
            try:
                cache.set(file_bytes, result)
            except Exception as exc:
                logger.warning("Failed to cache analysis result: %s", exc)

        if is_pdf:
            report_url = await run_in_threadpool(
                persist_dataset_analysis,
                file.filename,
                file_bytes,
                result,
                content_type="application/pdf",
            )
        else:
            report_url = await run_in_threadpool(
                persist_dataset_analysis,
                file.filename,
                file_bytes,
                result,
            )

        return {**result, "report_url": report_url}

    except SupabaseConfigurationError as exc:
        logger.error("Supabase configuration error: %s", exc)
        return JSONResponse(content={"error": str(exc)}, status_code=503)
    except SupabasePersistenceError as exc:
        logger.exception("Supabase persistence failed")
        return JSONResponse(content={"error": str(exc)}, status_code=502)
    except Exception:
        logger.exception("Unexpected error while processing upload")
        return JSONResponse(
            content={"error": "The upload could not be processed."},
            status_code=500,
        )


EXPLORER_CATEGORICAL_VALUE_LIMIT = 500
EXPLORER_CATEGORICAL_THRESHOLD = 100


def _explorer_column_types(dataframe: pd.DataFrame, known_types: dict | None) -> dict[str, str]:
    result: dict[str, str] = {}
    for column in dataframe.columns:
        name = str(column)
        column_type = (known_types or {}).get(name)
        if column_type is None:
            column_type, _ = _classify_column(dataframe[column], column)
        if column_type == "numeric":
            result[name] = "numeric"
        elif column_type == "date":
            result[name] = "date"
        elif column_type in {"boolean", "categorical"}:
            result[name] = (
                "categorical"
                if dataframe[column].nunique(dropna=True)
                <= EXPLORER_CATEGORICAL_THRESHOLD
                else "text"
            )
        else:
            result[name] = "text"
    return result


def _decode_list_parameter(value: str | None, label: str) -> list:
    if value is None:
        return []
    try:
        decoded = json.loads(value)
    except json.JSONDecodeError as exc:
        raise HTTPException(status_code=400, detail=f"{label} must be valid JSON.") from exc
    if not isinstance(decoded, list):
        raise HTTPException(status_code=400, detail=f"{label} must be a JSON array.")
    return decoded


@app.get("/dataset")
def explore_dataset(
    page: int = 1,
    page_size: int = 10,
    search: str = "",
    sort_by: str | None = None,
    sort_order: str = "asc",
    filters: str | None = None,
    filter_columns: str | None = None,
):
    stored = dataset_store.get_dataset()
    if stored is None:
        raise HTTPException(status_code=400, detail="No dataset is currently loaded.")
    if page < 1:
        raise HTTPException(status_code=400, detail="Page must be at least 1.")
    if page_size not in {10, 25, 50, 100}:
        raise HTTPException(status_code=400, detail="Page size must be 10, 25, 50, or 100.")
    if sort_order not in {"asc", "desc"}:
        raise HTTPException(status_code=400, detail="Sort order must be 'asc' or 'desc'.")

    dataframe = stored.dataframe
    column_names = [str(column) for column in dataframe.columns]
    column_types = _explorer_column_types(dataframe, stored.column_types)
    valid_columns = set(column_names)
    query_filters = _decode_list_parameter(filters, "Filters")
    requested_filter_columns = _decode_list_parameter(filter_columns, "Filter columns")

    if sort_by is not None and sort_by not in valid_columns:
        raise HTTPException(status_code=400, detail="Sort column does not exist.")
    if any(not isinstance(column, str) or column not in valid_columns for column in requested_filter_columns):
        raise HTTPException(status_code=400, detail="A filter column does not exist.")
    if len(query_filters) > 50:
        raise HTTPException(status_code=400, detail="A maximum of 50 filters is allowed.")

    mask = pd.Series(True, index=dataframe.index)
    if search:
        search_mask = pd.Series(False, index=dataframe.index)
        for column in dataframe.columns:
            search_mask |= (
                dataframe[column]
                .astype("string")
                .str.contains(search, case=False, regex=False, na=False)
            )
        mask &= search_mask

    prepared_columns: dict[str, pd.Series] = {}
    for item in query_filters:
        if not isinstance(item, dict):
            raise HTTPException(status_code=400, detail="Each filter must be an object.")
        column = item.get("column")
        operator = item.get("operator")
        value = item.get("value")
        if not isinstance(column, str) or column not in valid_columns:
            raise HTTPException(status_code=400, detail="A filter column does not exist.")
        if not isinstance(value, str):
            raise HTTPException(status_code=400, detail="Filter values must be strings.")
        if not isinstance(operator, str):
            raise HTTPException(status_code=400, detail="Filter operator is invalid.")

        column_type = column_types[column]
        allowed_operators = (
            {"equals", "greater_than", "less_than", "between"}
            if column_type == "numeric"
            else {"contains", "equals"}
        )
        if operator not in allowed_operators:
            raise HTTPException(status_code=400, detail="Filter operator is not valid for this column.")
        if column not in prepared_columns:
            _, prepared_columns[column] = _classify_column(
                dataframe[column], column
            )
        series = prepared_columns[column]

        if column_type == "numeric":
            try:
                number = float(value)
                if not math.isfinite(number):
                    raise ValueError
                numeric_series = pd.to_numeric(series, errors="coerce")
                if operator == "equals":
                    condition = numeric_series == number
                elif operator == "greater_than":
                    condition = numeric_series > number
                elif operator == "less_than":
                    condition = numeric_series < number
                else:
                    upper = float(item.get("second_value", ""))
                    if not math.isfinite(upper):
                        raise ValueError
                    condition = (numeric_series >= number) & (numeric_series <= upper)
            except (TypeError, ValueError):
                raise HTTPException(
                    status_code=400,
                    detail="Numeric filters require finite numeric values.",
                ) from None
        else:
            text_series = series.astype("string")
            if column_type == "categorical":
                condition = text_series == value
            elif operator == "contains":
                condition = text_series.str.contains(value, case=False, regex=False, na=False)
            else:
                condition = text_series.str.casefold() == value.casefold()
        mask &= condition.fillna(False)

    filtered = dataframe.loc[mask]
    total_records = len(dataframe)
    matching_records = len(filtered)

    if sort_by is not None:
        if sort_by not in prepared_columns:
            _, prepared_columns[sort_by] = _classify_column(
                dataframe[sort_by], sort_by
            )
        sort_values = prepared_columns[sort_by].loc[filtered.index]
        if column_types[sort_by] in {"text", "categorical"}:
            sort_values = sort_values.astype("string").str.casefold()
        order = sort_values.sort_values(
            ascending=sort_order == "asc",
            na_position="last",
            kind="mergesort",
        ).index
        filtered = filtered.loc[order]

    page_count = max(1, math.ceil(matching_records / page_size))
    start = (page - 1) * page_size
    page_rows = filtered.iloc[start : start + page_size]

    categorical_options: dict[str, list] = {}
    truncated_options: list[str] = []
    for column in set(requested_filter_columns):
        if column_types[column] != "categorical":
            continue
        values = dataframe[column].dropna().unique().tolist()
        if len(values) > EXPLORER_CATEGORICAL_VALUE_LIMIT:
            truncated_options.append(column)
            values = values[:EXPLORER_CATEGORICAL_VALUE_LIMIT]
        categorical_options[column] = [
            to_jsonable(value) for value in values
        ]

    return {
        "column_names": column_names,
        "column_types": column_types,
        "rows": _records(page_rows),
        "total_records": total_records,
        "matching_records": matching_records,
        "page": page,
        "page_size": page_size,
        "page_count": page_count,
        "categorical_options": categorical_options,
        "categorical_options_truncated": truncated_options,
    }


@app.post("/api/agent/investigate")
def agent_investigate(body: InvestigateRequest):
    stored = dataset_store.get_dataset()
    if stored is None:
        return JSONResponse(
            content={
                "error": "No dataset uploaded. Upload a CSV or PDF via POST /upload first.",
                "code": "no_dataset",
            },
            status_code=400,
        )

    try:
        payload = investigate(
            body.question,
            stored.dataframe,
            document_context=stored.document_context,
        )
        return {
            "question": payload["question"],
            "answer": payload["answer"],
            "evidence": payload["evidence"],
            "tools_used": payload["tools_used"],
            "investigation": payload["investigation"],
        }
    except AgentError as exc:
        logger.warning("Agent investigation rejected: code=%s", exc.code)
        if exc.code in {
            "invalid_question",
            "missing_dataframe",
            "invalid_dataframe",
            "empty_dataset",
        }:
            status = 400
        elif exc.code.startswith("llm_"):
            status = 502
        else:
            status = 500
        return JSONResponse(
            content={"error": str(exc), "code": exc.code},
            status_code=status,
        )
    except Exception:
        logger.exception("Agent investigation failed")
        return JSONResponse(
            content={"error": "Investigation could not be completed.", "code": "agent_failure"},
            status_code=500,
        )
