import json
import time
from contextlib import contextmanager
from unittest import TestCase
from unittest.mock import patch
from uuid import uuid4

from fastapi.testclient import TestClient
from langgraph.checkpoint.memory import MemorySaver

from backend.business_logic import chat_agent
from backend.business_logic.ai_providers.base import ChatDelta
from backend.business_logic.ai_providers.fake import FakeAdapter
from backend.controllers import chat as chat_controller
from backend.data_access import database
from backend.main import app
from backend.observability import trace_id


def _tool_call(name, args, call_id="call_1"):
    return ChatDelta(
        tool_call_chunks=(
            {
                "type": "tool_call_chunk",
                "name": name,
                "id": call_id,
                "args": json.dumps(args),
                "index": 0,
            },
        )
    )


class _ScriptedProvider:
    def __init__(self, *turns):
        self._turns = iter(turns)

    def get_chat_model(self):
        return FakeAdapter([next(self._turns)]).get_chat_model()


class _FakeChatRepo:
    def __init__(self, notes=None):
        self.sessions = set()
        self.messages = []
        self.tool_calls = {}
        self.notes = dict(notes or {})
        self.snapshots = {}

    def validate_scope(self, scope):
        return None

    def ensure_session(self, chat_id, title=None):
        self.sessions.add(str(chat_id))
        return {"id": chat_id, "title": title}

    def save_message(self, chat_id, role, content, *, message_id=None, scope=None, parts=None, citations=None):
        self.messages.append(
            {
                "id": str(message_id or uuid4()),
                "chat_id": str(chat_id),
                "role": role,
                "content": content,
                "citations": citations,
            }
        )
        return message_id

    def put_pending(self, chat_id, call_id, name, args, description):
        row = {
            "chat_id": str(chat_id),
            "call_id": call_id,
            "name": name,
            "args_json": args,
            "status": "needs_confirmation",
            "description": description,
            "result_json": None,
        }
        self.tool_calls[call_id] = row
        return row

    def get_tool_call(self, chat_id, call_id):
        row = self.tool_calls.get(call_id)
        return row if row and row["chat_id"] == str(chat_id) else None

    def get_tool_call_by_id(self, call_id):
        return self.tool_calls.get(call_id)

    def decide_tool_call(self, chat_id, call_id, decision, execute):
        row = self.tool_calls[call_id]
        if decision == "approve":
            result = execute(None, row["name"], row["args_json"])
            row.update(status="completed", result_json=result)
        else:
            row.update(status="rejected", result_json=None)
        return row

    def item_detail(self, scope, item_id):
        item_key = str(item_id)
        note = self.notes[item_key]
        return {"itemId": item_key.replace("-", ""), "kind": "note", "title": "Note", "note": note, "tags": [], "chunks": []}

    def apply_write(self, conn, scope, name, args):
        if name == "edit_note":
            item_key = str(args["itemId"])
            snap_id = str(uuid4())
            self.snapshots[snap_id] = (item_key, self.notes[item_key])
            self.notes[item_key] = args["after"]
            return {"itemId": item_key.replace("-", ""), "snapshotId": snap_id}
        return {"ok": True}

    def revert_snapshot(self, item_id, snapshot_id):
        entry = self.snapshots.get(str(snapshot_id))
        if entry is None or entry[0] != str(item_id):
            raise ValueError("Snapshot does not belong to this note")
        new_snap = str(uuid4())
        self.snapshots[new_snap] = (str(item_id), self.notes[str(item_id)])
        self.notes[str(item_id)] = entry[1]
        return {"itemId": str(item_id).replace("-", ""), "snapshotId": new_snap}


def _parse_ndjson(body: str) -> list[dict]:
    return [json.loads(line) for line in body.splitlines() if line.strip()]


