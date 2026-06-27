-- Phase 2 Marketing integrations: SEO, analytics, social, content, reporting

INSERT INTO department_template_integrations (department_template_id, provider, is_required)
SELECT dt.id, p.provider, false
FROM department_templates dt
CROSS JOIN (
  VALUES
    ('google_search_console'),
    ('google_analytics'),
    ('twitter'),
    ('wordpress'),
    ('google_sheets'),
    ('semrush'),
    ('canva')
) AS p(provider)
WHERE dt.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_template_integrations x
    WHERE x.department_template_id = dt.id AND x.provider = p.provider
  );

-- Backfill tools column on existing Marketing agents (graph wiring)
UPDATE department_employees child
SET tools = CASE child.role
  WHEN 'marketing_director' THEN ARRAY['google_analytics']::text[]
  WHEN 'campaign_manager' THEN ARRAY['google_analytics', 'meta_ads', 'google_ads']::text[]
  WHEN 'research_analyst' THEN ARRAY['google_sheets', 'hubspot']::text[]
  WHEN 'seo_specialist' THEN ARRAY['google_search_console', 'semrush']::text[]
  WHEN 'content_writer' THEN ARRAY['wordpress', 'canva']::text[]
  WHEN 'social_media_manager' THEN ARRAY['linkedin', 'meta_ads', 'twitter', 'canva']::text[]
  WHEN 'email_marketing_manager' THEN ARRAY['mailchimp', 'gmail']::text[]
  WHEN 'meta_ads_manager' THEN ARRAY['meta_ads']::text[]
  WHEN 'google_ads_manager' THEN ARRAY['google_ads']::text[]
  ELSE child.tools
END
FROM departments d
WHERE child.department_id = d.id
  AND d.name = 'Marketing'
  AND child.role IN (
    'marketing_director', 'campaign_manager', 'research_analyst', 'seo_specialist',
    'content_writer', 'social_media_manager', 'email_marketing_manager',
    'meta_ads_manager', 'google_ads_manager'
  );
