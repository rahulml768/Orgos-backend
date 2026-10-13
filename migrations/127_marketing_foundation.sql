-- Shared, editable Marketing documents. Backend service role owns access;
-- API checks active company membership and Marketing authority.
CREATE TABLE IF NOT EXISTS public.marketing_foundation (
    company_id uuid NOT NULL REFERENCES public.companies(id) ON DELETE CASCADE,
    document_key text NOT NULL CHECK (document_key IN
      ('product_information','marketing_strategy','competitor_analysis','brand_voice','content_strategy')),
    content text NOT NULL CHECK (length(content) <= 6000),
    sources jsonb NOT NULL DEFAULT '[]'::jsonb,
    status text NOT NULL DEFAULT 'draft' CHECK (status IN ('draft','reviewed')),
    version integer NOT NULL DEFAULT 1 CHECK (version > 0),
    updated_at timestamptz NOT NULL DEFAULT now(),
    updated_by uuid,
    PRIMARY KEY (company_id, document_key)
);
ALTER TABLE public.marketing_foundation ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.marketing_foundation FROM anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON public.marketing_foundation TO service_role;

CREATE TABLE IF NOT EXISTS public.marketing_foundation_jobs (
    company_id uuid PRIMARY KEY REFERENCES public.companies(id) ON DELETE CASCADE,
    status text NOT NULL DEFAULT 'queued' CHECK (status IN ('queued','running','ready','failed')),
    stage text NOT NULL DEFAULT 'research',
    attempts integer NOT NULL DEFAULT 0,
    version integer NOT NULL DEFAULT 1,
    error text,
    updated_at timestamptz NOT NULL DEFAULT now()
);
ALTER TABLE public.marketing_foundation_jobs ENABLE ROW LEVEL SECURITY;
REVOKE ALL ON public.marketing_foundation_jobs FROM anon, authenticated;
GRANT SELECT, INSERT, UPDATE ON public.marketing_foundation_jobs TO service_role;
