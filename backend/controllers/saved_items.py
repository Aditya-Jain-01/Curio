from pathlib import Path
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, Response, UploadFile
from fastapi import Path as PathParameter
from fastapi.responses import FileResponse

from backend.business_logic import ocr, processing, saved_items
from backend.controllers.schemas import (
    ExtractedMentionResponse,
    SavedItemDetail,
    SavedItemMetadata,
    SavedItemResponse,
    SavedItemSuggestions,
)


router = APIRouter()
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGES_PER_ITEM = 10
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
IMAGE_RESPONSES = {
    200: {"content": {"image/png": {"schema": {"type": "string", "format": "binary"}}}},
    404: {"description": "Saved image not found"},
}


@router.post(
    "/saved-items",
    status_code=201,
    response_model=SavedItemDetail,
    responses={409: {"description": "An image with identical bytes is already saved"}},
)
def create_saved_item(
    image: Annotated[list[UploadFile], File(min_length=1, max_length=MAX_IMAGES_PER_ITEM)],
    note: Annotated[str | None, Form()] = None,
):
    uploads = []
    for upload in image:
        data = upload.file.read(MAX_IMAGE_BYTES + 1)
        if len(data) > MAX_IMAGE_BYTES:
            raise HTTPException(status_code=413, detail="Image exceeds 5 MiB")
        if not data.startswith(PNG_SIGNATURE):
            raise HTTPException(status_code=415, detail="Expected a PNG upload")
        uploads.append((upload.filename or "image.png", data))

    try:
        return saved_items.save_item_with_images(uploads, note)
    except saved_items.RepeatedImageError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except saved_items.DuplicateImageError as error:
        raise HTTPException(
            status_code=409,
            detail={"message": str(error), "saved_item_id": error.saved_item_id.hex},
        ) from error
    except saved_items.DatabaseRequiredError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except saved_items.StorageError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@router.get("/saved-items", response_model=list[SavedItemResponse])
def list_saved_items(q: str | None = None, category: str | None = None):
    return saved_items.list_items(q, category)


@router.get("/saved-items/{saved_item_id}", response_model=SavedItemDetail)
def get_saved_item(saved_item_id: UUID):
    item = saved_items.get_item(saved_item_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Saved item not found")
    return item


@router.patch("/saved-items/{saved_item_id}", response_model=SavedItemDetail)
def update_saved_item(saved_item_id: UUID, metadata: SavedItemMetadata):
    try:
        item = saved_items.update_metadata(saved_item_id, metadata.model_dump(exclude_unset=True))
    except saved_items.DatabaseRequiredError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    if item is None:
        raise HTTPException(status_code=404, detail="Database-backed saved item not found")
    return item


@router.get("/saved-items/{saved_item_id}/suggestions", response_model=SavedItemSuggestions)
def suggest_saved_item_metadata(saved_item_id: UUID):
    suggestions = saved_items.suggest_metadata(saved_item_id)
    if suggestions is None:
        raise HTTPException(status_code=404, detail="Saved item not found")
    return suggestions


@router.get("/saved-items/{saved_item_id}/extractions", response_model=list[ExtractedMentionResponse])
def get_saved_item_extractions(saved_item_id: UUID):
    extractions = saved_items.list_extractions(saved_item_id)
    if extractions is None:
        raise HTTPException(status_code=404, detail="Saved item not found")
    return extractions


@router.post(
    "/saved-items/{saved_item_id}/images/{position}/process",
    response_model=list[ExtractedMentionResponse],
)
def process_saved_image(saved_item_id: UUID, position: Annotated[int, PathParameter(ge=0)]):
    try:
        return processing.process_saved_image(saved_item_id, position)
    except saved_items.DatabaseRequiredError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    except (ocr.SavedImageNotFoundError, FileNotFoundError) as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ocr.InvalidImageError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    except saved_items.StorageError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error


@router.get(
    "/saved-items/{saved_item_id}/image",
    response_class=FileResponse,
    responses=IMAGE_RESPONSES,
)
def get_saved_item_image(saved_item_id: UUID) -> Response:
    return _image_response(saved_item_id, 0)


@router.get(
    "/saved-items/{saved_item_id}/images/{position}",
    response_class=FileResponse,
    responses=IMAGE_RESPONSES,
)
def get_saved_item_image_at_position(
    saved_item_id: UUID, position: Annotated[int, PathParameter(ge=0)]
) -> Response:
    return _image_response(saved_item_id, position)


def _image_response(saved_item_id: UUID, position: int) -> Response:
    try:
        image = saved_items.get_image(saved_item_id, position)
    except saved_items.StorageError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    if image is None:
        raise HTTPException(status_code=404, detail="Saved image not found")
    if isinstance(image, Path):
        return FileResponse(image, media_type="image/png")
    return Response(image, media_type="image/png")
