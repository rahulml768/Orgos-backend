-- =====================================
-- Creative Assets table
-- Stores metadata for all generated visual assets (images, video briefs)
-- so agents can search and reuse them.
-- =====================================

CREATE TABLE IF NOT EXISTS creative_assets (
  id UUID PRIMARY KEY DEFAULT gen_random_uuid(),
  company_id UUID NOT NULL REFERENCES companies(id) ON DELETE CASCADE,
  asset_type TEXT NOT NULL DEFAULT 'image',  -- image, video_brief, carousel, infographic
  prompt TEXT NOT NULL,
  full_prompt TEXT,
  platform TEXT NOT NULL DEFAULT 'general',  -- linkedin, instagram, facebook, twitter, general
  style TEXT DEFAULT '',
  dimensions TEXT DEFAULT '',
  file_path TEXT NOT NULL,
  agent_role TEXT DEFAULT '',
  department_id UUID REFERENCES departments(id) ON DELETE SET NULL,
  tags TEXT[] DEFAULT '{}',
  reuse_count INTEGER DEFAULT 0,
  created_at TIMESTAMPTZ DEFAULT now(),
  updated_at TIMESTAMPTZ DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_creative_assets_company ON creative_assets(company_id);
CREATE INDEX IF NOT EXISTS idx_creative_assets_platform ON creative_assets(company_id, platform);
CREATE INDEX IF NOT EXISTS idx_creative_assets_type ON creative_assets(company_id, asset_type);
CREATE INDEX IF NOT EXISTS idx_creative_assets_tags ON creative_assets USING GIN(tags);

-- RPC to atomically increment reuse count
CREATE OR REPLACE FUNCTION increment_asset_reuse(asset_id_param UUID)
RETURNS VOID AS $$
BEGIN
  UPDATE creative_assets
  SET reuse_count = reuse_count + 1,
      updated_at = now()
  WHERE id = asset_id_param;
END;
$$ LANGUAGE plpgsql;
