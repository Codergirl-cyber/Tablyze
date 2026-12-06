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

alter table public.dataset_analyses enable row level security;

grant usage on schema public to service_role;
grant select, insert on table public.dataset_analyses to service_role;

insert into storage.buckets (id, name, public, file_size_limit, allowed_mime_types)
values ('bucket1', 'bucket1', false, 10485760, array['text/csv', 'application/pdf'])
on conflict (id) do update
set
  public = excluded.public,
  file_size_limit = excluded.file_size_limit,
  allowed_mime_types = excluded.allowed_mime_types;

notify pgrst, 'reload schema';
