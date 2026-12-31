import math
from functools import cached_property

from .base import EMBEDDING_DIMS, require_embedding_dims, validated_embeddings


DEFAULT_EMBEDDING_MODEL = "jinaai/jina-embeddings-v2-small-en"
DEFAULT_RERANK_MODEL = "BAAI/bge-reranker-base"


class FastEmbedAdapter:
    def __init__(self, model: str = DEFAULT_EMBEDDING_MODEL, rerank_model: str = DEFAULT_RERANK_MODEL):
        self._model = model
        self._rerank_model = rerank_model

    @cached_property
    def _embedding(self):
        from fastembed import TextEmbedding

        return TextEmbedding(model_name=self._model)

    @cached_property
    def _reranker(self):
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        return TextCrossEncoder(model_name=self._rerank_model)

    def embed(self, texts: list[str], dims: int = EMBEDDING_DIMS) -> list[list[float]]:
        require_embedding_dims(dims)
        if not texts:
            return []
        return validated_embeddings(self._embedding.embed(texts), len(texts))

    def rerank(self, query: str, docs: list[str]) -> list[float]:
        if not docs:
            return []
        logits = [float(score) for score in self._reranker.rerank(query, docs)]
        if len(logits) != len(docs) or not all(math.isfinite(logit) for logit in logits):
            raise ValueError("Reranker must return one finite score per document")
        return [1 / (1 + math.exp(-max(-700.0, logit))) for logit in logits]
