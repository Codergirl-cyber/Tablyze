import io
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image
import pandas as pd
from reportlab.lib import colors
from reportlab.lib.pagesizes import letter
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import (
    PageBreak,
    Paragraph,
    SimpleDocTemplate,
    Table,
    TableStyle,
)
from reportlab.pdfgen import canvas

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pymupdf as fitz  # noqa: E402
from ocr_processing import OCRPageExtraction, OCRProcessingError  # noqa: E402
from analysis import analyze_dataframe  # noqa: E402
from pdf_processing import (  # noqa: E402
    PDFProcessingError,
    _table_to_dataframe,
    extract_pdf,
)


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


def make_multiple_tables_pdf() -> bytes:
    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=letter)

    def table(rows):
        result = Table(rows)
        result.setStyle(
            TableStyle(
                [
                    ("GRID", (0, 0), (-1, -1), 0.5, colors.black),
                    ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ]
            )
        )
        return result

    document.build(
        [
            table([["Product", "Revenue"], ["Alpha", "120"]]),
            PageBreak(),
            table([["Product", "Revenue"], ["Beta", "250"]]),
        ]
    )
    return buffer.getvalue()


def make_incompatible_tables_pdf() -> bytes:
    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=letter)
    tables = []
    for rows in (
        [["Product", "Revenue"], ["Alpha", "120"]],
        [["Region", "Units"], ["North", "3"]],
    ):
        table = Table(rows)
        table.setStyle(TableStyle([("GRID", (0, 0), (-1, -1), 0.5, colors.black)]))
        tables.append(table)
    document.build(tables)
    return buffer.getvalue()


def make_text_only_pdf() -> bytes:
    buffer = io.BytesIO()
    document = SimpleDocTemplate(buffer, pagesize=letter)
    document.build(
        [Paragraph("A searchable document without a table.", getSampleStyleSheet()["BodyText"])]
    )
    return buffer.getvalue()


def make_paragraph_pdf() -> bytes:
    buffer = io.BytesIO()
    document = canvas.Canvas(buffer, pagesize=letter)
    text = document.beginText(72, 720)
    text.setFont("Helvetica", 16)
    for line in (
        "Quarterly report",
        "Revenue increased to 1,250 dollars.",
        "The team shipped 42 products in 2025.",
    ):
        text.textLine(line)
    document.drawText(text)
    document.save()
    return buffer.getvalue()


def make_scanned_pdf(pdf_bytes: bytes) -> bytes:
    source = fitz.open(stream=pdf_bytes, filetype="pdf")
    scanned = fitz.open()
    for source_page in source:
        image = source_page.get_pixmap(
            matrix=fitz.Matrix(2, 2),
            alpha=False,
        ).tobytes("png")
        page = scanned.new_page(
            width=source_page.rect.width,
            height=source_page.rect.height,
        )
        page.insert_image(page.rect, stream=image)
    result = scanned.tobytes()
    scanned.close()
    source.close()
    return result


def make_tilted_student_table_pdf() -> bytes:
    buffer = io.BytesIO()
    document = SimpleDocTemplate(
        buffer,
        pagesize=letter,
        leftMargin=20,
        rightMargin=20,
        topMargin=60,
        bottomMargin=60,
    )
    table = Table(
        [
            ["SID", "Name", "Reg_Id", "Branch", "Email", "Date of Birth"],
            ["S001", "Asha Patel", "REG-1001", "CSE", "asha.patel@example.edu", "2004-01-12"],
            ["S002", "Rohan Mehta", "", "ECE", "rohan.mehta@example.edu", "2003-11-03"],
            ["S003", "Mira Shah", "REG-1003", "IT", "", "2004-05-21"],
            ["S004", "Dev Kumar", "REG-1004", "", "dev.kumar@example.edu", "2003-09-14"],
            ["S005", "Isha Rao", "REG-1005", "ME", "isha.rao@example.edu", ""],
        ],
        colWidths=[55, 90, 90, 70, 165, 90],
        repeatRows=1,
    )
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.6, colors.black),
                ("BACKGROUND", (0, 0), (-1, 0), colors.lightgrey),
                ("FONTSIZE", (0, 0), (-1, -1), 8),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
            ]
        )
    )
    document.build([table])

    source = fitz.open(stream=buffer.getvalue(), filetype="pdf")
    scanned = fitz.open()
    for source_page in source:
        image_bytes = source_page.get_pixmap(
            matrix=fitz.Matrix(2, 2),
            alpha=False,
        ).tobytes("png")
        image = Image.open(io.BytesIO(image_bytes)).rotate(
            1.5,
            resample=Image.Resampling.BICUBIC,
            expand=False,
            fillcolor="white",
        )
        rotated_image = io.BytesIO()
        image.save(rotated_image, format="PNG")
        page = scanned.new_page(
            width=source_page.rect.width,
            height=source_page.rect.height,
        )
        page.insert_image(page.rect, stream=rotated_image.getvalue())

    result = scanned.tobytes()
    scanned.close()
    source.close()
    return result


