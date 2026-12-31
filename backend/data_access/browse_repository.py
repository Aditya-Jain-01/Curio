from . import database


_SEARCH_JOINS = """
    LEFT JOIN LATERAL (
        SELECT jsonb_build_object('id', evidence.id, 'raw_text', evidence.raw_text,
            'position', image.position, 'bounding_box', evidence.bounding_box) AS match
        FROM curio.media_asset AS image
        JOIN curio.asset_access AS access ON access.id = image.id AND access.state = 'ready'
        JOIN curio.evidence_segment AS evidence ON evidence.media_asset_id = image.id
            AND evidence.source_kind = 'ocr'
        WHERE %(query)s <> '' AND image.saved_content_id = item.id AND image.ocr_processed_at IS NOT NULL
            AND strpos(lower(evidence.raw_text), lower(%(query)s)) > 0
        ORDER BY image.position, evidence.bounding_box[2], evidence.bounding_box[1], evidence.id
        LIMIT 1
    ) AS ocr ON true
    LEFT JOIN LATERAL (
        SELECT concat_ws(' ', record.title, record.author) AS match
        FROM curio.media_asset AS image
        JOIN curio.book_source AS source ON source.media_asset_id = image.id
        JOIN curio.book_record AS record ON record.id = source.book_id
        WHERE %(query)s <> '' AND image.saved_content_id = item.id
            AND strpos(lower(concat_ws(' ', record.title, record.author)), lower(%(query)s)) > 0
        ORDER BY image.position, record.id LIMIT 1
    ) AS book ON ocr.match IS NULL
"""


def list_page(*, query, category, tag, media_type, folder_id, review_tags, sort, after, limit, metadata_only=False):
    title_key = "lower(left(coalesce(item.title, asset.original_filename, item.note, item.url, 'Untitled item'), 500))"
    date_key = "to_char(item.created_at AT TIME ZONE 'UTC', 'YYYY-MM-DD\"T\"HH24:MI:SS.US')"
    key = title_key if sort == "title" else date_key
    order_key = "sort_value.key" if sort == "title" else "item.created_at"
    cursor_key = "%(after_key)s" if sort == "title" else "coalesce((nullif(%(after_key)s, '') || 'Z')::timestamptz, '-infinity')"
    direction, comparison = ("DESC", "<") if sort == "newest" else ("ASC", ">")
    cursor = f"AND ({order_key}, item.id) {comparison} ({cursor_key}, %(after_id)s)" if after else ""
    matches = "NULL::jsonb AS ocr_match, NULL::text AS linked_match" if metadata_only else "ocr.match AS ocr_match, book.match AS linked_match"
    source_matches = "" if metadata_only else """
        OR ocr.match IS NOT NULL OR book.match IS NOT NULL
        OR EXISTS (SELECT FROM curio.media_asset AS image WHERE image.saved_content_id = item.id
            AND strpos(lower(image.original_filename), lower(%(query)s)) > 0)
    """
    params = {
        "query": query, "category": category, "tag": tag, "kind": media_type, "folder": folder_id,
        "review": review_tags, "limit": limit, "after_key": after[0] if after else None,
        "after_id": after[1] if after else None, "inbox": category == "inbox" and not metadata_only,
    }
    with database.connect() as connection:
        return connection.execute(f"""
            WITH page AS MATERIALIZED (
                SELECT item.id, sort_value.key, {matches}
                FROM curio.saved_content AS item
                LEFT JOIN curio.media_asset AS asset ON asset.saved_content_id = item.id AND asset.position = 0
                LEFT JOIN curio.enrichment_job AS job ON job.saved_content_id = item.id
                CROSS JOIN LATERAL (SELECT ({key}) COLLATE "C" AS key) AS sort_value
                {_SEARCH_JOINS if not metadata_only else ""}
                WHERE item.trashed_at IS NULL
                  AND (%(category)s = '' OR (%(inbox)s AND item.category IS NULL)
                    OR (NOT %(inbox)s AND lower(item.category) = lower(%(category)s)))
                  AND (%(tag)s = '' OR EXISTS (SELECT FROM unnest(item.tags) AS label WHERE
                        lower(trim(regexp_replace(label, '[[:space:]]+', ' ', 'g'))) = lower(%(tag)s)))
                  AND (%(folder)s::uuid IS NULL OR EXISTS (SELECT FROM curio.folder_item AS membership
                        WHERE membership.folder_id = %(folder)s::uuid AND membership.saved_item_id = item.id))
                  AND (NOT %(review)s OR EXISTS (SELECT FROM jsonb_array_elements(job.tag_suggestions) AS suggestion
                        WHERE NOT EXISTS (SELECT FROM unnest(item.tags) AS label WHERE lower(label) = lower(suggestion->>'tag'))))
                  AND (%(query)s = '' {source_matches}
                       OR EXISTS (SELECT FROM unnest(ARRAY[item.note, item.title, item.description, item.category,
                            item.url, asset.original_filename] || item.tags) AS value WHERE strpos(lower(value), lower(%(query)s)) > 0))
                  AND (%(kind)s::text IS NULL OR coalesce(item.link_media_type, item.kind) = %(kind)s)
                  {cursor}
                ORDER BY {order_key} {direction}, item.id {direction} LIMIT %(limit)s
            )
            SELECT details.*, page.key, page.ocr_match, page.linked_match
            FROM page JOIN LATERAL ({database.ITEM_QUERY} WHERE item.id = page.id) AS details ON true
            ORDER BY page.key {direction}, page.id {direction}
        """, params).fetchall()


def facets():
    with database.connect() as connection:
        return connection.execute("""
            SELECT (SELECT count(*) FROM curio.saved_content WHERE trashed_at IS NULL AND category IS NULL) AS inbox_count,
                   ARRAY(SELECT DISTINCT category FROM curio.saved_content WHERE trashed_at IS NULL AND category IS NOT NULL) AS categories,
                   ARRAY(SELECT DISTINCT label FROM curio.saved_content CROSS JOIN LATERAL unnest(tags) AS label WHERE trashed_at IS NULL) AS tags
        """).fetchone()


def existing_ids(ids):
    with database.connect() as connection:
        rows = connection.execute("SELECT id FROM curio.saved_content WHERE id = ANY(%s)", (ids,)).fetchall()
    return {row["id"] for row in rows}
