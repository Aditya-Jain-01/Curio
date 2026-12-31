import os
from argparse import ArgumentParser
from pathlib import Path
from threading import Condition, Lock
from time import monotonic, sleep
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import psycopg
from psycopg.pq import TransactionStatus
from psycopg.rows import dict_row, tuple_row

from backend.media_types import detect_media_type


ITEM_QUERY = """
    SELECT replace(item.id::text, '-', '') AS saved_item_id,
           asset.original_filename, asset.width AS image_width, asset.height AS image_height,
           first_image.state AS image_access, item.note, item.title, item.description, item.category,
           item.kind, item.url, item.tags, item.link_media_type,
           CASE ocr_stage.status
               WHEN 'completed' THEN 'complete'
               WHEN 'cleaned' THEN 'failed'
               ELSE ocr_stage.status
           END AS ocr_status,
           CASE WHEN safety.status IN ('failed', 'cleaned') THEN 'failed'
                WHEN tags.status IN ('pending', 'processing') THEN tags.status
                WHEN tags.status IN ('failed', 'cleaned') OR ocr_stage.status = 'failed' THEN 'failed'
                ELSE job.status END AS enrichment_status,
           COALESCE(job.tag_suggestions, '[]'::jsonb) AS tag_suggestions,
           true AS metadata_editable,
           COALESCE((SELECT jsonb_agg(jsonb_build_object(
               'position', image.position,
               'original_filename', image.original_filename,
               'storage_key', image.storage_key,
               'object_bucket', image.object_bucket,
               'access_state', access.state,
               'width', image.width,
               'height', image.height
           ) ORDER BY image.position)
            FROM curio.media_asset AS image JOIN curio.asset_access AS access ON access.id = image.id
            WHERE image.saved_content_id = item.id), '[]'::jsonb) AS images
    FROM curio.saved_content AS item
    LEFT JOIN curio.media_asset AS asset
      ON asset.saved_content_id = item.id AND asset.position = 0
    LEFT JOIN curio.asset_access AS first_image ON first_image.id = asset.id
    LEFT JOIN curio.enrichment_job AS job ON job.saved_content_id = item.id
    LEFT JOIN curio.processing_stage AS ocr_stage ON ocr_stage.saved_content_id = item.id AND ocr_stage.stage = 'ocr'
    LEFT JOIN curio.processing_stage AS safety ON safety.saved_content_id = item.id AND safety.stage = 'safety_scan'
    LEFT JOIN curio.processing_stage AS tags ON tags.saved_content_id = item.id AND tags.stage = 'tags'
"""


def is_configured() -> bool:
    return bool(os.environ.get("DATABASE_URL"))


class _PooledConnection:
    def __init__(self, pool, connection):
        self._pool = pool
        self._connection = connection
        self._released = False

    def __getattr__(self, name):
        if self._released:
            raise psycopg.OperationalError("Connection has been released")
        return getattr(self._connection, name)

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        try:
            if exc_type is None:
                self.commit()
        finally:
            self.close()

    def close(self):
        if not self._released:
            self._released = True
            self._pool.release(self._connection)


class _ConnectionPool:
    def __init__(self, url, max_size=8, timeout=10):
        self.url = url
        self._max_size = max_size
        self._timeout = timeout
        self._condition = Condition()
        self._idle = []
        self._size = 0
        self._closed = False

    def acquire(self):
        deadline = monotonic() + self._timeout
        with self._condition:
            while not self._closed:
                if self._idle:
                    return _PooledConnection(self, self._idle.pop())
                if self._size < self._max_size:
                    self._size += 1
                    break
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise psycopg.OperationalError("Database connection pool timed out")
                self._condition.wait(remaining)
            else:
                raise psycopg.OperationalError("Database connection pool is closed")

        try:
            connection = psycopg.connect(
                self.url, connect_timeout=10, row_factory=dict_row, prepare_threshold=None,
            )
        except BaseException:
            with self._condition:
                self._size -= 1
                self._condition.notify()
            raise
        with self._condition:
            if not self._closed:
                return _PooledConnection(self, connection)
        self._discard(connection)
        raise psycopg.OperationalError("Database connection pool is closed")

    def release(self, connection):
        try:
            if connection.info.transaction_status in (TransactionStatus.INTRANS, TransactionStatus.INERROR):
                connection.rollback()
            reusable = connection.info.transaction_status == TransactionStatus.IDLE
        except psycopg.Error:
            reusable = False
        with self._condition:
            if reusable and not self._closed:
                self._idle.append(connection)
                self._condition.notify()
                return
        self._discard(connection)

    def _discard(self, connection):
        try:
            connection.close()
        finally:
            with self._condition:
                self._size -= 1
                self._condition.notify()

    def close(self):
        with self._condition:
            self._closed = True
            idle, self._idle = self._idle, []
            self._condition.notify_all()
        for connection in idle:
            self._discard(connection)


