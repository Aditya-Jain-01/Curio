import logging
import os
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from botocore.exceptions import BotoCoreError, ClientError
from psycopg.errors import UniqueViolation

from backend.data_access import database, local_storage, object_storage


class DuplicateImageError(Exception):
    def __init__(self, saved_item_id: UUID):
        self.saved_item_id = saved_item_id
        super().__init__("Image already saved")


class StorageError(Exception):
    pass


class DatabaseRequiredError(Exception):
    pass


class RepeatedImageError(Exception):
    pass


class RejectedImageError(Exception):
    pass


@dataclass(frozen=True)
class _Image:
    filename: str
    data: bytes
    digest: str


def _image_name(position: int) -> str:
    return f"image-{position}.png" if position else "original.png"


def _write_cloud(bucket: str, item_id: UUID, images: list[_Image]) -> None:
    attempted_keys = []
    try:
        for position, image in enumerate(images):
            key = f"{item_id.hex}/{_image_name(position)}"
            attempted_keys.append(key)
            object_storage.put_image(bucket, key, image.data)
    except (BotoCoreError, ClientError) as error:
        for key in attempted_keys:
            try:
                object_storage.delete_image(bucket, key)
            except (BotoCoreError, ClientError):
                logging.getLogger(__name__).warning("Could not remove failed upload object %s", key)
        raise StorageError("Could not save image to storage") from error


def save_item_with_images(uploads: list[tuple[str, bytes]], note: str | None, details: dict | None = None) -> dict:
    details = details or {}
    images = [_Image(filename, data, sha256(data).hexdigest()) for filename, data in uploads]
    if len({image.digest for image in images}) != len(images):
        raise RepeatedImageError("An upload contains the same image more than once")

    item_id = uuid4()
    metadata = {
        **details,
        "saved_item_id": item_id.hex,
        "original_filename": images[0].filename,
        "note": note,
        "images": [
            {"position": position, "original_filename": image.filename}
            for position, image in enumerate(images)
        ],
    }
    bucket = os.environ.get("CURIO_STORAGE_BUCKET")
    image_files = {_image_name(position): image.data for position, image in enumerate(images)}
    if not database.is_configured():
        if bucket:
            raise DatabaseRequiredError("Database required for object storage")
        local_storage.write_item(item_id, image_files, metadata)
        return metadata

    try:
        with database.connect() as connection:
            database.insert_item(connection, item_id, note, **details)
            # Take unique-index locks in a consistent order for overlapping batches.
            for position, image in sorted(enumerate(images), key=lambda entry: entry[1].digest):
                database.insert_asset(
                    connection, item_id, position, image.filename,
                    f"{item_id.hex}/{_image_name(position)}", image.digest,
                    object_bucket=bucket,
                )
            if bucket:
                _write_cloud(bucket, item_id, images)
            else:
                local_storage.write_item(item_id, image_files, None)
    except UniqueViolation as error:
        if error.diag.constraint_name != "uq_media_asset_sha256":
            raise
        existing = database.find_duplicate_asset(image.digest)
        if existing is None:
            raise
        if existing["access_state"] == "rejected":
            raise RejectedImageError("This image did not pass safety checks") from error
        raise DuplicateImageError(existing["saved_content_id"]) from error

    metadata["metadata_editable"] = True
    metadata["enrichment_status"] = "pending"
    return metadata


def store_batch_image(connection, item_id: UUID, filename: str, data: bytes, digest: str) -> None:
    bucket = os.environ.get("CURIO_STORAGE_BUCKET")
    name = _image_name(0)
    key = f"{item_id.hex}/{name}"
    database.insert_item(connection, item_id, None)
    database.insert_asset(connection, item_id, 0, filename, key, digest, object_bucket=bucket)
    if bucket:
        _write_cloud(bucket, item_id, [_Image(filename, data, digest)])
    else:
        try:
            local_storage.replace_capture_image(item_id, name, data)
        except OSError as error:
            raise StorageError("Could not save image to storage") from error


def save_text_item(kind, note, url, details):
    if not database.is_configured():
        raise DatabaseRequiredError("Database required for saving notes and links")
    item_id = uuid4()
    fallback = urlsplit(url).hostname if url else next(line.strip() for line in note.splitlines() if line.strip())
    fallback = fallback[:500].rstrip()
    with database.connect() as connection:
        database.insert_item(connection, item_id, note, kind=kind, url=url, fallback_title=fallback, **details)
    return {
        **details, "saved_item_id": item_id.hex, "kind": kind, "note": note, "url": url,
        "title": details.get("title") or fallback, "original_filename": None, "images": [],
        "metadata_editable": True, "enrichment_status": "pending",
    }


def _with_images(item: dict) -> dict:
    if item.get("kind", "image") == "image" and "images" not in item:
        item["images"] = [{"position": 0, "original_filename": item["original_filename"]}]
    return item


