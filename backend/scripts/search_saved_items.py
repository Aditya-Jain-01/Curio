import argparse

from backend.business_logic.saved_items import list_items


def main() -> None:
    parser = argparse.ArgumentParser(description="Search saved items and their evidence.")
    parser.add_argument("query", help="Text to find in saved items")
    parser.add_argument("--category")
    parser.add_argument("--tag")
    args = parser.parse_args()

    for item in list_items(args.query, category=args.category, tag=args.tag):
        title = item.get("title") or item.get("original_filename") or item.get("url") or "Untitled item"
        print(f"{item['saved_item_id']}  {title}")
        ocr_match = item.get("ocr_match")
        evidence = ocr_match["raw_text"] if ocr_match else item.get("linked_match")
        if evidence:
            print(f"  {evidence}")


if __name__ == "__main__":
    main()