_pool = None
_pool_lock = Lock()


def init_pool():
    global _pool
    url = os.environ.get("DATABASE_URL")
    with _pool_lock:
        if url and _pool is None:
            _pool = _ConnectionPool(url)


def close_pool():
    global _pool
    with _pool_lock:
        pool, _pool = _pool, None
    if pool is not None:
        pool.close()


def connect():
    url = os.environ["DATABASE_URL"]
    with _pool_lock:
        pool = _pool
    if pool is not None and pool.url == url:
        return pool.acquire()
    return psycopg.connect(url, connect_timeout=10, row_factory=dict_row)


def ping() -> bool:
    if not is_configured():
        return False
    try:
        with connect() as connection:
            connection.execute("SELECT 1")
    except psycopg.Error:
        return False
    return True


def insert_item(connection, item_id: UUID, note: str | None, *,
                kind="image", url=None, title=None, description=None, category=None, tags=None,
                fallback_title=None) -> None:
    connection.execute(
        """
        INSERT INTO curio.saved_content
            (id, note, kind, url, title, description, category, tags, link_media_type,
             title_user_owned, description_user_owned, category_user_owned)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (item_id, note, kind, url, title or fallback_title, description, category, tags or [],
         detect_media_type(kind, url) if kind == "link" else None,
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
            """
            SELECT asset.id, asset.ocr_processed_at
            FROM curio.media_asset AS asset
            JOIN curio.asset_access AS access ON access.id = asset.id
            WHERE asset.saved_content_id = %s AND asset.position = %s AND access.state = 'ready'
            """,
            (item_id, position),
        ).fetchone()


def get_original_asset(item_id: UUID, position: int):
    with connect() as connection:
        return connection.execute("""
            SELECT asset.storage_key, asset.object_bucket, asset.mime_type, asset.thumbnails, access.state AS access_state
            FROM curio.saved_content AS item
            LEFT JOIN curio.media_asset AS asset ON asset.saved_content_id = item.id AND asset.position = %s
            LEFT JOIN curio.asset_access AS access ON access.id = asset.id
            WHERE item.id = %s AND item.trashed_at IS NULL
        """, (position, item_id)).fetchone()


def list_asset_evidence(asset_id: UUID):
    with connect() as connection:
        return connection.execute(
            "SELECT id, raw_text FROM curio.evidence_segment WHERE media_asset_id = %s AND source_kind = 'ocr' ORDER BY id",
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
        return record_ocr_evidence(connection, asset_id, regions)


def record_ocr_evidence(connection, asset_id: UUID, regions: list[tuple[str, tuple[int, int, int, int]]]) -> bool:
    pending_asset = connection.execute(
        """
        UPDATE curio.media_asset SET ocr_processed_at = now()
        WHERE id = %s AND ocr_processed_at IS NULL AND NOT infected
        RETURNING id, saved_content_id
        """,
        (asset_id,),
    ).fetchone()
    if pending_asset is None:
        return False

    saved_content_id = pending_asset["saved_content_id"]
    with connection.cursor() as cursor:
        cursor.executemany(
            """
            INSERT INTO curio.evidence_segment (id, media_asset_id, saved_content_id, raw_text, bounding_box, source_kind)
            VALUES (%s, %s, %s, %s, %s, 'ocr')
            """,
            [(uuid4(), asset_id, saved_content_id, text, list(box)) for text, box in regions],
        )
    return True


def list_items(folder_id: UUID | None = None):
    with connect() as connection:
        order = " WHERE item.trashed_at IS NULL ORDER BY item.created_at DESC, item.id"
        if folder_id is None:
            return connection.execute(ITEM_QUERY + order).fetchall()
        return connection.execute(
            ITEM_QUERY + """
            JOIN curio.folder_item AS membership
              ON membership.saved_item_id = item.id AND membership.folder_id = %s
            """ + order,
            (folder_id,),
        ).fetchall()


def get_item(item_id: UUID, include_trashed: bool = False):
    condition = " WHERE item.id = %s" if include_trashed else " WHERE item.id = %s AND item.trashed_at IS NULL"
    with connect() as connection:
        return connection.execute(ITEM_QUERY + condition, (item_id,)).fetchone()


def get_duplicate_asset(connection, image_hash: str):
    return connection.execute("""
        SELECT asset.saved_content_id, access.state AS access_state FROM curio.media_asset AS asset
        JOIN curio.asset_access AS access ON access.id = asset.id WHERE asset.sha256 = %s
    """, (image_hash,)).fetchone()


def find_duplicate_asset(image_hash: str):
    with connect() as connection:
        return get_duplicate_asset(connection, image_hash)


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


def list_item_ocr_evidence(item_id: UUID, region_id: UUID | None = None) -> list[dict]:
    with connect() as connection:
        rows = connection.execute(
            """
            SELECT evidence.id, evidence.raw_text, asset.position, evidence.bounding_box
            FROM curio.media_asset AS asset
            JOIN curio.evidence_segment AS evidence ON evidence.media_asset_id = asset.id
            WHERE asset.saved_content_id = %s AND asset.ocr_processed_at IS NOT NULL
              AND evidence.source_kind = 'ocr' AND NOT asset.infected
              AND (%s::uuid IS NULL OR evidence.id = %s::uuid)
            ORDER BY asset.position, evidence.bounding_box[2], evidence.bounding_box[1], evidence.id
            LIMIT 60
            """,
            (item_id, region_id, region_id),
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
            JOIN curio.saved_content AS item ON item.id = asset.saved_content_id
            JOIN curio.evidence_segment AS evidence ON evidence.media_asset_id = asset.id
            WHERE item.trashed_at IS NULL
              AND asset.ocr_processed_at IS NOT NULL
              AND evidence.source_kind = 'ocr' AND NOT asset.infected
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


def _connect_for_migration(url: str, wait_for_db: bool):
    deadline = monotonic() + 30
    while True:
        try:
            return psycopg.connect(url, connect_timeout=3 if wait_for_db else 10)
        except psycopg.OperationalError:
            if not wait_for_db or monotonic() >= deadline:
                raise
            sleep(1)


def backfill_link_media_types(connection):
    with connection.cursor(name="unclassified_links", row_factory=tuple_row) as links, connection.cursor() as update:
        links.execute("SELECT id, url FROM curio.saved_content WHERE kind = 'link' AND link_media_type IS NULL")
        while rows := links.fetchmany(250):
            update.executemany("""
                UPDATE curio.saved_content SET link_media_type = %s WHERE id = %s AND link_media_type IS NULL
            """, [(detect_media_type("link", url), item_id) for item_id, url in rows])


def migrate(*, wait_for_db: bool = False) -> None:
    url = os.environ.get("DATABASE_URL_UNPOOLED") or os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("Set DATABASE_URL_UNPOOLED or DATABASE_URL before running the migration.")
    if "-pooler" in (urlsplit(url).hostname or ""):
        raise SystemExit("Set DATABASE_URL_UNPOOLED to Neon's direct connection string for migrations.")

    migrations = sorted(Path(__file__).with_name("migrations").glob("[0-9][0-9][0-9]_*.sql"))
    with _connect_for_migration(url, wait_for_db) as connection:
        for migration in migrations:
            connection.execute(migration.read_text(encoding="utf-8"), prepare=False)
        backfill_link_media_types(connection)
    print("Applied CURIO schema:", ", ".join(migration.stem for migration in migrations))


if __name__ == "__main__":
    parser = ArgumentParser(description="Apply Curio's PostgreSQL migrations")
    parser.add_argument("--wait-for-db", action="store_true", help="Retry the initial database connection for 30 seconds")
    migrate(wait_for_db=parser.parse_args().wait_for_db)
