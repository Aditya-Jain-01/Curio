"""Golden offline retrieval benchmark for T-F9-BE-2.

Run:
    python tests/eval_retrieval.py
"""

from datetime import UTC, datetime
import json
import math
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.business_logic import retrieval  # noqa: E402
from backend.business_logic.ai_providers.base import EMBEDDING_DIMS  # noqa: E402
from backend.business_logic.ai_providers.fake import FakeAdapter  # noqa: E402


_CONCEPTS = (
    ("valley", "contour", "diagram", "steep", "terrain", "ridge", "topography"),
    ("ocean", "tide", "coast", "harbor", "wave", "maritime"),
    ("invoice", "receipt", "tax", "total", "payment", "usd"),
    ("compiler", "parser", "lexer", "syntax", "ast", "token"),
)


class _SemanticTestEmbedder:
    """Deterministic 512-dim concept embedder for offline Recall@5 / MRR evaluation."""

    def embed(self, texts: list[str], dims: int = EMBEDDING_DIMS) -> list[list[float]]:
        vectors = []
        for text in texts:
            words = set(re.findall(r"\w+", text.casefold()))
            vec = [0.0] * dims
            for idx, group in enumerate(_CONCEPTS):
                vec[idx] = float(len(words.intersection(group)))
            vec[dims - 1] = 0.01  # keep vector nonzero
            norm = math.hypot(*vec)
            vectors.append([v / norm for v in vec])
        return vectors


def _cosine(vec_a: list[float], vec_b: list[float]) -> float:
    return sum(a * b for a, b in zip(vec_a, vec_b, strict=True))


class _InMemoryRepo:
    def __init__(self, docs: list[dict], embedder: _SemanticTestEmbedder):
        self.docs = docs
        vectors = embedder.embed([doc["text"] for doc in docs])
        for doc, vec in zip(docs, vectors, strict=True):
            doc["vector"] = vec

    def _matches_filters(self, doc: dict, filters) -> bool:
        if filters.kinds and doc["kind"] not in filters.kinds:
            return False
        if filters.color is not None:
            colors = doc.get("dominant_colors") or []
            if not any(retrieval.rgb_distance(c["rgb"], filters.color) <= filters.color_distance for c in colors):
                return False
        for phrase in filters.quoted_phrases:
            if phrase.casefold() not in doc["text"].casefold():
                return False
        return True

    def _to_row(self, doc: dict, score: float) -> dict:
        return {
            "item_id": doc["item_id"],
            "kind": doc["kind"],
            "created_at": doc["created_at"],
            "asset_position": 0,
            "thumbnails": {"sm": f"derived/{doc['item_id']}/sm.webp"} if doc["kind"] == "image" else None,
            "segment_id": doc["segment_id"],
            "source_kind": doc["source_kind"],
            "raw_text": doc["text"],
            "bounding_box": doc.get("bounding_box"),
            "page_number": None,
            "time_start": None,
            "time_end": None,
            "score": score,
        }

    def lexical_candidates(self, filters, query_text: str, limit: int = 50) -> list[dict]:
        terms = set(re.findall(r"\w+", query_text.casefold()))
        scored = []
        for doc in self.docs:
            if not self._matches_filters(doc, filters):
                continue
            overlap = len(terms.intersection(re.findall(r"\w+", doc["text"].casefold())))
            if overlap > 0:
                scored.append(self._to_row(doc, overlap / max(1, len(terms))))
        scored.sort(key=lambda row: row["score"], reverse=True)
        return scored[:limit]

    def vector_candidates(self, filters, vector_literal: str, limit: int = 50) -> list[dict]:
        query_vec = json.loads(vector_literal)
        scored = []
        for doc in self.docs:
            if not self._matches_filters(doc, filters):
                continue
            sim = _cosine(query_vec, doc["vector"])
            scored.append(self._to_row(doc, sim))
        scored.sort(key=lambda row: row["score"], reverse=True)
        return scored[:limit]


