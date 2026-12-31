import os
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from tempfile import SpooledTemporaryFile
from uuid import uuid4

from anyio import to_thread
from botocore.exceptions import BotoCoreError, ClientError
from PIL import Image, UnidentifiedImageError
from psycopg.errors import UniqueViolation

from backend.data_access import database, local_storage, object_storage, upload_repository as repository


PART_SIZE = 8 * 1024 * 1024
MAX_UPLOAD_BYTES = 256 * 1024 * 1024
MAX_PARTS = MAX_UPLOAD_BYTES // PART_SIZE
PUT_TTL = 15 * 60
PART_TTL = 60 * 60
READ_TTL = 5 * 60
# Keep signed writes from racing cleanup immediately after URL expiry.
LEASE_GRACE = timedelta(minutes=10)
_IMAGE_FORMATS = {
    "image/png": ("png", "PNG"),
    "image/jpeg": ("jpg", "JPEG"),
    "image/webp": ("webp", "WEBP"),
    "image/gif": ("gif", "GIF"),
}
_INITIAL_STAGES = ("safety_scan", "thumbnail", "visual_meta", "ocr", "vision_caption", "tags", "embed")


class UploadNotFound(Exception):
    pass


class UploadExpired(Exception):
    pass


class UploadConflict(Exception):
    pass


class InvalidUpload(Exception):
    pass


class UploadTooLarge(Exception):
    pass


class UploadUnavailable(Exception):
    pass


def _require_database():
    if not database.is_configured():
        raise UploadUnavailable("Database required for direct uploads")


def _bucket():
    bucket = os.environ.get("CURIO_STORAGE_BUCKET", "").strip() or None
    if bucket and not object_storage.is_configured():
        raise UploadUnavailable("Object storage is not configured")
    return bucket


def check_hashes(hashes):
    _require_database()
    hashes = [digest.lower() for digest in hashes]
    with database.connect() as connection:
        matches = {row["sha256"]: row for row in repository.find_by_hashes(connection, list(dict.fromkeys(hashes)))}
    results = []
    for digest in hashes:
        match = matches.get(digest)
        result = {"sha256": digest, "itemId": None, "assetId": None}
        if match and match["access_state"] == "rejected":
            result["rejected"] = True
        elif match:
            result.update(itemId=match["item_id"].hex, assetId=match["asset_id"])
        results.append(result)
    return results


def reserve_upload(filename, mime_type, size_bytes, expected_sha256=None, *, multipart=False):
    _require_database()
    bucket = _bucket()
    if mime_type not in _IMAGE_FORMATS or not 1 <= size_bytes <= MAX_UPLOAD_BYTES:
        raise InvalidUpload("Upload a supported raster image within the size limit")
    if bucket and not multipart and size_bytes > PART_SIZE:
        raise InvalidUpload("Use multipart upload for files larger than 8 MiB")
    reservation_id = uuid4()
    key = f"stored-files/{reservation_id.hex}.{_IMAGE_FORMATS[mime_type][0]}"
    ttl = PART_TTL if multipart else PUT_TTL
    now = datetime.now(UTC)
    expires_at = now + timedelta(seconds=ttl)
    response = {
        "reservationId": reservation_id, "storagePath": key, "expiresAt": expires_at,
        "mode": "local", "url": f"/v2/uploads/{reservation_id}/content",
    }
    upload_id = None
    part_size = None
    try:
        if bucket and multipart:
            upload_id = object_storage.create_multipart_upload(bucket, key, mime_type)
            part_size = PART_SIZE
            parts = []
            for number, offset in enumerate(range(0, size_bytes, part_size), 1):
                length = min(part_size, size_bytes - offset)
                url = object_storage.presign_upload_part(
                    bucket, key, upload_id, number, expires_in=ttl, content_length=length,
                )
                parts.append({"partNumber": number, "sizeBytes": length, "url": url})
            response.update(mode="multipart", chunkSizeBytes=part_size, parts=parts)
            del response["url"]
        elif bucket:
            response.update(
                mode="r2",
                url=object_storage.presign_put(
                    bucket, key, mime_type, expires_in=ttl, content_length=size_bytes, create_only=True,
                ),
                headers={"Content-Type": mime_type, "If-None-Match": "*"},
            )

        with database.connect() as connection:
            repository.create_reservation(
                connection, reservation_id=reservation_id, object_key=key, object_bucket=bucket,
                filename=filename, upload_id=upload_id, part_size_bytes=part_size,
                expected_bytes=size_bytes, expected_sha256=expected_sha256.lower() if expected_sha256 else None,
                mime_type=mime_type, lease_until=expires_at + LEASE_GRACE,
            )
    except Exception:
        if upload_id is not None:
            try:
                object_storage.abort_multipart_upload(bucket, key, upload_id)
            except (BotoCoreError, ClientError):
                # The storage lifecycle can also expire abandoned multipart uploads.
                pass
        raise
    return response


