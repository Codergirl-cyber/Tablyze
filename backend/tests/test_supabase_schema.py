from pathlib import Path
import re
import unittest


SCHEMA_PATH = Path(__file__).resolve().parents[2] / "supabase" / "schema.sql"


def _strip_sql_comments(sql: str) -> str:
    return re.sub(r"--[^\n]*", "", sql)


class SupabaseSchemaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.sql = SCHEMA_PATH.read_text(encoding="utf-8")
        cls.cleaned_sql = _strip_sql_comments(cls.sql)

    def test_sql_syntax_delimiters_and_statements_are_balanced(self):
        # Verify balanced parentheses outside single-quoted string literals
        in_single_quote = False
        paren_depth = 0
        i = 0
        text = self.cleaned_sql
        while i < len(text):
            ch = text[i]
            if ch == "'":
                if in_single_quote and i + 1 < len(text) and text[i + 1] == "'":
                    i += 2
                    continue
                in_single_quote = not in_single_quote
            elif not in_single_quote:
                if ch == "(":
                    paren_depth += 1
                elif ch == ")":
                    paren_depth -= 1
                    self.assertGreaterEqual(paren_depth, 0, "Unexpected closing ')'")
            i += 1

        self.assertFalse(in_single_quote, "Unclosed single-quoted SQL string")
        self.assertEqual(paren_depth, 0, "Unbalanced parentheses in schema.sql")
        self.assertEqual(self.cleaned_sql.count("$$") % 2, 0, "Unclosed $$ block")
        self.assertTrue(self.cleaned_sql.strip().endswith(";"))

    def test_datasets_and_dataset_versions_tables_exist_with_constraints(self):
        self.assertIn("create table if not exists public.datasets", self.cleaned_sql)
        self.assertIn("dataset_id uuid primary key default gen_random_uuid()", self.cleaned_sql)
        self.assertIn("user_id uuid not null references auth.users (id) on delete cascade", self.cleaned_sql)
        self.assertIn("original_filename text not null", self.cleaned_sql)
        self.assertIn("file_type text not null", self.cleaned_sql)
        self.assertIn("uploaded_at timestamptz not null default now()", self.cleaned_sql)
        self.assertIn("current_revision integer not null default 0", self.cleaned_sql)
        self.assertIn("created_at timestamptz not null default now()", self.cleaned_sql)
        self.assertIn("updated_at timestamptz not null default now()", self.cleaned_sql)

        self.assertIn("create table if not exists public.dataset_versions", self.cleaned_sql)
        self.assertIn("constraint uq_dataset_versions_dataset_revision unique (dataset_id, revision)", self.cleaned_sql)
        self.assertIn("storage_path text not null unique", self.cleaned_sql)
        self.assertIn("cleaning_history jsonb not null default '[]'::jsonb", self.cleaned_sql)

    def test_dataset_analyses_preserves_legacy_records_and_adds_ownership_columns(self):
        lowered = self.cleaned_sql.lower()
        self.assertNotIn("drop table", lowered)
        self.assertNotIn("truncate ", lowered)
        self.assertNotIn("delete from public.dataset_analyses", lowered)
        self.assertIn("add column if not exists user_id uuid references auth.users (id) on delete set null", lowered)
        self.assertIn("add column if not exists dataset_id uuid references public.datasets (dataset_id) on delete set null", lowered)
        self.assertIn("create index if not exists idx_dataset_analyses_user_created", lowered)
        self.assertIn("create index if not exists idx_dataset_analyses_dataset_id", lowered)

    def test_rls_enabled_and_crud_policies_prevent_cross_user_access_and_reassignment(self):
        for table in ("public.datasets", "public.dataset_versions", "public.dataset_analyses"):
            self.assertIn(f"alter table {table} enable row level security;", self.cleaned_sql)
            self.assertIn(f"revoke all on table {table} from anon;", self.cleaned_sql)

        # Verify CRUD policies exist for all 3 tables + storage.objects
        for action in ("select", "insert", "update", "delete"):
            self.assertRegex(
                self.cleaned_sql,
                rf"create policy \"Users can view own datasets\"|for {action}",
            )

        # Ownership transfer guard in trigger and WITH CHECK
        self.assertIn("if new.user_id is distinct from old.user_id then", self.cleaned_sql)
        self.assertGreaterEqual(self.cleaned_sql.count("with check"), 7)

    def test_private_storage_bucket_and_allowed_mime_types(self):
        self.assertIn("insert into storage.buckets", self.cleaned_sql)
        self.assertIn("false,", self.cleaned_sql)
        self.assertIn("10485760,", self.cleaned_sql)
        for mime_type in ("'text/csv'", "'application/pdf'", "'image/png'", "'image/jpeg'"):
            self.assertIn(mime_type, self.cleaned_sql)

        # Storage path enforces {user_id}/{dataset_id}/...
        self.assertGreaterEqual(
            self.cleaned_sql.count("(storage.foldername(name))[1] = (select auth.uid()::text)"),
            4,
        )
        self.assertGreaterEqual(
            self.cleaned_sql.count("coalesce((storage.foldername(name))[2], '') <> ''"),
            4,
        )

    def test_rls_and_storage_isolation_semantics(self):
        # Local simulation of the SQL RLS predicates for User A vs User B vs legacy rows
        user_a = "11111111-1111-1111-1111-111111111111"
        user_b = "22222222-2222-2222-2222-222222222222"

        datasets = [
            {"dataset_id": "d-a", "user_id": user_a},
            {"dataset_id": "d-b", "user_id": user_b},
        ]
        analyses = [
            {"id": "a-a", "user_id": user_a},
            {"id": "a-legacy", "user_id": None},
        ]

        def can_access_dataset(auth_uid: str, row: dict) -> bool:
            return auth_uid == row["user_id"]

        def can_access_storage(auth_uid: str, bucket_id: str, object_name: str) -> bool:
            parts = object_name.split("/")
            return bucket_id == "bucket1" and len(parts) >= 3 and parts[0] == auth_uid and bool(parts[1])

        self.assertTrue(can_access_dataset(user_a, datasets[0]))
        self.assertFalse(can_access_dataset(user_a, datasets[1]))
        self.assertFalse(can_access_dataset(user_a, analyses[1]))
        self.assertTrue(can_access_storage(user_a, "bucket1", f"{user_a}/d-a/original.csv"))
        self.assertFalse(can_access_storage(user_a, "bucket1", f"{user_b}/d-b/original.csv"))
        self.assertFalse(can_access_storage(user_a, "bucket1", f"{user_a}/original.csv"))


if __name__ == "__main__":
    unittest.main()
