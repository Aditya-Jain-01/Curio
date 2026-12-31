from functools import cached_property

from .base import LangChainChatAdapter, ProviderConfigurationError, VisionResult, caption_image


class NativeChatAdapter(LangChainChatAdapter):
    def __init__(self, provider: str, model: str):
        self._provider = provider
        self._model = model

    @cached_property
    def _chat_model(self):
        try:
            from langchain.chat_models import init_chat_model
        except ImportError as error:
            raise ProviderConfigurationError("Install the ai-native extra to use a native LangChain provider") from error

        return init_chat_model(self._model, model_provider=self._provider)

    def get_chat_model(self):
        return self._chat_model

    def caption(self, image_bytes: bytes, mime_type: str) -> VisionResult:
        return caption_image(self.get_chat_model(), image_bytes, mime_type)
