CREATE EXTENSION IF NOT EXISTS vector;
CREATE EXTENSION IF NOT EXISTS pg_trgm;

ALTER TABLE curio.evidence_segment
    ALTER COLUMN media_asset_id DROP NOT NULL;

ALTER TABLE curio.evidence_segment
    ADD COLUMN IF NOT EXISTS saved_content_id uuid REFERENCES curio.saved_content (id) ON DELETE CASCADE,
    ADD COLUMN IF NOT EXISTS embedding vector(512),
    ADD COLUMN IF NOT EXISTS page_number int,
    ADD COLUMN IF NOT EXISTS time_start double precision,
    ADD COLUMN IF NOT EXISTS time_end double precision,
    ADD COLUMN IF NOT EXISTS tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple', coalesce(raw_text, ''))) STORED;

UPDATE curio.evidence_segment AS seg
SET saved_content_id = asset.saved_content_id
FROM curio.media_asset AS asset
WHERE seg.media_asset_id = asset.id AND seg.saved_content_id IS NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint WHERE conname = 'ck_evidence_segment_owner'
    ) THEN
        ALTER TABLE curio.evidence_segment
            ADD CONSTRAINT ck_evidence_segment_owner
            CHECK (media_asset_id IS NOT NULL OR saved_content_id IS NOT NULL);
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_evidence_segment_saved_content_id
    ON curio.evidence_segment (saved_content_id);

CREATE UNIQUE INDEX IF NOT EXISTS uq_evidence_note_item
    ON curio.evidence_segment (saved_content_id) WHERE source_kind = 'note';

CREATE INDEX IF NOT EXISTS idx_evidence_segment_embedding_hnsw
    ON curio.evidence_segment USING hnsw (embedding vector_cosine_ops) WHERE embedding IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_evidence_segment_tsv
    ON curio.evidence_segment USING gin (tsv);

CREATE INDEX IF NOT EXISTS idx_evidence_segment_raw_text_trgm
    ON curio.evidence_segment USING gin (raw_text gin_trgm_ops);

CREATE INDEX IF NOT EXISTS idx_saved_content_keyset_desc
    ON curio.saved_content (created_at DESC, id DESC);
