import asyncio
import contextvars
import json
import queue
from threading import Thread
from typing import Annotated
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import ValidationError

from backend.business_logic import chat_agent
from backend.controllers.schemas import (
    ChatbotRequest,
    NoteRevertResponse,
    ToolCallRequest,
    ToolCallResponse,
    ToolDescribeRequest,
    ToolDescribeResponse,
    ToolStatusResponse,
)
from backend.data_access import database


router = APIRouter(prefix="/v2")
PING_INTERVAL_SECONDS = 5.0
_DONE = object()


def agent_session(model: str | None = None):
    return chat_agent.open_chat_agent()


def _require_database():
    if not database.is_configured():
        raise HTTPException(status_code=503, detail="Database required for chat")


@router.post("/chatbot")
async def chatbot_stream(payload: ChatbotRequest):
    _require_database()
    try:
        chat_agent.normalize_scope(payload.scope)
    except (ValidationError, ValueError) as error:
        raise HTTPException(status_code=422, detail="Invalid chat scope") from error

    if payload.continue_:
        if payload.chatId is None:
            raise HTTPException(status_code=422, detail="Provide chatId when continuing a chat stream")
    else:
        if not payload.history or payload.history[-1].role != "user" or not payload.history[-1].content.strip():
            raise HTTPException(status_code=422, detail="Send a user message to start the turn")

    chat_id = str(payload.chatId or uuid4())
    user_msg_id = str(uuid4())
    asst_msg_id = str(uuid4())
    history = [entry.model_dump() for entry in payload.history[-30:]]
    event_queue: queue.Queue = queue.Queue()
    ctx = contextvars.copy_context()

    def _run():
        try:
            with agent_session(payload.model) as graph:
                for event in chat_agent.stream_turn(
                    graph,
                    chat_id,
                    history,
                    payload.scope,
                    continue_stream=payload.continue_,
                    read_only=payload.readOnly,
                    user_message_id=user_msg_id,
                    assistant_message_id=asst_msg_id,
                ):
                    event_queue.put(("event", event))
        except ValueError as error:
            event_queue.put(("event", {"type": "error", "detail": str(error)}))
            event_queue.put(("event", {"type": "end", "status": "error"}))
        except Exception:
            event_queue.put(("event", {"type": "error", "detail": "Chat stream failed"}))
            event_queue.put(("event", {"type": "end", "status": "error"}))
        finally:
            event_queue.put((_DONE, None))

    Thread(target=lambda: ctx.run(_run), name="curio-chat-stream", daemon=True).start()

    async def _ndjson():
        while True:
            try:
                kind, data = await asyncio.to_thread(event_queue.get, True, PING_INTERVAL_SECONDS)
            except queue.Empty:
                yield json.dumps({"type": "ping"}) + "\n"
                continue
            if kind is _DONE:
                return
            yield json.dumps(data, ensure_ascii=False, default=str) + "\n"

    return StreamingResponse(
        _ndjson(),
        media_type="application/x-ndjson",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


@router.post("/chatbot/tools/describe", response_model=ToolDescribeResponse)
def describe_tool(payload: ToolDescribeRequest):
    _require_database()
    try:
        return chat_agent.describe_tool_call(payload.callId, payload.chatId)
    except chat_agent.ToolCallNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error)) from error


@router.get("/chatbot/tools/status", response_model=ToolStatusResponse)
def tool_status(
    callId: Annotated[str, Query(min_length=1, max_length=128)],
    chatId: UUID | None = None,
):
    _require_database()
    try:
        return chat_agent.tool_call_status(callId, chatId)
    except chat_agent.ToolCallNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error


@router.post("/chatbot/tools/call", response_model=ToolCallResponse)
def call_tool(payload: ToolCallRequest):
    _require_database()
    try:
        with agent_session() as graph:
            return chat_agent.execute_tool_call(graph, payload.callId, payload.decision, payload.chatId)
    except chat_agent.ToolCallNotFound as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    except ValueError as error:
        raise HTTPException(status_code=409, detail=str(error)) from error


@router.post("/notepads/{item_id}/snapshots/{snapshot_id}/revert", response_model=NoteRevertResponse)
def revert_snapshot(item_id: UUID, snapshot_id: UUID):
    _require_database()
    try:
        return chat_agent.revert_note_snapshot(item_id, snapshot_id)
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
