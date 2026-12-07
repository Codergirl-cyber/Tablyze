import io
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import main  # noqa: E402
from pdf_processing import PDFExtraction  # noqa: E402
from persistence import SupabasePersistenceError  # noqa: E402


class UploadPersistenceRouteTests(unittest.IsolatedAsyncioTestCase):
    async def make_upload(self):
        return main.UploadFile(
            filename="dataset.csv",
            file=io.BytesIO(b"measure\n1\n"),
        )

    async def test_upload_persists_analysis_in_backend(self):
        upload = await self.make_upload()
        analysis = {"rows": 1}

        with (
            patch.object(main, "analyze_dataframe", return_value=analysis),
            patch.object(main.dataset_store, "set_dataset"),
            patch.object(main, "run_in_threadpool", new_callable=AsyncMock) as persist,
        ):
            persist.return_value = "https://example.supabase.co/report.pdf"
            result = await main.upload(upload)

        self.assertEqual(
            result,
            {**analysis, "report_url": "https://example.supabase.co/report.pdf"},
        )
        persist.assert_awaited_once_with(
            main.persist_dataset_analysis,
            "dataset.csv",
            b"measure\n1\n",
            analysis,
        )

    async def test_persistence_errors_are_returned_to_the_client(self):
        upload = await self.make_upload()
        error = SupabasePersistenceError("Storage unavailable")

        with (
            patch.object(main, "analyze_dataframe", return_value={"rows": 1}),
            patch.object(main.dataset_store, "set_dataset"),
            patch.object(
                main,
                "run_in_threadpool",
                new_callable=AsyncMock,
                side_effect=error,
            ),
        ):
            response = await main.upload(upload)

        self.assertEqual(response.status_code, 502)
        self.assertIn("Storage unavailable", response.body.decode())

    async def test_pdf_upload_uses_extracted_data_and_pdf_content_type(self):
        upload = main.UploadFile(
            filename="report.pdf",
            file=io.BytesIO(b"%PDF-1.7"),
        )
        dataframe = pd.DataFrame({"revenue": [120, 250]})
        extraction = PDFExtraction(
            dataframe=dataframe,
            document_text="Annual report narrative.",
            page_count=2,
            table_count=1,
            ocr_pages=[2],
            dataframe_source="tables",
        )
        analysis = {"rows": 2, "columns": 1}

        with (
            patch.object(main, "extract_pdf", return_value=extraction),
            patch.object(main, "analyze_dataframe", return_value=analysis),
            patch.object(main.dataset_store, "set_dataset") as set_dataset,
            patch.object(
                main,
                "persist_dataset_analysis",
                return_value="https://example.supabase.co/report.pdf",
            ) as persist,
        ):
            result = await main.upload(upload)

        self.assertEqual(result["pdf_metadata"]["tables_found"], 1)
        self.assertEqual(result["pdf_metadata"]["ocr_pages"], [2])
        set_dataset.assert_called_once_with(
            dataframe,
            "report.pdf",
            "Annual report narrative.",
        )
        persist.assert_called_once_with(
            "report.pdf",
            b"%PDF-1.7",
            {**analysis, "pdf_metadata": result["pdf_metadata"]},
            content_type="application/pdf",
        )


if __name__ == "__main__":
    unittest.main()
