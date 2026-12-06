import io
import sys
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import main  # noqa: E402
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


if __name__ == "__main__":
    unittest.main()
