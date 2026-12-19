ALTER TABLE curio.saved_content
    ADD COLUMN IF NOT EXISTS kind text NOT NULL DEFAULT 'image'
        CHECK (kind IN ('image', 'note', 'link')),
    ADD COLUMN IF NOT EXISTS url text,
    ADD COLUMN IF NOT EXISTS tags text[] NOT NULL DEFAULT '{}';
