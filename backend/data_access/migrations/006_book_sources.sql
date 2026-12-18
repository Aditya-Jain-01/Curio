CREATE TABLE IF NOT EXISTS curio.book_record (
    id uuid PRIMARY KEY,
    title text NOT NULL CHECK (btrim(title) <> ''),
    author text CHECK (btrim(author) <> '')
);

CREATE TABLE IF NOT EXISTS curio.book_source (
    book_id uuid NOT NULL REFERENCES curio.book_record (id) ON DELETE CASCADE,
    media_asset_id uuid NOT NULL REFERENCES curio.media_asset (id) ON DELETE CASCADE,
    PRIMARY KEY (book_id, media_asset_id)
);

CREATE INDEX IF NOT EXISTS ix_book_source_media_asset_id
ON curio.book_source (media_asset_id);
