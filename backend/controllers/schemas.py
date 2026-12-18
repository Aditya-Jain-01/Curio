from typing import Annotated
from uuid import UUID

from pydantic import BaseModel, StringConstraints


class SavedItemMetadata(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)] | None = None
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)] | None = None
    category: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)] | None = None


class SavedItemSuggestions(BaseModel):
    title: str | None
    description: str | None


class SavedItemResponse(SavedItemMetadata):
    saved_item_id: str
    original_filename: str
    note: str | None
    metadata_editable: bool = False


class SavedImageResponse(BaseModel):
    position: int
    original_filename: str


class SavedItemDetail(SavedItemResponse):
    images: list[SavedImageResponse]


class ExtractedMentionResponse(BaseModel):
    id: UUID
    kind: str
    value: str
    evidence_segment_id: UUID
    raw_text: str
    bounding_box: tuple[int, int, int, int] | None
    media_asset_id: UUID
    position: int
    image_url: str


BookText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class BookRecordCreate(BaseModel):
    title: BookText
    author: BookText | None = None


class BookSourceResponse(SavedImageResponse):
    media_asset_id: UUID
    saved_item_id: str
    image_url: str


class BookRecordSummary(BaseModel):
    id: UUID
    title: str
    author: str | None


class BookRecordResponse(BookRecordSummary):
    sources: list[BookSourceResponse]
