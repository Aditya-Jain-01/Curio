from uuid import uuid4

from psycopg.types.json import Jsonb

from backend.data_access import database


def claim_next_stage(lease_seconds, max_attempts=4):
    with database.connect() as connection:
        connection.execute("""
            WITH expired AS (
                SELECT saved_content_id, stage FROM curio.processing_stage
                WHERE status = 'processing' AND lease_until <= clock_timestamp() AND attempts >= %s
                FOR UPDATE SKIP LOCKED
            )
            UPDATE curio.processing_stage AS job
            SET status = 'failed', lease_until = NULL, last_error_code = 'lease_expired'
            FROM expired
            WHERE job.saved_content_id = expired.saved_content_id AND job.stage = expired.stage
        """, (max_attempts,))
        _clean_failed_safety_dependents(connection)
        return connection.execute("""
            WITH candidate AS (
                SELECT job.saved_content_id, job.stage
                FROM curio.processing_stage AS job
                WHERE ((job.status = 'pending' AND job.available_at <= clock_timestamp()) OR
                       (job.status = 'processing' AND job.lease_until <= clock_timestamp()))
                  AND job.attempts < %s
                  AND (job.stage IN ('safety_scan', 'embed') OR EXISTS (
                      SELECT 1 FROM curio.processing_stage AS scan
                      WHERE scan.saved_content_id = job.saved_content_id
                        AND scan.stage = 'safety_scan' AND scan.status = 'completed'
                  ))
                  AND (job.stage <> 'embed' OR NOT EXISTS (
                      SELECT 1 FROM curio.processing_stage AS scan
                      WHERE scan.saved_content_id = job.saved_content_id
                        AND scan.stage = 'safety_scan' AND scan.status <> 'completed'
                  ))
                  AND (job.stage <> 'vision_caption' OR NOT EXISTS (
                      SELECT 1 FROM curio.processing_stage AS thumbnail
                      WHERE thumbnail.saved_content_id = job.saved_content_id
                        AND thumbnail.stage = 'thumbnail' AND thumbnail.status IN ('pending', 'processing')
                  ))
                  AND (job.stage NOT IN ('tags', 'embed') OR NOT EXISTS (
                      SELECT 1 FROM curio.processing_stage AS evidence
                      WHERE evidence.saved_content_id = job.saved_content_id
                        AND evidence.stage IN ('ocr', 'vision_caption')
                        AND evidence.status IN ('pending', 'processing')
                  ))
                ORDER BY job.available_at, job.saved_content_id, job.stage
                LIMIT 1 FOR UPDATE OF job SKIP LOCKED
            )
            UPDATE curio.processing_stage AS job
            SET status = 'processing', attempts = attempts + 1,
                lease_until = clock_timestamp() + %s * interval '1 second'
            FROM candidate
            WHERE job.saved_content_id = candidate.saved_content_id AND job.stage = candidate.stage
            RETURNING job.saved_content_id, job.stage, job.attempts, job.lease_until
        """, (max_attempts, lease_seconds)).fetchone()


def _clean_failed_safety_dependents(connection, item_id=None):
    connection.execute("""
        UPDATE curio.processing_stage AS job
        SET status = 'cleaned', lease_until = NULL, last_error_code = 'safety_scan_failed'
        FROM curio.processing_stage AS safety
        WHERE safety.saved_content_id = job.saved_content_id AND safety.stage = 'safety_scan'
          AND safety.status = 'failed' AND job.stage <> safety.stage AND job.status = 'pending'
          AND (%s::uuid IS NULL OR job.saved_content_id = %s)
    """, (item_id, item_id))


def mark_stage_completed(job, provenance, persist=None):
    return _finish_stage(job, "completed", None, None, provenance, persist)


def mark_stage_failed(job, error_code, backoff_seconds=None, *, provenance=None, persist=None):
    status = "failed" if backoff_seconds is None else "pending"
    return _finish_stage(job, status, error_code, backoff_seconds, provenance, persist)


def _finish_stage(job, status, error_code, delay, provenance, persist):
    with database.connect() as connection:
        result = connection.execute("""
            UPDATE curio.processing_stage
            SET status = %s, last_error_code = %s, lease_until = NULL, provenance = %s,
                available_at = clock_timestamp() + %s * interval '1 second'
            WHERE saved_content_id = %s AND stage = %s AND attempts = %s
              AND status = 'processing' AND lease_until > clock_timestamp()
              AND lease_until = %s
        """, (
            status, error_code, Jsonb(provenance) if provenance is not None else None, delay or 0,
            job["saved_content_id"], job["stage"], job["attempts"], job["lease_until"],
        ))
        if result.rowcount != 1:
            return False
        if persist is not None:
            persist(connection)
        if status == "failed" and job["stage"] == "safety_scan":
            _clean_failed_safety_dependents(connection, job["saved_content_id"])
        return True


