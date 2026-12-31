CREATE TABLE IF NOT EXISTS curio.memory_concept (
    id uuid PRIMARY KEY,
    parent_concept_id uuid REFERENCES curio.memory_concept (id) ON DELETE SET NULL,
    name text NOT NULL CHECK (char_length(name) BETWEEN 1 AND 120),
    description text,
    embedding vector(512),
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS curio.memory_item (
    id uuid PRIMARY KEY,
    concept_id uuid REFERENCES curio.memory_concept (id) ON DELETE SET NULL,
    content text NOT NULL CHECK (char_length(content) BETWEEN 1 AND 4000),
    source_item_id uuid REFERENCES curio.saved_content (id) ON DELETE SET NULL,
    source_segment_id uuid REFERENCES curio.evidence_segment (id) ON DELETE SET NULL,
    inferred boolean NOT NULL DEFAULT true,
    immutable boolean NOT NULL DEFAULT false,
    embedding vector(512),
    tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple', coalesce(content, ''))) STORED,
    occurred_at timestamptz,
    created_at timestamptz NOT NULL DEFAULT now(),
    modified_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS ix_memory_concept_embedding_hnsw
    ON curio.memory_concept USING hnsw (embedding vector_cosine_ops)
    WHERE embedding IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_memory_item_embedding_hnsw
    ON curio.memory_item USING hnsw (embedding vector_cosine_ops)
    WHERE embedding IS NOT NULL;

CREATE INDEX IF NOT EXISTS ix_memory_item_tsv
    ON curio.memory_item USING gin (tsv);

CREATE INDEX IF NOT EXISTS ix_memory_item_content_trgm
    ON curio.memory_item USING gin (content gin_trgm_ops);

CREATE INDEX IF NOT EXISTS ix_memory_item_concept
    ON curio.memory_item (concept_id, created_at DESC, id DESC);
