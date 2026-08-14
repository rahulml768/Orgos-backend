-- =====================================
-- WHERE A REPLY ACTUALLY GOES, WHEN THAT IS NOT WHO SENT IT.
--
-- `original_from` answers "who wrote this", and until now the reply path treated that as
-- the same question as "where does an answer go". On directly-written mail they are the
-- same address and nothing noticed. On a project tool they are not:
--
--   From:     "Yash Madaan (Basecamp)" <notifications@app.basecamp.com>
--   Reply-To: yash-madaan-Sez3Z8MGEfz1@replies.app.basecamp.com
--
-- Measured on the connected mailbox: 15 of the 18 surfaced messages that appeared to come
-- from a machine carry a Reply-To like this. Mail sent to it is routed back into the
-- conversation it came from, so those messages are answerable - which the From header alone
-- made them look like they were not. Replying to the From address would have reached a
-- notification address that goes nowhere, while somebody waited.
--
-- THIS COLUMN ANSWERS ONE QUESTION AND MUST NOT BE READ AS ANSWERING ANOTHER.
--
--     reply_to        WHERE a reply is routed
--     original_from   WHO the message was technically sent by
--     thread_id       WHICH conversation it belongs to
--     (nothing here)  WHO that person is to this company
--
-- The last row is the one to be careful about. A per-person reply address looks like an
-- identity and is not one: the mailbox receives these because the owner is a MEMBER of the
-- project, so the person on the other end is as likely to be a colleague or a contractor as
-- a customer. "yash-madaan-...@replies.app.basecamp.com" says a reply reaches Yash. It says
-- nothing about whether Yash is a client, and a pipeline that reads it as though it did
-- would start telling the founder that their own teammate is a customer asking about
-- pricing. Relationship is a separate question, answered from company knowledge and the
-- history of the thread, and it is not answered here.
--
-- WHY THE ROUTING PART IS A FACT AND NOT A GUESS. Reply-To is the sender's own declaration
-- of where replies belong - RFC 5322 exists for precisely this case. That puts it on the
-- safe side of the rule the filter tier already follows: evidence a sender supplied about
-- itself may be acted on; inferring something nobody stated may not. Nothing here parses a
-- body, matches a name, or reasons about who the human "probably" is.
--
-- STORED SEPARATELY RATHER THAN OVERWRITING original_from, because they answer different
-- questions and both are needed. A reply has to leave for one address while the record of
-- who sent the message stays true. Collapsing them would make one of the two wrong.
--
-- NULL IS THE COMMON CASE AND MEANS ONE THING: the sender declared nothing, so a reply goes
-- to whoever sent it. Not "we have not looked" - the header is read on the way in, at the
-- same moment as everything else on the row.
-- =====================================

alter table inbound_emails
  add column if not exists reply_to text;

comment on column inbound_emails.reply_to is
  'ROUTING ONLY: the address the sender declared replies should go to (RFC 5322 '
  'Reply-To), when it differs from who sent it. A project tool sends from a shared '
  'notification address and sets this to a per-person one that routes back into the '
  'thread. It says where an answer goes and NOTHING about who that person is to this '
  'company - the mailbox gets these because the owner is a project member, so the far end '
  'is as likely a colleague as a customer. Null means the sender declared nothing and a '
  'reply goes to original_from - not that we failed to look.';

notify pgrst, 'reload schema';
