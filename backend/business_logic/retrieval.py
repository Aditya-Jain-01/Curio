import json
import math
import re
from base64 import urlsafe_b64decode, urlsafe_b64encode
from collections.abc import Sequence
from datetime import datetime
from uuid import UUID

from backend.business_logic.ai_providers import get_embedding_provider, get_rerank_provider
from backend.business_logic.ai_providers.base import EMBEDDING_DIMS, validated_embeddings
from backend.business_logic.stages.embed import format_vector
from backend.config import ai_setting
from backend.data_access import retrieval_repository
from backend.data_access.retrieval_repository import SearchFilters


_QUOTED_RE = re.compile(r'"([^"]+)"')
DEFAULT_RERANK_CANDIDATES = 30
DEFAULT_RERANK_THRESHOLD = 0.3
RRF_K = 60


def parse_query(raw_query: str) -> tuple[list[str], str]:
    text = (raw_query or "").strip()
    phrases = [match.strip() for match in _QUOTED_RE.findall(text) if match.strip()]
    remainder = _QUOTED_RE.sub(" ", text)
    remainder = " ".join(remainder.split())
    return phrases, remainder


def rgb_distance(rgb_a: Sequence[float], rgb_b: Sequence[float]) -> float:
    return math.sqrt(sum((float(a) - float(b)) ** 2 for a, b in zip(rgb_a, rgb_b, strict=True)))


def encode_cursor(created_at: datetime, item_id: str | UUID) -> str:
    item_hex = item_id.hex if isinstance(item_id, UUID) else UUID(str(item_id)).hex
    payload = json.dumps([created_at.isoformat(), item_hex]).encode("utf-8")
    return urlsafe_b64encode(payload).decode("ascii")


def decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        raw_ts, raw_id = json.loads(urlsafe_b64decode(cursor.encode("ascii")).decode("utf-8"))
        return datetime.fromisoformat(raw_ts), UUID(raw_id)
    except (ValueError, TypeError, AttributeError) as error:
        raise ValueError("Invalid cursor") from error


def _build_filters(params: dict, extra_phrases: Sequence[str] = ()) -> SearchFilters:
    raw_folders = [*(params.get("parentIds") or ()), *(params.get("ancestorIds") or ())]
    folder_ids = tuple(
        folder if isinstance(folder, UUID) else UUID(str(folder))
        for folder in dict.fromkeys(raw_folders)
    )
    phrases = tuple(dict.fromkeys(phrase for phrase in extra_phrases if phrase.strip()))
    color = params.get("color")
    color_tuple = tuple(int(c) for c in color) if color is not None else None
    return SearchFilters(
        kinds=tuple(params.get("kinds") or ()),
        folder_ids=folder_ids,
        tags=tuple(params.get("tagIds") or ()),
        created_after=params.get("createdAfter"),
        created_before=params.get("createdBefore"),
        color=color_tuple,
        color_distance=float(params.get("colorDistance", 60.0)),
        quoted_phrases=phrases,
        category=params.get("category") or "",
        item_ids=tuple(params.get("_item_ids") or ()),
    )


def _thumbnails_for(item_id_hex: str, position: int, thumbnails: dict | None, kind: str) -> dict:
    if kind != "image":
        return {}
    base = f"/saved-items/{item_id_hex}/images/{position}"
    urls = {"original": base}
    if isinstance(thumbnails, dict):
        for tier in ("sm", "md"):
            if thumbnails.get(tier):
                urls[tier] = f"{base}?tier={tier}"
    return urls


def reciprocal_rank_fusion(ranked_lists: Sequence[Sequence[dict]], k: int = RRF_K) -> dict[str, dict]:
    fused: dict[str, dict] = {}
    for results in ranked_lists:
        seen_in_list: set[str] = set()
        rank = 0
        for row in results:
            item_id = row["item_id"]
            if isinstance(item_id, UUID):
                item_id = item_id.hex
            entry = fused.get(item_id)
            if entry is None:
                entry = {
                    "item_id": item_id,
                    "kind": row["kind"],
                    "title": row.get("title"),
                    "media_type": row.get("media_type"),
                    "category": row.get("category"),
                    "created_at": row["created_at"],
                    "asset_position": row.get("asset_position", 0),
                    "thumbnails": row.get("thumbnails"),
                    "rrf_score": 0.0,
                    "chunks": {},
                }
                fused[item_id] = entry

            seg_key = str(row["segment_id"])
            existing_chunk = entry["chunks"].get(seg_key)
            if existing_chunk is None or float(row["score"]) > float(existing_chunk["score"]):
                entry["chunks"][seg_key] = row

            if item_id not in seen_in_list:
                seen_in_list.add(item_id)
                rank += 1
                entry["rrf_score"] += 1.0 / (k + rank)

    return fused


