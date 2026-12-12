"""Extract searchable text and tabular data from uploaded PDF documents."""

from __future__ import annotations

import io
import logging
import re
from dataclasses import dataclass
from typing import Any

import pandas as pd
import pdfplumber
import pymupdf as fitz

from ocr_processing import OCRProcessingError, extract_ocr_page

logger = logging.getLogger(__name__)

MAX_DOCUMENT_CONTEXT_CHARS = 20_000
OCR_MAX_IMAGE_DIMENSION = 2400


class PDFProcessingError(Exception):
    """Raised when a PDF cannot be read or contains no usable content."""

    def __init__(self, message: str, status_code: int = 422) -> None:
        super().__init__(message)
        self.status_code = status_code


@dataclass
class PDFExtraction:
    dataframe: pd.DataFrame
    document_text: str
    page_count: int
    table_count: int
    ocr_pages: list[int]
    ocr_failed_pages: list[int]
    ocr_low_confidence_pages: list[int]
    dataframe_source: str


def _clean_cell(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None


def _unique_headers(cells: list[str | None]) -> list[str]:
    headers: list[str] = []
    seen: dict[str, int] = {}
    for index, value in enumerate(cells):
        base = value or f"Column {index + 1}"
        count = seen.get(base.casefold(), 0) + 1
        seen[base.casefold()] = count
        headers.append(base if count == 1 else f"{base}_{count}")
    return headers


def _table_to_dataframe(rows: list[list[Any]]) -> pd.DataFrame | None:
    normalized_rows = [
        [_clean_cell(cell) for cell in row]
        for row in rows
        if any(_clean_cell(cell) is not None for cell in row)
    ]
    if len(normalized_rows) < 2:
        return None

    width = len(normalized_rows[0])
    if width == 0:
        return None

    raw_headers = normalized_rows[0]
    if any(
        any(value is not None for value in row[width:])
        for row in normalized_rows[1:]
    ):
        raise PDFProcessingError(
            "A PDF table contains rows with inconsistent column counts."
        )

    headers = _unique_headers(raw_headers)
    body = []
    for row in normalized_rows[1:]:
        padded_row = (row + [None] * width)[:width]
        if all(
            (value or "").casefold() == (header or "").casefold()
            for value, header in zip(padded_row, raw_headers)
        ):
            continue
        body.append(padded_row)
    dataframe = pd.DataFrame(body, columns=headers).dropna(how="all")
    if dataframe.empty:
        return None

    return dataframe


def _is_scanned_page(page: fitz.Page, page_text: str) -> bool:
    if not page_text:
        return True
    if len(page_text) >= 200:
        return False

    page_area = page.rect.get_area()
    if page_area <= 0:
        return False
    try:
        return any(
            (fitz.Rect(image["bbox"]) & page.rect).get_area() / page_area >= 0.7
            for image in page.get_image_info()
        )
    except Exception:
        logger.exception("Could not inspect image coverage on a PDF page")
        return True


def extract_pdf(pdf_bytes: bytes) -> PDFExtraction:
    """Extract selectable PDF tables and OCR scanned pages when needed."""
    try:
        document = fitz.open(stream=pdf_bytes, filetype="pdf")
    except Exception as exc:
        raise PDFProcessingError("The uploaded file is not a valid PDF.", 400) from exc

    try:
        if document.needs_pass:
            raise PDFProcessingError("Password-protected PDFs are not supported.", 400)
        if document.page_count == 0:
            raise PDFProcessingError("The PDF contains no pages.", 422)

        page_texts: list[str] = []
        ocr_pages: list[int] = []
        ocr_failed_pages: list[int] = []
        ocr_low_confidence_pages: list[int] = []
        ocr_tables: list[pd.DataFrame] = []
        for page_number, page in enumerate(document, start=1):
            page_text = page.get_text("text").strip()
            page_texts.append(page_text)
            if not _is_scanned_page(page, page_text):
                continue

            page_width, page_height = page.rect.width, page.rect.height
            scale = min(
                2.0,
                OCR_MAX_IMAGE_DIMENSION / max(page_width, page_height),
            )
            try:
                image_bytes = page.get_pixmap(
                    matrix=fitz.Matrix(scale, scale),
                    alpha=False,
                ).tobytes("png")
                ocr_result = extract_ocr_page(image_bytes)
            except OCRProcessingError as exc:
                logger.warning("OCR failed on PDF page %d: %s", page_number, exc)
                ocr_failed_pages.append(page_number)
                continue
            except Exception as exc:
                logger.exception("Could not render PDF page %d for OCR", page_number)
                ocr_failed_pages.append(page_number)
                continue

            ocr_pages.append(page_number)
            logger.debug(
                "OCR text extracted from PDF page %d: %r",
                page_number,
                ocr_result.text,
            )
            page_texts[-1] = "\n".join(
                text for text in (page_text, ocr_result.text) if text
            )
            if ocr_result.low_confidence:
                ocr_low_confidence_pages.append(page_number)
            for table_index, rows in enumerate(ocr_result.table_rows):
                table_debug = (
                    ocr_result.table_debug[table_index]
                    if table_index < len(ocr_result.table_debug)
                    else {}
                )
                logger.debug(
                    "OCR table page=%d index=%d boundaries=%s data_rows=%d "
                    "columns=%d reconstructed_table=%r",
                    page_number,
                    table_index + 1,
                    {
                        "bounds": table_debug.get("table_bounds"),
                        "columns": table_debug.get("column_boundaries"),
                    },
                    max(0, len(rows) - 1),
                    max((len(row) for row in rows), default=0),
                    rows,
                )
                dataframe = _table_to_dataframe(rows)
                if dataframe is not None:
                    ocr_tables.append(dataframe)
    except PDFProcessingError:
        raise
    except Exception as exc:
        raise PDFProcessingError("The PDF could not be read.") from exc
    finally:
        document.close()

    tables_by_headers: dict[tuple[str, ...], list[pd.DataFrame]] = {}
    table_count = 0
    try:
        with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
            for page_number, page in enumerate(pdf.pages, start=1):
                if page_number in ocr_pages:
                    continue
                for rows in page.extract_tables() or []:
                    dataframe = _table_to_dataframe(rows)
                    if dataframe is None:
                        continue
                    table_count += 1
                    key = tuple(str(column) for column in dataframe.columns)
                    tables_by_headers.setdefault(key, []).append(dataframe)
        for dataframe in ocr_tables:
            table_count += 1
            key = tuple(str(column) for column in dataframe.columns)
            tables_by_headers.setdefault(key, []).append(dataframe)
    except PDFProcessingError:
        raise
    except Exception as exc:
        logger.exception("PDF table extraction failed")
        raise PDFProcessingError("Tables could not be extracted from this PDF.") from exc

    dataframe_source = "tables"
    if not tables_by_headers:
        if ocr_failed_pages and not any(page_texts):
            failed_pages = ", ".join(str(page) for page in ocr_failed_pages)
            raise PDFProcessingError(
                f"OCR could not read scanned page(s) {failed_pages}. Try a clearer PDF scan."
            )
        if not ocr_pages:
            raise PDFProcessingError(
                "No usable tabular data was found in this PDF. Upload a PDF with selectable table text."
            )

        text_rows = [
            re.sub(r"\s+", " ", line).strip()
            for text in page_texts
            for line in text.splitlines()
            if line.strip()
        ]
        if not text_rows:
            raise PDFProcessingError(
                "No readable text or usable table data was found in this PDF."
            )
        dataframe = pd.DataFrame({"Text": text_rows})
        dataframe_source = "ocr_text"
    elif len(tables_by_headers) > 1:
        raise PDFProcessingError(
            "This PDF contains tables with different column layouts. Upload a PDF with one consistent table structure."
        )
    else:
        matching_tables = next(iter(tables_by_headers.values()))
        dataframe = pd.concat(matching_tables, ignore_index=True)

    document_text = "\n\n".join(
        f"Page {page_number}\n{text}"
        for page_number, text in enumerate(page_texts, start=1)
        if text
    )
    if len(document_text) > MAX_DOCUMENT_CONTEXT_CHARS:
        document_text = (
            document_text[:MAX_DOCUMENT_CONTEXT_CHARS]
            + "\n[Document text truncated for AI analysis.]"
        )
    document_text = re.sub(r"\n{3,}", "\n\n", document_text).strip()

    return PDFExtraction(
        dataframe=dataframe,
        document_text=document_text,
        page_count=len(page_texts),
        table_count=table_count,
        ocr_pages=ocr_pages,
        ocr_failed_pages=ocr_failed_pages,
        ocr_low_confidence_pages=ocr_low_confidence_pages,
        dataframe_source=dataframe_source,
    )
