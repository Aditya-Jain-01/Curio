import json
from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import datetime
from uuid import UUID

from backend.media_types import detect_media_type
from backend.data_access import browse_repository, database, local_storage


def _decode_cursor(cursor, scope):
    if cursor is None:
        return None
    try:
        previous_scope, key, item_id = json.loads(urlsafe_b64decode(cursor))
        if previous_scope != scope or not isinstance(key, str) or len(key) > 1500 or "\x00" in key:
            raise ValueError
        if key and scope[-1] != "title" and datetime.fromisoformat(key).isoformat(timespec="microseconds") != key:
            raise ValueError
        return key, UUID(item_id)
    except (ValueError, TypeError, AttributeError) as error:
        raise ValueError("Invalid browse cursor") from error


def local_items():
    items = local_storage.list_metadata()
    ids = browse_repository.existing_ids([UUID(item["saved_item_id"]) for item in items]) if items and database.is_configured() else set()
    return [item for item in items if UUID(item["saved_item_id"]) not in ids]


def _local_matches(item, query, category, tag, media_type, review_tags, metadata_only):
    if review_tags or (media_type and detect_media_type(item.get("kind", "image"), item.get("url")) != media_type):
        return False
    label = (item.get("category") or "").casefold()
    if category and label != ("" if category == "inbox" and not metadata_only else category.casefold()):
        return False
    tags = item.get("tags", [])
    if tag and not any(" ".join(value.split()).casefold() == tag.casefold() for value in tags):
        return False
    values = [item.get(field) for field in ("title", "note", "description", "category", "url", "original_filename")]
    if not metadata_only:
        values.extend(image["original_filename"] for image in item.get("images", []))
    return not query or any(query.casefold() in (value or "").casefold() for value in values + tags)


def list_page(*, query, category, tag, media_type, folder_id, review_tags, sort, cursor, limit, metadata_only=False):
    query, category, tag = (query or "").strip(), (category or "").strip().lower(), " ".join((tag or "").split())
    if any("\x00" in value for value in (query, category, tag)):
        raise ValueError("Browse filters cannot include null characters")
    scope = [query, category, tag, media_type, str(folder_id) if folder_id else None, review_tags, sort]
    if metadata_only:
        scope.insert(-1, True)
    after = _decode_cursor(cursor, scope)
    rows = browse_repository.list_page(
        query=query, category=category, tag=tag, media_type=media_type, folder_id=folder_id,
        review_tags=review_tags, sort=sort, after=after, limit=limit + 1, metadata_only=metadata_only,
    ) if database.is_configured() else []
    newest = sort == "newest"
    for item in local_items() if folder_id is None else []:
        if _local_matches(item, query, category, tag, media_type, review_tags, metadata_only):
            title = next((item.get(field) for field in ("title", "original_filename", "note", "url") if item.get(field)), "Untitled item")
            key = title[:500].lower() if sort == "title" else ""
            position = (key, UUID(item["saved_item_id"]))
            if after is None or (position < after if newest else position > after):
                rows.append({**item, "key": key})
    rows.sort(key=lambda item: (item["key"], item["saved_item_id"]), reverse=newest)
    items = rows[:limit]
    next_cursor = None
    if len(rows) > limit:
        last = items[-1]
        next_cursor = urlsafe_b64encode(json.dumps([scope, last["key"], last["saved_item_id"]], ensure_ascii=False).encode()).decode()
    return {"items": items, "next_cursor": next_cursor}


def facets():
    data = browse_repository.facets() if database.is_configured() else {"tags": [], "categories": [], "inbox_count": 0}
    local = local_items()
    data["inbox_count"] += sum(not item.get("category") for item in local)
    data["categories"] = sorted(set(data["categories"]) | {item["category"] for item in local if item.get("category")})
    tags = [*data["tags"], *(label for item in local for label in item.get("tags", []))]
    data["tags"] = list({label.lower(): label for label in sorted(tags, reverse=True)}.values())
    return data
