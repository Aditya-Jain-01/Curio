import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row


ITEM_QUERY = """
    SELECT replace(item.id::text, '-', '') AS saved_item_id,
           asset.original_filename, item.note, item.title, item.description, item.category,
           item.kind, item.url, item.tags,
           job.status AS enrichment_status,
           COALESCE(job.tag_suggestions, '[]'::jsonb) AS tag_suggestions,
           true AS metadata_editable,
           COALESCE((SELECT jsonb_agg(jsonb_build_object(
               'position', image.position,
               'original_filename', image.original_filename,
               'storage_key', image.storage_key,
               'object_bucket', image.object_bucket
           ) ORDER BY image.position)
            FROM curio.media_asset AS image WHERE image.saved_content_id = item.id), '[]'::jsonb) AS images
    FROM curio.saved_content AS item
    LEFT JOIN curio.media_asset AS asset
      ON asset.saved_content_id = item.id AND asset.position = 0
    LEFT JOIN curio.enrichment_job AS job ON job.saved_content_id = item.id
"""


def is_configured() -> bool:
    return bool(os.environ.get("DATABASE_URL"))


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=10, row_factory=dict_row)


def insert_item(connection, item_id: UUID, note: str | None, *,
                kind="image", url=None, title=None, description=None, category=None, tags=None,
                fallback_title=None) -> None:
    connection.execute(
        """
        INSERT INTO curio.saved_content
            (id, note, kind, url, title, description, category, tags,
             title_user_owned, description_user_owned, category_user_owned)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (item_id, note, kind, url, title or fallback_title, description, category, tags or [],
         title is not None, description is not None, category is not None),
    )
    connection.execute(
        "INSERT INTO curio.enrichment_job (saved_content_id) VALUES (%s)", (item_id,)
    )


def insert_asset(
    connection,
    item_id: UUID,
    position: int,
    original_filename: str,
    storage_key: str,
    image_hash: str,
    *,
    object_bucket: str | None = None,
) -> UUID:
    asset_id = uuid4()
    connection.execute(
        """
        INSERT INTO curio.media_asset
            (id, saved_content_id, position, original_filename, storage_key, sha256, object_bucket)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        """,
        (asset_id, item_id, position, original_filename, storage_key, image_hash, object_bucket),
    )
    return asset_id


def insert_extracted_mention(
    connection,
    media_asset_id: UUID,
    *,
    raw_text: str,
    kind: str,
    value: str,
    bounding_box: tuple[int, int, int, int] | None = None,
) -> UUID:
    mention_id = uuid4()
    connection.execute(
        """
        WITH evidence AS (
            INSERT INTO curio.evidence_segment (id, media_asset_id, raw_text, bounding_box)
            VALUES (%s, %s, %s, %s) RETURNING id
        )
        INSERT INTO curio.extracted_mention (id, evidence_segment_id, kind, value)
        SELECT %s, id, %s, %s FROM evidence
        """,
        (uuid4(), media_asset_id, raw_text, list(bounding_box) if bounding_box is not None else None,
         mention_id, kind, value),
    )
    return mention_id


def list_extractions(item_id: UUID):
    with connect() as connection:
        return connection.execute(
            """
            SELECT mention.id, mention.kind, mention.value, evidence.id AS evidence_segment_id,
                   evidence.raw_text, evidence.bounding_box, asset.id AS media_asset_id, asset.position
            FROM curio.media_asset AS asset
            JOIN curio.evidence_segment AS evidence ON evidence.media_asset_id = asset.id
            JOIN curio.extracted_mention AS mention ON mention.evidence_segment_id = evidence.id
            WHERE asset.saved_content_id = %s
            ORDER BY asset.position, mention.id
            """,
            (item_id,),
        ).fetchall()


def get_asset_for_ocr(item_id: UUID, position: int):
    with connect() as connection:
        return connection.execute(
            "SELECT id, ocr_processed_at FROM curio.media_asset WHERE saved_content_id = %s AND position = %s",
            (item_id, position),
        ).fetchone()


def list_asset_evidence(asset_id: UUID):
    with connect() as connection:
        return connection.execute(
            "SELECT id, raw_text FROM curio.evidence_segment WHERE media_asset_id = %s ORDER BY id",
            (asset_id,),
        ).fetchall()


def link_author_mention(asset_id: UUID, evidence_id: UUID, author: str) -> bool:
    with connect() as connection:
        # Serialize author writes for this image so retries cannot add another mention.
        asset = connection.execute(
            "SELECT id FROM curio.media_asset WHERE id = %s FOR UPDATE", (asset_id,)
        ).fetchone()
        if asset is None:
            return False

        inserted = connection.execute(
            """
            INSERT INTO curio.extracted_mention (id, evidence_segment_id, kind, value)
            SELECT %s, source.id, 'author', %s
            FROM curio.evidence_segment AS source
            WHERE source.id = %s AND source.media_asset_id = %s
              AND NOT EXISTS (
                  SELECT 1 FROM curio.extracted_mention AS mention
                  JOIN curio.evidence_segment AS evidence ON evidence.id = mention.evidence_segment_id
                  WHERE evidence.media_asset_id = source.media_asset_id AND mention.kind = 'author'
              )
            RETURNING id
            """,
            (uuid4(), author, evidence_id, asset_id),
        ).fetchone()
    return inserted is not None


def store_ocr_evidence(asset_id: UUID, regions: list[tuple[str, tuple[int, int, int, int]]]) -> bool:
    with connect() as connection:
        pending_asset = connection.execute(
            """
            UPDATE curio.media_asset SET ocr_processed_at = now()
            WHERE id = %s AND ocr_processed_at IS NULL
            RETURNING id
            """,
            (asset_id,),
        ).fetchone()
        if pending_asset is None:
            return False

        with connection.cursor() as cursor:
            cursor.executemany(
                """
                INSERT INTO curio.evidence_segment (id, media_asset_id, raw_text, bounding_box)
                VALUES (%s, %s, %s, %s)
                """,
                [(uuid4(), asset_id, text, list(box)) for text, box in regions],
            )
    return True


def list_items(folder_id: UUID | None = None):
    with connect() as connection:
        order = " ORDER BY item.created_at DESC, item.id"
        if folder_id is None:
            return connection.execute(ITEM_QUERY + order).fetchall()
        return connection.execute(
            ITEM_QUERY + """
            JOIN curio.folder_item AS membership
              ON membership.saved_item_id = item.id AND membership.folder_id = %s
            """ + order,
            (folder_id,),
        ).fetchall()


def get_item(item_id: UUID):
    with connect() as connection:
        return connection.execute(ITEM_QUERY + " WHERE item.id = %s", (item_id,)).fetchone()


def get_item_id_by_hash(image_hash: str) -> UUID | None:
    with connect() as connection:
        row = connection.execute(
            "SELECT saved_content_id FROM curio.media_asset WHERE sha256 = %s",
            (image_hash,),
        ).fetchone()
    return row["saved_content_id"] if row else None


def update_item_metadata(item_id: UUID, changes: dict) -> bool:
    with connect() as connection:
        result = connection.execute(
            """
            UPDATE curio.saved_content
            SET title = CASE WHEN %(has_title)s THEN %(title)s ELSE title END,
                description = CASE WHEN %(has_description)s THEN %(description)s ELSE description END,
                category = CASE WHEN %(has_category)s THEN %(category)s ELSE category END,
                tags = CASE WHEN %(has_tags)s THEN %(tags)s::text[] ELSE tags END,
                title_user_owned = title_user_owned OR %(has_title)s,
                description_user_owned = description_user_owned OR %(has_description)s,
                category_user_owned = category_user_owned OR %(has_category)s
            WHERE id = %(id)s
            """,
            {
                "id": item_id,
                "has_title": "title" in changes,
                "title": changes.get("title"),
                "has_description": "description" in changes,
                "description": changes.get("description"),
                "has_category": "category" in changes,
                "category": changes.get("category"),
                "has_tags": "tags" in changes,
                "tags": changes.get("tags", []),
            },
        )
    return result.rowcount == 1


def list_item_ocr_text(item_id: UUID) -> list[str]:
    return [row["raw_text"] for row in list_item_ocr_evidence(item_id)]


def list_item_ocr_evidence(item_id: UUID) -> list[dict]:
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT evidence.id, evidence.raw_text, asset.position, evidence.bounding_box
            FROM curio.media_asset AS asset
            JOIN curio.evidence_segment AS evidence ON evidence.media_asset_id = asset.id
            WHERE asset.saved_content_id = %s AND asset.ocr_processed_at IS NOT NULL
            ORDER BY asset.position, evidence.bounding_box[2], evidence.bounding_box[1], evidence.id
            LIMIT 60
            """,
            (item_id,),
        ).fetchall()
    return rows


