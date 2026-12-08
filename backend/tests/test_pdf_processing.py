import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

import pymupdf as fitz
import pytesseract
from PIL import Image
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.platypus import SimpleDocTemplate, Table, TableStyle

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pdf_processing import PDFProcessingError, extract_pdf  # noqa: E402


def make_table_pdf() -> bytes:
    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=letter)
    table = Table(
        [
            ["Product", "Revenue", "Units"],
            ["Alpha", "1,200", "12"],
            ["Beta", "850", "9"],
        ]
    )
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
            ]
        )
    )
    document.build([table])
    return buffer.getvalue()


def make_scanned_pdf() -> bytes:
    image_buffer = io.BytesIO()
    Image.new("RGB", (200, 100), "white").save(image_buffer, format="PNG")
    document = fitz.open()
    page = document.new_page()
    page.insert_image(page.rect, stream=image_buffer.getvalue())
    pdf_bytes = document.tobytes()
    document.close()
    return pdf_bytes


class PDFProcessingTests(unittest.TestCase):
    def test_extracts_tables_and_converts_numeric_columns(self):
        extraction = extract_pdf(make_table_pdf())

        self.assertEqual(extraction.dataframe_source, "tables")
        self.assertEqual(extraction.table_count, 1)
        self.assertEqual(extraction.dataframe.columns.tolist(), ["Product", "Revenue", "Units"])
        self.assertEqual(extraction.dataframe["Revenue"].tolist(), [1200, 850])
        self.assertIn("Alpha", extraction.document_text)

    def test_ocr_extracts_text_from_image_pages(self):
        with (
            patch("pdf_processing.pytesseract.get_tesseract_version", return_value="5.0"),
            patch("pdf_processing.pytesseract.image_to_string", return_value="Scanned report text"),
        ):
            extraction = extract_pdf(make_scanned_pdf())

        self.assertEqual(extraction.ocr_pages, [1])
        self.assertEqual(extraction.dataframe_source, "page_text")
        self.assertEqual(extraction.dataframe.loc[0, "Text"], "Scanned report text")

    def test_scanned_pdf_reports_missing_tesseract(self):
        with patch(
            "pdf_processing.pytesseract.get_tesseract_version",
            side_effect=pytesseract.TesseractNotFoundError(),
        ):
            with self.assertRaises(PDFProcessingError) as raised:
                extract_pdf(make_scanned_pdf())

        self.assertEqual(raised.exception.status_code, 503)
        self.assertIn("Tesseract is not installed", str(raised.exception))

    def test_rejects_non_pdf_data(self):
        with self.assertRaises(PDFProcessingError) as raised:
            extract_pdf(b"not a PDF")

        self.assertEqual(raised.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
