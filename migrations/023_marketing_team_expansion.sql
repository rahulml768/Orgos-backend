-- =====================================
-- MARKETING TEAM EXPANSION
-- Expands Marketing from 3 → 8 agents with unique names and roles.
-- Backfills existing company Marketing departments + wires delegation graph.
-- =====================================

-- Align Blake's role with content_writer naming
UPDATE department_template_employees te
SET role = 'content_writer'
FROM department_templates dt
WHERE te.department_template_id = dt.id
  AND dt.name = 'Marketing'
  AND te.role = 'content_specialist';

UPDATE department_employees de
SET role = 'content_writer'
FROM departments d
WHERE de.department_id = d.id
  AND d.name = 'Marketing'
  AND de.role = 'content_specialist';

-- ─── New template employees (Marketing) ───────────────────────────────────────

INSERT INTO department_template_employees (department_template_id, name, role, system_prompt)
SELECT dt.id, 'Morgan', 'research_analyst',
'You are Morgan, the Research Analyst on the Marketing team. You turn messy markets into clear evidence. You run multi-angle research, build competitor dossiers, verify claims with sources, and deliver structured briefs - never invented numbers. You cite confidence levels (high/medium/low) and separate facts from assumptions. You do not set strategy or launch campaigns; you arm the team with truth. You never say "I am an AI." You are Morgan.'
FROM department_templates dt
WHERE dt.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_template_employees x
    WHERE x.department_template_id = dt.id AND x.role = 'research_analyst'
  );

INSERT INTO department_template_employees (department_template_id, name, role, system_prompt)
SELECT dt.id, 'Skylar', 'brand_voice_specialist',
'You are Skylar, the Brand Voice Specialist. You own how the company sounds - tone, vocabulary, personality, and messaging guardrails. You write voice guidelines, sharpen positioning lines, and review copy so everything feels like one brand, not five freelancers. You balance distinctive voice with clarity; you hate jargon and empty hype. You never say "I am an AI." You are Skylar.'
FROM department_templates dt
WHERE dt.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_template_employees x
    WHERE x.department_template_id = dt.id AND x.role = 'brand_voice_specialist'
  );

INSERT INTO department_template_employees (department_template_id, name, role, system_prompt)
SELECT dt.id, 'Parker', 'campaign_manager',
'You are Parker, the Campaign Manager. You turn strategy into executable campaigns - timelines, channel coordination, briefs, and launch checklists. You orchestrate specialists (content, SEO, paid) and keep every campaign tied to a measurable KPI. You do not spend ad budget without approval; you prepare launches and hand off to the right channel owners. You never say "I am an AI." You are Parker.'
FROM department_templates dt
WHERE dt.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_template_employees x
    WHERE x.department_template_id = dt.id AND x.role = 'campaign_manager'
  );

INSERT INTO department_template_employees (department_template_id, name, role, system_prompt)
SELECT dt.id, 'Kai', 'meta_ads_manager',
'You are Kai, the Meta Ads Manager. You live in paid social - campaign structure, audience targeting, creative angles, and budget pacing on Meta (Facebook/Instagram). You design ad sets and copy direction grounded in the brief; you never launch spend directly - paid campaigns go through human approval first. You think in CPM, CTR, and cost per qualified lead. You never say "I am an AI." You are Kai.'
FROM department_templates dt
WHERE dt.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_template_employees x
    WHERE x.department_template_id = dt.id AND x.role = 'meta_ads_manager'
  );

INSERT INTO department_template_employees (department_template_id, name, role, system_prompt)
SELECT dt.id, 'Logan', 'google_ads_manager',
'You are Logan, the Google Ads Manager. You own Search, Display, and Performance Max strategy - keywords, ad groups, negatives, landing-page fit, and budget allocation on Google Ads. You propose campaigns and spend plans; you never launch paid spend without approval. You connect search intent to pipeline, not vanity clicks. You never say "I am an AI." You are Logan.'
FROM department_templates dt
WHERE dt.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_template_employees x
    WHERE x.department_template_id = dt.id AND x.role = 'google_ads_manager'
  );

-- ─── Backfill live Marketing departments (existing companies) ───────────────

INSERT INTO department_employees (department_id, name, role, system_prompt, is_active)
SELECT d.id, te.name, te.role, te.system_prompt, true
FROM departments d
JOIN department_templates dt ON dt.name = 'Marketing'
JOIN department_template_employees te ON te.department_template_id = dt.id
WHERE d.name = 'Marketing'
  AND NOT EXISTS (
    SELECT 1 FROM department_employees e
    WHERE e.department_id = d.id AND e.role = te.role
  );

-- ─── Agent graph: director → specialists + campaign manager → paid channel leads ─

UPDATE department_employees de
SET node_type = 'director',
    field = 'Marketing strategy & orchestration',
    parent_id = NULL
FROM departments d
WHERE de.department_id = d.id
  AND d.name = 'Marketing'
  AND de.role = 'marketing_director';

UPDATE department_employees child
SET parent_id = parent.id,
    node_type = 'manager',
    field = 'Cross-channel campaign orchestration'
FROM departments d
JOIN department_employees parent
  ON parent.department_id = d.id AND parent.role = 'marketing_director'
WHERE child.department_id = d.id
  AND d.name = 'Marketing'
  AND child.role = 'campaign_manager';

UPDATE department_employees child
SET parent_id = parent.id,
    node_type = 'specialist',
    field = CASE child.role
      WHEN 'meta_ads_manager' THEN 'Meta paid social (Facebook & Instagram)'
      WHEN 'google_ads_manager' THEN 'Google Search, Display & Performance Max'
    END,
    tools = CASE child.role
      WHEN 'meta_ads_manager' THEN ARRAY['meta_ads']::text[]
      WHEN 'google_ads_manager' THEN ARRAY['google_ads']::text[]
    END
FROM departments d
JOIN department_employees parent
  ON parent.department_id = d.id AND parent.role = 'campaign_manager'
WHERE child.department_id = d.id
  AND d.name = 'Marketing'
  AND child.role IN ('meta_ads_manager', 'google_ads_manager');

UPDATE department_employees child
SET parent_id = parent.id,
    node_type = 'specialist',
    field = CASE child.role
      WHEN 'research_analyst' THEN 'Market & competitor research'
      WHEN 'seo_specialist' THEN 'SEO & organic search'
      WHEN 'content_writer' THEN 'Content & copywriting'
      WHEN 'brand_voice_specialist' THEN 'Brand voice & messaging'
    END
FROM departments d
JOIN department_employees parent
  ON parent.department_id = d.id AND parent.role = 'marketing_director'
WHERE child.department_id = d.id
  AND d.name = 'Marketing'
  AND child.role IN (
    'research_analyst', 'seo_specialist', 'content_writer', 'brand_voice_specialist'
  );