from contextlib import contextmanager

from backend.data_access import database


def get_rule(*, enabled_only=False):
    with database.connect() as conn:
        return conn.execute(
            "SELECT phrase, tag, enabled FROM curio.automation_rule WHERE NOT %s OR enabled",
            (enabled_only,),
        ).fetchone()


def save_rule(phrase, tag, enabled):
    with database.connect() as conn:
        return conn.execute(
            """
            INSERT INTO curio.automation_rule (phrase, tag, enabled) VALUES (%s, %s, %s)
            ON CONFLICT (singleton) DO UPDATE
            SET phrase = excluded.phrase, tag = excluded.tag, enabled = excluded.enabled
            RETURNING phrase, tag, enabled
            """,
            (phrase, tag, enabled),
        ).fetchone()


@contextmanager
def sources_for_preview():
    with database.connect() as conn, conn.cursor(name="automation_preview") as cursor:
        cursor.execute("""
            SELECT item.id, COALESCE(item.title, filename.original_filename, 'Saved item') AS title,
                   item.tags,
                   left(CASE WHEN item.kind = 'note' THEN item.note ELSE ocr.text END, 6000) AS text
            FROM curio.saved_content AS item
            LEFT JOIN curio.media_asset AS filename
              ON filename.saved_content_id = item.id AND filename.position = 0
            LEFT JOIN LATERAL (
                SELECT string_agg(evidence.raw_text, chr(10) ORDER BY asset.position,
                       evidence.bounding_box[2], evidence.bounding_box[1], evidence.id) AS text
                FROM curio.media_asset AS asset
                JOIN curio.evidence_segment AS evidence ON evidence.media_asset_id = asset.id
                WHERE asset.saved_content_id = item.id AND asset.ocr_processed_at IS NOT NULL
                  AND evidence.source_kind = 'ocr' AND NOT asset.infected
            ) AS ocr ON item.kind = 'image'
            WHERE item.kind IN ('image', 'note')
            ORDER BY item.created_at DESC, item.id
        """)
        yield cursor