def list_items(q: str | None = None, category: str | None = None, tag: str | None = None,
               folder_id: UUID | None = None, review_tags: bool = False):
    items = [_with_images(item) for item in local_storage.list_metadata()] if folder_id is None else []
    database_enabled = database.is_configured()
    database_ids = set()
    if database_enabled:
        database_items = database.list_items(folder_id) if folder_id else database.list_items()
        database_ids = {item["saved_item_id"] for item in database_items}
        items = database_items + [item for item in items if item["saved_item_id"] not in database_ids]

    term = (q or "").strip()
    query = term.casefold()
    category_key = (category or "").strip().casefold()
    if category_key:
        items = [item for item in items if (item.get("category") or "").casefold() == category_key]
    tag_key = " ".join((tag or "").split()).casefold()
    if tag_key:
        items = [
            item for item in items
            if any(" ".join(label.split()).casefold() == tag_key for label in item.get("tags", []))
        ]
    if review_tags:
        items = [item for item in items if _has_pending_tag_suggestions(item)]
    if not query:
        return items

    ocr_matches = database.search_item_ocr_evidence(term) if database_enabled else {}
    linked_ids = [UUID(item["saved_item_id"]) for item in items
                  if item["saved_item_id"] in database_ids and item["saved_item_id"] not in ocr_matches]
    linked_matches = database.search_linked_metadata(term, linked_ids) if linked_ids else {}
    results = []
    for item in items:
        item_id = item["saved_item_id"]
        ocr_match = ocr_matches.get(item_id)
        if ocr_match is not None:
            results.append({**item, "ocr_match": ocr_match})
        elif (
            any(query in (item.get(field) or "").casefold()
                for field in ("note", "title", "description", "category", "url", "original_filename"))
            or any(query in tag.casefold() for tag in item.get("tags", []))
            or any(query in image["original_filename"].casefold() for image in item["images"])
        ):
            results.append(item)
        elif item_id in linked_matches:
            results.append({**item, "linked_match": linked_matches[item_id]})
    return results


def _has_pending_tag_suggestions(item: dict) -> bool:
    current_tags = {tag.casefold() for tag in item.get("tags", [])}
    return any(
        suggestion["tag"].casefold() not in current_tags
        for suggestion in item.get("tag_suggestions", [])
    )


def list_extracted_text(saved_item_id: UUID, region_id: UUID | None = None) -> list[dict] | None:
    if get_item(saved_item_id) is None:
        return None
    if not database.is_configured():
        return []
    return database.list_item_ocr_evidence(saved_item_id, region_id) if region_id else database.list_item_ocr_evidence(saved_item_id)


def get_item(saved_item_id: UUID):
    if database.is_configured():
        item = database.get_item(saved_item_id)
        if item is not None:
            return item

    metadata = local_storage.get_metadata(saved_item_id)
    return _with_images(metadata) if metadata is not None else None


def list_extractions(saved_item_id: UUID):
    if get_item(saved_item_id) is None:
        return None
    if not database.is_configured():
        return []

    return [
        {**mention, "image_url": f"/saved-items/{saved_item_id.hex}/images/{mention['position']}"}
        for mention in database.list_extractions(saved_item_id)
    ]


def update_metadata(saved_item_id: UUID, changes: dict) -> dict | None:
    if not database.is_configured():
        raise DatabaseRequiredError("Database required for editing saved item metadata")
    if not database.update_item_metadata(saved_item_id, changes):
        return None
    return database.get_item(saved_item_id)


def suggest_metadata(saved_item_id: UUID) -> dict | None:
    item = get_item(saved_item_id)
    if item is None:
        return None
    title = description = None
    if database.is_configured() and (not item.get("title") or not item.get("description")):
        lines = dict()
        for raw in database.list_item_ocr_text(saved_item_id):
            line = " ".join(raw.split())
            if sum(character.isalpha() for character in line) >= 3:
                lines.setdefault(line.casefold(), line)
        excerpts = list(lines.values())
        if excerpts and not item.get("title"):
            title = excerpts[0][:100].rstrip()
        if len(excerpts) > 1 and not item.get("description"):
            description = " ".join(excerpts[1:4])[:280].rstrip()
    return {"title": title, "description": description}


def get_image(saved_item_id: UUID, position: int = 0, tier: str = "original") -> bytes | Path | None:
    return get_original(saved_item_id, position, tier=tier)[0]


def get_original(saved_item_id: UUID, position: int, tier: str = "original") -> tuple[bytes | Path | None, str]:
    asset = database.get_original_asset(saved_item_id, position) if database.is_configured() else None
    mime_type = (asset and asset["mime_type"]) or "image/png"
    if asset is not None and asset["access_state"] != "ready":
        return None, mime_type
    thumbnails = (asset and asset.get("thumbnails")) or {}
    if tier != "original" and thumbnails.get(tier):
        storage_key = thumbnails[tier]
        mime_type = "image/webp"
    else:
        storage_key = asset["storage_key"] if asset else f"{saved_item_id.hex}/{_image_name(position)}"
    if asset and asset["object_bucket"]:
        try:
            return object_storage.get_image(asset["object_bucket"], storage_key), mime_type
        except (BotoCoreError, ClientError) as error:
            raise StorageError("Could not read image from storage") from error

    return local_storage.get_image_path(storage_key), mime_type
