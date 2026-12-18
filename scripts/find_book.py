import argparse
import json

from backend.config import FIXTURES_DIR, IMAGES_DIR


books_path = FIXTURES_DIR / "books.json"
BOOKS = json.loads(books_path.read_text(encoding="utf-8"))


def main() -> None:
    parser = argparse.ArgumentParser(description="Find saved book screenshots by author.")
    parser.add_argument("author", help="Full author name, for example 'James Dyson'")
    args = parser.parse_args()

    author = args.author.strip().casefold()
    matches = [book for book in BOOKS if book["author"].casefold() == author]
    if not matches:
        print(f"No books found for {args.author!r}.")
        return

    for book in matches:
        print(f"{book['title']} by {book['author']}")
        print(IMAGES_DIR / book["image"])


if __name__ == "__main__":
    main()