def _reservation(connection, reservation_id):
    reservation = repository.lock_reservation(connection, reservation_id)
    if reservation is None:
        raise UploadNotFound("Upload reservation not found")
    if not reservation["committed_asset_id"] and reservation["lease_until"] <= datetime.now(UTC):
        raise UploadExpired("Upload reservation expired")
    return reservation


def _head_matches(reservation, head):
    if head["ContentLength"] != reservation["expected_bytes"]:
        raise UploadConflict("Uploaded object size differs from the reservation")
    if head.get("ContentType") != reservation["mime_type"]:
        raise UploadConflict("Uploaded object MIME type differs from the reservation")
    if not head.get("ETag"):
        raise UploadConflict("Uploaded object is missing its ETag")


def complete_multipart(reservation_id, parts):
    _require_database()
    with database.connect() as connection:
        reservation = _reservation(connection, reservation_id)
        part_size = reservation["part_size_bytes"]
        if part_size is None:
            raise UploadConflict("This reservation is not a multipart upload")
        if reservation["upload_id"] is None:
            return
        ordered_parts = sorted(parts, key=lambda part: part["PartNumber"])
        expected_parts = (reservation["expected_bytes"] + part_size - 1) // part_size
        if [part["PartNumber"] for part in ordered_parts] != list(range(1, expected_parts + 1)):
            raise InvalidUpload("Provide one ETag for every reserved part")
        bucket, key = reservation["object_bucket"], reservation["object_key"]
        # A previous completion can have succeeded even if its response or DB commit was lost.
        head = object_storage.head_object(bucket, key)
        if head is None:
            try:
                object_storage.complete_multipart_upload(
                    bucket, key, reservation["upload_id"], ordered_parts, create_only=True,
                )
            except ClientError as error:
                code = error.response["Error"]["Code"]
                if code not in {"InvalidPart", "InvalidPartOrder", "EntityTooSmall", "NoSuchUpload", "PreconditionFailed", "412"}:
                    raise
                head = object_storage.head_object(bucket, key)
                if head is None:
                    raise UploadConflict("Multipart upload could not be completed with those parts") from error
            else:
                head = object_storage.head_object(bucket, key)
                if head is None:
                    raise UploadConflict("Completed object is unavailable")
        _head_matches(reservation, head)
        repository.clear_multipart_upload(connection, reservation_id)


def _local_reservation(connection, reservation_id):
    reservation = _reservation(connection, reservation_id)
    if reservation["object_bucket"] or reservation["committed_asset_id"]:
        raise UploadConflict("This reservation cannot accept a local upload")
    return reservation


def _put_local_upload(reservation_id, source):
    _require_database()
    with database.connect() as connection:
        reservation = _local_reservation(connection, reservation_id)
        local_storage.store_reserved_upload(
            reservation["object_key"], source, reservation["expected_bytes"], reservation["expected_sha256"],
        )


def _local_upload_size(reservation_id):
    _require_database()
    with database.connect() as connection:
        return _local_reservation(connection, reservation_id)["expected_bytes"]


async def receive_local_upload(reservation_id, chunks):
    expected_bytes = await to_thread.run_sync(_local_upload_size, reservation_id)
    try:
        async with local_storage.buffer_reserved_upload(chunks, expected_bytes) as source:
            await to_thread.run_sync(_put_local_upload, reservation_id, source)
    except BufferError as error:
        raise UploadTooLarge(str(error)) from error
    except ValueError as error:
        raise UploadConflict(str(error)) from error


def _payload_metadata(source, reservation):
    remaining = reservation["expected_bytes"]
    digest = sha256()
    with SpooledTemporaryFile(max_size=1024 * 1024) as image_file:
        while data := source.read(min(1024 * 1024, remaining + 1)):
            remaining -= len(data)
            if remaining < 0:
                break
            digest.update(data)
            image_file.write(data)
        if remaining:
            raise UploadConflict("Uploaded object size differs from the reservation")
        recorded = digest.hexdigest()
        if reservation["expected_sha256"] and recorded != reservation["expected_sha256"]:
            raise UploadConflict("Uploaded object SHA-256 differs from the reservation")
        image_file.seek(0)
        try:
            with Image.open(image_file, formats=[_IMAGE_FORMATS[reservation["mime_type"]][1]]) as image:
                width, height = image.size
        except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
            raise InvalidUpload("Could not read image dimensions for the declared MIME type") from error
    if Image.MAX_IMAGE_PIXELS is not None and width * height > Image.MAX_IMAGE_PIXELS:
        raise InvalidUpload("Image exceeds the pixel limit")
    return recorded, width, height


