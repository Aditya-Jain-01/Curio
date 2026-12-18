from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, HTTPException, Path

from backend.business_logic import books, saved_items
from backend.controllers.schemas import BookRecordCreate, BookRecordResponse, BookRecordSummary


router = APIRouter()


@router.get("/books")
def find_books(author: str):
    return books.find_books(author)


@router.get("/book-records", response_model=list[BookRecordSummary])
def list_book_records():
    try:
        return books.list_book_records()
    except saved_items.DatabaseRequiredError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@router.post("/book-records", status_code=201, response_model=BookRecordResponse)
def create_book_record(record: BookRecordCreate):
    try:
        return books.create_book_record(record.title, record.author)
    except saved_items.DatabaseRequiredError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error


@router.get("/book-records/{book_id}", response_model=BookRecordResponse)
def get_book_record(book_id: UUID):
    try:
        book = books.get_book_record(book_id)
    except saved_items.DatabaseRequiredError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    if book is None:
        raise HTTPException(status_code=404, detail="Book record not found")
    return book


@router.put("/book-records/{book_id}/sources/{saved_item_id}/{position}", status_code=204)
def link_book_source(book_id: UUID, saved_item_id: UUID, position: Annotated[int, Path(ge=0)]):
    try:
        linked = books.link_book_source(book_id, saved_item_id, position)
    except saved_items.DatabaseRequiredError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    if not linked:
        raise HTTPException(status_code=404, detail="Book record or saved image not found")


@router.put("/book-records/{book_id}", response_model=BookRecordSummary)
def update_book_record(book_id: UUID, record: BookRecordCreate):
    try:
        updated = books.update_book_record(book_id, record.title, record.author)
    except saved_items.DatabaseRequiredError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
    if updated is None:
        raise HTTPException(status_code=404, detail="Book record not found")
    return updated


@router.delete("/book-records/{book_id}/sources/{saved_item_id}/{position}", status_code=204)
def unlink_book_source(book_id: UUID, saved_item_id: UUID, position: Annotated[int, Path(ge=0)]):
    try:
        books.unlink_book_source(book_id, saved_item_id, position)
    except saved_items.DatabaseRequiredError as error:
        raise HTTPException(status_code=503, detail=str(error)) from error
