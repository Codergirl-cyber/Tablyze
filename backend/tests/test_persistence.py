import os
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from persistence import (  # noqa: E402
    SupabaseConfigurationError,
    SupabasePersistenceError,
    persist_dataset_analysis,
)


class SupabasePersistenceTests(unittest.TestCase):
    def setUp(self):
        self.client = MagicMock()
        self.storage = self.client.storage.from_.return_value
        self.storage.create_signed_url.return_value = {
            "signedURL": "https://example.supabase.co/report.pdf",
        }

    @patch.dict(
        os.environ,
        {
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_SECRET_KEY": "test-secret",
        },
    )
    @patch("persistence.create_client")
    def test_uploads_file_and_analysis(self, create_client):
        create_client.return_value = self.client
        csv_bytes = b"measure\n1\n"
        analysis = {"rows": 1}

        report_url = persist_dataset_analysis("test data.csv", csv_bytes, analysis)

        self.client.storage.from_.assert_called_once_with("bucket1")
        csv_upload, report_upload = self.storage.upload.call_args_list
        upload_call = csv_upload
        report_storage_path = report_upload.args[0]
        storage_path = upload_call.args[0]
        self.assertTrue(storage_path.endswith("/test_data.csv"))
        self.assertEqual(upload_call.args[1], csv_bytes)
        self.assertEqual(
            upload_call.kwargs["file_options"],
            {"content-type": "text/csv", "upsert": "false"},
        )
        self.assertTrue(report_storage_path.endswith("/test_data-analysis.pdf"))
        self.assertTrue(report_upload.args[1].startswith(b"%PDF-"))
        self.assertEqual(
            report_upload.kwargs["file_options"],
            {"content-type": "application/pdf", "upsert": "false"},
        )
        self.storage.create_signed_url.assert_called_once_with(
            report_storage_path,
            7 * 24 * 60 * 60,
            options={"download": "test_data-analysis.pdf"},
        )
        self.client.table.assert_called_once_with("dataset_analyses")
        self.client.table.return_value.insert.assert_called_once_with(
            {
                "filename": "test data.csv",
                "storage_path": storage_path,
                "report_storage_path": report_storage_path,
                "file_size": len(csv_bytes),
                "analysis": analysis,
            }
        )
        self.assertEqual(report_url, "https://example.supabase.co/report.pdf")
        create_client.assert_called_once_with(
            "https://example.supabase.co",
            "test-secret",
        )

    @patch.dict(
        os.environ,
        {
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_SECRET_KEY": "test-secret",
            "SUPABASE_STORAGE_BUCKET": "custom-bucket",
        },
    )
    @patch("persistence.create_client")
    def test_uses_configured_storage_bucket(self, create_client):
        create_client.return_value = self.client

        persist_dataset_analysis("data.csv", b"a\n1\n", {"rows": 1})

        self.client.storage.from_.assert_called_once_with("custom-bucket")

    @patch.dict(
        os.environ,
        {
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_SECRET_KEY": "test-secret",
        },
    )
    @patch("persistence.create_client")
    def test_persists_uploaded_pdf_with_pdf_content_type(self, create_client):
        create_client.return_value = self.client
        pdf_bytes = b"%PDF-1.7 source"

        persist_dataset_analysis(
            "report.pdf",
            pdf_bytes,
            {"rows": 1},
            content_type="application/pdf",
        )

        source_upload, _ = self.storage.upload.call_args_list
        self.assertTrue(source_upload.args[0].endswith("/report.pdf"))
        self.assertEqual(source_upload.args[1], pdf_bytes)
        self.assertEqual(
            source_upload.kwargs["file_options"]["content-type"],
            "application/pdf",
        )

    @patch.dict(os.environ, {}, clear=True)
    @patch("persistence.create_client")
    def test_requires_backend_supabase_configuration(self, create_client):
        with self.assertRaises(SupabaseConfigurationError):
            persist_dataset_analysis("data.csv", b"a\n1\n", {"rows": 1})

        create_client.assert_not_called()

    @patch.dict(
        os.environ,
        {
            "SUPABASE_URL": "https://example.supabase.co",
            "SUPABASE_SECRET_KEY": "test-secret",
        },
    )
    @patch("persistence.create_client")
    def test_removes_uploaded_file_if_analysis_insert_fails(self, create_client):
        create_client.return_value = self.client
        self.client.table.return_value.insert.return_value.execute.side_effect = (
            RuntimeError("insert failed")
        )

        with self.assertRaises(SupabasePersistenceError):
            persist_dataset_analysis("data.csv", b"a\n1\n", {"rows": 1})

        csv_path, report_path = [call.args[0] for call in self.storage.upload.call_args_list]
        self.storage.remove.assert_called_once_with([csv_path, report_path])


if __name__ == "__main__":
    unittest.main()
