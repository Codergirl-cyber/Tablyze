-- User-scoped dataset schema and Storage configuration for Tablyze.
-- Safe to run repeatedly on both fresh and existing databases without
-- deleting or reassigning legacy records.

-- ---------------------------------------------------------------------------
-- 1. Core user-owned datasets table
-- ---------------------------------------------------------------------------
create table if not exists public.datasets (
  dataset_id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade,
  original_filename text not null check (char_length(trim(original_filename)) > 0),
  file_type text not null check (lower(trim(file_type)) in ('csv', 'pdf', 'png', 'jpg', 'jpeg')),
  uploaded_at timestamptz not null default now(),
  current_revision integer not null default 0 check (current_revision >= 0),
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

create index if not exists idx_datasets_user_updated
  on public.datasets (user_id, updated_at desc);

create or replace function public.set_datasets_updated_at()
returns trigger
language plpgsql
as $$
begin
  if new.user_id is distinct from old.user_id then
    raise exception 'Dataset ownership (user_id) cannot be transferred to another user.';
  end if;
  new.updated_at = now();
  return new;
end;
$$;

drop trigger if exists trg_datasets_updated_at on public.datasets;
create trigger trg_datasets_updated_at
  before update on public.datasets
  for each row
  execute function public.set_datasets_updated_at();

-- ---------------------------------------------------------------------------
-- 2. Dataset revisions / materialized versions table
-- ---------------------------------------------------------------------------
create table if not exists public.dataset_versions (
  id uuid primary key default gen_random_uuid(),
  dataset_id uuid not null references public.datasets (dataset_id) on delete cascade,
  revision integer not null check (revision >= 0),
  storage_path text not null unique check (char_length(trim(storage_path)) > 0),
  cleaning_history jsonb not null default '[]'::jsonb,
  metadata jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default now(),
  constraint uq_dataset_versions_dataset_revision unique (dataset_id, revision)
);

create index if not exists idx_dataset_versions_dataset_revision
  on public.dataset_versions (dataset_id, revision desc);

-- ---------------------------------------------------------------------------
-- 3. Update existing dataset_analyses table (preserving legacy records)
-- ---------------------------------------------------------------------------
create table if not exists public.dataset_analyses (
  id uuid primary key default gen_random_uuid(),
  filename text not null,
  storage_path text not null unique,
  report_storage_path text,
  file_size bigint not null check (file_size >= 0),
  analysis jsonb not null,
  created_at timestamptz not null default now()
);

alter table public.dataset_analyses
  add column if not exists report_storage_path text;

alter table public.dataset_analyses
  add column if not exists user_id uuid references auth.users (id) on delete set null;

alter table public.dataset_analyses
  add column if not exists dataset_id uuid references public.datasets (dataset_id) on delete set null;

create index if not exists idx_dataset_analyses_user_created
  on public.dataset_analyses (user_id, created_at desc);

create index if not exists idx_dataset_analyses_dataset_id
  on public.dataset_analyses (dataset_id);

-- ---------------------------------------------------------------------------
-- 4. Row Level Security (RLS)
-- ---------------------------------------------------------------------------
alter table public.datasets enable row level security;
alter table public.dataset_versions enable row level security;
alter table public.dataset_analyses enable row level security;

-- datasets policies
drop policy if exists "Users can view own datasets" on public.datasets;
create policy "Users can view own datasets"
  on public.datasets
  for select
  to authenticated
  using ((select auth.uid()) = user_id);

drop policy if exists "Users can insert own datasets" on public.datasets;
create policy "Users can insert own datasets"
  on public.datasets
  for insert
  to authenticated
  with check ((select auth.uid()) = user_id);

drop policy if exists "Users can update own datasets" on public.datasets;
create policy "Users can update own datasets"
  on public.datasets
  for update
  to authenticated
  using ((select auth.uid()) = user_id)
  with check ((select auth.uid()) = user_id);

drop policy if exists "Users can delete own datasets" on public.datasets;
create policy "Users can delete own datasets"
  on public.datasets
  for delete
  to authenticated
  using ((select auth.uid()) = user_id);

-- dataset_versions policies (ownership inherited from parent dataset)
drop policy if exists "Users can view own dataset versions" on public.dataset_versions;
create policy "Users can view own dataset versions"
  on public.dataset_versions
  for select
  to authenticated
  using (
    exists (
      select 1
      from public.datasets d
      where d.dataset_id = dataset_versions.dataset_id
        and d.user_id = (select auth.uid())
    )
  );

drop policy if exists "Users can insert own dataset versions" on public.dataset_versions;
create policy "Users can insert own dataset versions"
  on public.dataset_versions
  for insert
  to authenticated
  with check (
    exists (
      select 1
      from public.datasets d
      where d.dataset_id = dataset_versions.dataset_id
        and d.user_id = (select auth.uid())
    )
  );

drop policy if exists "Users can update own dataset versions" on public.dataset_versions;
create policy "Users can update own dataset versions"
  on public.dataset_versions
  for update
  to authenticated
  using (
    exists (
      select 1
      from public.datasets d
      where d.dataset_id = dataset_versions.dataset_id
        and d.user_id = (select auth.uid())
    )
  )
  with check (
    exists (
      select 1
      from public.datasets d
      where d.dataset_id = dataset_versions.dataset_id
        and d.user_id = (select auth.uid())
    )
  );

drop policy if exists "Users can delete own dataset versions" on public.dataset_versions;
create policy "Users can delete own dataset versions"
  on public.dataset_versions
  for delete
  to authenticated
  using (
    exists (
      select 1
      from public.datasets d
      where d.dataset_id = dataset_versions.dataset_id
        and d.user_id = (select auth.uid())
    )
  );

-- dataset_analyses policies (legacy rows with user_id is null remain private to service_role)
drop policy if exists "Users can view own dataset analyses" on public.dataset_analyses;
create policy "Users can view own dataset analyses"
  on public.dataset_analyses
  for select
  to authenticated
  using ((select auth.uid()) = user_id);

drop policy if exists "Users can insert own dataset analyses" on public.dataset_analyses;
create policy "Users can insert own dataset analyses"
  on public.dataset_analyses
  for insert
  to authenticated
  with check ((select auth.uid()) = user_id);

drop policy if exists "Users can update own dataset analyses" on public.dataset_analyses;
create policy "Users can update own dataset analyses"
  on public.dataset_analyses
  for update
  to authenticated
  using ((select auth.uid()) = user_id)
  with check ((select auth.uid()) = user_id);

drop policy if exists "Users can delete own dataset analyses" on public.dataset_analyses;
create policy "Users can delete own dataset analyses"
  on public.dataset_analyses
  for delete
  to authenticated
  using ((select auth.uid()) = user_id);

-- ---------------------------------------------------------------------------
-- 5. SQL Grants
-- ---------------------------------------------------------------------------
grant usage on schema public to authenticated, service_role;

revoke all on table public.datasets from anon;
revoke all on table public.dataset_versions from anon;
revoke all on table public.dataset_analyses from anon;

grant select, insert, update, delete on table public.datasets to authenticated, service_role;
grant select, insert, update, delete on table public.dataset_versions to authenticated, service_role;
grant select, insert, update, delete on table public.dataset_analyses to authenticated, service_role;

-- ---------------------------------------------------------------------------
-- 6. Private Storage Bucket & User-Scoped Storage RLS ({user_id}/{dataset_id}/...)
-- ---------------------------------------------------------------------------
insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values (
  'bucket1',
  'bucket1',
  false,
  10485760,
  array[
    'text/csv',
    'application/csv',
    'application/pdf',
    'image/png',
    'image/jpeg'
  ]
)
on conflict (id) do update
set
  public = excluded.public,
  file_size_limit = excluded.file_size_limit,
  allowed_mime_types = excluded.allowed_mime_types;

drop policy if exists "Users can read own bucket1 objects" on storage.objects;
create policy "Users can read own bucket1 objects"
  on storage.objects
  for select
  to authenticated
  using (
    bucket_id = 'bucket1'
    and (storage.foldername(name))[1] = (select auth.uid()::text)
    and coalesce((storage.foldername(name))[2], '') <> ''
  );

drop policy if exists "Users can upload own bucket1 objects" on storage.objects;
create policy "Users can upload own bucket1 objects"
  on storage.objects
  for insert
  to authenticated
  with check (
    bucket_id = 'bucket1'
    and (storage.foldername(name))[1] = (select auth.uid()::text)
    and coalesce((storage.foldername(name))[2], '') <> ''
  );

drop policy if exists "Users can update own bucket1 objects" on storage.objects;
create policy "Users can update own bucket1 objects"
  on storage.objects
  for update
  to authenticated
  using (
    bucket_id = 'bucket1'
    and (storage.foldername(name))[1] = (select auth.uid()::text)
    and coalesce((storage.foldername(name))[2], '') <> ''
  )
  with check (
    bucket_id = 'bucket1'
    and (storage.foldername(name))[1] = (select auth.uid()::text)
    and coalesce((storage.foldername(name))[2], '') <> ''
  );

drop policy if exists "Users can delete own bucket1 objects" on storage.objects;
create policy "Users can delete own bucket1 objects"
  on storage.objects
  for delete
  to authenticated
  using (
    bucket_id = 'bucket1'
    and (storage.foldername(name))[1] = (select auth.uid()::text)
    and coalesce((storage.foldername(name))[2], '') <> ''
  );

notify pgrst, 'reload schema';
