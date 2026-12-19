CREATE TABLE IF NOT EXISTS curio.folder (
    id uuid PRIMARY KEY,
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 80),
    name_key text NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS curio.folder_item (
    folder_id uuid NOT NULL REFERENCES curio.folder(id) ON DELETE CASCADE,
    saved_item_id uuid NOT NULL REFERENCES curio.saved_content(id) ON DELETE CASCADE,
    PRIMARY KEY (folder_id, saved_item_id)
);

CREATE INDEX IF NOT EXISTS ix_folder_item_saved_item
    ON curio.folder_item (saved_item_id, folder_id);
