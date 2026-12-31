import asyncio
import math
import os
import sys
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from backend.business_logic.ai_providers import (
    get_chat_provider, get_embedding_provider, get_rerank_provider, get_vision_provider,
)
from backend.business_logic.ai_providers import telemetry
from backend.business_logic.ai_providers.base import ChatDelta, ProviderConfigurationError, validated_embeddings
from backend.business_logic.ai_providers.compatible import OpenAICompatibleAdapter
from backend.business_logic.ai_providers.fake import FakeAdapter
from backend.business_logic.ai_providers.fastembed_local import FastEmbedAdapter
from backend.business_logic.ai_providers.native import NativeChatAdapter
from backend.business_logic.ai_providers.provider_adapters import GeminiAdapter, GroqAdapter, OllamaAdapter
from backend.observability import trace_id


_PROVIDER_SETTINGS = {
    "CURIO_VISION_PROVIDER": "",
    "CURIO_CHAT_PROVIDER": "",
    "CURIO_EMBEDDING_PROVIDER": "",
    "CURIO_RERANK_PROVIDER": "",
}
_LANGFUSE_SETTINGS = {"LANGFUSE_PUBLIC_KEY": "", "LANGFUSE_SECRET_KEY": "", "LANGFUSE_TRACING_ENABLED": ""}


class ProviderFactoryTest(TestCase):
    def test_all_capabilities_can_use_the_offline_fake(self):
        with patch.dict(os.environ, dict.fromkeys(_PROVIDER_SETTINGS, " Fake ")):
            providers = [get_vision_provider(), get_chat_provider(), get_embedding_provider(), get_rerank_provider()]
        for provider in providers:
            self.assertIsInstance(provider, FakeAdapter)

    def test_missing_or_unsupported_selection_explains_configuration(self):
        with patch.dict(os.environ, _PROVIDER_SETTINGS):
            with self.assertRaisesRegex(ProviderConfigurationError, "CURIO_CHAT_PROVIDER"):
                get_chat_provider()
        with patch.dict(os.environ, {"CURIO_VISION_PROVIDER": "groq"}):
            with self.assertRaisesRegex(ProviderConfigurationError, "CURIO_VISION_PROVIDER"):
                get_vision_provider()

    def test_real_adapters_are_selected_without_importing_the_sdk(self):
        settings = {
            "CURIO_VISION_PROVIDER": "gemini", "CURIO_GEMINI_VISION_MODEL": "vision-test",
            "GEMINI_API_KEY": "placeholder", "GOOGLE_API_KEY": "",
            "CURIO_CHAT_PROVIDER": "groq", "CURIO_GROQ_CHAT_MODEL": "chat-test", "GROQ_API_KEY": "placeholder",
            "CURIO_EMBEDDING_PROVIDER": "ollama", "CURIO_OLLAMA_EMBEDDING_MODEL": "embed-test",
            "CURIO_RERANK_PROVIDER": "fastembed",
        }
        blocked = dict.fromkeys(("langchain_google_genai", "langchain_groq", "langchain_ollama", "fastembed"))
        with patch.dict(os.environ, settings), patch.dict(sys.modules, blocked):
            self.assertIsInstance(get_vision_provider(), GeminiAdapter)
            self.assertIsInstance(get_chat_provider(), GroqAdapter)
            self.assertIsInstance(get_embedding_provider(), OllamaAdapter)
            self.assertIsInstance(get_rerank_provider(), FastEmbedAdapter)
            self.assertIs(get_rerank_provider(), get_rerank_provider())

    def test_openai_compatible_configuration_uses_explicit_endpoint_and_models(self):
        settings = {
            "CURIO_CHAT_PROVIDER": "openai-compatible",
            "CURIO_EMBEDDING_PROVIDER": "openai-compatible",
            "CURIO_LLM_BASE_URL": "https://gateway.example/v1/",
            "CURIO_LLM_API_KEY": "test-gateway-key",
            "CURIO_LLM_MODEL": "vendor/chat-model",
            "CURIO_LLM_EMBEDDING_MODEL": "vendor/embed-model",
            "CURIO_LLM_EMBEDDING_DIMENSIONS": "512",
            "GOOGLE_API_KEY": "",
            "GEMINI_API_KEY": "",
        }
        sdk = SimpleNamespace(ChatOpenAI=Mock(), OpenAIEmbeddings=Mock())
        sdk.OpenAIEmbeddings.return_value.embed_documents.return_value = [[1.0] * 512]
        with patch.dict(os.environ, settings), patch.dict(sys.modules, {"langchain_openai": sdk}):
            chat = get_chat_provider()
            self.assertIsInstance(chat, OpenAICompatibleAdapter)
            sdk.ChatOpenAI.assert_not_called()
            chat.get_chat_model()
            self.assertEqual(len(get_embedding_provider().embed(["probe"])[0]), 512)
        sdk.ChatOpenAI.assert_called_once_with(
            model="vendor/chat-model", base_url="https://gateway.example/v1",
            api_key="test-gateway-key", use_responses_api=False,
        )
        sdk.OpenAIEmbeddings.assert_called_once_with(
            model="vendor/embed-model", base_url="https://gateway.example/v1",
            api_key="test-gateway-key", dimensions=512, check_embedding_ctx_length=False,
            model_kwargs={"encoding_format": "float"},
        )

    def test_openai_compatible_chosen_without_valid_base_url_raises(self):
        settings = {
            "CURIO_CHAT_PROVIDER": "openai-compatible", "CURIO_LLM_MODEL": "vendor/chat-model",
            "CURIO_LLM_BASE_URL": "https://user:password@gateway.example/v1",
        }
        with patch.dict(os.environ, settings):
            with self.assertRaisesRegex(ProviderConfigurationError, "CURIO_LLM_BASE_URL") as error:
                get_chat_provider()
        self.assertNotIn("password", str(error.exception))

    def test_native_adapter_passes_provider_and_model_to_langchain(self):
        settings = {
            "CURIO_CHAT_PROVIDER": "langchain",
            "CURIO_CHAT_MODEL_PROVIDER": "anthropic",
            "CURIO_CHAT_MODEL": "local-test-model",
        }
        sdk = SimpleNamespace(init_chat_model=Mock())
        with patch.dict(os.environ, settings), patch.dict(sys.modules, {"langchain.chat_models": sdk}):
            chat = get_chat_provider()
            self.assertIsInstance(chat, NativeChatAdapter)
            sdk.init_chat_model.assert_not_called()
            chat.get_chat_model()
        sdk.init_chat_model.assert_called_once_with("local-test-model", model_provider="anthropic")


