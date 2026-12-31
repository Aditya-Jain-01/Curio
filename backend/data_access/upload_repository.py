from uuid import uuid4


def find_by_hashes(connection, hashes):
    return connection.execute("""
        SELECT asset.id AS asset_id, saved_content_id AS item_id, sha256, mime_type,
               width, height, size_bytes, storage_key, object_bucket, access.state AS access_state
        FROM curio.media_asset AS asset JOIN curio.asset_access AS access USING (id)
        WHERE sha256 = ANY(%s)
    """, (hashes,)).fetchall()


def create_reservation(
    connection, *, reservation_id, object_key, object_bucket, filename, upload_id,
    part_size_bytes, expected_bytes, expected_sha256, mime_type, lease_until,
):
    connection.execute("""
        INSERT INTO curio.upload_reservation (
            id, object_key, object_bucket, original_filename, upload_id, part_size_bytes,
            expected_bytes, expected_sha256, mime_type, lease_until
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
    """, (
        reservation_id, object_key, object_bucket, filename, upload_id, part_size_bytes,
        expected_bytes, expected_sha256, mime_type, lease_until,
    ))


def lock_reservation(connection, reservation_id):
    return connection.execute("""
        SELECT id, object_key, object_bucket, original_filename, upload_id, part_size_bytes,
               expected_bytes, expected_sha256, mime_type, lease_until, committed_asset_id
        FROM curio.upload_reservation
        WHERE id = %s FOR UPDATE
    """, (reservation_id,)).fetchone()


def clear_multipart_upload(connection, reservation_id):
    connection.execute("""
        UPDATE curio.upload_reservation SET upload_id = NULL WHERE id = %s
    """, (reservation_id,))


def mark_committed(connection, reservation_id, asset_id):
    connection.execute("""
        UPDATE curio.upload_reservation SET committed_asset_id = %s WHERE id = %s
    """, (asset_id, reservation_id))


def list_expired_reservations(connection, limit=100):
    # A duplicate may link to an older asset, but its own storage key is unowned.
    return connection.execute("""
        SELECT reservation.id, reservation.object_key, reservation.object_bucket, reservation.upload_id
        FROM curio.upload_reservation AS reservation
        WHERE reservation.lease_until <= now()
          AND (reservation.cleanup_after IS NULL OR reservation.cleanup_after <= now())
          AND NOT EXISTS (
              SELECT 1 FROM curio.media_asset AS asset WHERE asset.storage_key = reservation.object_key
                AND asset.object_bucket IS NOT DISTINCT FROM reservation.object_bucket
          )
        ORDER BY reservation.lease_until, reservation.id
        LIMIT %s FOR UPDATE OF reservation SKIP LOCKED
    """, (limit,)).fetchall()


def delete_reservation(connection, reservation_id):
    connection.execute("DELETE FROM curio.upload_reservation WHERE id = %s", (reservation_id,))


def defer_cleanup(connection, reservation_id):
    connection.execute("""
        UPDATE curio.upload_reservation SET cleanup_after = now() + interval '5 minutes' WHERE id = %s
    """, (reservation_id,))


def insert_image_asset(connection, reservation, sha256, width, height):
    item_id = uuid4()
    asset_id = uuid4()
    # Direct uploads enter the stage queue without starting a legacy OCR job.
    connection.execute("""
        INSERT INTO curio.saved_content
            (id, kind, title, title_user_owned, description_user_owned, category_user_owned)
        VALUES (%s, 'image', %s, false, false, false)
    """, (item_id, reservation["original_filename"]))
    return connection.execute("""
        INSERT INTO curio.media_asset (
            id, saved_content_id, position, original_filename, storage_key, object_bucket,
            sha256, mime_type, size_bytes, width, height
        )
        VALUES (%s, %s, 0, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id AS asset_id, saved_content_id AS item_id, sha256, mime_type,
                  width, height, size_bytes, storage_key, object_bucket
    """, (
        asset_id, item_id, reservation["original_filename"], reservation["object_key"], reservation["object_bucket"],
        sha256, reservation["mime_type"], reservation["expected_bytes"], width, height,
    )).fetchone()


def enqueue_stages(connection, item_id, stages):
    connection.execute("""
        INSERT INTO curio.processing_stage (saved_content_id, stage, status)
        SELECT %s, stage, 'pending' FROM unnest(%s::text[]) AS stage
        ON CONFLICT (saved_content_id, stage) DO NOTHING
    """, (item_id, list(stages)))


def get_asset(connection, asset_id):
    return connection.execute("""
        SELECT asset.id AS asset_id, saved_content_id AS item_id, sha256, mime_type, width, height,
               size_bytes, storage_key, object_bucket, thumbnails, access.state AS access_state
        FROM curio.media_asset AS asset JOIN curio.asset_access AS access USING (id)
        WHERE asset.id = %s
    """, (asset_id,)).fetchone()
