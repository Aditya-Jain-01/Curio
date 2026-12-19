ALTER TABLE curio.capture_batch
    ADD COLUMN IF NOT EXISTS created_at timestamptz NOT NULL DEFAULT now();

CREATE INDEX IF NOT EXISTS ix_capture_batch_recent
    ON curio.capture_batch (created_at DESC, id DESC);
