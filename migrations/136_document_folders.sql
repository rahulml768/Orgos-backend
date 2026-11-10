-- Folders for the Documents page. A folder holds files and other folders, a file is in at
-- most one folder, and deleting a folder moves what is inside it up one level - it never
-- deletes files. Run once in the Supabase SQL editor. Safe to run again.

create table if not exists document_folders (
    id          uuid primary key default gen_random_uuid(),
    company_id  uuid not null references companies(id) on delete cascade,
    name        text not null,
    parent_id   uuid references document_folders(id) on delete set null,
    created_by  uuid references users_profile(id) on delete set null,
    created_at  timestamptz default now()
);

-- One folder name per level of a workspace, whatever its capitals.
create unique index if not exists idx_document_folders_name
    on document_folders(company_id, coalesce(parent_id, '00000000-0000-0000-0000-000000000000'::uuid), lower(name));

create index if not exists idx_document_folders_parent on document_folders(parent_id);

alter table company_documents
    add column if not exists folder_id uuid references document_folders(id) on delete set null;

create index if not exists idx_company_documents_folder on company_documents(folder_id);

-- Same stance as the rest of the schema (see 134): only the backend's service role reads this.
alter table document_folders enable row level security;
