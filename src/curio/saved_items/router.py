from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from fastapi.responses import FileResponse

from curio.saved_items import service
from curio.saved_items.schemas import SavedItemResponse


router = APIRouter()
MAX_IMAGE_BYTES = 5 * 1024 * 1024
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"


@router.post(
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

    try:
        return service.save_item(data, image.filename or "image.png", note)
    except service.DuplicateImageError as error:
        raise HTTPException(
            status_code=409,
            detail={"message": str(error), "saved_item_id": error.saved_item_id.hex},
        ) from error
    except service.DatabaseRequiredError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except service.StorageError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@router.get("/saved-items", response_model=list[SavedItemResponse])
def list_saved_items():
    return service.list_items()


@router.get("/saved-items/{saved_item_id}", response_model=SavedItemResponse)
def get_saved_item(saved_item_id: UUID):
    item = service.get_item(saved_item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Saved item not found")
    return item


@router.get(
    "/saved-items/{saved_item_id}/image",
    response_class=FileResponse,
    responses={
        200: {"content": {"image/png": {"schema": {"type": "string", "format": "binary"}}}},
        404: {"description": "Saved image not found"},
    },
)
def get_saved_item_image(saved_item_id: UUID) -> Response:
    try:
        image = service.get_image(saved_item_id)
    except service.StorageError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    if image is None:
        raise HTTPException(status_code=404, detail="Saved image not found")
    if isinstance(image, Path):
        return FileResponse(image, media_type="image/png")
    return Response(image, media_type="image/png")
