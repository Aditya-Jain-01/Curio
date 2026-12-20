from psycopg.types.json import Jsonb

from backend.data_access import database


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
