-- =====================================
-- WHAT A STEP IS WAITING ON, AND WHEN IT IS DUE.
--
-- Steps had an ORDER (`position`) and nothing else. Order is not dependency: it says the
-- deck is listed after the research, not that the deck cannot start until the research is
-- done - and the second is the only one that carries consequence forward. So a step could
-- sit blocked for eight days and the review would report it as one stuck item, when what
-- was actually true is that everything behind it had stopped too and a dated thing at the
-- end of the chain was no longer reachable.
--
-- That is the difference between reporting status and running something. "Landing page is
-- blocked" is an observation. "The investor meeting is at risk because the landing page it
-- needs has been blocked eight days" is the reasoning a founder is actually missing - and
-- it is arithmetic over a graph, not judgement, so it can be computed rather than guessed.
--
-- `depends_on` is an array of step ids rather than an edge table. Dependencies per step are
-- few, every step of every live initiative is already read in one query for the review, and
-- the whole graph is resolved in memory - a join would buy referential integrity for a case
-- where a dangling id can simply be ignored. Ids may point at steps in a DIFFERENT
-- initiative on purpose: the chain a founder actually cares about (site → landing page →
-- demo → investor meeting) rarely respects the boundaries the work was filed under.
--
-- `due_date` is per step because only the initiative had one, which made every step inside
-- it share a single far-off date. A rolling plan needs to know the deck is due Wednesday,
-- not that the launch is due in three weeks.
-- =====================================

alter table initiative_steps
    add column if not exists depends_on uuid[] not null default '{}',
    add column if not exists due_date   date;

-- The review asks "what is due in the next few days" across every live initiative at once.
create index if not exists idx_initiative_steps_due
    on initiative_steps(company_id, due_date)
    where due_date is not null;

notify pgrst, 'reload schema';
