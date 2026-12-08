"""Extract searchable text and tabular data from uploaded PDF documents."""

from __future__ import annotations

import io
import logging
import os
import re
from dataclasses import dataclass
from typing import Any

import pandas as pd
import pdfplumber
import pytesseract
import pymupdf as fitz
from PIL import Image

logger = logging.getLogger(__name__)

MAX_DOCUMENT_CONTEXT_CHARS = 20_000
OCR_TIMEOUT_SECONDS = 15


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

    width = max(len(row) for row in normalized_rows)
    if width == 0:
        return None

    headers = _unique_headers(normalized_rows[0] + [None] * (width - len(normalized_rows[0])))
    body = []
    for row in normalized_rows[1:]:
        padded_row = (row + [None] * width)[:width]
        if all(
            (value or "").casefold() == header.casefold()
            for value, header in zip(padded_row, headers)
        ):
            continue
        body.append(padded_row)
    dataframe = pd.DataFrame(body, columns=headers).dropna(how="all")
    if dataframe.empty:
        return None

    for column in dataframe.columns:
        values = dataframe[column].astype("string").str.replace(",", "", regex=False)
        numeric = pd.to_numeric(values, errors="coerce")
        non_empty_count = int(values.notna().sum())
        numeric_count = int(numeric.notna().sum())
        if non_empty_count and numeric_count / non_empty_count >= 0.8:
            dataframe[column] = numeric

    return dataframe


def _ocr_page(page: fitz.Page, page_number: int) -> str:
    command = os.getenv("TESSERACT_CMD", "").strip()
    if command:
        pytesseract.pytesseract.tesseract_cmd = command

    try:
        pytesseract.get_tesseract_version()
    except pytesseract.TesseractNotFoundError as exc:
        raise PDFProcessingError(
            "This PDF needs OCR, but Tesseract is not installed or configured. "
            "Install Tesseract or set TESSERACT_CMD on the backend.",
            status_code=503,
        ) from exc

    try:
        pixmap = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
        image = Image.frombytes("RGB", (pixmap.width, pixmap.height), pixmap.samples)
        return pytesseract.image_to_string(
            image,
            lang="eng",
            timeout=OCR_TIMEOUT_SECONDS,
        ).strip()
    except RuntimeError as exc:
        logger.warning("OCR timed out on PDF page %d", page_number)
        raise PDFProcessingError(
            f"OCR timed out on page {page_number}. Try a smaller or clearer PDF."
        ) from exc
    except PDFProcessingError:
        raise
    except Exception as exc:
        logger.exception("OCR failed on PDF page %d", page_number)
        raise PDFProcessingError(
            f"OCR could not process page {page_number}."
        ) from exc


def extract_pdf(pdf_bytes: bytes) -> PDFExtraction:
    """Extract PDF text and tables, using OCR for image-based pages."""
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
        for page_index, page in enumerate(document):
            page_number = page_index + 1
            text = page.get_text("text").strip()
            if len(text) < 80 and page.get_images(full=True):
                ocr_text = _ocr_page(page, page_number)
                text = "\n".join(part for part in (text, ocr_text) if part)
                ocr_pages.append(page_number)
            page_texts.append(text)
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
            for page in pdf.pages:
                for rows in page.extract_tables() or []:
                    dataframe = _table_to_dataframe(rows)
                    if dataframe is None:
                        continue
                    table_count += 1
                    key = tuple(str(column) for column in dataframe.columns)
                    tables_by_headers.setdefault(key, []).append(dataframe)
    except Exception as exc:
        logger.exception("PDF table extraction failed")
        raise PDFProcessingError("Tables could not be extracted from this PDF.") from exc

    if tables_by_headers:
        matching_tables = max(
            tables_by_headers.values(),
            key=lambda group: sum(len(table) for table in group),
        )
        dataframe = pd.concat(matching_tables, ignore_index=True)
        dataframe_source = "tables"
    else:
        text_rows = [
            {"Page": page_number, "Text": text[:MAX_DOCUMENT_CONTEXT_CHARS]}
            for page_number, text in enumerate(page_texts, start=1)
            if text
        ]
        if not text_rows:
            raise PDFProcessingError(
                "No readable text or tables were found in this PDF."
            )
        dataframe = pd.DataFrame(text_rows)
        dataframe_source = "page_text"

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
        dataframe_source=dataframe_source,
    )
