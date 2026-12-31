from functools import cached_property

from .base import (
    EMBEDDING_DIMS, LangChainChatAdapter, VisionResult, caption_image,
    require_embedding_dims, validated_embeddings,
)


class GeminiAdapter(LangChainChatAdapter):
    def __init__(self, model: str, api_key: str):
        self._model = model
        self._api_key = api_key

    @cached_property
    def _chat_model(self):
        from langchain_google_genai import ChatGoogleGenerativeAI

        return ChatGoogleGenerativeAI(model=self._model, google_api_key=self._api_key)

    @cached_property
    def _embedding_model(self):
        from langchain_google_genai import GoogleGenerativeAIEmbeddings

        return GoogleGenerativeAIEmbeddings(
            model=self._model, google_api_key=self._api_key, output_dimensionality=EMBEDDING_DIMS,
        )

    def get_chat_model(self):
        return self._chat_model

    def caption(self, image_bytes: bytes, mime_type: str) -> VisionResult:
        return caption_image(self.get_chat_model(), image_bytes, mime_type)

    def embed(self, texts: list[str], dims: int = EMBEDDING_DIMS) -> list[list[float]]:
        require_embedding_dims(dims)
        if not texts:
            return []
        return validated_embeddings(self._embedding_model.embed_documents(texts), len(texts))


class GroqAdapter(LangChainChatAdapter):
    def __init__(self, model: str, api_key: str):
        self._model = model
        self._api_key = api_key

    @cached_property
    def _chat_model(self):
        from langchain_groq import ChatGroq

        return ChatGroq(model=self._model, api_key=self._api_key)

    def get_chat_model(self):
        return self._chat_model


class OllamaAdapter(LangChainChatAdapter):
    def __init__(self, model: str, base_url: str):
        self._model = model
        self._base_url = base_url

    @cached_property
    def _chat_model(self):
        from langchain_ollama import ChatOllama

        return ChatOllama(model=self._model, base_url=self._base_url)

    @cached_property
    def _embedding_model(self):
        from langchain_ollama import OllamaEmbeddings

        return OllamaEmbeddings(model=self._model, base_url=self._base_url, dimensions=EMBEDDING_DIMS)

    def get_chat_model(self):
        return self._chat_model

    def caption(self, image_bytes: bytes, mime_type: str) -> VisionResult:
        return caption_image(self.get_chat_model(), image_bytes, mime_type)

    def embed(self, texts: list[str], dims: int = EMBEDDING_DIMS) -> list[list[float]]:
        require_embedding_dims(dims)
        if not texts:
            return []
        return validated_embeddings(self._embedding_model.embed_documents(texts), len(texts))
