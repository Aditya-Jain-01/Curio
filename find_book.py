import argparse
from pathlib import Path
import json


books_path = Path(__file__).with_name("books.json")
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

    image_folder = Path(__file__).resolve().with_name("images")
    for book in matches:
        print(f"{book['title']} by {book['author']}")
        print(image_folder / book["image"])


if __name__ == "__main__":
    main()
