-- =====================================
-- PINNED CHATS - a conversation the founder keeps coming back to stays on top.
--
-- The sidebar is ordered by last activity, so the first growth plan - the thread a new
-- founder is meant to work from for weeks - sinks under every quick question within a
-- day. A timestamp rather than a boolean: it says both whether and since when, and
-- ordering pinned chats by it keeps the most recently pinned first without a second key.
--
-- Nullable: unpinned is the normal case.
-- =====================================

alter table chat_sessions
    add column if not exists pinned_at timestamptz;

-- The growth plan thread is pinned from birth; pin the ones written before this existed.
update chat_sessions
   set pinned_at = created_at
 where external_ref = 'growth_plan:first'
   and pinned_at is null;
