import json
import os
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from botocore.exceptions import BotoCoreError, ClientError
from psycopg.errors import UniqueViolation

from curio import database, object_storage
from curio.config import UPLOADS_PATH


class DuplicateImageError(Exception):
    def __init__(self, saved_item_id: UUID):
        self.saved_item_id = saved_item_id
        super().__init__("Image already saved")


class StorageError(Exception):
    pass


class DatabaseRequiredError(Exception):
    pass


def save_item(data: bytes, original_filename: str, note: str | None) -> dict[str, str | None]:
    item_id = uuid4()
    image_hash = sha256(data).hexdigest()
    metadata = {
        "saved_item_id": item_id.hex,
        "original_filename": original_filename,
        "note": note,
    }
    storage_key = f"{item_id.hex}/original.png"
    bucket = os.environ.get("CURIO_STORAGE_BUCKET")

    try:
        if bucket:
            if not database.is_configured():
                raise DatabaseRequiredError("Database required for object storage")
            with database.connect() as connection:
                database.insert_item(
                    connection, item_id, original_filename, note, storage_key, image_hash,
                    object_bucket=bucket,
                )
                try:
                    object_storage.put_image(bucket, storage_key, data)
                except (BotoCoreError, ClientError) as error:
                    raise StorageError("Could not save image to storage") from error
        else:
            UPLOADS_PATH.mkdir(exist_ok=True)
            with TemporaryDirectory(dir=UPLOADS_PATH) as staging:
                item_dir = Path(staging) / item_id.hex
                item_dir.mkdir()
                (item_dir / "original.png").write_bytes(data)
                destination = UPLOADS_PATH / item_id.hex
                if database.is_configured():
                    with database.connect() as connection:
                        database.insert_item(connection, item_id, original_filename, note, storage_key, image_hash)
                        item_dir.rename(destination)
                else:
                    (item_dir / "metadata.json").write_text(json.dumps(metadata, indent=2), encoding="utf-8")
                    item_dir.rename(destination)
    except UniqueViolation as error:
        if error.diag.constraint_name != "uq_media_asset_sha256":
            raise
        existing_id = database.get_item_id_by_hash(image_hash)
        if existing_id is None:
            raise
        raise DuplicateImageError(existing_id) from error

    return metadata


def list_items():
    local_items = [
        json.loads(path.read_text(encoding="utf-8"))
        for path in sorted(UPLOADS_PATH.glob("*/metadata.json"))
    ]
    if not database.is_configured():
        return local_items

    database_items = database.list_items()
    database_ids = {item["saved_item_id"] for item in database_items}
    return database_items + [item for item in local_items if item["saved_item_id"] not in database_ids]


def get_item(saved_item_id: UUID):
    if database.is_configured():
        item = database.get_item(saved_item_id)
        if item is not None:
            return item

    metadata_path = UPLOADS_PATH / saved_item_id.hex / "metadata.json"
    try:
        metadata_text = metadata_path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    return json.loads(metadata_text)


def get_image(saved_item_id: UUID) -> bytes | Path | None:
    item = database.get_item(saved_item_id) if database.is_configured() else None
    storage_key = item["storage_key"] if item else f"{saved_item_id.hex}/original.png"
    if item and item["object_bucket"]:
        try:
            return object_storage.get_image(item["object_bucket"], storage_key)
        except (BotoCoreError, ClientError) as error:
            raise StorageError("Could not read image from storage") from error

    image_path = (UPLOADS_PATH / storage_key).resolve()
    if image_path.is_relative_to(UPLOADS_PATH.resolve()) and image_path.is_file():
        return image_path
    return None
