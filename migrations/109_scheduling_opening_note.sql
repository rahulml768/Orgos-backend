-- =====================================
-- WHY THIS OFFER EXISTS, IN THE MESSAGE ITSELF.
--
-- Not every set of times is a first ask. When a founder says "I'm out today", a meeting is
-- cancelled and the person who was coming is offered new ones - and until now they got the
-- ordinary first-offer wording, "would any of these work?", as though nothing had happened.
--
-- What that reads like on their side is the whole problem: a cold calendar cancellation
-- from Google, and then an email asking about times, with no sentence anywhere connecting
-- the two and nobody saying sorry. A person doing this by hand would never send that. They
-- would write "something came up today, can we move it?" - one line, and it is the line
-- that makes it a message from somebody rather than from a system.
--
-- Null for a genuine first ask, which is most of them and needs no explanation.
-- =====================================

alter table scheduling_requests
  add column if not exists opening_note text;

comment on column scheduling_requests.opening_note is
  'One line explaining why these times are being offered - "I have had to cancel today". '
  'Goes at the top of the email, above the times. Null for a first ask, which needs no '
  'explanation.';

notify pgrst, 'reload schema';