def make_blank_pdf() -> bytes:
    document = fitz.open()
    document.new_page()
    result = document.tobytes()
    document.close()
    return result


class PDFProcessingTests(unittest.TestCase):
    def test_extracts_table_cells_without_coercing_source_values(self):
        extraction = extract_pdf(make_table_pdf())

        self.assertEqual(extraction.dataframe_source, "tables")
        self.assertEqual(extraction.table_count, 1)
        self.assertEqual(extraction.dataframe.columns.tolist(), ["Product", "Revenue", "Units"])
        self.assertEqual(extraction.dataframe["Revenue"].tolist(), ["1,200", "850"])
        self.assertIn("Alpha", extraction.document_text)
        analysis = analyze_dataframe(extraction.dataframe)
        self.assertEqual(analysis["numeric_summary"]["Revenue"]["mean"], 1025)

    def test_combines_compatible_tables_across_pages_without_duplicate_headers(self):
        extraction = extract_pdf(make_multiple_tables_pdf())

        self.assertEqual(extraction.page_count, 2)
        self.assertEqual(extraction.table_count, 2)
        self.assertEqual(extraction.dataframe.columns.tolist(), ["Product", "Revenue"])
        self.assertEqual(extraction.dataframe["Product"].tolist(), ["Alpha", "Beta"])
        self.assertEqual(extraction.ocr_pages, [])

    def test_rejects_tables_with_incompatible_column_layouts(self):
        with self.assertRaisesRegex(PDFProcessingError, "different column layouts"):
            extract_pdf(make_incompatible_tables_pdf())

    def test_rejects_searchable_pdf_without_tabular_data(self):
        with self.assertRaisesRegex(PDFProcessingError, "No usable tabular data"):
            extract_pdf(make_text_only_pdf())

    def test_extracts_a_scanned_table_and_passes_it_to_analysis(self):
        extraction = extract_pdf(make_scanned_pdf(make_table_pdf()))

        self.assertEqual(extraction.ocr_pages, [1])
        self.assertEqual(extraction.dataframe_source, "tables")
        self.assertEqual(extraction.table_count, 1)
        self.assertEqual(
            extraction.dataframe.columns.tolist(),
            ["Product", "Revenue", "Units"],
        )
        self.assertEqual(extraction.dataframe["Product"].tolist(), ["Alpha", "Beta"])
        self.assertIn("1,200", extraction.document_text)
        self.assertEqual(
            analyze_dataframe(extraction.dataframe)["numeric_summary"]["Revenue"][
                "mean"
            ],
            1025,
        )

    def test_reconstructs_tilted_student_table_with_empty_cells(self):
        with self.assertLogs("pdf_processing", level="DEBUG") as captured:
            extraction = extract_pdf(make_tilted_student_table_pdf())

        self.assertEqual(extraction.dataframe_source, "tables")
        self.assertEqual(extraction.dataframe.shape, (5, 6))
        self.assertEqual(extraction.dataframe.columns[0], "SID")
        self.assertEqual(extraction.dataframe.columns[-1], "Date of Birth")
        self.assertEqual(extraction.dataframe.iloc[1, 0], "S002")
        self.assertTrue(pd.isna(extraction.dataframe.iloc[1, 2]))
        self.assertEqual(extraction.dataframe.iloc[1, 3], "ECE")
        self.assertEqual(
            extraction.dataframe.iloc[1, 4],
            "rohan.mehta@example.edu",
        )
        analysis = analyze_dataframe(extraction.dataframe)
        self.assertEqual(analysis["rows"], 5)
        self.assertEqual(analysis["columns"], 6)

        debug_output = "\n".join(captured.output)
        self.assertIn("OCR text extracted from PDF page 1", debug_output)
        self.assertIn("data_rows=5 columns=6", debug_output)
        self.assertIn("boundaries=", debug_output)
        self.assertIn("reconstructed_table=", debug_output)

    def test_extracts_scanned_paragraphs_as_text_rows(self):
        extraction = extract_pdf(make_scanned_pdf(make_paragraph_pdf()))

        self.assertEqual(extraction.dataframe_source, "ocr_text")
        self.assertEqual(extraction.table_count, 0)
        self.assertTrue(
            extraction.dataframe["Text"].str.contains("1,250", regex=False).any()
        )
        self.assertIn("42 products in 2025", extraction.document_text)

    def test_ocr_processes_scanned_pages_alongside_selectable_pages(self):
        selectable = fitz.open(stream=make_table_pdf(), filetype="pdf")
        scanned = fitz.open(
            stream=make_scanned_pdf(make_table_pdf()),
            filetype="pdf",
        )
        combined = fitz.open()
        combined.insert_pdf(selectable)
        combined.insert_pdf(scanned)
        pdf_bytes = combined.tobytes()
        combined.close()
        selectable.close()
        scanned.close()

        extraction = extract_pdf(pdf_bytes)

        self.assertEqual(extraction.page_count, 2)
        self.assertEqual(extraction.ocr_pages, [2])
        self.assertEqual(extraction.table_count, 2)
        self.assertEqual(
            extraction.dataframe["Product"].tolist(),
            ["Alpha", "Beta", "Alpha", "Beta"],
        )

    def test_ocr_processes_multiple_scanned_pages(self):
        extraction = extract_pdf(make_scanned_pdf(make_multiple_tables_pdf()))

        self.assertEqual(extraction.page_count, 2)
        self.assertEqual(extraction.ocr_pages, [1, 2])
        self.assertEqual(extraction.dataframe["Product"].tolist(), ["Alpha", "Beta"])

    def test_unreadable_scanned_page_fails_without_fabricating_data(self):
        with self.assertRaisesRegex(PDFProcessingError, "No readable text"):
            extract_pdf(make_blank_pdf())

    def test_ocr_engine_failure_returns_a_page_specific_error(self):
        with (
            patch(
                "pdf_processing.extract_ocr_page",
                side_effect=OCRProcessingError("OCR engine unavailable"),
            ),
            self.assertRaisesRegex(PDFProcessingError, "scanned page\\(s\\) 1"),
        ):
            extract_pdf(make_blank_pdf())

    def test_low_confidence_ocr_is_reported_for_review(self):
        ocr_result = OCRPageExtraction(
            text="A low confidence reading: 1250",
            table_rows=[],
            low_confidence=True,
        )
        with patch("pdf_processing.extract_ocr_page", return_value=ocr_result):
            extraction = extract_pdf(make_blank_pdf())

        self.assertEqual(extraction.ocr_low_confidence_pages, [1])
        self.assertEqual(extraction.dataframe["Text"].tolist(), [ocr_result.text])

    def test_removes_repeated_headers_from_table_body(self):
        dataframe = _table_to_dataframe(
            [
                ["Name", "Value"],
                ["Alpha", "1"],
                ["Name", "Value"],
                ["Beta", "2"],
            ]
        )

        self.assertEqual(dataframe["Name"].tolist(), ["Alpha", "Beta"])

    def test_rejects_rows_with_additional_unheaded_cells(self):
        with self.assertRaisesRegex(PDFProcessingError, "inconsistent column counts"):
            _table_to_dataframe(
                [
                    ["Name", "Value"],
                    ["Alpha", "1", "unexpected"],
                ]
            )

    def test_rejects_non_pdf_data(self):
        with self.assertRaises(PDFProcessingError) as raised:
            extract_pdf(b"not a PDF")

        self.assertEqual(raised.exception.status_code, 400)


if __name__ == "__main__":
    unittest.main()
