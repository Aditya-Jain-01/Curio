from uuid import UUID, uuid4

from backend.data_access import database


_SELECT_MEMORY = """
    SELECT m.id, m.concept_id, c.name AS concept_name, m.content,
           m.source_item_id, m.source_segment_id, m.inferred, m.immutable,
           m.occurred_at, m.created_at, m.modified_at
    FROM curio.memory_item AS m
    LEFT JOIN curio.memory_concept AS c ON c.id = m.concept_id
"""


def ensure_concept(
    name: str,
    *,
    description: str | None = None,
    parent_concept_id: UUID | None = None,
    embedding_literal: str | None = None,
) -> dict:
    with database.connect() as connection:
        existing = connection.execute(
            """
            SELECT id, parent_concept_id, name, description, created_at
            FROM curio.memory_concept
            WHERE lower(name) = lower(%s)
              AND parent_concept_id IS NOT DISTINCT FROM %s::uuid
            ORDER BY created_at ASC, id ASC
            LIMIT 1
            """,
            (name, parent_concept_id),
        ).fetchone()
        if existing is not None:
            return existing
        return connection.execute(
            """
            INSERT INTO curio.memory_concept (id, parent_concept_id, name, description, embedding)
            VALUES (%s, %s, %s, %s, %s::vector)
            RETURNING id, parent_concept_id, name, description, created_at
            """,
            (uuid4(), parent_concept_id, name, description, embedding_literal),
        ).fetchone()


def create_memory(
    *,
    content: str,
    concept_id: UUID | None = None,
    source_item_id: UUID | None = None,
    source_segment_id: UUID | None = None,
    inferred: bool = True,
    immutable: bool = False,
    embedding_literal: str | None = None,
    occurred_at=None,
) -> dict:
    with database.connect() as connection:
        return connection.execute(
            f"""
            WITH inserted AS (
                INSERT INTO curio.memory_item (
                    id, concept_id, content, source_item_id, source_segment_id,
                    inferred, immutable, embedding, occurred_at
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s, %s::vector, %s)
                RETURNING *
            )
            SELECT m.id, m.concept_id, c.name AS concept_name, m.content,
                   m.source_item_id, m.source_segment_id, m.inferred, m.immutable,
                   m.occurred_at, m.created_at, m.modified_at
            FROM inserted AS m
            LEFT JOIN curio.memory_concept AS c ON c.id = m.concept_id
            """,
            (
                uuid4(),
                concept_id,
                content,
                source_item_id,
                source_segment_id,
                inferred,
                immutable,
                embedding_literal,
                occurred_at,
            ),
        ).fetchone()


def get_memory(memory_id: UUID) -> dict | None:
    with database.connect() as connection:
        return connection.execute(
            f"{_SELECT_MEMORY} WHERE m.id = %s",
            (memory_id,),
        ).fetchone()


def list_memories_by_ids(memory_ids: list[UUID]) -> list[dict]:
    if not memory_ids:
        return []
    with database.connect() as connection:
        return connection.execute(
            f"{_SELECT_MEMORY} WHERE m.id = ANY(%s::uuid[]) ORDER BY m.created_at ASC, m.id ASC",
            (memory_ids,),
        ).fetchall()


