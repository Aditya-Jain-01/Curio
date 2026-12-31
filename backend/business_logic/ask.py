import re
from uuid import UUID

from backend.business_logic.browse import local_items
from backend.data_access import ask_repository, database


_WORDS = re.compile(r"[^\W_]+")
_SENTENCES = re.compile(r"(?<=[.!?])\s+|\n+")
_COMMON = set("about and any are can came could did for from had have how its of our see tell that the their there "
              "these they this those up was were what when where which who will with would you your".split())


def _matches(terms, sources):
    for item in sources:
        passages = (passage for field in ("description", "note", "title")
                    for passage in _SENTENCES.split(item.get(field) or "") if passage)
        scored = ((len(terms.intersection(_WORDS.findall(text.lower()))), text) for text in passages)
        score, text = max(scored, default=(0, ""), key=lambda match: match[0])
        if score:
            title = item.get("title") or item.get("original_filename") or item.get("note") or item.get("url") or "Untitled item"
            yield score, {"saved_item_id": item["saved_item_id"], "title": title[:500], "text": text}


def _best(matches, initial=()):
    top = list(initial)
    for match in matches:
        top.append(match)
        top.sort(key=lambda result: -result[0])
        del top[3:]
    return top


def find_passages(question, category, attached_ids):
    terms = {word for word in _WORDS.findall(question.lower()) if len(word) > 1} - _COMMON
    if not terms:
        return []
    top = []
    if database.is_configured():
        with ask_repository.sources(category, attached_ids) as sources:
            top = _best(_matches(terms, sources))
    allowed_ids = set(attached_ids)
    local = (item for item in local_items()
             if (not category or item.get("category") == category)
             and (not allowed_ids or UUID(item["saved_item_id"]) in allowed_ids))
    return [match for _, match in _best(_matches(terms, local), top)]
