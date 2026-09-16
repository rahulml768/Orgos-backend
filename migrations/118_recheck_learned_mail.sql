-- Old sender-wide learned decisions must not leave recent incidents hidden,
-- or keep surfacing routine traffic. Rejudge once, without changing founder rules,
-- structural bulk exclusions, or whether a message has already been shown.
update inbound_emails e
set attention = 'review',
    attention_reason = 'Rechecking sender-wide learned decision against this message',
    attention_at = now()
where e.source = 'inbox'
  and e.attention_by = 'learned'
  and e.attention in ('hold', 'surface')
  and e.received_at >= now() - interval '7 days'
  and exists (select 1 from gmail_sync_state s
              where s.company_id = e.company_id and s.enabled = true);