def update_memory(
    memory_id: UUID,
    *,
    content: str | None = None,
    has_content: bool = False,
    concept_id: UUID | None = None,
    has_concept_id: bool = False,
    embedding_literal: str | None = None,
    has_embedding: bool = False,
    occurred_at=None,
    has_occurred_at: bool = False,
) -> dict | None:
    with database.connect() as connection:
        return connection.execute(
            """
            WITH updated AS (
                UPDATE curio.memory_item
                SET content = CASE WHEN %(has_content)s THEN %(content)s ELSE content END,
                    concept_id = CASE WHEN %(has_concept_id)s THEN %(concept_id)s::uuid ELSE concept_id END,
                    embedding = CASE WHEN %(has_embedding)s THEN %(embedding)s::vector ELSE embedding END,
                    occurred_at = CASE WHEN %(has_occurred_at)s THEN %(occurred_at)s::timestamptz ELSE occurred_at END,
                    modified_at = now()
                WHERE id = %(id)s::uuid AND NOT immutable
                RETURNING *
            )
            SELECT m.id, m.concept_id, c.name AS concept_name, m.content,
                   m.source_item_id, m.source_segment_id, m.inferred, m.immutable,
                   m.occurred_at, m.created_at, m.modified_at
            FROM updated AS m
            LEFT JOIN curio.memory_concept AS c ON c.id = m.concept_id
            """,
            {
                "id": memory_id,
                "has_content": has_content,
                "content": content,
                "has_concept_id": has_concept_id,
                "concept_id": concept_id,
                "has_embedding": has_embedding,
                "embedding": embedding_literal,
                "has_occurred_at": has_occurred_at,
                "occurred_at": occurred_at,
            },
        ).fetchone()


def delete_memory(memory_id: UUID) -> bool:
    with database.connect() as connection:
        row = connection.execute(
            "DELETE FROM curio.memory_item WHERE id = %s AND NOT immutable RETURNING id",
            (memory_id,),
        ).fetchone()
    return row is not None


def delete_mutable_memories(memory_ids: list[UUID]) -> list[UUID]:
    if not memory_ids:
        return []
    with database.connect() as connection:
        rows = connection.execute(
            "DELETE FROM curio.memory_item WHERE id = ANY(%s::uuid[]) AND NOT immutable RETURNING id",
            (memory_ids,),
        ).fetchall()
    return [row["id"] for row in rows]


def lexical_search(query: str, *, limit: int = 30, concept_id: UUID | None = None) -> list[dict]:
    with database.connect() as connection:
        return connection.execute(
            f"""
            SELECT m.id, m.concept_id, c.name AS concept_name, m.content,
                   m.source_item_id, m.source_segment_id, m.inferred, m.immutable,
                   m.occurred_at, m.created_at, m.modified_at,
                   (ts_rank_cd(m.tsv, websearch_to_tsquery('simple', %(q)s))
                    + similarity(m.content, %(q)s)) AS score
            FROM curio.memory_item AS m
            LEFT JOIN curio.memory_concept AS c ON c.id = m.concept_id
            WHERE (%(concept_id)s::uuid IS NULL OR m.concept_id = %(concept_id)s::uuid)
              AND (
                  m.tsv @@ websearch_to_tsquery('simple', %(q)s)
                  OR m.content %% %(q)s
                  OR strpos(lower(m.content), lower(%(q)s)) > 0
              )
            ORDER BY score DESC, m.modified_at DESC, m.id DESC
            LIMIT %(limit)s
            """,
            {"q": query, "concept_id": concept_id, "limit": limit},
        ).fetchall()


def vector_search(vector_literal: str, *, limit: int = 30, concept_id: UUID | None = None) -> list[dict]:
    with database.connect() as connection:
        return connection.execute(
            f"""
            SELECT m.id, m.concept_id, c.name AS concept_name, m.content,
                   m.source_item_id, m.source_segment_id, m.inferred, m.immutable,
                   m.occurred_at, m.created_at, m.modified_at,
                   (1.0 - (m.embedding <=> %(vec)s::vector)) AS score
            FROM curio.memory_item AS m
            LEFT JOIN curio.memory_concept AS c ON c.id = m.concept_id
            WHERE m.embedding IS NOT NULL
              AND (%(concept_id)s::uuid IS NULL OR m.concept_id = %(concept_id)s::uuid)
            ORDER BY m.embedding <=> %(vec)s::vector ASC, m.modified_at DESC, m.id DESC
            LIMIT %(limit)s
            """,
            {"vec": vector_literal, "concept_id": concept_id, "limit": limit},
        ).fetchall()
