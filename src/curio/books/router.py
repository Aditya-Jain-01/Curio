import json

from fastapi import APIRouter

from curio.config import FIXTURES_DIR


router = APIRouter()
BOOKS_PATH = FIXTURES_DIR / "books.json"


@router.get("/books")
def find_books(author: str):
    books = json.loads(BOOKS_PATH.read_text(encoding="utf-8"))
    search_name = author.strip().casefold()
    return [book for book in books if (book.get("author") or "").casefold() == search_name]