class FakeAdapterTest(TestCase):
    def test_caption_and_normalized_embeddings_are_deterministic(self):
        provider = FakeAdapter()
        self.assertEqual(provider.caption(b"abc", "image/png"), {
            "caption": "Fake caption for image/png (3 bytes)", "keywords": ["fixture"],
        })
        vectors = provider.embed(["red kite", "blue kite", ""])
        self.assertEqual(vectors, FakeAdapter().embed(["red kite", "blue kite", ""]))
        self.assertNotEqual(vectors[0], vectors[1])
        for vector in vectors:
            self.assertEqual(len(vector), 512)
            self.assertAlmostEqual(math.hypot(*vector), 1.0)
        self.assertEqual(provider.embed([]), [])
        with self.assertRaisesRegex(ValueError, "512"):
            provider.embed(["red kite"], dims=384)

    def test_lexical_reranking_preserves_order_and_uses_whole_terms(self):
        provider = FakeAdapter()
        docs = ["kite", "RED KITE!", "kiteboard", "red"]
        self.assertEqual(provider.rerank("Red kite", docs), [0.5, 1.0, 0.0, 0.5])
        self.assertEqual(provider.rerank("", docs), [0.0] * len(docs))

    def test_offline_chat_replays_tool_calls_and_text_deltas(self):
        script = [
            ChatDelta(tool_call_chunks=({"name": "lookup", "args": "{}", "id": "call-1", "index": 0},)),
            ChatDelta("Found "), ChatDelta("the fixture."),
        ]
        provider = FakeAdapter(script)
        with patch.dict(sys.modules, {"langchain_core": None}):
            self.assertEqual(list(provider.stream([], tools=["lookup"])), script)


