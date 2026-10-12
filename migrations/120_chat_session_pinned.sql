

alter table chat_sessions
    add column if not exists pinned_at timestamptz;

-- The growth plan thread is pinned from birth; pin the ones written before this existed.
update chat_sessions
   set pinned_at = created_at
 where external_ref = 'growth_plan:first'
   and pinned_at is null;