def search_item_ocr_evidence(query: str) -> dict[str, dict]:
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT DISTINCT ON (asset.saved_content_id)
                   asset.saved_content_id, evidence.id, evidence.raw_text,
                   asset.position, evidence.bounding_box
            FROM curio.media_asset AS asset
            JOIN curio.evidence_segment AS evidence ON evidence.media_asset_id = asset.id
            WHERE asset.ocr_processed_at IS NOT NULL
              AND strpos(lower(evidence.raw_text), lower(%s)) > 0
            ORDER BY asset.saved_content_id, asset.position,
                     evidence.bounding_box[2], evidence.bounding_box[1], evidence.id
            """,
            (query,),
        ).fetchall()
    return {row["saved_content_id"].hex: row for row in rows}


def search_linked_metadata(query: str, item_ids: list[UUID]) -> dict[str, str]:
    """Find existing catalog metadata linked to saved images."""
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT DISTINCT ON (asset.saved_content_id)
                   asset.saved_content_id, concat_ws(' ', record.title, record.author) AS match
            FROM curio.media_asset AS asset
            JOIN curio.book_source AS source ON source.media_asset_id = asset.id
            JOIN curio.book_record AS record ON record.id = source.book_id
            WHERE asset.saved_content_id = ANY(%s::uuid[])
              AND strpos(lower(concat_ws(' ', record.title, record.author)), lower(%s)) > 0
            ORDER BY asset.saved_content_id, asset.position, record.id
            """,
            (item_ids, query),
        ).fetchall()
    return {row["saved_content_id"].hex: row["match"] for row in rows}


def migrate() -> None:
    url = os.environ.get("DATABASE_URL_UNPOOLED") or os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("Set DATABASE_URL_UNPOOLED or DATABASE_URL before running the migration.")
    if "-pooler" in (urlsplit(url).hostname or ""):
        raise SystemExit("Set DATABASE_URL_UNPOOLED to Neon's direct connection string for migrations.")

    migrations = sorted(Path(__file__).with_name("migrations").glob("[0-9][0-9][0-9]_*.sql"))
    with psycopg.connect(url, connect_timeout=10) as connection:
        for migration in migrations:
            connection.execute(migration.read_text(encoding="utf-8"), prepare=False)
    print("Applied CURIO schema:", ", ".join(migration.stem for migration in migrations))


if __name__ == "__main__":
    migrate()