class AdapterContractTest(TestCase):
    def test_chat_binding_keeps_text_and_tool_chunks(self):
        model = Mock()
        tool_calls = [{"name": "lookup", "args": "{", "id": "call-1", "index": 0}]
        model.bind_tools.return_value.stream.return_value = [SimpleNamespace(text="test", tool_call_chunks=tool_calls)]
        adapter = GroqAdapter("tool-model", "token")
        with patch.dict(adapter.__dict__, {"_chat_model": model}):
            self.assertEqual(list(adapter.stream(["question"], ["tool"])), [ChatDelta("test", tuple(tool_calls))])
        model.bind_tools.assert_called_once_with(["tool"])
        model.bind_tools.return_value.stream.assert_called_once_with(["question"])

    def test_hosted_and_local_embeddings_require_512_finite_values(self):
        for adapter in (GeminiAdapter("gemini", "token"), OllamaAdapter("ollama", "http://localhost")):
            with self.subTest(adapter=type(adapter).__name__):
                model = Mock()
                model.embed_documents.return_value = [[1.0] * 512]
                with patch.dict(adapter.__dict__, {"_embedding_model": model}):
                    self.assertEqual(len(adapter.embed(["fixture"])[0]), 512)
                    model.embed_documents.assert_called_once_with(["fixture"])
                    model.embed_documents.return_value = [[1.0] * 384]
                    with self.assertRaisesRegex(ValueError, "512"):
                        adapter.embed(["fixture"])
        for response in ([[0.0] * 512], [[float("nan")] * 512], [[float("inf")] * 512]):
            with self.assertRaises(ValueError):
                validated_embeddings(response, 1)
        with self.assertRaisesRegex(ValueError, "number"):
            validated_embeddings([], 1)

    def test_fastembed_reranks_to_scores_between_zero_and_one(self):
        provider = FastEmbedAdapter()
        reranker = Mock()
        reranker.rerank.return_value = [-2.0, 0.0, 2.0]
        provider.__dict__["_reranker"] = reranker
        scores = provider.rerank("query", ["low", "middle", "high"])
        self.assertTrue(0 < scores[0] < scores[1] == 0.5 < scores[2] < 1)
        self.assertEqual(provider.rerank("query", []), [])
        reranker.rerank.assert_called_once_with("query", ["low", "middle", "high"])


class TelemetryTest(TestCase):
    def test_unconfigured_tracing_neither_imports_sdk_nor_changes_calls(self):
        @telemetry.observe()
        def sample(value):
            return value + 1

        @telemetry.observe
        async def async_sample(value):
            return value * 2

        with patch.dict(os.environ, _LANGFUSE_SETTINGS), patch.object(telemetry, "_client") as sdk:
            self.assertIsNone(telemetry.get_langfuse_handler())
            self.assertEqual(sample(5), 6)
            self.assertEqual(asyncio.run(async_sample(5)), 10)
            sdk.assert_not_called()

    def test_missing_sdk_is_optional_even_when_keys_are_set(self):
        settings = {**_LANGFUSE_SETTINGS, "LANGFUSE_PUBLIC_KEY": "test-key", "LANGFUSE_SECRET_KEY": "test-secret"}
        with patch.dict(os.environ, settings), patch.dict(sys.modules, {"langfuse": None}):
            self.assertIsNone(telemetry.get_langfuse_handler())

    def test_handler_correlates_request_and_accepts_only_operational_metadata(self):
        client = Mock()
        client.create_trace_id.return_value = "provider-trace"
        valid_id = "1234567890abcdef1234567890abcdef"
        token = trace_id.set(valid_id)
        try:
            with (
                patch.object(telemetry, "_get_client", return_value=(client, "test-key")),
                patch.object(telemetry, "_callback_type") as handler_type,
            ):
                telemetry.get_langfuse_handler(metadata={
                    "provider": "groq", "operation": "chat", "prompt": "private text", "unused": "value",
                })
                handler_type.return_value.assert_called_once_with(
                    public_key="test-key", trace_context={"trace_id": valid_id},
                    metadata={"provider": "groq", "operation": "chat"},
                )
                telemetry.get_langfuse_handler(trace_id="external-request", metadata={"operation": "private text"})
                client.create_trace_id.assert_called_once_with(seed="external-request")
                handler_type.return_value.assert_called_with(
                    public_key="test-key", trace_context={"trace_id": "provider-trace"}, metadata={},
                )
        finally:
            trace_id.reset(token)