def stage_assets(item_id):
    with database.connect() as connection:
        return connection.execute("""
            SELECT id, position, storage_key, object_bucket, mime_type, thumbnails, ocr_processed_at
            FROM curio.media_asset WHERE saved_content_id = %s ORDER BY position
        """, (item_id,)).fetchall()


def mark_assets_infected(connection, asset_ids):
    connection.execute("UPDATE curio.media_asset SET infected = true WHERE id = ANY(%s)", (asset_ids,))


def store_thumbnails(connection, asset_id, width, height, thumbnails):
    connection.execute("""
        UPDATE curio.media_asset SET width = %s, height = %s, thumbnails = %s WHERE id = %s
    """, (width, height, Jsonb(thumbnails), asset_id))


def store_visual_metadata(connection, asset_id, colors, phash):
    connection.execute("""
        UPDATE curio.media_asset SET dominant_colors = %s, phash = %s WHERE id = %s
    """, (Jsonb(colors), phash, asset_id))


def store_vision_caption(connection, asset_id, caption, keywords):
    connection.execute("""
        INSERT INTO curio.evidence_segment (id, media_asset_id, saved_content_id, source_kind, raw_text, keywords)
        SELECT %s, id, saved_content_id, 'vision_caption', %s, %s
        FROM curio.media_asset WHERE id = %s
        ON CONFLICT (media_asset_id) WHERE source_kind = 'vision_caption'
        DO UPDATE SET
            raw_text = excluded.raw_text,
            keywords = excluded.keywords,
            saved_content_id = excluded.saved_content_id,
            embedding = CASE
                WHEN curio.evidence_segment.raw_text IS DISTINCT FROM excluded.raw_text
                  OR curio.evidence_segment.keywords IS DISTINCT FROM excluded.keywords
                THEN NULL
                ELSE curio.evidence_segment.embedding
            END
    """, (uuid4(), caption, keywords, asset_id))


def sync_note_evidence(item_id, note_text):
    if not (note_text or "").strip():
        return
    with database.connect() as connection:
        item = connection.execute("SELECT note FROM curio.saved_content WHERE id = %s FOR SHARE", (item_id,)).fetchone()
        if item is None or item["note"] != note_text:
            return
        connection.execute("""
            INSERT INTO curio.evidence_segment (id, media_asset_id, saved_content_id, source_kind, raw_text)
            VALUES (%s, NULL, %s, 'note', %s)
            ON CONFLICT (saved_content_id) WHERE source_kind = 'note'
            DO UPDATE SET
                raw_text = excluded.raw_text,
                embedding = CASE
                    WHEN curio.evidence_segment.raw_text IS DISTINCT FROM excluded.raw_text
                    THEN NULL
                    ELSE curio.evidence_segment.embedding
                END
        """, (uuid4(), item_id, note_text))


def list_unembedded_evidence(item_id):
    with database.connect() as connection:
        return connection.execute("""
            SELECT evidence.id, evidence.source_kind, evidence.raw_text, evidence.keywords
            FROM curio.evidence_segment AS evidence
            LEFT JOIN curio.media_asset AS asset ON asset.id = evidence.media_asset_id
            WHERE (evidence.saved_content_id = %s OR asset.saved_content_id = %s)
              AND (asset.id IS NULL OR NOT asset.infected)
              AND evidence.source_kind IN ('ocr', 'note', 'vision_caption')
              AND evidence.embedding IS NULL
              AND btrim(evidence.raw_text) <> ''
            ORDER BY coalesce(asset.position, -1), evidence.source_kind, evidence.id
        """, (item_id, item_id)).fetchall()


def store_segment_embeddings(connection, updates):
    with connection.cursor() as cursor:
        cursor.executemany(
            "UPDATE curio.evidence_segment SET embedding = %s::vector WHERE id = %s",
            updates,
        )


def enqueue_embed_stage(connection, item_id):
    connection.execute("""
        INSERT INTO curio.processing_stage (saved_content_id, stage, status)
        VALUES (%s, 'embed', 'pending')
        ON CONFLICT (saved_content_id, stage)
        DO UPDATE SET
            status = 'pending',
            attempts = 0,
            available_at = clock_timestamp(),
            lease_until = NULL,
            last_error_code = NULL
    """, (item_id,))


