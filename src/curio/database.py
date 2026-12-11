import os
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row


ITEM_QUERY = """
    SELECT replace(item.id::text, '-', '') AS saved_item_id,
           asset.original_filename, item.note, asset.storage_key, asset.object_bucket
    FROM curio.saved_content AS item
    JOIN curio.media_asset AS asset
      ON asset.saved_content_id = item.id AND asset.position = 0
"""


def is_configured() -> bool:
    return bool(os.environ.get("DATABASE_URL"))


def connect():
    return psycopg.connect(os.environ["DATABASE_URL"], connect_timeout=10, row_factory=dict_row)


def insert_item(
    connection,
    item_id: UUID,
    original_filename: str,
    note: str | None,
    storage_key: str,
    image_hash: str,
    *,
    object_bucket: str | None = None,
) -> None:
    connection.execute(
        "INSERT INTO curio.saved_content (id, note) VALUES (%s, %s)",
        (item_id, note),
    )
    connection.execute(
        """
        INSERT INTO curio.media_asset
            (id, saved_content_id, position, original_filename, storage_key, sha256, object_bucket)
        VALUES (%s, %s, 0, %s, %s, %s, %s)
        """,
        (uuid4(), item_id, original_filename, storage_key, image_hash, object_bucket),
    )


def list_items():
    with connect() as connection:
        return connection.execute(ITEM_QUERY + " ORDER BY item.created_at DESC, item.id").fetchall()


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
