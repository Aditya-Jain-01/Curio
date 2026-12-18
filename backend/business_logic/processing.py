from uuid import UUID

from backend.business_logic import author_extraction, ocr, saved_items
from backend.data_access import database


def process_saved_image(saved_item_id: UUID, position: int) -> list[dict]:
    if not database.is_configured():
        raise saved_items.DatabaseRequiredError("Database required for image processing")

    ocr.process_image(saved_item_id, position)
    author_extraction.extract_author(saved_item_id, position)
    extractions = saved_items.list_extractions(saved_item_id)
    if extractions is None:
        raise ocr.SavedImageNotFoundError("Saved item not found")
    return [mention for mention in extractions if mention["position"] == position]
