from uuid import UUID

from backend.business_logic.saved_items import DatabaseRequiredError
from backend.data_access import book_repository, database


def _require_database() -> None:
    if not database.is_configured():
        raise DatabaseRequiredError("Database required for book records")


def find_books(author: str) -> list[dict]:
    search_name = author.strip().casefold()
    return [
        book
        for book in book_repository.list_books()
        if (book.get("author") or "").casefold() == search_name
    ]


def list_book_records() -> list[dict]:
    _require_database()
    return book_repository.list_book_records()


def create_book_record(title: str, author: str | None) -> dict:
    _require_database()
    return {**book_repository.create_book_record(title, author), "sources": []}


def get_book_record(book_id: UUID) -> dict | None:
    _require_database()
    book = book_repository.get_book_record(book_id)
    if book is None:
        return None
    for source in book["sources"]:
        source["image_url"] = f"/saved-items/{source['saved_item_id']}/images/{source['position']}"
    return book


def link_book_source(book_id: UUID, saved_item_id: UUID, position: int) -> bool:
    _require_database()
    return book_repository.link_book_source(book_id, saved_item_id, position)


def update_book_record(book_id: UUID, title: str, author: str | None) -> dict | None:
    _require_database()
    return book_repository.update_book_record(book_id, title, author)


def unlink_book_source(book_id: UUID, saved_item_id: UUID, position: int) -> None:
    _require_database()
    book_repository.unlink_book_source(book_id, saved_item_id, position)