def _format_hit(entry: dict, score: float) -> dict:
    ordered_chunks = sorted(
        entry["chunks"].values(),
        key=lambda chunk: float(chunk["score"]),
        reverse=True,
    )
    top_chunk = ordered_chunks[0]
    item_id = entry["item_id"]
    position = top_chunk.get("asset_position", entry.get("asset_position", 0))
    return {
        "itemId": item_id,
        "kind": entry["kind"],
        "title": entry.get("title"),
        "mediaType": entry.get("media_type"),
        "category": entry.get("category"),
        "score": round(float(score), 6),
        "matchReason": top_chunk["source_kind"],
        "thumbnails": _thumbnails_for(item_id, position, top_chunk.get("thumbnails", entry.get("thumbnails")), entry["kind"]),
        "chunks": [
            {
                "segmentId": str(chunk["segment_id"]),
                "sourceKind": chunk["source_kind"],
                "text": chunk["raw_text"],
                "boundingBox": chunk.get("bounding_box"),
                "pageNumber": chunk.get("page_number"),
                "timeStart": chunk.get("time_start"),
                "timeEnd": chunk.get("time_end"),
                "score": round(float(chunk["score"]), 6),
            }
            for chunk in ordered_chunks[:5]
        ],
    }


def search(
    params: dict,
    *,
    repository=retrieval_repository,
    embedding_provider=None,
    rerank_provider=None,
) -> dict:
    raw_queries = [q.strip() for q in (params.get("queries") or ()) if q and q.strip()]
    single_query = (params.get("query") or "").strip()
    if not raw_queries:
        if not single_query:
            raise ValueError("Provide a search query")
        raw_queries = [single_query]

    phrases: list[str] = []
    search_terms: list[str] = []
    for raw in raw_queries:
        found_phrases, remainder = parse_query(raw)
        phrases.extend(found_phrases)
        term = remainder or " ".join(found_phrases)
        if term:
            search_terms.append(term)

    if not search_terms:
        raise ValueError("Provide a search query")

    filters = _build_filters(params, extra_phrases=phrases)
    rerank_limit = int(params.get("rerankCandidates", DEFAULT_RERANK_CANDIDATES))
    candidate_limit = max(rerank_limit, 50)
    threshold = params.get("precision")
    if threshold is None:
        threshold = params.get("rerankThreshold", DEFAULT_RERANK_THRESHOLD)
    threshold = float(threshold)
    page_limit = int(params.get("limit", 20))

    cursor_offset = 0
    if params.get("cursor"):
        try:
            cursor_offset = int(urlsafe_b64decode(params["cursor"].encode("ascii")).decode("ascii"))
            if cursor_offset < 0:
                raise ValueError
        except (ValueError, TypeError, AttributeError) as error:
            raise ValueError("Invalid cursor") from error

    embedder = embedding_provider
    if embedder is None and ai_setting("CURIO_EMBEDDING_PROVIDER"):
        embedder = get_embedding_provider()

    ranked_lists: list[Sequence[dict]] = []
    for term in search_terms:
        ranked_lists.append(repository.lexical_candidates(filters, term, limit=candidate_limit))
        if embedder is not None:
            raw_vectors = embedder.embed([term], dims=EMBEDDING_DIMS)
            vector = validated_embeddings(raw_vectors, 1)[0]
            ranked_lists.append(repository.vector_candidates(filters, format_vector(vector), limit=candidate_limit))

    fused = reciprocal_rank_fusion(ranked_lists)
    if not fused:
        return {"total": 0, "hasMore": False, "nextCursor": None, "hits": []}

    ordered = sorted(
        fused.values(),
        key=lambda entry: (entry["rrf_score"], entry["created_at"], entry["item_id"]),
        reverse=True,
    )[:rerank_limit]

    reranker = rerank_provider
    if reranker is None and ai_setting("CURIO_RERANK_PROVIDER"):
        reranker = get_rerank_provider()

    if reranker is not None:
        primary_query = search_terms[0]
        docs = [
            " ".join(
                chunk["raw_text"]
                for chunk in sorted(entry["chunks"].values(), key=lambda c: float(c["score"]), reverse=True)[:3]
            )
            for entry in ordered
        ]
        scores = [float(score) for score in reranker.rerank(primary_query, docs)]
    else:
        max_rrf = max(entry["rrf_score"] for entry in ordered)
        scores = [(entry["rrf_score"] / max_rrf) if max_rrf > 0 else 0.0 for entry in ordered]

    scored = [
        (entry, score)
        for entry, score in zip(ordered, scores, strict=True)
        if score >= threshold
    ]
    scored.sort(key=lambda pair: (pair[1], pair[0]["created_at"], pair[0]["item_id"]), reverse=True)

    total = len(scored)
    page = scored[cursor_offset:cursor_offset + page_limit]
    has_more = cursor_offset + page_limit < total
    next_cursor = (
        urlsafe_b64encode(str(cursor_offset + page_limit).encode("ascii")).decode("ascii")
        if has_more
        else None
    )
    return {
        "total": total,
        "hasMore": has_more,
        "nextCursor": next_cursor,
        "hits": [_format_hit(entry, score) for entry, score in page],
    }


def filter_resources(params: dict, *, repository=retrieval_repository) -> dict:
    filters = _build_filters(params)
    decoded_cursor = decode_cursor(params["cursor"]) if params.get("cursor") else None
    limit = int(params.get("limit", 20))
    rows = repository.filter_resources(filters, decoded_cursor, limit=limit + 1)
    has_more = len(rows) > limit
    items = rows[:limit]
    next_cursor = None
    if has_more and items:
        last = items[-1]
        next_cursor = encode_cursor(last["created_at"], last["saved_item_id"])
    return {"items": items, "hasMore": has_more, "nextCursor": next_cursor}
