-- =====================================
-- WHAT DESERVES A PERSON'S ATTENTION - AND THE THIRD ANSWER.
--
-- The forwarded pipeline has a two-way decision because a human already made the hard part:
-- they chose to forward it. An inbox has no such fact, and a two-way decision there is the
-- design mistake this column exists to avoid.
--
-- A yes/no filter has to drop, and a drop is permanent, invisible, AND SELF-CONFIRMING:
-- once something stops being shown it can never be discovered to have mattered. The error
-- cannot be proven wrong, so it never gets fixed. That is not a filter that occasionally
-- errs; it is a filter that goes quietly blind and reports success the whole time.
--
-- So there are four values, and the middle two are the point:
--
--   drop      structurally certain. Both independent signals agree it is bulk, or this
--             account sent it. Measured on 296 real messages: 87%, and zero of them from
--             anyone the founder has ever written to.
--   review    not certain. The model decides - this is what a model call is FOR, and
--             measured volume says roughly five a day, which is affordable precisely
--             because it was measured rather than assumed.
--   surface   worth a person's attention.
--   hold      not worth interrupting for, AND STILL VISIBLE. This is the value that makes
--             the whole thing safe: everything learned later may move mail to `hold` and
--             nothing may ever learn its way to `drop`. A held message can be looked at,
--             which means a wrong hold can be found, which means the learning can be
--             proven wrong. That is the only difference between a system that improves and
--             one that decays.
--
-- WHY THE REASON IS STORED AND NOT DERIVED. "Why did I never see this?" has to have an
-- answer eighteen months later, from the row itself, without re-running anything against a
-- classifier that has since changed its mind.
-- =====================================

alter table inbound_emails
  add column if not exists attention        text,
  add column if not exists attention_reason text,
  add column if not exists attention_by     text,
  add column if not exists attention_at     timestamptz;

comment on column inbound_emails.attention is
  'drop | review | surface | hold. Null means not looked at. Nothing may LEARN its way to '
  'drop - that value is only ever written by rules whose evidence the sender supplied '
  'about itself, never by a judgement about whether the founder cares.';
comment on column inbound_emails.attention_reason is
  'Why, in words, kept on the row. "Why did I never see this?" must be answerable later '
  'without re-running a classifier that has since changed.';
comment on column inbound_emails.attention_by is
  'Which tier decided: structural | model | learned | founder. Lets a wrong verdict be '
  'traced to the thing that produced it instead of to the system in general.';

-- The queue each tier reads, and the "what was held this week" view a founder needs in
-- order to catch what was wrongly quietened.
create index if not exists inbound_emails_attention
  on inbound_emails (company_id, attention, received_at desc);

notify pgrst, 'reload schema';
