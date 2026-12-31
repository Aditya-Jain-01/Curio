from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from backend.data_access import database


@dataclass(frozen=True)
class SearchFilters:
    kinds: tuple[str, ...] = ()
    folder_ids: tuple[UUID, ...] = ()
    tags: tuple[str, ...] = ()
    created_after: datetime | None = None
    created_before: datetime | None = None
    color: tuple[int, int, int] | None = None
    color_distance: float = 60.0
    quoted_phrases: tuple[str, ...] = ()
    category: str = ""
    item_ids: tuple[UUID, ...] = ()


class SearchQueryBuilder:
    """Build parameterized SQL WHERE clauses strictly without upload-batch signals."""

    def __init__(self, filters: SearchFilters):
        self.filters = filters

    def build_item_where(self) -> tuple[str, dict]:
        clauses = ["item.trashed_at IS NULL"]
        params: dict = {}
        f = self.filters

        if f.item_ids:
            clauses.append("item.id = ANY(%(item_ids)s::uuid[])")
            params["item_ids"] = list(f.item_ids)

        if f.category.casefold() == "inbox":
            clauses.append("item.category IS NULL")
        elif f.category:
            clauses.append("lower(item.category) = lower(%(category)s)")
            params["category"] = f.category

        if f.kinds:
            clauses.append(
                "coalesce(item.link_media_type, item.kind) = ANY(%(kinds)s)"
            )
            params["kinds"] = list(f.kinds)

        if f.folder_ids:
            clauses.append(
                "EXISTS (SELECT 1 FROM curio.folder_item AS fi "
                "WHERE fi.saved_item_id = item.id AND fi.folder_id = ANY(%(folder_ids)s::uuid[]))"
            )
            params["folder_ids"] = list(f.folder_ids)

        if f.tags:
            normalized = [" ".join(tag.split()).casefold() for tag in f.tags if tag.strip()]
            if normalized:
                clauses.append(
                    "EXISTS (SELECT 1 FROM unnest(item.tags) AS t "
                    "WHERE lower(btrim(regexp_replace(t, '[[:space:]]+', ' ', 'g'))) = ANY(%(tags)s))"
                )
                params["tags"] = normalized

        if f.created_after is not None:
            clauses.append("item.created_at >= %(created_after)s")
            params["created_after"] = f.created_after

        if f.created_before is not None:
            clauses.append("item.created_at <= %(created_before)s")
            params["created_before"] = f.created_before

        if f.color is not None:
            r, g, b = f.color
            clauses.append(
                "EXISTS ("
                "SELECT 1 FROM curio.media_asset AS c_asset "
                "JOIN curio.asset_access AS c_acc ON c_acc.id = c_asset.id AND c_acc.state = 'ready' "
                "CROSS JOIN LATERAL jsonb_array_elements(coalesce(c_asset.dominant_colors, '[]'::jsonb)) AS dc "
                "WHERE c_asset.saved_content_id = item.id AND NOT c_asset.infected "
                "AND sqrt("
                "power(((dc->'rgb'->>0)::double precision - %(color_r)s), 2) + "
                "power(((dc->'rgb'->>1)::double precision - %(color_g)s), 2) + "
                "power(((dc->'rgb'->>2)::double precision - %(color_b)s), 2)"
                ") <= %(color_distance)s)"
            )
            params.update(
                color_r=float(r),
                color_g=float(g),
                color_b=float(b),
                color_distance=float(f.color_distance),
            )

        for index, phrase in enumerate(f.quoted_phrases):
            key = f"phrase_{index}"
            clauses.append(
                "("
                f"strpos(lower(coalesce(item.title, '')), lower(%({key})s)) > 0 "
                f"OR strpos(lower(coalesce(item.note, '')), lower(%({key})s)) > 0 "
                f"OR strpos(lower(coalesce(item.description, '')), lower(%({key})s)) > 0 "
                "OR EXISTS ("
                "SELECT 1 FROM curio.evidence_segment AS p_seg "
                "LEFT JOIN curio.media_asset AS p_asset ON p_asset.id = p_seg.media_asset_id "
                "LEFT JOIN curio.asset_access AS p_acc ON p_acc.id = p_asset.id "
                "WHERE coalesce(p_seg.saved_content_id, p_asset.saved_content_id) = item.id "
                "AND (p_asset.id IS NULL OR (NOT p_asset.infected AND p_acc.state = 'ready')) "
                f"AND strpos(lower(p_seg.raw_text), lower(%({key})s)) > 0"
                "))"
            )
            params[key] = phrase

        return " AND ".join(clauses), params


