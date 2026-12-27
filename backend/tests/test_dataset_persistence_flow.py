from types import SimpleNamespace
import sys
from pathlib import Path
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from agent.state import DatasetAccessDenied, DatasetRevisionConflict  # noqa: E402
from dataset_repository import SupabaseDatasetRepository  # noqa: E402
import main  # noqa: E402
from persistence import SupabasePersistenceError  # noqa: E402


class _FakeStorageBucket:
    def __init__(self, fail_on_path_contains: str | None = None):
        self.objects: dict[str, bytes] = {}
        self.fail_on_path_contains = fail_on_path_contains

    def upload(self, path: str, data: bytes, file_options=None):
        if self.fail_on_path_contains and self.fail_on_path_contains in path:
            raise RuntimeError("Simulated storage upload failure")
        self.objects[path] = data
        return {"path": path}

    def download(self, path: str) -> bytes:
        if path not in self.objects:
            raise KeyError(path)
        return self.objects[path]

    def remove(self, paths: list[str]):
        for path in paths:
            self.objects.pop(path, None)
        return {"removed": paths}

    def create_signed_url(self, path: str, expires_in: int, options=None):
        return {"signedURL": f"https://example.supabase.co/signed/{path}"}


class _FakeQuery:
    def __init__(self, tables: dict[str, list[dict]], table_name: str, fail_on_table: str | None):
        self.tables = tables
        self.table_name = table_name
        self.fail_on_table = fail_on_table
        self._op = "select"
        self._payload = None
        self._filters: list[tuple[str, object]] = []
        self._order_col: str | None = None
        self._order_desc = False
        self._limit: int | None = None

    def select(self, *_args):
        self._op = "select"
        return self

    def insert(self, payload: dict):
        self._op = "insert"
        self._payload = dict(payload)
        return self

    def update(self, payload: dict):
        self._op = "update"
        self._payload = dict(payload)
        return self

    def delete(self):
        self._op = "delete"
        return self

    def eq(self, col: str, value: object):
        self._filters.append((col, value))
        return self

    def order(self, col: str, desc: bool = False):
        self._order_col = col
        self._order_desc = desc
        return self

    def limit(self, count: int):
        self._limit = count
        return self

    def _matches(self, row: dict) -> bool:
        return all(row.get(col) == val for col, val in self._filters)

    def execute(self):
        if self.fail_on_table == self.table_name and self._op in {"insert", "update"}:
            raise RuntimeError(f"Simulated DB failure on {self.table_name}")

        rows = self.tables[self.table_name]
        if self._op == "insert":
            rows.append(self._payload)
            return SimpleNamespace(data=[self._payload])

        if self._op == "select":
            matched = [dict(r) for r in rows if self._matches(r)]
            if self._order_col:
                matched.sort(
                    key=lambda r: r.get(self._order_col, 0),
                    reverse=self._order_desc,
                )
            if self._limit is not None:
                matched = matched[: self._limit]
            return SimpleNamespace(data=matched)

        if self._op == "update":
            updated = []
            for row in rows:
                if self._matches(row):
                    row.update(self._payload)
                    updated.append(dict(row))
            return SimpleNamespace(data=updated)

        if self._op == "delete":
            kept = []
            deleted = []
            for row in rows:
                if self._matches(row):
                    deleted.append(dict(row))
                else:
                    kept.append(row)
            self.tables[self.table_name] = kept
            if self.table_name == "datasets":
                deleted_ids = {r["dataset_id"] for r in deleted}
                self.tables["dataset_versions"] = [
                    v
                    for v in self.tables["dataset_versions"]
                    if v.get("dataset_id") not in deleted_ids
                ]
            return SimpleNamespace(data=deleted)

        return SimpleNamespace(data=[])


class _FakeSupabaseClient:
    def __init__(self, fail_on_path_contains: str | None = None, fail_on_table: str | None = None):
        self.bucket = _FakeStorageBucket(fail_on_path_contains=fail_on_path_contains)
        self.storage = SimpleNamespace(from_=lambda _name: self.bucket)
        self.tables: dict[str, list[dict]] = {
            "datasets": [],
            "dataset_versions": [],
            "dataset_analyses": [],
        }
        self.fail_on_table = fail_on_table

    def table(self, name: str):
        return _FakeQuery(self.tables, name, self.fail_on_table)


