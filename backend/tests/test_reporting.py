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


if __name__ == "__main__":
    unittest.main()