_SEGMENT_SELECT = """
    SELECT replace(item.id::text, '-', '') AS item_id,
           item.kind, item.category, coalesce(item.link_media_type, item.kind) AS media_type,
           coalesce(item.title, asset.original_filename, item.url) AS title,
           item.created_at,
           coalesce(asset.position, 0) AS asset_position,
           asset.thumbnails,
           seg.id AS segment_id,
           seg.source_kind,
           seg.raw_text,
           seg.bounding_box,
           seg.page_number,
           seg.time_start,
           seg.time_end,
"""


def lexical_candidates(filters: SearchFilters, query_text: str, limit: int = 50) -> list[dict]:
    where_sql, params = SearchQueryBuilder(filters).build_item_where()
    params.update(q=query_text, limit=limit)
    with database.connect() as connection:
        return connection.execute(
            f"""
            {_SEGMENT_SELECT}
                   (ts_rank_cd(seg.tsv, websearch_to_tsquery('simple', %(q)s))
                    + similarity(seg.raw_text, %(q)s)) AS score
            FROM curio.evidence_segment AS seg
            LEFT JOIN curio.media_asset AS asset ON asset.id = seg.media_asset_id
            LEFT JOIN curio.asset_access AS acc ON acc.id = asset.id
            JOIN curio.saved_content AS item
              ON item.id = coalesce(seg.saved_content_id, asset.saved_content_id)
            WHERE (asset.id IS NULL OR (NOT asset.infected AND acc.state = 'ready'))
              AND seg.source_kind IN ('ocr', 'note', 'vision_caption', 'pdf_page', 'transcript')
              AND ({where_sql})
              AND (
                  seg.tsv @@ websearch_to_tsquery('simple', %(q)s)
                  OR seg.raw_text %% %(q)s
                  OR strpos(lower(seg.raw_text), lower(%(q)s)) > 0
              )
            ORDER BY score DESC, item.created_at DESC, item.id DESC
            LIMIT %(limit)s
            """,
            params,
        ).fetchall()


def vector_candidates(filters: SearchFilters, vector_literal: str, limit: int = 50) -> list[dict]:
    where_sql, params = SearchQueryBuilder(filters).build_item_where()
    params.update(vec=vector_literal, limit=limit)
    with database.connect() as connection:
        return connection.execute(
            f"""
            {_SEGMENT_SELECT}
                   (1.0 - (seg.embedding <=> %(vec)s::vector)) AS score
            FROM curio.evidence_segment AS seg
            LEFT JOIN curio.media_asset AS asset ON asset.id = seg.media_asset_id
            LEFT JOIN curio.asset_access AS acc ON acc.id = asset.id
            JOIN curio.saved_content AS item
              ON item.id = coalesce(seg.saved_content_id, asset.saved_content_id)
            WHERE (asset.id IS NULL OR (NOT asset.infected AND acc.state = 'ready'))
              AND seg.source_kind IN ('ocr', 'note', 'vision_caption', 'pdf_page', 'transcript')
              AND seg.embedding IS NOT NULL
              AND ({where_sql})
            ORDER BY seg.embedding <=> %(vec)s::vector ASC, item.created_at DESC, item.id DESC
            LIMIT %(limit)s
            """,
            params,
        ).fetchall()


def filter_resources(
    filters: SearchFilters,
    cursor: tuple[datetime, UUID] | None,
    limit: int = 20,
) -> list[dict]:
    where_sql, params = SearchQueryBuilder(filters).build_item_where()
    cursor_sql = ""
    if cursor is not None:
        cursor_ts, cursor_id = cursor
        cursor_sql = "AND (item.created_at, item.id) < (%(cursor_ts)s, %(cursor_id)s)"
        params.update(cursor_ts=cursor_ts, cursor_id=cursor_id)
    params["limit"] = limit
    with database.connect() as connection:
        return connection.execute(
            f"""
            WITH page AS MATERIALIZED (
                SELECT item.id, item.created_at
                FROM curio.saved_content AS item
                WHERE ({where_sql}) {cursor_sql}
                ORDER BY item.created_at DESC, item.id DESC
                LIMIT %(limit)s
            )
            SELECT details.*, page.created_at
            FROM page
            JOIN LATERAL ({database.ITEM_QUERY} WHERE item.id = page.id) AS details ON true
            ORDER BY page.created_at DESC, page.id DESC
            """,
            params,
        ).fetchall()
