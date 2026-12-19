ALTER TABLE curio.saved_content
    ADD COLUMN IF NOT EXISTS title_user_owned boolean NOT NULL DEFAULT true,
    ADD COLUMN IF NOT EXISTS description_user_owned boolean NOT NULL DEFAULT true,
    ADD COLUMN IF NOT EXISTS category_user_owned boolean NOT NULL DEFAULT true;

CREATE TABLE IF NOT EXISTS curio.enrichment_job (
    saved_content_id uuid PRIMARY KEY REFERENCES curio.saved_content (id) ON DELETE CASCADE,
    status text NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending', 'processing', 'complete', 'unavailable', 'failed')),
    attempts integer NOT NULL DEFAULT 0,
    lease_until timestamptz,
    evidence_refs jsonb
);
