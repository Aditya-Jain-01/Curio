from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, Field, StringConstraints, computed_field, field_validator

from backend.business_logic.media_types import MediaType, detect_media_type


class SavedItemMetadata(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)] | None = None
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)] | None = None
    category: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)] | None = None
    tags: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]] = Field(default_factory=list, max_length=50)

    @field_validator("tags")
    @classmethod
    def normalize_tags(cls, tags):
        normalized = {}
        for tag in tags:
            tag = " ".join(tag.split())
            normalized.setdefault(tag.casefold(), tag)
        return list(normalized.values())


class NoteCapture(SavedItemMetadata):
    note: str

    @field_validator("note")
    @classmethod
    def require_text(cls, note):
        if not note.strip():
            raise ValueError("Enter a note")
        return note


class LinkCapture(SavedItemMetadata):
    url: str
    note: str | None = None

    @field_validator("url")
    @classmethod
    def validate_url(cls, url):
        if any(character.isspace() or ord(character) < 32 or character == "\\" for character in url):
            raise ValueError("Enter an absolute HTTP or HTTPS URL")
        parsed = urlsplit(url)
        if parsed.scheme not in ("http", "https") or not parsed.hostname or parsed.username is not None:
            raise ValueError("Enter an absolute HTTP or HTTPS URL without credentials")
        # Accessing port also rejects invalid or out-of-range port numbers.
        if parsed.port == 0:
            raise ValueError("Enter a valid URL port")
        return url


class SavedItemSuggestions(BaseModel):
    title: str | None
    description: str | None


class ExtractedTextResponse(BaseModel):
    id: UUID
    raw_text: str
    position: int
    bounding_box: tuple[int, int, int, int] | None


class SavedItemResponse(SavedItemMetadata):
    saved_item_id: str
    original_filename: str | None
    note: str | None
    kind: Literal["image", "note", "link"] = "image"
    url: str | None = None
    metadata_editable: bool = False
    enrichment_status: Literal["pending", "processing", "complete", "unavailable", "failed"] | None = None
    ocr_match: ExtractedTextResponse | None = None

    @computed_field
    @property
    def media_type(self) -> MediaType:
        return detect_media_type(self.kind, self.url)


class SavedImageResponse(BaseModel):
    position: int
    original_filename: str


class TagSuggestion(BaseModel):
    tag: str
    excerpt: str


class SavedItemDetail(SavedItemResponse):
    images: list[SavedImageResponse]
    tag_suggestions: list[TagSuggestion] = Field(default_factory=list)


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
