CREATE TABLE IF NOT EXISTS curio.capture_batch (
    id uuid PRIMARY KEY,
    idempotency_key text NOT NULL UNIQUE,
    manifest_digest text NOT NULL
);

CREATE TABLE IF NOT EXISTS curio.capture_entry (
    id uuid PRIMARY KEY,
    batch_id uuid NOT NULL REFERENCES curio.capture_batch(id),
    client_entry_id text NOT NULL,
    position integer NOT NULL,
    filename text,
    expected_bytes integer,
    uploaded_digest text,
    saved_item_id uuid REFERENCES curio.saved_content(id),
    duplicate boolean NOT NULL DEFAULT false,
    UNIQUE (batch_id, client_entry_id),
    UNIQUE (batch_id, position)
);
