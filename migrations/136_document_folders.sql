-- Folders for the Documents page. Flat (no nesting): a folder holds files, a file is in at
-- most one folder, and deleting a folder puts its files back at the top level - it never
-- deletes them. Run once in the Supabase SQL editor. Safe to run again.

create table if not exists document_folders (
    id          uuid primary key default gen_random_uuid(),
    company_id  uuid not null references companies(id) on delete cascade,
    name        text not null,
    created_by  uuid references users_profile(id) on delete set null,
    created_at  timestamptz default now()
);

-- One folder name per workspace, whatever its capitals.
create unique index if not exists idx_document_folders_name
    on document_folders(company_id, lower(name));

alter table company_documents
    add column if not exists folder_id uuid references document_folders(id) on delete set null;

create index if not exists idx_company_documents_folder on company_documents(folder_id);

-- Same stance as the rest of the schema (see 134): only the backend's service role reads this.
alter table document_folders enable row level security;
