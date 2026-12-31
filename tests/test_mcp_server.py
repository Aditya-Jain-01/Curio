import json
from contextlib import contextmanager
from importlib.util import find_spec
from pathlib import Path
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from uuid import uuid4

from backend import mcp_server
from backend.business_logic import chat_agent, folders, memories, retrieval, saved_items
from backend.business_logic.ai_providers.base import ChatDelta
from backend.business_logic.ai_providers.fake import FakeAdapter


HAS_LANGGRAPH = find_spec("langgraph") is not None
if HAS_LANGGRAPH:
    from langgraph.checkpoint.memory import MemorySaver


class _FakeFastMCP:
    def __init__(self, name: str):
        self.name = name
        self.tools: dict[str, object] = {}

    def tool(self):
        def register(fn):
            self.tools[fn.__name__] = fn
            return fn

        return register


class _ScriptedProvider:
    def __init__(self, *turns):
        self._turns = iter(turns)

    def get_chat_model(self):
        return FakeAdapter([next(self._turns)]).get_chat_model()


class McpServerTest(TestCase):
    def test_registers_only_four_read_only_tools(self):
        server = mcp_server.create_mcp_server(fastmcp_cls=_FakeFastMCP)
        self.assertEqual(server.name, "Curio")
        self.assertEqual(tuple(server.tools.keys()), mcp_server.READ_ONLY_TOOLS)

    def test_source_contains_no_raw_sql(self):
        source = Path(mcp_server.__file__).read_text(encoding="utf-8")
        for forbidden in ("SELECT ", "INSERT ", "UPDATE ", "DELETE "):
            self.assertNotIn(forbidden, source)

    def test_missing_mcp_sdk_gives_clear_error(self):
        with patch.dict("sys.modules", {"mcp": None, "mcp.server": None, "mcp.server.fastmcp": None}):
            with self.assertRaisesRegex(RuntimeError, "uv sync --extra mcp"):
                mcp_server.create_mcp_server()

    def test_search_curio_delegates_with_alias_and_preserves_provenance(self):
        folder_uuid = uuid4()
        item_hex = uuid4().hex
        seg_id = str(uuid4())
        fake_result = {
            "total": 1,
            "hasMore": False,
            "hits": [
                {
                    "itemId": item_hex,
                    "kind": "image",
                    "title": "Valley Diagram",
                    "mediaType": "image",
                    "category": "Study",
                    "score": 0.94,
                    "matchReason": "ocr",
                    "chunks": [
                        {
                            "segmentId": seg_id,
                            "sourceKind": "ocr",
                            "text": "Steep contour lines",
                            "boundingBox": [10, 20, 100, 50],
                            "pageNumber": None,
                            "timeStart": None,
                            "timeEnd": None,
                            "score": 0.94,
                        }
                    ],
                }
            ],
        }
        with (
            patch.object(folders, "resolve_folder_ref", return_value=folder_uuid) as mock_resolve,
            patch.object(retrieval, "search", return_value=fake_result) as mock_search,
        ):
            out = mcp_server.search_curio(
                "valley",
                kinds=["image"],
                folder_id="@alias::inbox",
                tag_ids=["geo"],
                color=[40, 120, 60],
                limit=5,
            )

        mock_resolve.assert_called_once_with("@alias::inbox")
        mock_search.assert_called_once_with(
            {
                "query": "valley",
                "limit": 5,
                "kinds": ["image"],
                "parentIds": [str(folder_uuid)],
                "tagIds": ["geo"],
                "color": (40, 120, 60),
            }
        )
        self.assertEqual(out["hits"][0]["itemId"], item_hex)
        chunk = out["hits"][0]["chunks"][0]
        self.assertEqual(chunk["segmentId"], seg_id)
        self.assertEqual(chunk["sourceKind"], "ocr")
        self.assertEqual(chunk["boundingBox"], [10, 20, 100, 50])

        with self.assertRaises(ValueError):
            mcp_server.search_curio("   ")
        with self.assertRaises(ValueError):
            mcp_server.search_curio("ok", color=[300, 0, 0])
        with self.assertRaises(ValueError):
            mcp_server.search_curio("ok", limit=0)

    def test_get_item_returns_evidence_and_strips_storage_internals(self):
        item_uuid = uuid4()
        seg_uuid = uuid4()
        fake_item = {
            "saved_item_id": item_uuid.hex,
            "kind": "image",
            "title": "Scan",
            "description": None,
            "category": "Notes",
            "note": "Check contour",
            "url": None,
            "tags": ["geo"],
            "images": [
                {
                    "position": 0,
                    "original_filename": "scan.png",
                    "storage_key": "secret/path/original.png",
                    "object_bucket": "private-bucket",
                    "width": 800,
                    "height": 600,
                    "access_state": "ready",
                }
            ],
        }
        fake_ocr = [
            {"id": seg_uuid, "raw_text": "Contour line", "position": 0, "bounding_box": [1, 2, 30, 40]}
        ]
        with (
            patch.object(saved_items, "get_item", return_value=fake_item),
            patch.object(saved_items, "list_extracted_text", return_value=fake_ocr),
        ):
            out = mcp_server.get_item(str(item_uuid))

        self.assertTrue(out["found"])
        self.assertEqual(out["itemId"], item_uuid.hex)
        self.assertNotIn("storage_key", out["images"][0])
        self.assertNotIn("object_bucket", out["images"][0])
        self.assertEqual(
            out["ocrEvidence"],
            [{"segmentId": str(seg_uuid), "rawText": "Contour line", "position": 0, "boundingBox": [1, 2, 30, 40]}],
        )

        with patch.object(saved_items, "get_item", return_value=None):
            self.assertEqual(mcp_server.get_item(str(item_uuid)), {"found": False, "itemId": item_uuid.hex})

        with self.assertRaises(ValueError):
            mcp_server.get_item("not-a-uuid")

    def test_ask_curio_enforces_read_only_with_mocked_agent(self):
        fake_graph = object()

        @contextmanager
        def _fake_open():
            yield fake_graph

        with (
            patch.object(chat_agent, "open_chat_agent", side_effect=_fake_open),
            patch.object(
                chat_agent,
                "start_turn",
                return_value={"reply": "Grounded answer [1]", "citations": [{"itemId": "abc"}]},
            ) as mock_start,
        ):
            out = mcp_server.ask_curio("What is saved?", scope={"type": "workspace"})

        self.assertTrue(mock_start.call_args.kwargs["read_only"])
        self.assertEqual(out, {"answer": "Grounded answer [1]", "citations": [{"itemId": "abc"}], "readOnly": True})

    @skipUnless(HAS_LANGGRAPH, "Install langgraph")
    def test_ask_curio_blocks_write_tool_in_real_chat_agent(self):
        repo = Mock()
        provider = _ScriptedProvider(
            ChatDelta(
                tool_call_chunks=(
                    {
                        "type": "tool_call_chunk",
                        "name": "create_note",
                        "id": "call_write",
                        "args": json.dumps({"title": "Injected", "text": "Nope"}),
                        "index": 0,
                    },
                )
            ),
            ChatDelta("Done"),
        )
        graph = chat_agent.build_chat_agent(MemorySaver(), provider=provider, repository=repo)

        @contextmanager
        def _fake_open():
            yield graph

        with patch.object(chat_agent, "open_chat_agent", side_effect=_fake_open):
            out = mcp_server.ask_curio("Create a note for me")

        self.assertEqual(out["answer"], chat_agent.INSUFFICIENT_EVIDENCE)
        self.assertEqual(out["citations"], [])
        self.assertTrue(out["readOnly"])
        repo.put_pending.assert_not_called()

    def test_search_memories_delegates_and_preserves_provenance(self):
        src_item = str(uuid4())
        src_seg = str(uuid4())
        fake_res = {
            "queries": ["valley", "ridge"],
            "total": 1,
            "hits": [
                {
                    "id": str(uuid4()),
                    "content": "Prefer concise diagrams",
                    "sourceItemId": src_item,
                    "sourceSegmentId": src_seg,
                    "inferred": True,
                    "immutable": False,
                }
            ],
        }
        with patch.object(memories, "search_memories", return_value=fake_res) as mock_mem:
            out = mcp_server.search_memories("valley", expand_queries=True, limit=5)

        mock_mem.assert_called_once_with("valley", expand_queries=True, limit=5)
        self.assertEqual(out["hits"][0]["sourceItemId"], src_item)
        self.assertEqual(out["hits"][0]["sourceSegmentId"], src_seg)
