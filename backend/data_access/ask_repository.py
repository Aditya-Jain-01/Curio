from contextlib import contextmanager

from . import database


@contextmanager
def sources(category, item_ids):
    with database.connect() as connection, connection.cursor(name="ask_sources") as cursor:
        cursor.execute("""
            SELECT replace(item.id::text, '-', '') AS saved_item_id, item.note, item.description,
                   item.title, item.url, asset.original_filename
            FROM curio.saved_content AS item
            LEFT JOIN curio.media_asset AS asset ON asset.saved_content_id = item.id AND asset.position = 0
            WHERE item.trashed_at IS NULL
              AND (%(category)s = '' OR item.category = %(category)s)
              AND (%(ids)s::uuid[] IS NULL OR item.id = ANY(%(ids)s::uuid[]))
            ORDER BY item.created_at DESC, item.id
        """, {"category": category, "ids": item_ids or None})
        yield cursor
