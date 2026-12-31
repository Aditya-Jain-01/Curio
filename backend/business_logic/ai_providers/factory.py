from functools import lru_cache
from urllib.parse import urlsplit

from backend.config import ai_setting

from .base import EMBEDDING_DIMS, ChatProvider, EmbeddingProvider, ProviderConfigurationError, RerankProvider, VisionProvider
from .compatible import OpenAICompatibleAdapter
from .fake import FakeAdapter
from .fastembed_local import DEFAULT_EMBEDDING_MODEL, DEFAULT_RERANK_MODEL, FastEmbedAdapter
from .native import NativeChatAdapter
from .provider_adapters import GeminiAdapter, GroqAdapter, OllamaAdapter


@lru_cache(maxsize=16)
def _adapter(adapter_type, *settings):
    return adapter_type(*settings)


def _required_setting(name, fallback=""):
    value = ai_setting(name, fallback)
    if not value:
        raise ProviderConfigurationError(f"Set {name} to use the selected AI provider")
    return value


def _select(capability, providers):
    name = f"CURIO_{capability.upper()}_PROVIDER"
    provider = ai_setting(name).lower()
    if provider == "fake":
        return _adapter(FakeAdapter)
    if provider not in providers:
        choices = ", ".join((*providers, "fake"))
        raise ProviderConfigurationError(f"Set {name} to one of: {choices}")
    return providers[provider]()


def _gemini(capability):
    model = _required_setting(f"CURIO_GEMINI_{capability.upper()}_MODEL")
    key = _required_setting("GOOGLE_API_KEY", ai_setting("GEMINI_API_KEY"))
    return _adapter(GeminiAdapter, model, key)


def _ollama(capability):
    fallback_model = ai_setting("CURIO_OLLAMA_MODEL") if capability == "chat" else ""
    model = _required_setting(f"CURIO_OLLAMA_{capability.upper()}_MODEL", fallback_model)
    return _adapter(OllamaAdapter, model, ai_setting("CURIO_OLLAMA_URL", "http://127.0.0.1:11434"))


def _groq():
    return _adapter(GroqAdapter, _required_setting("CURIO_GROQ_CHAT_MODEL"), _required_setting("GROQ_API_KEY"))


def _fastembed():
    return _adapter(
        FastEmbedAdapter,
        ai_setting("CURIO_FASTEMBED_MODEL", DEFAULT_EMBEDDING_MODEL),
        ai_setting("CURIO_FASTEMBED_RERANK_MODEL", DEFAULT_RERANK_MODEL),
    )


def _compatible_base_url():
    value = _required_setting("CURIO_LLM_BASE_URL")
    try:
        endpoint = urlsplit(value)
        if (
            endpoint.scheme in {"http", "https"} and endpoint.hostname and endpoint.port != 0
            and endpoint.username is None and not endpoint.query and not endpoint.fragment
            and not any(char.isspace() for char in value)
        ):
            return value.rstrip("/")
    except ValueError:
        pass
    raise ProviderConfigurationError("Set CURIO_LLM_BASE_URL to an HTTP(S) API base URL")


def _compatible(capability):
    model_setting = {
        "chat": "CURIO_LLM_MODEL",
        "vision": "CURIO_LLM_VISION_MODEL",
        "embedding": "CURIO_LLM_EMBEDDING_MODEL",
    }[capability]
    model = _required_setting(model_setting)
    base_url = _compatible_base_url()
    api_key = _required_setting("CURIO_LLM_API_KEY")
    dimensions = None
    if capability == "embedding":
        configured_dims = ai_setting("CURIO_LLM_EMBEDDING_DIMENSIONS")
        if configured_dims and configured_dims != str(EMBEDDING_DIMS):
            raise ProviderConfigurationError(f"Leave CURIO_LLM_EMBEDDING_DIMENSIONS unset or set it to {EMBEDDING_DIMS}")
        if configured_dims:
            dimensions = EMBEDDING_DIMS
    return _adapter(OpenAICompatibleAdapter, model, base_url, api_key, dimensions)


def _native(capability):
    prefix = f"CURIO_{capability.upper()}"
    provider = _required_setting(f"{prefix}_MODEL_PROVIDER")
    model = _required_setting(f"{prefix}_MODEL")
    return _adapter(NativeChatAdapter, provider, model)


def get_vision_provider() -> VisionProvider:
    return _select("vision", {
        "gemini": lambda: _gemini("vision"),
        "ollama": lambda: _ollama("vision"),
        "openai-compatible": lambda: _compatible("vision"),
        "langchain": lambda: _native("vision"),
    })


def get_embedding_provider() -> EmbeddingProvider:
    return _select("embedding", {
        "gemini": lambda: _gemini("embedding"),
        "ollama": lambda: _ollama("embedding"),
        "fastembed": _fastembed,
        "openai-compatible": lambda: _compatible("embedding"),
    })


def get_chat_provider() -> ChatProvider:
    return _select("chat", {
        "gemini": lambda: _gemini("chat"),
        "ollama": lambda: _ollama("chat"),
        "groq": _groq,
        "openai-compatible": lambda: _compatible("chat"),
        "langchain": lambda: _native("chat"),
    })


def get_rerank_provider() -> RerankProvider:
    return _select("rerank", {"fastembed": _fastembed})
