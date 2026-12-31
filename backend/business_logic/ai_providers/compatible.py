from functools import cached_property

from .base import (
    EMBEDDING_DIMS, LangChainChatAdapter, ProviderConfigurationError, VisionResult, caption_image,
    require_embedding_dims, validated_embeddings,
)


class OpenAICompatibleAdapter(LangChainChatAdapter):
    def __init__(self, model: str, base_url: str, api_key: str, dimensions: int | None = None):
        self._model = model
        self._base_url = base_url
        self._api_key = api_key
        self._dimensions = dimensions

    @cached_property
    def _chat_model(self):
        try:
            from langchain_openai import ChatOpenAI
        except ImportError as error:
            raise ProviderConfigurationError("Install the ai-compatible extra to use an OpenAI-compatible endpoint") from error

        return ChatOpenAI(
            model=self._model, base_url=self._base_url, api_key=self._api_key,
            use_responses_api=False,
        )

    @cached_property
    def _embedding_model(self):
        try:
            from langchain_openai import OpenAIEmbeddings
        except ImportError as error:
            raise ProviderConfigurationError("Install the ai-compatible extra to use an OpenAI-compatible endpoint") from error

        return OpenAIEmbeddings(
            model=self._model, base_url=self._base_url, api_key=self._api_key,
            dimensions=self._dimensions, check_embedding_ctx_length=False,
            model_kwargs={"encoding_format": "float"},
        )

    def get_chat_model(self):
        return self._chat_model

    def caption(self, image_bytes: bytes, mime_type: str) -> VisionResult:
        return caption_image(self.get_chat_model(), image_bytes, mime_type, method="function_calling")

    def embed(self, texts: list[str], dims: int = EMBEDDING_DIMS) -> list[list[float]]:
        require_embedding_dims(dims)
        if not texts:
            return []
        return validated_embeddings(self._embedding_model.embed_documents(texts), len(texts))
