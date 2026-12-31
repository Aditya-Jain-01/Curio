from pathlib import Path
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, File, Form, HTTPException, Query, Response, UploadFile
from fastapi import Path as PathParameter
from fastapi.responses import FileResponse
from pydantic import ValidationError

from backend.business_logic import ask, browse, image_safety, ocr, processing, saved_items
from backend.media_types import MediaType
from backend.data_access import database, enrichment_repository
from backend.controllers.schemas import (
    AskPassage,
    AskPassageQuery,
    ExtractedMentionResponse,
    ExtractedTextResponse,
    LinkCapture,
    NoteCapture,
    SavedItemDetail,
    SavedItemFacets,
    SavedItemMetadata,
    SavedItemPage,
    SavedItemResponse,
    SavedItemSuggestions,
)


router = APIRouter()
MAX_IMAGE_BYTES = 5 * 1024 * 1024
MAX_IMAGES_PER_ITEM = 10
PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
IMAGE_RESPONSES = {
    200: {"content": {mime: {"schema": {"type": "string", "format": "binary"}}
                      for mime in ("image/png", "image/jpeg", "image/gif", "image/webp")}},
    404: {"description": "Saved image not found"},
}


def read_png(upload: UploadFile) -> bytes:
    data = upload.file.read(MAX_IMAGE_BYTES + 1)
    if len(data) > MAX_IMAGE_BYTES:
        raise HTTPException(status_code=413, detail="Image exceeds 5 MiB")
    if not data.startswith(PNG_SIGNATURE):
        raise HTTPException(status_code=415, detail="Expected a PNG upload")
    try:
        image_safety.check_header(data)
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error
    return data


@router.post(
    "/saved-items",
    status_code=201,
    response_model=SavedItemDetail,
    responses={409: {"description": "An image with identical bytes is already saved"}},
)
def create_saved_item(
    image: Annotated[list[UploadFile], File(min_length=1, max_length=MAX_IMAGES_PER_ITEM)],
    note: Annotated[str | None, Form()] = None,
    title: Annotated[str | None, Form()] = None,
    description: Annotated[str | None, Form()] = None,
    category: Annotated[str | None, Form()] = None,
    tags: Annotated[list[str] | None, Form()] = None,
):
    try:
        metadata = SavedItemMetadata(title=title, description=description, category=category, tags=tags or [])
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=error.errors(include_context=False)) from error
    uploads = []
    for upload in image:
        uploads.append((upload.filename or "image.png", read_png(upload)))

    try:
        return saved_items.save_item_with_images(uploads, note, metadata.model_dump(exclude_none=True))
    except (saved_items.RepeatedImageError, saved_items.RejectedImageError) as error:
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


def _save_text(kind, note, url, payload):
    details = payload.model_dump(exclude={"note", "url"}, exclude_unset=True)
    try:
        return saved_items.save_text_item(kind, note, url, details)
    except saved_items.DatabaseRequiredError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@router.post("/saved-items/notes", status_code=201, response_model=SavedItemDetail)
def create_note(payload: NoteCapture):
    return _save_text("note", payload.note, None, payload)


@router.post("/saved-items/links", status_code=201, response_model=SavedItemDetail)
def create_link(payload: LinkCapture):
    return _save_text("link", payload.note, payload.url, payload)


@router.get("/saved-items", response_model=list[SavedItemResponse])
def list_saved_items(
    response: Response,
    q: str | None = None,
    category: str | None = None,
    tag: str | None = None,
    folder: UUID | None = None,
    review: Literal["tags"] | None = None,
    cursor: Annotated[str | None, Query(max_length=24000)] = None,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
):
    if cursor is not None or limit is not None:
        try:
            page = browse.list_page(
                query=q,
                category=category,
                tag=tag,
                media_type=None,
                folder_id=folder,
                review_tags=review == "tags",
                sort="newest",
                cursor=cursor,
                limit=limit or 40,
            )
        except ValueError as error:
            raise HTTPException(422, str(error)) from error
        if page["next_cursor"]:
            response.headers["X-Next-Cursor"] = page["next_cursor"]
        return page["items"]
    return saved_items.list_items(q, category, tag, folder, review_tags=review == "tags")


@router.get("/saved-items/page", response_model=SavedItemPage)
def list_saved_item_page(
    q: Annotated[str | None, Query(max_length=500)] = None,
    category: Annotated[str | None, Query(max_length=80)] = None,
    tag: Annotated[str | None, Query(max_length=80)] = None,
    folder: UUID | None = None, review: Literal["tags"] | None = None, kind: MediaType | None = None,
    sort: Literal["newest", "oldest", "title"] = "newest",
    after: Annotated[str | None, Query(max_length=24000)] = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 40,
    metadata_only: bool = False,
):
    try:
        return browse.list_page(query=q, category=category, tag=tag, media_type=kind, folder_id=folder,
                                review_tags=review == "tags", sort=sort, cursor=after, limit=limit, metadata_only=metadata_only)
    except ValueError as error:
        raise HTTPException(422, str(error)) from error


@router.get("/saved-items/facets", response_model=SavedItemFacets)
def saved_item_facets():
    return browse.facets()


@router.post("/saved-items/passages", response_model=list[AskPassage])
def ask_passages(payload: AskPassageQuery):
    if "\x00" in payload.category:
        raise HTTPException(422, "Invalid category")
    return ask.find_passages(payload.question, payload.category, payload.attached_ids)


@router.delete("/saved-items/{saved_item_id}/tag-suggestions", status_code=204)
def dismiss_tag_suggestion(saved_item_id: UUID, tag: Annotated[str, Query(min_length=1, max_length=80)]):
    if not database.is_configured():
        raise HTTPException(503, "Database required for reviewing tag suggestions")
    enrichment_repository.dismiss_tag_suggestion(saved_item_id, tag)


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


@router.get("/saved-items/{saved_item_id}/text", response_model=list[ExtractedTextResponse])
def get_saved_item_text(saved_item_id: UUID, region: UUID | None = None):
    regions = saved_items.list_extracted_text(saved_item_id, region) if region else saved_items.list_extracted_text(saved_item_id)
    if regions is None:
        raise HTTPException(status_code=404, detail="Saved item not found")
    return regions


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
def get_saved_item_image(saved_item_id: UUID, tier: Literal["sm", "md", "original"] = "original") -> Response:
    return _image_response(saved_item_id, 0, tier=tier)


@router.get(
    "/saved-items/{saved_item_id}/images/{position}",
    response_class=FileResponse,
    responses=IMAGE_RESPONSES,
)
def get_saved_item_image_at_position(
    saved_item_id: UUID,
    position: Annotated[int, PathParameter(ge=0)],
    tier: Literal["sm", "md", "original"] = "original",
) -> Response:
    return _image_response(saved_item_id, position, tier=tier)


def _image_response(saved_item_id: UUID, position: int, tier: str = "original") -> Response:
    try:
        image, mime_type = saved_items.get_original(saved_item_id, position, tier=tier)
    except saved_items.StorageError as error:
        raise HTTPException(status_code=502, detail=str(error)) from error

    if image is None:
        raise HTTPException(status_code=404, detail="Saved image not found")
    if isinstance(image, Path):
        return FileResponse(image, media_type=mime_type)
    return Response(image, media_type=mime_type)
