"""Optional Langfuse tracing for operational data only."""

from functools import lru_cache, wraps
from inspect import iscoroutinefunction
from uuid import UUID

from backend.config import ai_setting


_METADATA_VALUES = {
    "operation": {"chat", "vision", "embed", "rerank"},
    "provider": {"gemini", "groq", "ollama", "fastembed", "fake", "openai-compatible", "langchain"},
}


@lru_cache(maxsize=1)
def _client(public_key, secret_key, base_url):
    from langfuse import Langfuse, is_langfuse_span

    return Langfuse(
        public_key=public_key, secret_key=secret_key, base_url=base_url or None,
        should_export_span=is_langfuse_span,
    )


def _get_client():
    public_key = ai_setting("LANGFUSE_PUBLIC_KEY")
    secret_key = ai_setting("LANGFUSE_SECRET_KEY")
    if not public_key or not secret_key or ai_setting("LANGFUSE_TRACING_ENABLED").lower() == "false":
        return None, ""
    try:
        return _client(public_key, secret_key, ai_setting("LANGFUSE_BASE_URL", ai_setting("LANGFUSE_HOST"))), public_key
    except ImportError:
        return None, ""


def _current_request_id():
    try:
        from backend.observability import trace_id
    except ModuleNotFoundError as error:
        if error.name != "backend.observability":
            raise
        return None
    return trace_id.get() or None


def _trace_context(client, request_id=None):
    request_id = request_id or _current_request_id()
    if request_id is None:
        return None
    try:
        request_uuid = UUID(hex=request_id)
    except ValueError:
        request_uuid = None
    if request_uuid is not None and request_uuid.int and len(request_id) == 32:
        return {"trace_id": request_uuid.hex}
    return {"trace_id": client.create_trace_id(seed=request_id)}


def _callback_kwargs(kwargs, **extra):
    # Forward only run identity and values controlled by this module.
    return {
        "run_id": kwargs["run_id"],
        "parent_run_id": kwargs.get("parent_run_id"),
        **extra,
    }


@lru_cache(maxsize=1)
def _callback_type():
    from langchain_core.messages import AIMessage
    from langchain_core.outputs import ChatGeneration, LLMResult
    from langfuse.langchain import CallbackHandler

    class CurioCallbackHandler(CallbackHandler):
        def __init__(self, metadata, **kwargs):
            super().__init__(**kwargs)
            self._curio_metadata = metadata

        def on_chain_start(self, serialized, inputs, **kwargs):
            return super().on_chain_start(None, None, **_callback_kwargs(
                kwargs, name="curio.chain", metadata=self._curio_metadata,
            ))

        def on_chat_model_start(self, serialized, messages, **kwargs):
            return self.on_llm_start(serialized, [], **kwargs)

        def on_llm_start(self, serialized, prompts, **kwargs):
            return super().on_llm_start(None, [], **_callback_kwargs(
                kwargs, name="curio.chat", metadata=self._curio_metadata,
                invocation_params={"model_name": self._curio_metadata.get("provider", "curio-chat")},
            ))

        def on_tool_start(self, serialized, input_str, **kwargs):
            return super().on_tool_start(None, "", **_callback_kwargs(kwargs, name="curio.tool"))

        def on_retriever_start(self, serialized, query, **kwargs):
            return super().on_retriever_start(None, "", **_callback_kwargs(kwargs, name="curio.retrieval"))

        def on_chain_end(self, outputs, **kwargs):
            return super().on_chain_end(None, **_callback_kwargs(kwargs))

        def on_llm_end(self, response, **kwargs):
            usage = None
            if response.generations and response.generations[-1]:
                generation = response.generations[-1][-1]
                counts = getattr(getattr(generation, "message", None), "usage_metadata", None) or {}
                keys = ("input_tokens", "output_tokens", "total_tokens")
                if all(type(counts.get(key)) is int for key in keys):
                    usage = {key: counts[key] for key in keys}
            result = LLMResult(generations=[[ChatGeneration(message=AIMessage(content="", usage_metadata=usage))]])
            return super().on_llm_end(result, **_callback_kwargs(kwargs))

        def on_tool_end(self, output, **kwargs):
            return super().on_tool_end(None, **_callback_kwargs(kwargs))

        def on_retriever_end(self, documents, **kwargs):
            return super().on_retriever_end([], **_callback_kwargs(kwargs))

        def on_chain_error(self, error, **kwargs):
            return super().on_chain_error(RuntimeError("Curio chain failed"), **_callback_kwargs(kwargs))

        def on_llm_error(self, error, **kwargs):
            return super().on_llm_error(RuntimeError("Curio chat failed"), **_callback_kwargs(kwargs))

        def on_tool_error(self, error, **kwargs):
            return super().on_tool_error(RuntimeError("Curio tool failed"), **_callback_kwargs(kwargs))

        def on_retriever_error(self, error, **kwargs):
            return super().on_retriever_error(RuntimeError("Curio retrieval failed"), **_callback_kwargs(kwargs))

        def on_agent_action(self, action, **kwargs):
            return None

        def on_agent_finish(self, finish, **kwargs):
            return None

    return CurioCallbackHandler


def get_langfuse_handler(trace_id: str | None = None, metadata: dict | None = None):
    client, public_key = _get_client()
    if client is None:
        return None
    try:
        callback = _callback_type()
    except ImportError:
        return None

    safe_metadata = {
        key: value for key, value in (metadata or {}).items()
        if isinstance(value, str) and value in _METADATA_VALUES.get(key, ())
    }
    return callback(metadata=safe_metadata, public_key=public_key, trace_context=_trace_context(client, trace_id))


class _ObservationError(Exception):
    def __init__(self, original):
        super().__init__("Curio observation failed")
        self.original = original


def observe(function=None):
    """Decorate a sync or async operation without collecting its arguments or result."""
    def decorate(target):
        @lru_cache(maxsize=1)
        def traced():
            from langfuse import observe as langfuse_observe

            return langfuse_observe(
                name=target.__name__, capture_input=False, capture_output=False,
            )(safe_call)

        def tracing_kwargs(client, public_key):
            from opentelemetry.trace import get_current_span

            options = {"langfuse_public_key": public_key}
            context = _trace_context(client)
            if context and not get_current_span().get_span_context().is_valid:
                options["langfuse_trace_id"] = context["trace_id"]
            return options

        if iscoroutinefunction(target):
            async def safe_call(*args, **kwargs):
                try:
                    return (await target(*args, **kwargs),)
                except Exception as error:
                    raise _ObservationError(error) from None

            @wraps(target)
            async def wrapped(*args, **kwargs):
                client, public_key = _get_client()
                if client is None:
                    return await target(*args, **kwargs)
                try:
                    result, = await traced()(*args, **kwargs, **tracing_kwargs(client, public_key))
                    return result
                except _ObservationError as error:
                    original = error.original
                raise original
        else:
            def safe_call(*args, **kwargs):
                try:
                    return (target(*args, **kwargs),)
                except Exception as error:
                    raise _ObservationError(error) from None

            @wraps(target)
            def wrapped(*args, **kwargs):
                client, public_key = _get_client()
                if client is None:
                    return target(*args, **kwargs)
                try:
                    result, = traced()(*args, **kwargs, **tracing_kwargs(client, public_key))
                    return result
                except _ObservationError as error:
                    original = error.original
                raise original
        return wrapped

    return decorate if function is None else decorate(function)
