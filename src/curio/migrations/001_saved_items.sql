CREATE SCHEMA IF NOT EXISTS curio;

CREATE TABLE IF NOT EXISTS curio.saved_content (
    id uuid PRIMARY KEY,
    note text,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS curio.media_asset (
    id uuid PRIMARY KEY,
    saved_content_id uuid NOT NULL REFERENCES curio.saved_content (id) ON DELETE CASCADE,
    position integer NOT NULL CHECK (position >= 0),
    original_filename text NOT NULL,
    storage_key text NOT NULL UNIQUE,
    UNIQUE (saved_content_id, position)
);
