import json
import os
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated
from uuid import UUID, uuid4

from botocore.exceptions import BotoCoreError, ClientError
from fastapi import FastAPI, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse
from psycopg.errors import UniqueViolation
from pydantic import BaseModel

from curio import database, object_storage

app = FastAPI()

BOOKS_PATH = Path(__file__).with_name("books.json")
UPLOADS_PATH = Path(os.environ.get("CURIO_UPLOADS_DIR", Path(__file__).with_name("uploads")))
MAX_IMAGE_BYTES = 5 * 1024 * 1024
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


class SavedItemResponse(BaseModel):
    saved_item_id: str
    original_filename: str
    note: str | None


@app.get("/books")
def find_books(author: str):
    books = json.loads(BOOKS_PATH.read_text(encoding="utf-8"))
    search_name = author.strip().casefold()

    return [
        book
        for book in books
        if (book.get("author") or "").casefold() == search_name
    ]


def save_item(
    data: bytes,
    original_filename: str,
    note: str | None,
    image_hash: str,
) -> dict[str, str | None]:
    item_id = uuid4()
    metadata = {
        "saved_item_id": item_id.hex,
        "original_filename": original_filename,
        "note": note,
    }
    storage_key = f"{item_id.hex}/original.png"
    bucket = os.environ.get("CURIO_STORAGE_BUCKET")

    if bucket:
        if not database.is_configured():
            raise HTTPException(status_code=503, detail="Database required for object storage")
        with database.connect() as connection:
            database.insert_item(
                connection, item_id, original_filename, note, storage_key, image_hash,
                object_bucket=bucket,
            )
            try:
                object_storage.put_image(bucket, storage_key, data)
            except (BotoCoreError, ClientError) as error:
                raise HTTPException(status_code=502, detail="Could not save image to storage") from error
        return metadata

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
            (item_dir / "metadata.json").write_text(
                json.dumps(metadata, indent=2),
                encoding="utf-8",
            )
            item_dir.rename(destination)

    return metadata


@app.post(
    "/saved-items",
    status_code=201,
    response_model=SavedItemResponse,
    responses={409: {"description": "An image with identical bytes is already saved"}},
)
def create_saved_item(
    image: Annotated[UploadFile, File()],
    note: Annotated[str | None, Form()] = None,
):
    data = image.file.read(MAX_IMAGE_BYTES + 1)

    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Image exceeds 5 MiB")

    if not data.startswith(PNG_SIGNATURE):
        raise HTTPException(status_code=415, detail="Expected a PNG upload")

    image_hash = sha256(data).hexdigest()
    try:
        return save_item(data, image.filename or "image.png", note, image_hash)
    except UniqueViolation as error:
        if error.diag.constraint_name != "uq_media_asset_sha256":
            raise
        existing_id = database.get_item_id_by_hash(image_hash)
        if existing_id is None:
            raise
        raise HTTPException(
            status_code=409,
            detail={"message": "Image already saved", "saved_item_id": existing_id.hex},
        ) from error


@app.get("/saved-items", response_model=list[SavedItemResponse])
def list_saved_items():
    metadata_paths = sorted(UPLOADS_PATH.glob("*/metadata.json"))
    local_items = [
        json.loads(metadata_path.read_text(encoding="utf-8"))
        for metadata_path in metadata_paths
    ]
    if not database.is_configured():
        return local_items

    database_items = database.list_items()
    database_ids = {item["saved_item_id"] for item in database_items}
    return database_items + [item for item in local_items if item["saved_item_id"] not in database_ids]


@app.get("/saved-items/{saved_item_id}", response_model=SavedItemResponse)
def get_saved_item(saved_item_id: UUID):
    if database.is_configured():
        item = database.get_item(saved_item_id)
        if item is not None:
            return item

    metadata_path = UPLOADS_PATH / saved_item_id.hex / "metadata.json"

    try:
        metadata_text = metadata_path.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise HTTPException(status_code=404, detail="Saved item not found") from error

    return json.loads(metadata_text)


@app.get("/saved-items/{saved_item_id}/image",
    response_class=FileResponse,
    responses={
        200: {"content": {"image/png": {"schema": {"type": "string", "format": "binary"}}}},
        404: {"description": "Saved image not found"},
    },
)
def get_saved_item_image(saved_item_id: UUID) -> Response:
    item = database.get_item(saved_item_id) if database.is_configured() else None
    storage_key = item["storage_key"] if item else f"{saved_item_id.hex}/original.png"
    if item and item["object_bucket"]:
        try:
            data = object_storage.get_image(item["object_bucket"], storage_key)
        except (BotoCoreError, ClientError) as error:
            raise HTTPException(status_code=502, detail="Could not read image from storage") from error
        if data is None:
            raise HTTPException(status_code=404, detail="Saved image not found")
        return Response(data, media_type="image/png")

    image_path = (UPLOADS_PATH / storage_key).resolve()
    if not image_path.is_relative_to(UPLOADS_PATH.resolve()) or not image_path.is_file():
        raise HTTPException(status_code=404, detail="Saved image not found")

    return FileResponse(image_path, media_type="image/png")