class ChatStreamingTest(TestCase):
    def setUp(self):
        self.client = TestClient(app, client=("192.0.2.90", 1234))

    def _session_patch(self, graph):
        @contextmanager
        def _fake_session(model=None):
            yield graph

        return patch.object(chat_controller, "agent_session", side_effect=_fake_session)

    def test_ndjson_stream_headers_event_order_and_citation_verification(self):
        chat_id = uuid4()
        item_id = uuid4()
        seg_id = uuid4()
        fake_id = uuid4()
        repo = _FakeChatRepo()
        seen_traces = []

        def fake_search(params):
            seen_traces.append(trace_id.get())
            return {
                "hits": [
                    {
                        "itemId": item_id.hex,
                        "chunks": [{"segmentId": str(seg_id), "sourceKind": "ocr", "text": "Steep valley"}],
                    }
                ]
            }

        provider = _ScriptedProvider(
            _tool_call("search_library", {"query": "valley"}),
            ChatDelta(f"Found it [cite:{seg_id}] [cite:{fake_id}]"),
        )
        graph = chat_agent.build_chat_agent(MemorySaver(), provider=provider, repository=repo, search=fake_search)

        with (
            patch.object(database, "is_configured", return_value=True),
            self._session_patch(graph),
        ):
            response = self.client.post(
                "/v2/chatbot",
                headers={"X-Request-Id": "req-chat-123"},
                json={
                    "chatId": str(chat_id),
                    "history": [{"role": "user", "content": "Find the valley"}],
                    "scope": {"type": "workspace"},
                },
            )

        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.headers["content-type"].startswith("application/x-ndjson"))
        self.assertEqual(response.headers.get("cache-control"), "no-cache")
        self.assertEqual(response.headers.get("x-accel-buffering"), "no")
        self.assertEqual(seen_traces, ["req-chat-123"])

        events = _parse_ndjson(response.text)
        types = [event["type"] for event in events if event["type"] != "usage-update"]
        self.assertEqual(types, ["start", "tool-call", "tool-result", "text", "citations", "end"])
        self.assertEqual(events[0]["chatId"], str(chat_id))
        text_event = next(e for e in events if e["type"] == "text")
        cite_event = next(e for e in events if e["type"] == "citations")
        self.assertEqual(text_event["content"], "Found it [1]")
        self.assertEqual(cite_event["citations"], [{"itemId": item_id.hex, "segmentId": str(seg_id), "sourceKind": "ocr"}])

    def test_history_is_capped_at_30_messages(self):
        captured = []

        class RecordingProvider:
            def get_chat_model(self):
                fake_model = FakeAdapter([ChatDelta("No match")]).get_chat_model()

                class Wrapper:
                    def bind_tools(self, tools):
                        return self

                    def invoke(self, messages, config=None):
                        captured.append(messages)
                        return fake_model.invoke(messages)

                return Wrapper()

        repo = _FakeChatRepo()
        graph = chat_agent.build_chat_agent(MemorySaver(), provider=RecordingProvider(), repository=repo)
        history = [
            {"role": "user" if i % 2 == 0 else "assistant", "content": f"Message {i}"}
            for i in range(39)
        ] + [{"role": "user", "content": "Final question"}]

        with (
            patch.object(database, "is_configured", return_value=True),
            self._session_patch(graph),
        ):
            response = self.client.post("/v2/chatbot", json={"history": history})

        self.assertEqual(response.status_code, 200)
        # 1 SystemMessage + 30 capped history messages
        self.assertEqual(len(captured[0]), 31)
        self.assertEqual(captured[0][1].content, "Message 10")
        self.assertEqual(captured[0][-1].content, "Final question")

    def test_keepalive_ping_emitted_during_slow_tool(self):
        repo = _FakeChatRepo()

        def slow_search(params):
            time.sleep(0.16)
            return {"hits": []}

        provider = _ScriptedProvider(
            _tool_call("search_library", {"query": "slow"}),
            ChatDelta("Done"),
        )
        graph = chat_agent.build_chat_agent(MemorySaver(), provider=provider, repository=repo, search=slow_search)

        with (
            patch.object(database, "is_configured", return_value=True),
            patch.object(chat_controller, "PING_INTERVAL_SECONDS", 0.04),
            self._session_patch(graph),
        ):
            response = self.client.post(
                "/v2/chatbot",
                json={"history": [{"role": "user", "content": "Search slowly"}]},
            )

        events = _parse_ndjson(response.text)
        self.assertIn("ping", [e["type"] for e in events])
        self.assertEqual(events[-1]["type"], "end")

    def test_tool_describe_status_approve_reject_and_continue(self):
        for decision, expected_status, expected_note in (
            ("approve", "completed", "Updated note"),
            ("reject", "rejected", "Original note"),
        ):
            with self.subTest(decision=decision):
                item_id = uuid4()
                chat_id = uuid4()
                repo = _FakeChatRepo({str(item_id): "Original note"})
                provider = _ScriptedProvider(
                    _tool_call(
                        "edit_note",
                        {
                            "itemId": str(item_id),
                            "changes": [{"mode": "replace", "search": "Original", "replace": "Updated"}],
                        },
                    ),
                    ChatDelta("Done"),
                )
                graph = chat_agent.build_chat_agent(MemorySaver(), provider=provider, repository=repo)

                with (
                    patch.object(database, "is_configured", return_value=True),
                    patch.object(chat_agent, "chat_repository", repo),
                    self._session_patch(graph),
                ):
                    stream = self.client.post(
                        "/v2/chatbot",
                        json={
                            "chatId": str(chat_id),
                            "history": [{"role": "user", "content": "Edit note"}],
                            "scope": {"type": "item", "itemId": str(item_id)},
                        },
                    )
                    events = _parse_ndjson(stream.text)
                    call_event = next(e for e in events if e["type"] == "tool-call")
                    self.assertEqual(call_event["status"], "needs_confirmation")
                    self.assertEqual(events[-1]["status"], "needs_confirmation")
                    call_id = call_event["callId"]

                    cont = self.client.post(
                        "/v2/chatbot",
                        json={"chatId": str(chat_id), "continue": True},
                    )
                    cont_events = _parse_ndjson(cont.text)
                    self.assertEqual(cont_events[-1]["status"], "needs_confirmation")

                    desc = self.client.post("/v2/chatbot/tools/describe", json={"callId": call_id})
                    self.assertEqual(desc.status_code, 200, desc.text)
                    change = desc.json()["preview"]["changes"][0]
                    self.assertEqual(change["mode"], "replace")
                    self.assertEqual((change["search"], change["replace"], change["location"]), ("Original", "Updated", 0))

                    status = self.client.get("/v2/chatbot/tools/status", params={"callId": call_id})
                    self.assertEqual(status.status_code, 200)
                    self.assertEqual(status.json()["status"], "needs_confirmation")

                    res = self.client.post("/v2/chatbot/tools/call", json={"callId": call_id, "decision": decision})
                    self.assertEqual(res.status_code, 200, res.text)
                    self.assertEqual(res.json()["status"], expected_status)
                    self.assertEqual(repo.notes[str(item_id)], expected_note)

                    replay = self.client.post(
                        "/v2/chatbot",
                        json={"chatId": str(chat_id), "continue": True},
                    )
                    replay_events = _parse_ndjson(replay.text)
                    self.assertEqual([e["type"] for e in replay_events], ["start", "text", "citations", "end"])

                    if decision == "approve":
                        snap_id = res.json()["result"]["snapshotId"]
                        rev = self.client.post(f"/v2/notepads/{item_id}/snapshots/{snap_id}/revert")
                        self.assertEqual(rev.status_code, 200, rev.text)
                        self.assertEqual(repo.notes[str(item_id)], "Original note")
                        missing = self.client.post(f"/v2/notepads/{item_id}/snapshots/{uuid4()}/revert")
                        self.assertEqual(missing.status_code, 404)

    def test_validation_errors_and_503_when_db_unconfigured(self):
        with patch.object(database, "is_configured", return_value=False):
            self.assertEqual(self.client.post("/v2/chatbot", json={"history": [{"role": "user", "content": "Hi"}]}).status_code, 503)
            self.assertEqual(self.client.post("/v2/chatbot/tools/describe", json={"callId": "x"}).status_code, 503)
            self.assertEqual(self.client.get("/v2/chatbot/tools/status", params={"callId": "x"}).status_code, 503)
            self.assertEqual(self.client.post("/v2/chatbot/tools/call", json={"callId": "x", "decision": "approve"}).status_code, 503)
            self.assertEqual(self.client.post(f"/v2/notepads/{uuid4()}/snapshots/{uuid4()}/revert").status_code, 503)

        with patch.object(database, "is_configured", return_value=True):
            self.assertEqual(self.client.post("/v2/chatbot", json={"history": []}).status_code, 422)
            self.assertEqual(self.client.post("/v2/chatbot", json={"continue": True}).status_code, 422)
            self.assertEqual(
                self.client.post("/v2/chatbot", json={"history": [{"role": "user", "content": "Hi"}], "scope": {"type": "bad"}}).status_code,
                422,
            )