class DurableDatasetPersistenceTests(unittest.TestCase):
    def setUp(self):
        main.dataset_store.clear()
        self.fake_client = _FakeSupabaseClient()
        self.repo = SupabaseDatasetRepository()
        self.active_user = main.AuthenticatedUser(id="user-a")
        main.app.dependency_overrides[main.get_current_user] = lambda: self.active_user
        self.client = TestClient(main.app)

    def tearDown(self):
        main.app.dependency_overrides.pop(main.get_current_user, None)
        main.dataset_store.clear()

    def test_upload_retrieve_restart_restore_cleaning_undo_and_pdf_context(self):
        with (
            patch("dataset_repository._get_supabase_client", return_value=(self.fake_client, "bucket1")),
            patch.object(main, "dataset_repository", self.repo),
        ):
            # 1. Upload & persist CSV dataset
            upload_resp = self.client.post(
                "/upload",
                files={"file": ("sales.csv", b"amount,group\n10,A\n,B\n30,A\n", "text/csv")},
            )
            self.assertEqual(upload_resp.status_code, 200)
            upload_data = upload_resp.json()
            dataset_id = upload_data["dataset_id"]
            self.assertTrue(dataset_id)

            # Storage objects use {user_id}/{dataset_id}/...
            self.assertTrue(
                all(path.startswith(f"user-a/{dataset_id}/") for path in self.fake_client.bucket.objects)
            )

            # 2. Retrieve by dataset_id
            ds_resp = self.client.get("/dataset", params={"dataset_id": dataset_id})
            self.assertEqual(ds_resp.status_code, 200)
            self.assertEqual(ds_resp.json()["total_records"], 3)

            # 4 & 5. Apply cleaning operation -> revision 1
            apply_resp = self.client.post(
                "/dataset/cleaning/apply",
                json={
                    "dataset_id": dataset_id,
                    "revision": 0,
                    "operation": {"kind": "fill_missing", "column": "amount", "strategy": "mean"},
                },
            )
            self.assertEqual(apply_resp.status_code, 200)
            self.assertEqual(apply_resp.json()["status"]["revision"], 1)

            # 9. Revision conflict rejected
            conflict_resp = self.client.post(
                "/dataset/cleaning/apply",
                json={
                    "dataset_id": dataset_id,
                    "revision": 0,
                    "operation": {"kind": "remove_duplicates", "keep": "first"},
                },
            )
            self.assertEqual(conflict_resp.status_code, 409)

            # 3. Simulate backend restart (clear in-memory DatasetStore)
            main.dataset_store.clear()
            self.assertFalse(main.dataset_store.has_dataset("user-a", dataset_id))

            # Restore from Supabase on read
            restored_resp = self.client.get("/dataset/cleaning", params={"dataset_id": dataset_id})
            self.assertEqual(restored_resp.status_code, 200)
            restored_status = restored_resp.json()
            self.assertEqual(restored_status["revision"], 1)
            self.assertTrue(restored_status["is_cleaned"])
            self.assertEqual(restored_status["missing_values"]["amount"], 0)

            # 5. Undo after restart works using restored undo_stack
            undo_resp = self.client.post(
                "/dataset/cleaning/undo",
                json={"dataset_id": dataset_id, "revision": 1},
            )
            self.assertEqual(undo_resp.status_code, 200)
            self.assertEqual(undo_resp.json()["status"]["revision"], 2)
            self.assertEqual(undo_resp.json()["status"]["missing_values"]["amount"], 1)

            # 7 & 8. User B cannot read, modify, or delete User A's dataset
            self.active_user = main.AuthenticatedUser(id="user-b")
            self.assertEqual(
                self.client.get("/dataset", params={"dataset_id": dataset_id}).status_code,
                403,
            )
            self.assertEqual(
                self.client.post(
                    "/dataset/cleaning/apply",
                    json={
                        "dataset_id": dataset_id,
                        "revision": 2,
                        "operation": {"kind": "remove_duplicates", "keep": "first"},
                    },
                ).status_code,
                403,
            )
            with self.assertRaises(DatasetAccessDenied):
                self.repo.delete_dataset("user-b", dataset_id)

            # Even after restart, User B cannot read User A's dataset from Supabase
            main.dataset_store.clear()
            self.assertEqual(
                self.client.get("/dataset", params={"dataset_id": dataset_id}).status_code,
                403,
            )

    def test_pdf_document_context_is_persisted_and_restored_after_restart(self):
        with patch("dataset_repository._get_supabase_client", return_value=(self.fake_client, "bucket1")):
            persisted = self.repo.create_dataset(
                user_id="user-a",
                filename="report.pdf",
                file_bytes=b"%PDF-1.7",
                dataframe=pd.DataFrame({"revenue": [100, 200]}),
                analysis={"rows": 2, "columns": 1},
                content_type="application/pdf",
                column_types={"revenue": "numeric"},
                document_context="Quarterly revenue rose by 15%.",
            )
            restored = self.repo.load_dataset("user-a", persisted.dataset_id)

        self.assertIsNotNone(restored)
        self.assertEqual(restored.document_context, "Quarterly revenue rose by 15%.")
        self.assertEqual(restored.column_types, {"revenue": "numeric"})

    def test_failed_persistence_rolls_back_without_orphaned_records_or_objects(self):
        failing_client = _FakeSupabaseClient(fail_on_table="dataset_versions")
        with (
            patch("dataset_repository._get_supabase_client", return_value=(failing_client, "bucket1")),
            patch.object(main, "dataset_repository", self.repo),
        ):
            resp = self.client.post(
                "/upload",
                files={"file": ("sales.csv", b"amount\n10\n", "text/csv")},
            )

        self.assertEqual(resp.status_code, 502)
        self.assertEqual(failing_client.bucket.objects, {})
        self.assertEqual(failing_client.tables["datasets"], [])
        self.assertEqual(failing_client.tables["dataset_versions"], [])
        self.assertEqual(failing_client.tables["dataset_analyses"], [])
        self.assertFalse(main.dataset_store.has_dataset("user-a"))

    def test_failed_cleaning_persistence_rolls_back_in_memory_state(self):
        with (
            patch("dataset_repository._get_supabase_client", return_value=(self.fake_client, "bucket1")),
            patch.object(main, "dataset_repository", self.repo),
        ):
            upload_resp = self.client.post(
                "/upload",
                files={"file": ("sales.csv", b"amount\n10\n\n30\n", "text/csv")},
            )
            dataset_id = upload_resp.json()["dataset_id"]

            with patch.object(
                self.repo,
                "save_revision",
                side_effect=SupabasePersistenceError("DB write failed"),
            ):
                fail_resp = self.client.post(
                    "/dataset/cleaning/apply",
                    json={
                        "dataset_id": dataset_id,
                        "revision": 0,
                        "operation": {"kind": "fill_missing", "column": "amount", "strategy": "mean"},
                    },
                )

            self.assertEqual(fail_resp.status_code, 502)
            state = main.dataset_store.get_cleaning_state("user-a", dataset_id)
            self.assertEqual(state.revision, 0)
            self.assertEqual(state.history, [])

    def test_repository_revision_conflict_is_rejected_without_orphan_storage(self):
        with patch("dataset_repository._get_supabase_client", return_value=(self.fake_client, "bucket1")):
            persisted = self.repo.create_dataset(
                user_id="user-a",
                filename="data.csv",
                file_bytes=b"x\n1\n",
                dataframe=pd.DataFrame({"x": [1]}),
                analysis={"rows": 1},
            )
            initial_objects = set(self.fake_client.bucket.objects.keys())
            with self.assertRaises(DatasetRevisionConflict):
                self.repo.save_revision(
                    user_id="user-a",
                    dataset_id=persisted.dataset_id,
                    expected_revision=99,
                    new_revision=100,
                    dataframe=pd.DataFrame({"x": [2]}),
                    cleaning_history=[],
                    column_types={"x": "numeric"},
                    original_column_types={"x": "numeric"},
                    document_context=None,
                    undo_revisions=[],
                )
            self.assertEqual(set(self.fake_client.bucket.objects.keys()), initial_objects)


if __name__ == "__main__":
    unittest.main()
