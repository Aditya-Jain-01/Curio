import re
from uuid import UUID

from backend.data_access import database


NAME_PART = r"(?:[A-Z]\.|[A-Z][A-Za-z]+(?:[-'][A-Z][A-Za-z]+)*)"
SPACED_BYLINE = re.compile(rf"(?i:by)\s+({NAME_PART}(?:\s+{NAME_PART})+)")
COMPACT_BYLINE = re.compile(r"(?i:by)\s*([A-Z]{2,})([A-Z]\.)([A-Z]{2,})")


def _author_from_byline(text: str) -> str | None:
    text = text.strip()
    if match := SPACED_BYLINE.fullmatch(text):
        parts = match.group(1).split()
    elif match := COMPACT_BYLINE.fullmatch(text):
        parts = match.groups()
    else:
        return None

    return " ".join(part.title() if part.isupper() else part for part in parts)


def extract_author(saved_item_id: UUID, position: int) -> str | None:
    asset = database.get_asset_for_ocr(saved_item_id, position)
    if asset is None:
        raise ValueError("No database-backed image at that saved-item ID and position")
    if asset["ocr_processed_at"] is None:
        raise ValueError("Process this image with OCR before extracting its author")

    candidates = {}
    for evidence in database.list_asset_evidence(asset["id"]):
        author = _author_from_byline(evidence["raw_text"])
        if author:
            candidates.setdefault(author.casefold(), (author, evidence["id"]))

    if len(candidates) != 1:
        return None
    author, evidence_id = next(iter(candidates.values()))
    return author if database.link_author_mention(asset["id"], evidence_id, author) else None
