import math
import random
import re
from collections.abc import Sequence
from functools import cached_property

from .base import EMBEDDING_DIMS, ChatDelta, VisionResult, require_embedding_dims


class FakeAdapter:
    """Scriptable provider for offline tests without optional SDKs."""

    def __init__(self, chat_script: Sequence[ChatDelta] | None = None):
        self._chat_script = tuple(chat_script) if chat_script is not None else (ChatDelta("Fake reply."),)

    def caption(self, image_bytes: bytes, mime_type: str) -> VisionResult:
        return {"caption": f"Fake caption for {mime_type} ({len(image_bytes)} bytes)", "keywords": ["fixture"]}

    def embed(self, texts: list[str], dims: int = EMBEDDING_DIMS) -> list[list[float]]:
        require_embedding_dims(dims)
        embeddings = []
        for text in texts:
            rng = random.Random(text)
            values = [rng.uniform(-1, 1) for _ in range(dims)]
            norm = math.hypot(*values)
            embeddings.append([value / norm for value in values])
        return embeddings

    def rerank(self, query: str, docs: list[str]) -> list[float]:
        terms = set(re.findall(r"\w+", query.casefold()))
        if not terms:
            return [0.0 for _ in docs]
        return [len(terms.intersection(re.findall(r"\w+", doc.casefold()))) / len(terms) for doc in docs]

    def stream(self, messages, tools=()):
        yield from self._chat_script

    @cached_property
    def _chat_model(self):
        from langchain_core.language_models import BaseChatModel
        from langchain_core.messages import AIMessageChunk, message_chunk_to_message
        from langchain_core.outputs import ChatGeneration, ChatGenerationChunk, ChatResult

        script = self._chat_script

        class ScriptedChatModel(BaseChatModel):
            @property
            def _llm_type(self) -> str:
                return "curio-fake"

            def bind_tools(self, tools, **kwargs):
                return self.bind(tools=tools, **kwargs)

            def _stream(self, messages, stop=None, run_manager=None, **kwargs):
                for delta in script:
                    yield ChatGenerationChunk(message=AIMessageChunk(
                        content=delta.text, tool_call_chunks=list(delta.tool_call_chunks),
                    ))

            def _generate(self, messages, stop=None, run_manager=None, **kwargs):
                message = AIMessageChunk(content="")
                for chunk in self._stream(messages):
                    message += chunk.message
                return ChatResult(generations=[ChatGeneration(message=message_chunk_to_message(message))])

        return ScriptedChatModel()

    def get_chat_model(self):
        return self._chat_model
