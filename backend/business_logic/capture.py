import json
from hashlib import sha256
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from psycopg.errors import UniqueViolation

from backend.business_logic import saved_items, uploads
from backend.data_access import capture_repository as repository, database, upload_repository


class CaptureConflict(Exception):
    pass


class CaptureNotFound(Exception):
    pass


def create_batch(key, entries):
    digest = sha256(json.dumps(entries, sort_keys=True).encode()).hexdigest()
    batch_id = uuid4()
    with database.connect() as connection:
        if not repository.create_batch(connection, batch_id, key, digest):
            existing = repository.find_batch(connection, key)
            if existing["manifest_digest"] != digest:
                raise CaptureConflict("This idempotency key is already used for a different manifest")
            return repository.read_batch(connection, existing["id"])

        for position, entry in enumerate(entries):
            entry_id = uuid4()
            item_id = None
            if entry["kind"] == "note":
                item_id = entry_id
                note = entry["note"]
                database.insert_item(
                    connection, item_id, note, kind="note",
                    fallback_title=note.strip().splitlines()[0][:500].rstrip(),
                )
            elif entry["kind"] == "link":
                item_id = entry_id
                url = entry["url"]
                database.insert_item(
                    connection, item_id, None, kind="link", url=url,
                    fallback_title=urlsplit(url).hostname[:500],
                )
            repository.add_entry(connection, entry_id, batch_id, entry, position, item_id)
        return repository.read_batch(connection, batch_id)


def read_batch(batch_id):
    with database.connect() as connection:
        result = repository.read_batch(connection, batch_id)
        if result is None:
            raise CaptureNotFound("Capture batch not found")
        return result


def recent_batch():
    with database.connect() as connection:
        return repository.recent_batch(connection)


def retry_text(batch_id, entry_id):
    with database.connect() as connection:
        entry = repository.lock_entry(connection, batch_id, entry_id)
        if entry is None or entry["filename"] is None:
            raise CaptureNotFound("Capture file entry not found")
        if entry["saved_item_id"] is None:
            raise CaptureConflict("Save the original before retrying text processing")
        repository.requeue_text(connection, entry["saved_item_id"])
        return repository.read_entry(connection, entry_id)


def upload_file(batch_id, entry_id, data):
    digest = sha256(data).hexdigest()
    with database.connect() as connection:
        # The row lock reserves the upload until commit and releases on rollback.
        entry = repository.lock_entry(connection, batch_id, entry_id)
        if entry is None or entry["filename"] is None:
            raise CaptureNotFound("Capture file entry not found")
        if entry["saved_item_id"]:
            if entry["uploaded_digest"] != digest:
                raise CaptureConflict("This entry has already committed different bytes")
            return repository.read_entry(connection, entry_id)
        if len(data) != entry["expected_bytes"]:
            raise CaptureConflict("The file size does not match the manifest")

        item_id = entry_id
        duplicate = False
        try:
            with connection.transaction():
                saved_items.store_batch_image(connection, item_id, entry["filename"], data, digest)
        except UniqueViolation as error:
            if error.diag.constraint_name != "uq_media_asset_sha256":
                raise
            existing = database.get_duplicate_asset(connection, digest)
            if existing is None:
                raise
            if existing["access_state"] == "rejected":
                raise saved_items.RejectedImageError("This image did not pass safety checks") from error
            item_id = existing["saved_content_id"]
            duplicate = True
        repository.finish_entry(connection, entry_id, item_id, digest, duplicate)
        return repository.read_entry(connection, entry_id)


def _check_entry_for_commit(entry, digest):
    if entry is None or entry["filename"] is None:
        raise CaptureNotFound("Capture file entry not found")
    if entry["saved_item_id"] and entry["uploaded_digest"] != digest:
        raise CaptureConflict("This entry has already committed different bytes")


def commit_entry(batch_id, entry_id, reservation_id=None, digest=None):
    if reservation_id is not None:
        result = uploads.commit_file(reservation_id)
        item_id = UUID(result["itemId"])
        recorded_digest = result["sha256"]
        with database.connect() as connection:
            entry = repository.lock_entry(connection, batch_id, entry_id)
            _check_entry_for_commit(entry, recorded_digest)
            if entry["saved_item_id"]:
                return repository.read_entry(connection, entry_id)
            if result["sizeBytes"] != entry["expected_bytes"]:
                raise CaptureConflict("The file size does not match the manifest")
            repository.finish_entry(connection, entry_id, item_id, recorded_digest, result["duplicate"])
            return repository.read_entry(connection, entry_id)

    normalized = digest.lower()
    with database.connect() as connection:
        entry = repository.lock_entry(connection, batch_id, entry_id)
        _check_entry_for_commit(entry, normalized)
        if entry["saved_item_id"]:
            return repository.read_entry(connection, entry_id)
        matches = upload_repository.find_by_hashes(connection, [normalized])
        if not matches:
            raise CaptureConflict("Upload the file before committing it")
        match = matches[0]
        if match["access_state"] == "rejected":
            raise saved_items.RejectedImageError("This image did not pass safety checks")
        repository.finish_entry(connection, entry_id, match["item_id"], normalized, True)
        return repository.read_entry(connection, entry_id)