def main() -> int:
    ts = datetime(2026, 12, 31, tzinfo=UTC)
    corpus = [
        {
            "item_id": "item-valley",
            "segment_id": "seg-1",
            "kind": "image",
            "source_kind": "vision_caption",
            "text": "Steep valley diagram showing contour elevation lines along a ridge",
            "dominant_colors": [{"rgb": [40, 120, 60], "score": 0.7}],
            "capture_batch_id": "shared-batch-1",
            "created_at": ts,
        },
        {
            # Unrelated item intentionally placed in the SAME capture_batch as item-valley
            "item_id": "item-batch-unrelated",
            "segment_id": "seg-2",
            "kind": "image",
            "source_kind": "ocr",
            "text": "Monthly grocery receipt milk bread apples total 12.50 USD",
            "dominant_colors": [{"rgb": [240, 240, 240], "score": 0.9}],
            "capture_batch_id": "shared-batch-1",
            "created_at": ts,
        },
        {
            "item_id": "item-ocr-exact",
            "segment_id": "seg-3",
            "kind": "image",
            "source_kind": "ocr",
            "text": "Exam question: find VIOLET KESTREL 83917 on the coastal tide map",
            "bounding_box": [120, 48, 360, 88],
            "dominant_colors": [{"rgb": [30, 80, 190], "score": 0.8}],
            "capture_batch_id": "batch-2",
            "created_at": ts,
        },
        {
            "item_id": "item-compiler",
            "segment_id": "seg-4",
            "kind": "note",
            "source_kind": "note",
            "text": "Compiler design notes: lexer feeds token stream into AST parser",
            "capture_batch_id": "batch-3",
            "created_at": ts,
        },
        {
            "item_id": "item-red-poster",
            "segment_id": "seg-5",
            "kind": "image",
            "source_kind": "vision_caption",
            "text": "Crimson sunset over ocean harbor waves",
            "dominant_colors": [{"rgb": [220, 35, 35], "score": 0.85}],
            "capture_batch_id": "batch-4",
            "created_at": ts,
        },
    ]

    embedder = _SemanticTestEmbedder()
    reranker = FakeAdapter()
    repo = _InMemoryRepo(corpus, embedder)

    queries = [
        ({"query": "terrain topography ridge diagram"}, "item-valley"),
        ({"query": '"VIOLET KESTREL 83917"'}, "item-ocr-exact"),
        ({"query": "syntax parser ast"}, "item-compiler"),
        ({"query": "maritime ocean wave", "color": (215, 40, 40)}, "item-red-poster"),
    ]

    recall_hits = 0
    rr_sum = 0.0
    for params, expected_id in queries:
        res = retrieval.search(
            {**params, "rerankThreshold": 0.0},
            repository=repo,
            embedding_provider=embedder,
            rerank_provider=reranker,
        )
        ranked = [hit["itemId"] for hit in res["hits"]]
        if expected_id in ranked[:5]:
            recall_hits += 1
        if expected_id in ranked:
            rr_sum += 1.0 / (ranked.index(expected_id) + 1)

    recall_at_5 = recall_hits / len(queries)
    mrr = rr_sum / len(queries)

    exact_res = retrieval.search(
        {"query": '"VIOLET KESTREL 83917"', "rerankThreshold": 0.0},
        repository=repo,
        embedding_provider=embedder,
        rerank_provider=reranker,
    )
    exact_precision = 1.0 if [h["itemId"] for h in exact_res["hits"]] == ["item-ocr-exact"] else 0.0

    color_res = retrieval.search(
        {"query": "ocean", "color": (220, 35, 35), "colorDistance": 20.0, "rerankThreshold": 0.0},
        repository=repo,
        embedding_provider=embedder,
        rerank_provider=reranker,
    )
    color_accuracy = 1.0 if [h["itemId"] for h in color_res["hits"]] == ["item-red-poster"] else 0.0

    batch_res = retrieval.search(
        {"query": "steep valley contour diagram", "rerankThreshold": 0.3},
        repository=repo,
        embedding_provider=embedder,
        rerank_provider=reranker,
    )
    unrelated_scores = [h["score"] for h in batch_res["hits"] if h["itemId"] == "item-batch-unrelated"]
    batch_leakage_boost = max(unrelated_scores, default=0.0)

    print(f"Recall@5={recall_at_5:.3f}")
    print(f"MRR={mrr:.3f}")
    print(f"EXACT_PHRASE_PRECISION={exact_precision:.3f}")
    print(f"RGB_COLOR_ACCURACY={color_accuracy:.3f}")
    print(f"BATCH_LEAKAGE_BOOST={batch_leakage_boost:.1f}")

    assert recall_at_5 >= 0.9, f"Recall@5 too low: {recall_at_5}"
    assert mrr >= 0.8, f"MRR too low: {mrr}"
    assert exact_precision == 1.0, f"Exact phrase precision failed: {exact_precision}"
    assert color_accuracy == 1.0, f"RGB color accuracy failed: {color_accuracy}"
    assert batch_leakage_boost == 0.0, f"Upload-batch leakage detected: {batch_leakage_boost}"
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