def _inspect_object(reservation):
    key = reservation["object_key"]
    bucket = reservation["object_bucket"]
    if bucket is None:
        path = local_storage.get_image_path(key)
        if path is None:
            raise UploadConflict("Upload the file before committing it")
        with local_storage.open_image(path) as source:
            identity = _file_identity(os.fstat(source.fileno()))
            return _payload_metadata(source, reservation), identity
    head = object_storage.head_object(bucket, key)
    if head is None:
        raise UploadConflict("Upload the file before committing it")
    _head_matches(reservation, head)
    with object_storage.open_object(bucket, key, etag=head["ETag"]) as source:
        return _payload_metadata(source, reservation), (head["ETag"], head.get("VersionId"))


def _file_identity(stat):
    return stat.st_dev, stat.st_ino, stat.st_size, stat.st_mtime_ns


def _check_inspected_object(reservation, identity):
    bucket, key = reservation["object_bucket"], reservation["object_key"]
    if bucket is None:
        path = local_storage.get_image_path(key)
        try:
            current = _file_identity(path.stat()) if path is not None else None
        except FileNotFoundError:
            current = None
    else:
        head = object_storage.head_object(bucket, key)
        if head is not None:
            _head_matches(reservation, head)
        current = (head["ETag"], head.get("VersionId")) if head else None
    if current != identity:
        raise UploadConflict("Uploaded object changed before commit. Retry the upload.")


def _file_result(asset, reservation):
    if asset.get("access_state") == "rejected":
        raise InvalidUpload("This image did not pass safety checks")
    duplicate = (asset["object_bucket"], asset["storage_key"]) != (
        reservation["object_bucket"], reservation["object_key"],
    )
    return {
        "itemId": asset["item_id"].hex, "assetId": asset["asset_id"], "sha256": asset["sha256"],
        "sizeBytes": asset["size_bytes"], "mimeType": asset["mime_type"], "width": asset["width"],
        "height": asset["height"], "duplicate": duplicate,
    }


def commit_file(reservation_id, width=None, height=None):
    _require_database()
    with database.connect() as connection:
        reservation = _reservation(connection, reservation_id)
        if reservation["committed_asset_id"]:
            asset = repository.get_asset(connection, reservation["committed_asset_id"])
            return _file_result(asset, reservation)
        if reservation["upload_id"]:
            raise UploadConflict("Complete the multipart upload before committing it")
    (digest, actual_width, actual_height), identity = _inspect_object(reservation)
    if width is not None and (width, height) != (actual_width, actual_height):
        raise InvalidUpload("Provided dimensions differ from the uploaded image")
    with database.connect() as connection:
        current = _reservation(connection, reservation_id)
        if current["committed_asset_id"]:
            return _file_result(repository.get_asset(connection, current["committed_asset_id"]), current)
        if current != reservation:
            raise UploadConflict("Upload reservation changed before commit. Retry the upload.")
        _check_inspected_object(current, identity)
        try:
            with connection.transaction():
                asset = repository.insert_image_asset(connection, reservation, digest, actual_width, actual_height)
                repository.enqueue_stages(connection, asset["item_id"], _INITIAL_STAGES)
        except UniqueViolation as error:
            if error.diag.constraint_name != "uq_media_asset_sha256":
                raise
            matches = repository.find_by_hashes(connection, [digest])
            if not matches:
                raise
            asset = matches[0]
        repository.mark_committed(connection, reservation_id, asset["asset_id"])
        return _file_result(asset, reservation)


def _asset_location(asset_id, tier):
    _require_database()
    with database.connect() as connection:
        asset = repository.get_asset(connection, asset_id)
    if asset is None or asset["access_state"] != "ready":
        raise UploadNotFound("Asset not found")
    thumbnails = asset["thumbnails"] or {}
    if tier != "original" and thumbnails.get(tier):
        return asset["object_bucket"], thumbnails[tier], "image/webp", tier
    return asset["object_bucket"], asset["storage_key"], asset["mime_type"] or "image/png", "original"


def resolve_asset(asset_id, tier):
    bucket, key, mime_type, resolved_tier = _asset_location(asset_id, tier)
    if bucket:
        if not object_storage.is_configured():
            raise UploadUnavailable("Object storage is not configured")
        url = object_storage.presign_get(bucket, key, expires_in=READ_TTL)
        return {"mode": "r2", "url": url, "tier": resolved_tier, "mimeType": mime_type}
    if local_storage.get_image_path(key) is None:
        raise UploadNotFound("Asset file not found")
    return {
        "mode": "local", "url": f"/v2/assets/{asset_id}/content?tier={resolved_tier}",
        "tier": resolved_tier, "mimeType": mime_type,
    }


def local_asset(asset_id, tier):
    bucket, key, mime_type, _ = _asset_location(asset_id, tier)
    if bucket is not None:
        raise UploadNotFound("Asset file is not stored locally")
    path = local_storage.get_image_path(key)
    if path is None:
        raise UploadNotFound("Asset file not found")
    return path, mime_type
