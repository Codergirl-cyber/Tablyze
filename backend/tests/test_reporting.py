import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from reporting import generate_analysis_pdf  # noqa: E402


class AnalysisPdfTests(unittest.TestCase):
    def test_generates_pdf_with_full_analysis_payload(self):
        pdf = generate_analysis_pdf(
            "sample.csv",
            {
                "rows": 2,
                "columns": 1,
                "missing_values": {"measure": 1},
            },
        )

        self.assertTrue(pdf.startswith(b"%PDF-"))
        self.assertGreater(len(pdf), 500)

    def test_uses_generic_uploaded_file_label_for_pdf_inputs(self):
        import pymupdf

        pdf = generate_analysis_pdf("quarterly.pdf", {"rows": 3, "columns": 2})
        with pymupdf.open(stream=pdf, filetype="pdf") as document:
            text = "\n".join(page.get_text("text") for page in document)

        self.assertIn("Uploaded file: quarterly.pdf", text)
        self.assertNotIn("CSV file:", text)


if __name__ == "__main__":
    unittest.main()
