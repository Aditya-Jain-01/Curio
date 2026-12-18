import argparse
import sys
from uuid import UUID

from backend.business_logic.ocr import process_image
from backend.data_access import database


def main() -> int:
    parser = argparse.ArgumentParser(description="Save OCR evidence for one image in a saved item.")
    parser.add_argument("saved_item_id", type=UUID)
    parser.add_argument("position", type=int, help="Zero-based image position")
    args = parser.parse_args()
    if args.position < 0:
        parser.error("position must be zero or greater")
    if not database.is_configured():
        parser.error("Set DATABASE_URL to process a saved image")

    try:
        count = process_image(args.saved_item_id, args.position)
    except Exception as error:
        print(f"Processing failed: {error}", file=sys.stderr)
        return 1
    if count is None:
        print("Image already processed.")
    else:
        print(f"Saved {count} OCR evidence region(s) for image at position {args.position}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
