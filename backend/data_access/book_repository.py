import json
from uuid import UUID, uuid4

from backend.config import FIXTURES_DIR
from backend.data_access import database


def list_books() -> list[dict]:
    return json.loads((FIXTURES_DIR / "books.json").read_text(encoding="utf-8"))


def list_book_records() -> list[dict]:
    with database.connect() as connection:
        return connection.execute(
            """
            SELECT id, title, author
            FROM curio.book_record
            ORDER BY lower(title), lower(author), id
            """
        ).fetchall()


def create_book_record(title: str, author: str | None) -> dict:
    with database.connect() as connection:
        return connection.execute(
            """
            INSERT INTO curio.book_record (id, title, author)
            VALUES (%s, %s, %s)
            RETURNING id, title, author
            """,
            (uuid4(), title, author),
        ).fetchone()


def get_book_record(book_id: UUID) -> dict | None:
    with database.connect() as connection:
        return connection.execute(
            """
            SELECT book.id, book.title, book.author,
                   COALESCE(jsonb_agg(jsonb_build_object(
                       'media_asset_id', asset.id,
                       'saved_item_id', replace(asset.saved_content_id::text, '-', ''),
                       'position', asset.position,
                       'original_filename', asset.original_filename
                   ) ORDER BY asset.saved_content_id, asset.position)
                   FILTER (WHERE asset.id IS NOT NULL), '[]'::jsonb) AS sources
            FROM curio.book_record AS book
            LEFT JOIN curio.book_source AS source ON source.book_id = book.id
            LEFT JOIN curio.media_asset AS asset ON asset.id = source.media_asset_id
            WHERE book.id = %s
            GROUP BY book.id
            """,
            (book_id,),
        ).fetchone()


def update_book_record(book_id: UUID, title: str, author: str | None) -> dict | None:
    with database.connect() as connection:
        return connection.execute(
            """
            UPDATE curio.book_record SET title = %s, author = %s
            WHERE id = %s RETURNING id, title, author
            """,
            (title, author, book_id),
        ).fetchone()


def unlink_book_source(book_id: UUID, saved_item_id: UUID, position: int) -> None:
    with database.connect() as connection:
        connection.execute(
            """
            DELETE FROM curio.book_source AS source USING curio.media_asset AS asset
            WHERE source.book_id = %s AND source.media_asset_id = asset.id
              AND asset.saved_content_id = %s AND asset.position = %s
            """,
            (book_id, saved_item_id, position),
        )


def link_book_source(book_id: UUID, saved_item_id: UUID, position: int) -> bool:
    with database.connect() as connection:
        # Keep both referenced rows available until the link is written.
        source = connection.execute(
            """
            SELECT asset.id
            FROM curio.book_record AS book
            CROSS JOIN curio.media_asset AS asset
            WHERE book.id = %s AND asset.saved_content_id = %s AND asset.position = %s
            FOR KEY SHARE OF book, asset
            """,
            (book_id, saved_item_id, position),
        ).fetchone()
        if source is None:
            return False

        connection.execute(
            """
            INSERT INTO curio.book_source (book_id, media_asset_id)
            VALUES (%s, %s)
            ON CONFLICT (book_id, media_asset_id) DO NOTHING
            """,
            (book_id, source["id"]),
        )
    return True
