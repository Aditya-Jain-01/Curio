ALTER TABLE curio.folder
    ADD COLUMN IF NOT EXISTS root_type text NOT NULL DEFAULT 'SPACE',
    ADD COLUMN IF NOT EXISTS system_alias text,
    ADD COLUMN IF NOT EXISTS parent_id uuid REFERENCES curio.folder (id) ON DELETE SET NULL;

DO $$
BEGIN
    IF NOT EXISTS (
        SELECT 1 FROM pg_constraint
        WHERE conname = 'folder_root_type_check' AND conrelid = 'curio.folder'::regclass
    ) THEN
        ALTER TABLE curio.folder
            ADD CONSTRAINT folder_root_type_check
            CHECK (root_type IN ('SYSTEM', 'SPACE', 'INTEGRATION'));
    END IF;
END $$;

CREATE UNIQUE INDEX IF NOT EXISTS ix_folder_system_alias
    ON curio.folder (system_alias) WHERE system_alias IS NOT NULL;

UPDATE curio.folder
SET root_type = 'SYSTEM', system_alias = 'inbox'
WHERE name_key = 'inbox' AND system_alias IS NULL
  AND NOT EXISTS (SELECT 1 FROM curio.folder WHERE system_alias = 'inbox');

INSERT INTO curio.folder (id, name, name_key, root_type, system_alias)
VALUES ('00000000-0000-0000-0000-000000000001', 'Inbox', 'inbox', 'SYSTEM', 'inbox')
ON CONFLICT DO NOTHING;

UPDATE curio.folder
SET root_type = 'SYSTEM', system_alias = 'bin'
WHERE name_key = 'bin' AND system_alias IS NULL
  AND NOT EXISTS (SELECT 1 FROM curio.folder WHERE system_alias = 'bin');

INSERT INTO curio.folder (id, name, name_key, root_type, system_alias)
VALUES ('00000000-0000-0000-0000-000000000002', 'Bin', 'bin', 'SYSTEM', 'bin')
ON CONFLICT DO NOTHING;

ALTER TABLE curio.saved_content
    ADD COLUMN IF NOT EXISTS trashed_at timestamptz;

CREATE INDEX IF NOT EXISTS idx_saved_content_trashed_at
    ON curio.saved_content (trashed_at, id) WHERE trashed_at IS NOT NULL;
