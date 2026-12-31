ALTER TABLE curio.media_asset
    ADD COLUMN IF NOT EXISTS mime_type text,
    ADD COLUMN IF NOT EXISTS size_bytes bigint,
    ADD COLUMN IF NOT EXISTS width int,
    ADD COLUMN IF NOT EXISTS height int,
    ADD COLUMN IF NOT EXISTS infected boolean NOT NULL DEFAULT false,
    ADD COLUMN IF NOT EXISTS dominant_colors jsonb,
    ADD COLUMN IF NOT EXISTS phash text,
    ADD COLUMN IF NOT EXISTS thumbnails jsonb;

CREATE TABLE IF NOT EXISTS curio.upload_reservation (
    id uuid PRIMARY KEY,
    object_key text UNIQUE NOT NULL,
    object_bucket text,
    original_filename text NOT NULL,
    upload_id text,
    part_size_bytes bigint,
    expected_bytes bigint NOT NULL CHECK (expected_bytes > 0),
    expected_sha256 text,
    mime_type text NOT NULL,
    lease_until timestamptz NOT NULL,
    committed_asset_id uuid REFERENCES curio.media_asset(id) ON DELETE SET NULL,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_upload_reservation_expiry
    ON curio.upload_reservation (lease_until, id);

CREATE TABLE IF NOT EXISTS curio.processing_stage (
    saved_content_id uuid REFERENCES curio.saved_content(id) ON DELETE CASCADE,
    stage text NOT NULL,
    status text NOT NULL CHECK (status IN ('pending', 'processing', 'completed', 'failed', 'cleaned')),
    attempts int NOT NULL DEFAULT 0,
    available_at timestamptz NOT NULL DEFAULT now(),
    lease_until timestamptz,
    last_error_code text,
    provenance jsonb,
    PRIMARY KEY (saved_content_id, stage)
);

CREATE INDEX IF NOT EXISTS idx_processing_stage_claim
    ON curio.processing_stage (available_at, saved_content_id) WHERE status = 'pending';

CREATE INDEX IF NOT EXISTS idx_processing_stage_expired
    ON curio.processing_stage (lease_until) WHERE status = 'processing';

ALTER TABLE curio.evidence_segment
    ADD COLUMN IF NOT EXISTS source_kind text NOT NULL DEFAULT 'ocr'
        CHECK (source_kind IN ('ocr', 'note', 'vision_caption', 'pdf_page', 'transcript')),
    ADD COLUMN IF NOT EXISTS keywords text[];

CREATE UNIQUE INDEX IF NOT EXISTS uq_evidence_vision_caption_asset
    ON curio.evidence_segment (media_asset_id) WHERE source_kind = 'vision_caption';

CREATE OR REPLACE VIEW curio.asset_access AS
SELECT asset.id,
       CASE WHEN asset.infected OR safety.status IN ('failed', 'cleaned') THEN 'rejected'
            WHEN safety.status = 'completed' OR (safety.stage IS NULL AND asset.mime_type IS NULL) THEN 'ready'
            ELSE 'pending' END AS state
FROM curio.media_asset AS asset
LEFT JOIN curio.processing_stage AS safety
  ON safety.saved_content_id = asset.saved_content_id AND safety.stage = 'safety_scan';

ALTER TABLE curio.upload_reservation ADD COLUMN IF NOT EXISTS cleanup_after timestamptz;

CREATE INDEX IF NOT EXISTS idx_saved_content_browse_date ON curio.saved_content (created_at, id);

ALTER TABLE curio.saved_content ADD COLUMN IF NOT EXISTS link_media_type text;
