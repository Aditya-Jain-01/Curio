ALTER TABLE curio.enrichment_job
    ADD COLUMN IF NOT EXISTS tag_suggestions jsonb NOT NULL DEFAULT '[]'::jsonb;
