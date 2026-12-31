from datetime import datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, computed_field, field_validator, model_validator

from backend.media_types import MediaType, detect_media_type
from backend.business_logic.uploads import MAX_PARTS, MAX_UPLOAD_BYTES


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
    link_media_type: MediaType | None = Field(default=None, exclude=True)
    metadata_editable: bool = False
    enrichment_status: Literal["pending", "processing", "complete", "unavailable", "failed"] | None = None
    ocr_status: Literal["pending", "processing", "complete", "failed"] | None = None
    image_access: Literal["pending", "ready", "rejected"] | None = None
    image_width: int | None = None
    image_height: int | None = None
    ocr_match: ExtractedTextResponse | None = None
    linked_match: str | None = None

    @computed_field
    @property
    def media_type(self) -> MediaType:
        return self.link_media_type or detect_media_type(self.kind, self.url)


class SavedImageResponse(BaseModel):
    position: int
    original_filename: str
    access_state: Literal["pending", "ready", "rejected"] = "ready"
    width: int | None = None
    height: int | None = None


class SavedItemPage(BaseModel):
    items: list[SavedItemResponse]
    next_cursor: str | None


class SavedItemFacets(BaseModel):
    inbox_count: int
    categories: list[str]
    tags: list[str]


class AskPassageQuery(BaseModel):
    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
    category: Annotated[str, StringConstraints(max_length=80)] = ""
    attached_ids: list[UUID] = Field(default_factory=list, max_length=100)


class AskPassage(BaseModel):
    saved_item_id: str
    title: str
    text: str


class TagSuggestion(BaseModel):
    tag: str
    excerpt: str
    source_kind: Literal["ocr", "vision_caption"] | None = None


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


Sha256Hex = Annotated[str, StringConstraints(pattern=r"^[a-fA-F0-9]{64}$")]
RasterMime = Literal["image/png", "image/jpeg", "image/webp", "image/gif"]
AssetTier = Literal["sm", "md", "original"]


class CheckUploadHashes(BaseModel):
    hashes: Annotated[list[Sha256Hex], Field(min_length=1, max_length=1000)]


class UploadHashMatch(BaseModel):
    rejected: bool = False
    sha256: Sha256Hex
    itemId: str | None
    assetId: UUID | None


class UploadRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    filename: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    mime_type: RasterMime = Field(alias="mimeType")
    size_bytes: int = Field(alias="sizeBytes", gt=0, le=MAX_UPLOAD_BYTES)
    sha256: Sha256Hex | None = None

    @field_validator("filename")
    @classmethod
    def validate_filename(cls, filename):
        if filename in {".", ".."} or any(ch in "/\\" or ord(ch) < 32 or ord(ch) == 127 for ch in filename):
            raise ValueError("Use a filename without path separators or control characters")
        return filename


class _UploadReservation(BaseModel):
    reservationId: UUID
    storagePath: str
    expiresAt: datetime


class LocalUploadReservation(_UploadReservation):
    mode: Literal["local"]
    url: str


class DirectUploadReservation(_UploadReservation):
    mode: Literal["r2"]
    url: str
    headers: dict[str, str]


class PresignedUploadPart(BaseModel):
    partNumber: int
    sizeBytes: int
    url: str


class MultipartUploadReservation(_UploadReservation):
    mode: Literal["multipart"]
    chunkSizeBytes: int
    parts: list[PresignedUploadPart]


class UploadedPart(BaseModel):
    partNumber: int = Field(ge=1, le=MAX_PARTS)
    etag: Annotated[str, StringConstraints(pattern=r"^[!-~]{1,256}$")]


class CompleteMultipartUpload(BaseModel):
    reservationId: UUID
    parts: Annotated[list[UploadedPart], Field(min_length=1, max_length=MAX_PARTS)]


class CommitUploadedFile(BaseModel):
    reservationId: UUID
    width: int | None = Field(default=None, gt=0)
    height: int | None = Field(default=None, gt=0)

    @model_validator(mode="after")
    def require_both_dimensions(self):
        if (self.width is None) != (self.height is None):
            raise ValueError("Supply both width and height")
        return self


