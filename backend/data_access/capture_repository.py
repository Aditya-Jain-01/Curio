def create_batch(connection, batch_id, key, digest):
    return connection.execute("""
        INSERT INTO curio.capture_batch (id, idempotency_key, manifest_digest) VALUES (%s, %s, %s)
        ON CONFLICT (idempotency_key) DO NOTHING RETURNING id
    """, (batch_id, key, digest)).fetchone()


def find_batch(connection, key):
    return connection.execute("""
        SELECT id, manifest_digest FROM curio.capture_batch WHERE idempotency_key = %s
    """, (key,)).fetchone()


def add_entry(connection, entry_id, batch_id, entry, position, item_id):
    connection.execute("""
        INSERT INTO curio.capture_entry
            (id, batch_id, client_entry_id, position, filename, expected_bytes, saved_item_id)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
    """, (entry_id, batch_id, entry["client_entry_id"], position,
          entry.get("filename"), entry.get("expected_bytes"), item_id))


def _read_entry(select_filter):
    return """
        SELECT entry.id, entry.client_entry_id, entry.filename, entry.expected_bytes,
               COALESCE(entry.filename, item.title, item.url) AS label,
               replace(entry.saved_item_id::text, '-', '') AS saved_item_id, entry.duplicate,
               CASE WHEN entry.saved_item_id IS NULL THEN 'awaiting_upload'
                    WHEN entry.duplicate THEN 'duplicate' ELSE 'committed' END AS upload_state,
               job.status AS processing_state
        FROM curio.capture_entry AS entry
        LEFT JOIN curio.saved_content AS item ON item.id = entry.saved_item_id
        LEFT JOIN curio.enrichment_job AS job ON job.saved_content_id = entry.saved_item_id
    """ + select_filter


def read_batch(connection, batch_id):
    if not connection.execute("SELECT id FROM curio.capture_batch WHERE id = %s", (batch_id,)).fetchone():
        return None
    entries = connection.execute(
        _read_entry("WHERE entry.batch_id = %s ORDER BY entry.position"), (batch_id,)
    ).fetchall()
    return {"id": batch_id, "entries": entries}


def recent_batch(connection):
    row = connection.execute("""
        SELECT id FROM curio.capture_batch
        ORDER BY created_at DESC, id DESC LIMIT 1
    """).fetchone()
    return read_batch(connection, row["id"]) if row else {"id": None, "entries": []}


def lock_entry(connection, batch_id, entry_id):
    return connection.execute("""
        SELECT * FROM curio.capture_entry WHERE batch_id = %s AND id = %s FOR UPDATE
    """, (batch_id, entry_id)).fetchone()


def finish_entry(connection, entry_id, item_id, digest, duplicate):
    connection.execute("""
        UPDATE curio.capture_entry
        SET saved_item_id = %s, uploaded_digest = %s, duplicate = %s WHERE id = %s
    """, (item_id, digest, duplicate, entry_id))


def read_entry(connection, entry_id):
    return connection.execute(_read_entry("WHERE entry.id = %s"), (entry_id,)).fetchone()


def find_duplicate(connection, digest):
    return connection.execute("""
        SELECT saved_content_id FROM curio.media_asset WHERE sha256 = %s
    """, (digest,)).fetchone()["saved_content_id"]


def requeue_text(connection, item_id):
    connection.execute("""
        UPDATE curio.enrichment_job
        SET status = 'pending', lease_until = NULL
        WHERE saved_content_id = %s AND status = 'failed'
    """, (item_id,))