def list_stage_evidence(item_id):
    with database.connect() as connection:
        return connection.execute("""
            SELECT evidence.id, evidence.raw_text, evidence.source_kind, evidence.keywords
            FROM curio.evidence_segment AS evidence
            JOIN curio.media_asset AS asset ON asset.id = evidence.media_asset_id
            WHERE asset.saved_content_id = %s AND NOT asset.infected
              AND evidence.source_kind IN ('ocr', 'vision_caption')
            ORDER BY asset.position, evidence.source_kind, evidence.bounding_box[2], evidence.bounding_box[1], evidence.id
        """, (item_id,)).fetchall()


def store_stage_tag_suggestions(connection, item_id, suggestions):
    # Reuse the existing review queue without publishing a job for the legacy worker to claim.
    connection.execute("""
        INSERT INTO curio.enrichment_job (saved_content_id, status, tag_suggestions)
        SELECT %s, 'complete', COALESCE(jsonb_agg(entry.value ORDER BY entry.ordinality), '[]'::jsonb)
        FROM curio.saved_content AS item
        CROSS JOIN LATERAL jsonb_array_elements(%s) WITH ORDINALITY AS entry
        WHERE item.id = %s AND NOT EXISTS (
            SELECT 1 FROM unnest(item.tags) AS tag WHERE lower(tag) = lower(entry.value ->> 'tag')
        )
        ON CONFLICT (saved_content_id) DO UPDATE SET tag_suggestions = excluded.tag_suggestions
    """, (item_id, Jsonb(suggestions), item_id))


def claim():
    with database.connect() as conn:
        conn.execute(
            """
            UPDATE curio.enrichment_job
            SET status = 'failed', lease_until = NULL
            WHERE status = 'processing' AND lease_until <= now() AND attempts >= 2
            """
        )
        return conn.execute(
            """
            WITH candidate AS (
                SELECT job.saved_content_id
                FROM curio.enrichment_job AS job
                JOIN curio.saved_content AS item ON item.id = job.saved_content_id
                WHERE job.status = 'pending'
                   OR (job.status = 'processing' AND job.lease_until <= now())
                ORDER BY item.created_at, item.id
                LIMIT 1 FOR UPDATE OF job SKIP LOCKED
            )
            UPDATE curio.enrichment_job AS job
            SET status = 'processing', attempts = attempts + 1,
                lease_until = now() + interval '10 minutes'
            FROM candidate
            WHERE job.saved_content_id = candidate.saved_content_id
            RETURNING job.saved_content_id, job.attempts
            """
        ).fetchone()


def tag_vocabulary():
    with database.connect() as conn:
        rows = conn.execute("SELECT DISTINCT unnest(tags) AS tag FROM curio.saved_content ORDER BY tag").fetchall()
        return [row["tag"] for row in rows]


def dismiss_tag_suggestion(item_id, tag):
    with database.connect() as conn:
        conn.execute(
            """
            UPDATE curio.enrichment_job AS job
            SET tag_suggestions = (
                SELECT COALESCE(jsonb_agg(suggestion.value ORDER BY suggestion.ordinality), '[]'::jsonb)
                FROM jsonb_array_elements(job.tag_suggestions) WITH ORDINALITY AS suggestion
                WHERE suggestion.value ->> 'tag' <> %s
            )
            WHERE job.saved_content_id = %s
            """,
            (tag, item_id),
        )


def finish(job, status, *, title=None, description=None, category=None, provenance=None, tag_suggestions=None):
    with database.connect() as conn:
        result = conn.execute(
            """
            UPDATE curio.enrichment_job
            SET status = %s, lease_until = NULL, evidence_refs = %s, tag_suggestions = %s
            WHERE saved_content_id = %s AND attempts = %s
              AND status = 'processing' AND lease_until > now()
            """,
            (status, Jsonb(provenance) if provenance else None, Jsonb(tag_suggestions or []),
             job["saved_content_id"], job["attempts"]),
        )
        if result.rowcount != 1:
            return False
        conn.execute(
            """
            UPDATE curio.saved_content
            SET title = CASE WHEN title_user_owned THEN title ELSE COALESCE(%s, title) END,
                description = CASE WHEN description_user_owned THEN description ELSE COALESCE(%s, description) END,
                category = CASE WHEN category_user_owned THEN category ELSE COALESCE(%s, category) END
            WHERE id = %s
            """,
            (title, description, category, job["saved_content_id"]),
        )
        return True
