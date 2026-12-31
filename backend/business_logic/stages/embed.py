from collections.abc import Sequence

from backend.business_logic.ai_providers import get_embedding_provider
from backend.business_logic.ai_providers.base import EMBEDDING_DIMS, validated_embeddings
from backend.config import ai_setting
from backend.data_access import database, enrichment_repository

from . import StageResult


EMBED_BATCH_SIZE = 32
MAX_SEGMENT_CHARS = 8000


def format_vector(values: Sequence[float]) -> str:
    return "[" + ",".join(f"{value:.8g}" for value in values) + "]"


def _segment_text(row: dict) -> str:
    text = (row["raw_text"] or "").replace("\x00", "").strip()
    if row["source_kind"] == "vision_caption" and row.get("keywords"):
        keywords = [word.replace("\x00", "").strip() for word in row["keywords"] if word and word.strip()]
        if keywords:
            text = f"{text}\nKeywords: {', '.join(keywords)}" if text else ", ".join(keywords)
    return text[:MAX_SEGMENT_CHARS]


def run(job):
    if not ai_setting("CURIO_EMBEDDING_PROVIDER"):
        return StageResult({"stage": "embed", "skipped": "provider_unconfigured"})

    item_id = job["saved_content_id"]
    item = database.get_item(item_id)
    if item is not None and (item.get("note") or "").strip():
        enrichment_repository.sync_note_evidence(item_id, item["note"])

    segments = enrichment_repository.list_unembedded_evidence(item_id)
    if not segments:
        return StageResult({"stage": "embed", "embedded": 0, "skipped": "no_text_segments"})

    provider = get_embedding_provider()
    updates = []
    for start in range(0, len(segments), EMBED_BATCH_SIZE):
        batch = segments[start:start + EMBED_BATCH_SIZE]
        texts = [_segment_text(row) for row in batch]
        raw_vectors = provider.embed(texts, dims=EMBEDDING_DIMS)
        vectors = validated_embeddings(raw_vectors, len(texts))
        updates.extend((format_vector(vector), row["id"]) for row, vector in zip(batch, vectors, strict=True))

    def persist(connection):
        enrichment_repository.store_segment_embeddings(connection, updates)

    return StageResult({
        "stage": "embed",
        "dims": EMBEDDING_DIMS,
        "embedded": len(updates),
        "segments": [str(segment_id) for _, segment_id in updates],
    }, persist)
