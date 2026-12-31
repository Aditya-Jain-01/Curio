from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, File, Header, HTTPException, UploadFile
from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator

from backend.business_logic import capture, saved_items
from backend.business_logic.uploads import MAX_UPLOAD_BYTES
from backend.controllers.saved_items import read_png
from backend.controllers.schemas import LinkCapture, Sha256Hex
from backend.controllers.uploads import _upload_errors
from backend.data_access import database


router = APIRouter(prefix="/capture-batches")
EntryKey = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]


class FileEntry(BaseModel):
    kind: Literal["file"]
    client_entry_id: EntryKey
    filename: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=255)]
    expected_bytes: Annotated[int, Field(gt=0, le=MAX_UPLOAD_BYTES)]


class EntryCommit(BaseModel):
    reservationId: UUID | None = None
    sha256: Sha256Hex | None = None

    @model_validator(mode="after")
    def require_exactly_one(self):
        if (self.reservationId is None) == (self.sha256 is None):
            raise ValueError("Provide exactly one of reservationId or sha256")
        return self


class NoteEntry(BaseModel):
    kind: Literal["note"]
    client_entry_id: EntryKey
    note: Annotated[str, StringConstraints(min_length=1, max_length=10_000)]

    @field_validator("note")
    @classmethod
    def validate_note(cls, note):
        if not note.strip() or "\0" in note:
            raise ValueError("Enter note text without null characters")
        return note


class LinkEntry(BaseModel):
    kind: Literal["link"]
    client_entry_id: EntryKey
    url: str

    @field_validator("url")
    @classmethod
    def validate_url(cls, url):
        return LinkCapture.validate_url(url)


class Manifest(BaseModel):
    entries: Annotated[list[Annotated[FileEntry | NoteEntry | LinkEntry, Field(discriminator="kind")]],
                       Field(min_length=1, max_length=12)]

    @model_validator(mode="after")
    def validate_entries(self):
        if len({entry.client_entry_id for entry in self.entries}) != len(self.entries):
            raise ValueError("Capture entry IDs must be unique")
        if sum(isinstance(entry, NoteEntry) for entry in self.entries) > 1:
            raise ValueError("A batch can include one standalone note")
        if sum(isinstance(entry, LinkEntry) for entry in self.entries) > 1:
            raise ValueError("A batch can include one standalone link")
        if sum(isinstance(entry, FileEntry) for entry in self.entries) > 10:
            raise ValueError("A batch can include ten PNGs")
        return self


def run_capture(operation, *args):
    if not database.is_configured():
        raise HTTPException(503, "Database required for capture batches")
    try:
        return operation(*args)
    except capture.CaptureConflict as error:
        raise HTTPException(409, str(error)) from error
    except capture.CaptureNotFound as error:
        raise HTTPException(404, str(error)) from error
    except saved_items.RejectedImageError as error:
        raise HTTPException(422, str(error)) from error
    except saved_items.StorageError as error:
        raise HTTPException(502, str(error)) from error


@router.post("", status_code=201)
def create_batch(payload: Manifest, idempotency_key: Annotated[str, Header(min_length=1, max_length=128)]):
    return run_capture(capture.create_batch, idempotency_key, payload.model_dump()["entries"])


@router.get("/recent")
def recent_batch():
    return run_capture(capture.recent_batch)


@router.get("/{batch_id}")
def read_batch(batch_id: UUID):
    return run_capture(capture.read_batch, batch_id)


@router.put("/{batch_id}/entries/{entry_id}/file")
def upload_file(batch_id: UUID, entry_id: UUID, image: Annotated[list[UploadFile], File(min_length=1, max_length=1)]):
    return run_capture(capture.upload_file, batch_id, entry_id, read_png(image[0]))


@router.post("/{batch_id}/entries/{entry_id}/commit")
def commit_entry(batch_id: UUID, entry_id: UUID, payload: EntryCommit):
    with _upload_errors():
        return run_capture(capture.commit_entry, batch_id, entry_id, payload.reservationId, payload.sha256)


@router.post("/{batch_id}/entries/{entry_id}/retry-text")
def retry_text(batch_id: UUID, entry_id: UUID):
    return run_capture(capture.retry_text, batch_id, entry_id)