class CommittedUpload(BaseModel):
    itemId: str
    assetId: UUID
    sha256: Sha256Hex
    sizeBytes: int | None
    mimeType: str | None
    width: int | None
    height: int | None
    duplicate: bool


class ResolvedUploadAsset(BaseModel):
    mode: Literal["local", "r2"]
    url: str
    tier: AssetTier
    mimeType: str


class _SearchFilterFields(BaseModel):
    category: Annotated[str, StringConstraints(strip_whitespace=True, max_length=80)] = ""
    kinds: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=64)]] = Field(
        default_factory=list, max_length=20
    )
    parentIds: list[UUID] = Field(default_factory=list, max_length=100)
    ancestorIds: list[UUID] = Field(default_factory=list, max_length=100)
    tagIds: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]] = Field(
        default_factory=list, max_length=50
    )
    createdAfter: datetime | None = None
    createdBefore: datetime | None = None
    color: tuple[int, int, int] | None = None
    colorDistance: float = Field(default=60.0, gt=0, le=442.0)

    @field_validator("color")
    @classmethod
    def validate_rgb(cls, color):
        if color is not None and any(not 0 <= channel <= 255 for channel in color):
            raise ValueError("RGB channels must be between 0 and 255")
        return color


class SearchRequest(_SearchFilterFields):
    query: Annotated[str, StringConstraints(max_length=1000)] = ""
    queries: list[Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]] = Field(
        default_factory=list, max_length=8
    )
    rerankCandidates: int = Field(default=30, ge=1, le=100)
    precision: float | None = Field(default=None, ge=0.0, le=1.0)
    rerankThreshold: float = Field(default=0.3, ge=0.0, le=1.0)
    limit: int = Field(default=20, ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=4096)

    @model_validator(mode="after")
    def require_query(self):
        if not self.query.strip() and not self.queries:
            raise ValueError("Provide query or queries")
        return self


class SearchChunk(BaseModel):
    segmentId: str
    sourceKind: str
    text: str
    boundingBox: tuple[int, int, int, int] | None = None
    pageNumber: int | None = None
    timeStart: float | None = None
    timeEnd: float | None = None
    score: float


class SearchHit(BaseModel):
    itemId: str
    kind: str
    title: str | None = None
    mediaType: str | None = None
    category: str | None = None
    score: float
    matchReason: str
    thumbnails: dict[str, str]
    chunks: list[SearchChunk]


class SearchResponse(BaseModel):
    total: int
    hasMore: bool
    nextCursor: str | None = None
    hits: list[SearchHit]


class ResourceFilterRequest(_SearchFilterFields):
    limit: int = Field(default=20, ge=1, le=100)
    cursor: str | None = Field(default=None, max_length=4096)


class ResourceFilterResponse(BaseModel):
    items: list[SavedItemResponse]
    hasMore: bool
    nextCursor: str | None = None


class ChatHistoryMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: Annotated[str, StringConstraints(max_length=10_000)]


class ChatbotRequest(BaseModel):
    model_config = ConfigDict(populate_by_name=True)

    chatId: UUID | None = None
    history: list[ChatHistoryMessage] = Field(default_factory=list)
    scope: dict = Field(default_factory=lambda: {"type": "workspace"})
    model: str | None = Field(default=None, max_length=120)
    continue_: bool = Field(default=False, alias="continue")
    readOnly: bool = False


class ToolDescribeRequest(BaseModel):
    callId: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    chatId: UUID | None = None


class ToolDescribeResponse(BaseModel):
    callId: str
    chatId: str
    name: str
    status: str
    description: str | None = None
    preview: dict


class ToolStatusResponse(BaseModel):
    callId: str
    chatId: str
    name: str
    status: str
    description: str | None = None
    result: dict | None = None


class ToolCallRequest(BaseModel):
    callId: Annotated[str, StringConstraints(min_length=1, max_length=128)]
    decision: Literal["approve", "reject"]
    chatId: UUID | None = None


class ToolCallResponse(BaseModel):
    callId: str
    chatId: str
    name: str
    status: str
    result: dict | None = None
    reply: str | None = None
    citations: list[dict] = Field(default_factory=list)
    nextInterrupt: dict | None = None


class NoteRevertResponse(BaseModel):
    itemId: str
    snapshotId: str | None = None
