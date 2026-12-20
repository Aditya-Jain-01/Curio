import argparse
import sys
from uuid import UUID

from psycopg import Error as DatabaseError

from backend.business_logic.author_extraction import extract_author
from backend.data_access import database


def main() -> int:
    parser = argparse.ArgumentParser(description="Extract a book author from a saved image's OCR evidence.")
    parser.add_argument("saved_item_id", type=UUID)
    parser.add_argument("position", type=int, help="Zero-based image position")
    args = parser.parse_args()
    if args.position < 0:
        parser.error("position must be zero or greater")
    if not database.is_configured():
        parser.error("Set DATABASE_URL to extract an author")

    try:
        author = extract_author(args.saved_item_id, args.position)
    except (ValueError, OSError, DatabaseError) as error:
        print(f"Extraction failed: {error}", file=sys.stderr)
        return 1

    print(f"Saved author: {author}" if author else "No new author saved.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
