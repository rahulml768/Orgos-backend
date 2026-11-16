-- Playbook documents are written one at a time with room to be complete (marketing_setup.DOC_CHARS);
-- the store keeps room above that for the founder's own edits (marketing_setup.STORED_CHARS).
-- The old 6000 check was declared inline, so it is found by what it checks, not by a name.
DO $$
DECLARE c record;
BEGIN
  FOR c IN SELECT conname FROM pg_constraint
           WHERE conrelid = 'public.marketing_foundation'::regclass AND contype = 'c'
             AND pg_get_constraintdef(oid) ILIKE '%length(content)%'
  LOOP
    EXECUTE format('ALTER TABLE public.marketing_foundation DROP CONSTRAINT %I', c.conname);
  END LOOP;
END $$;

ALTER TABLE public.marketing_foundation
    ADD CONSTRAINT marketing_foundation_content_check CHECK (length(content) <= 30000);
