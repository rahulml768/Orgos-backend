-- LinkedIn Ads + TikTok (paid + organic) for Marketing

INSERT INTO department_template_integrations (department_template_id, provider, is_required)
SELECT dt.id, p.provider, false
FROM department_templates dt
CROSS JOIN (
  VALUES ('linkedin_ads'), ('tiktok_ads'), ('tiktok')
) AS p(provider)
WHERE dt.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_template_integrations x
    WHERE x.department_template_id = dt.id AND x.provider = p.provider
  );

UPDATE department_employees child
SET tools = CASE child.role
  WHEN 'campaign_manager' THEN ARRAY['google_analytics', 'meta_ads', 'google_ads', 'linkedin_ads', 'tiktok_ads']::text[]
  WHEN 'social_media_manager' THEN ARRAY['linkedin', 'meta_ads', 'twitter', 'tiktok', 'canva']::text[]
  ELSE child.tools
END
FROM departments d
WHERE child.department_id = d.id
  AND d.name = 'Marketing'
  AND child.role IN ('campaign_manager', 'social_media_manager');
