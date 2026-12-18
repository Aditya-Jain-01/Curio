CREATE TABLE IF NOT EXISTS curio.evidence_segment (
    id uuid PRIMARY KEY,
    media_asset_id uuid NOT NULL REFERENCES curio.media_asset (id) ON DELETE CASCADE,
    raw_text text NOT NULL,
    bounding_box integer[] CHECK (cardinality(bounding_box) = 4)
);

CREATE INDEX IF NOT EXISTS ix_evidence_segment_media_asset_id
ON curio.evidence_segment (media_asset_id);

CREATE TABLE IF NOT EXISTS curio.extracted_mention (
    id uuid PRIMARY KEY,
    evidence_segment_id uuid NOT NULL REFERENCES curio.evidence_segment (id) ON DELETE CASCADE,
    kind text NOT NULL,
    value text NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_extracted_mention_evidence_segment_id
ON curio.extracted_mention (evidence_segment_id);
