import json
from contextlib import contextmanager
from datetime import UTC, datetime
from importlib.util import find_spec
from unittest import TestCase, skipUnless
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

from fastapi.testclient import TestClient

from backend.business_logic import chat_agent, memories
from backend.business_logic.ai_providers.base import ChatDelta
from backend.business_logic.ai_providers.fake import FakeAdapter
from backend.data_access import database, memory_repository
from backend.main import app


HAS_LANGGRAPH = find_spec("langgraph") is not None
if HAS_LANGGRAPH:
    from langchain_core.messages import HumanMessage
    from langgraph.checkpoint.memory import MemorySaver


class _FakeMemoryRepo:
    def __init__(self):
        self.concepts: dict[UUID, dict] = {}
        self.rows: dict[UUID, dict] = {}
        self.queries_seen: list[str] = []

    def ensure_concept(self, name, *, description=None, parent_concept_id=None, embedding_literal=None):
        for concept in self.concepts.values():
            if concept["name"].casefold() == name.casefold() and concept["parent_concept_id"] == parent_concept_id:
                return concept
        cid = uuid4()
        concept = {
            "id": cid,
            "parent_concept_id": parent_concept_id,
            "name": name,
            "description": description,
            "created_at": datetime.now(UTC),
        }
        self.concepts[cid] = concept
        return concept

    def create_memory(
        self,
        *,
        content,
        concept_id=None,
        source_item_id=None,
        source_segment_id=None,
        inferred=True,
        immutable=False,
        embedding_literal=None,
        occurred_at=None,
    ):
        mid = uuid4()
        now = datetime.now(UTC)
        concept = self.concepts.get(concept_id) if concept_id else None
        row = {
            "id": mid,
            "concept_id": concept_id,
            "concept_name": concept["name"] if concept else None,
            "content": content,
            "source_item_id": source_item_id,
            "source_segment_id": source_segment_id,
            "inferred": inferred,
            "immutable": immutable,
            "embedding": embedding_literal,
            "occurred_at": occurred_at,
            "created_at": now,
            "modified_at": now,
        }
        self.rows[mid] = row
        return dict(row)

    def get_memory(self, memory_id):
        row = self.rows.get(memory_id)
        return dict(row) if row else None

    def list_memories_by_ids(self, memory_ids):
        return [dict(self.rows[mid]) for mid in memory_ids if mid in self.rows]

    def update_memory(
        self,
        memory_id,
        *,
        content=None,
        has_content=False,
        concept_id=None,
        has_concept_id=False,
        embedding_literal=None,
        has_embedding=False,
        occurred_at=None,
        has_occurred_at=False,
    ):
        row = self.rows.get(memory_id)
        if row is None or row["immutable"]:
            return None
        if has_content:
            row["content"] = content
        if has_concept_id:
            row["concept_id"] = concept_id
            concept = self.concepts.get(concept_id) if concept_id else None
            row["concept_name"] = concept["name"] if concept else None
        if has_embedding:
            row["embedding"] = embedding_literal
        if has_occurred_at:
            row["occurred_at"] = occurred_at
        row["modified_at"] = datetime.now(UTC)
        return dict(row)

    def delete_memory(self, memory_id):
        row = self.rows.get(memory_id)
        if row is None or row["immutable"]:
            return False
        del self.rows[memory_id]
        return True

    def delete_mutable_memories(self, memory_ids):
        deleted = []
        for mid in memory_ids:
            if self.delete_memory(mid):
                deleted.append(mid)
        return deleted

    def lexical_search(self, query, *, limit=30, concept_id=None):
        self.queries_seen.append(query)
        terms = [t for t in query.casefold().split() if t]
        matches = []
        for row in self.rows.values():
            if concept_id is not None and row["concept_id"] != concept_id:
                continue
            text = row["content"].casefold()
            overlap = sum(1 for term in terms if term in text)
            if overlap:
                matches.append({**row, "score": float(overlap)})
        matches.sort(key=lambda r: r["score"], reverse=True)
        return matches[:limit]

    def vector_search(self, vector_literal, *, limit=30, concept_id=None):
        return []


class _ScoreReranker:
    def __init__(self, weights: dict[str, float]):
        self.weights = weights

    def rerank(self, query: str, docs: list[str]) -> list[float]:
        scores = []
        for doc in docs:
            low = doc.casefold()
            score = next((w for token, w in self.weights.items() if token in low), 0.1)
            scores.append(score)
        return scores


class _ScriptedChatProvider:
    def __init__(self, *turns):
        self._turns = iter(turns)

    def get_chat_model(self):
        return FakeAdapter([next(self._turns)]).get_chat_model()


class MemoriesOfflineTest(TestCase):
    def setUp(self):
        self.repo = _FakeMemoryRepo()
        self.client = TestClient(app)

    def test_immutable_survives_update_delete_and_consolidation_with_provenance(self):
        item_id = uuid4()
        segment_id = uuid4()
        pinned = memories.create_memory(
            {"content": "Always keep exam formula sheets verbatim", "immutable": True, "infer": False},
            repository=self.repo,
        )
        mutable = memories.create_memory(
            {
                "content": "Prefer concise valley diagrams",
                "conceptName": "Study Preferences",
                "sourceItemId": item_id,
                "sourceSegmentId": segment_id,
                "infer": True,
            },
            repository=self.repo,
        )
        self.assertTrue(pinned["immutable"])
        self.assertFalse(pinned["inferred"])
        self.assertEqual(mutable["sourceItemId"], str(item_id))
        self.assertEqual(mutable["sourceSegmentId"], str(segment_id))

        consolidated = memories.consolidate_memories(
            [UUID(pinned["id"]), UUID(mutable["id"])],
            "User prefers concise topographic valley diagrams",
            repository=self.repo,
        )
        self.assertEqual(consolidated["preservedImmutableIds"], [pinned["id"]])
        self.assertEqual(consolidated["consolidatedIds"], [mutable["id"]])
        self.assertIsNotNone(self.repo.get_memory(UUID(pinned["id"])))
        self.assertIsNone(self.repo.get_memory(UUID(mutable["id"])))
        self.assertEqual(consolidated["memory"]["sourceItemId"], str(item_id))
        self.assertEqual(consolidated["memory"]["sourceSegmentId"], str(segment_id))

        with (
            patch.object(database, "is_configured", return_value=True),
            patch.object(memories, "memory_repository", self.repo),
        ):
            self.assertEqual(
                self.client.patch(f"/v2/memories/{pinned['id']}", json={"content": "Overwrite"}).status_code,
                403,
            )
            self.assertEqual(self.client.delete(f"/v2/memories/{pinned['id']}").status_code, 403)
            self.assertEqual(
                self.client.get(f"/v2/memories/{uuid4()}").status_code,
                404,
            )

    def test_expand_queries_and_rerank_threshold_filter_noise(self):
        memories.create_memory({"content": "Topography contour ridge steep valley"}, repository=self.repo)
        memories.create_memory({"content": "Contour grocery receipt milk"}, repository=self.repo)

        expander = _ScriptedChatProvider(ChatDelta('["valley topography", "ridge contour"]'))
        reranker = _ScoreReranker({"valley": 0.92, "grocery": 0.12})

        result = memories.search_memories(
            "contour",
            expand_queries=True,
            rerank_threshold=0.5,
            repository=self.repo,
            chat_provider=expander,
            rerank_provider=reranker,
        )
        self.assertEqual(result["queries"], ["contour", "valley topography", "ridge contour"])
        self.assertEqual(self.repo.queries_seen, ["contour", "valley topography", "ridge contour"])
        self.assertEqual(result["total"], 1)
        self.assertIn("valley", result["hits"][0]["content"])

    def test_ask_memories_grounds_or_abstains(self):
        empty = memories.ask_memories("quantum optics", expand_queries=False, repository=self.repo)
        self.assertEqual(empty["answer"], memories.INSUFFICIENT_MEMORY_EVIDENCE)
        self.assertEqual(empty["memories"], [])

        memories.create_memory({"content": "User studies compiler design on Sundays"}, repository=self.repo)
        synthesizer = _ScriptedChatProvider(ChatDelta("You study compiler design on Sundays."))
        grounded = memories.ask_memories(
            "compiler",
            expand_queries=False,
            repository=self.repo,
            chat_provider=synthesizer,
        )
        self.assertEqual(grounded["answer"], "You study compiler design on Sundays.")
        self.assertEqual(len(grounded["memories"]), 1)

    def test_http_503_and_422_validation(self):
        with patch.object(database, "is_configured", return_value=False):
            self.assertEqual(self.client.post("/v2/memories", json={"content": "x"}).status_code, 503)
            self.assertEqual(self.client.get("/v2/memories/search", params={"q": "x"}).status_code, 503)
            self.assertEqual(self.client.get("/v2/memories/ask", params={"q": "x"}).status_code, 503)

        with patch.object(database, "is_configured", return_value=True):
            self.assertEqual(self.client.get("/v2/memories/search", params={"q": "   "}).status_code, 422)
            self.assertEqual(self.client.get("/v2/memories/ask").status_code, 422)

    def test_memory_repository_honors_database_connect_patch(self):
        class _DummyCursor:
            def fetchall(self):
                return []

            def fetchone(self):
                return None

        class _DummyConn:
            def execute(self, *args, **kwargs):
                return _DummyCursor()

        calls = 0

        @contextmanager
        def _fake_connect():
            nonlocal calls
            calls += 1
            yield _DummyConn()

        with patch.object(database, "connect", side_effect=_fake_connect):
            self.assertIsNone(memory_repository.get_memory(uuid4()))
            self.assertEqual(memory_repository.lexical_search("q"), [])
        self.assertEqual(calls, 2)

    @skipUnless(HAS_LANGGRAPH, "Install langgraph")
    def test_search_memories_tool_records_provenance_in_chat_agent(self):
        source_item = uuid4()
        source_seg = uuid4()
        fake_id = uuid4()
        repo = Mock()
        mem_search = Mock(
            return_value={
                "queries": ["valley"],
                "total": 1,
                "hits": [
                    {
                        "id": str(uuid4()),
                        "conceptName": "Geography",
                        "content": "Steep valley contours mean elevation changes fast.",
                        "inferred": True,
                        "immutable": False,
                        "sourceItemId": str(source_item),
                        "sourceSegmentId": str(source_seg),
                        "score": 0.9,
                    }
                ],
            }
        )
        call = ChatDelta(
            tool_call_chunks=(
                {
                    "type": "tool_call_chunk",
                    "name": "search_memories",
                    "id": "call_mem",
                    "args": json.dumps({"query": "valley", "expandQueries": True, "limit": 4}),
                    "index": 0,
                },
            )
        )
        provider = _ScriptedChatProvider(call, ChatDelta(f"From memory [cite:{source_seg}] [cite:{fake_id}]"))
        graph = chat_agent.build_chat_agent(
            MemorySaver(),
            provider=provider,
            repository=repo,
            memory_search=mem_search,
        )
        result = chat_agent.start_turn(
            graph,
            uuid4(),
            [HumanMessage(content="What do I remember about valleys?")],
            {"type": "workspace"},
            read_only=True,
        )
        mem_search.assert_called_once_with("valley", expand_queries=True, limit=4)
        self.assertEqual(result["reply"], "From memory [1]")
        self.assertEqual(
            result["citations"],
            [{"itemId": source_item.hex, "segmentId": str(source_seg), "sourceKind": "memory_item"}],
        )
        self.assertIn(source_item.hex, result["retrieved_ids"])
        self.assertIn(source_seg.hex, result["retrieved_ids"])
        self.assertNotIn(fake_id.hex, result["retrieved_ids"])


@skipUnless(database.is_configured(), "Requires PostgreSQL")
class MemoriesIntegrationTest(TestCase):
    def setUp(self):
        self.item_id = uuid4()
        self.memory_ids: list[UUID] = []
        self.concept_ids: list[UUID] = []
        with database.connect() as conn:
            database.insert_item(conn, self.item_id, "Memory source note", kind="note")
        self.addCleanup(self._cleanup)

    def _cleanup(self):
        with database.connect() as conn:
            if self.memory_ids:
                conn.execute("DELETE FROM curio.memory_item WHERE id = ANY(%s::uuid[])", (self.memory_ids,))
            if self.concept_ids:
                conn.execute("DELETE FROM curio.memory_concept WHERE id = ANY(%s::uuid[])", (self.concept_ids,))
            conn.execute("DELETE FROM curio.saved_content WHERE id = %s", (self.item_id,))

    def test_memory_crud_immutable_guard_and_lexical_search(self):
        with TestClient(app) as client:
            pinned = client.post(
                "/v2/memories",
                json={
                    "content": "Immutable memory marker ZEBRA991",
                    "conceptName": f"Concept-{uuid4().hex[:8]}",
                    "sourceItemId": str(self.item_id),
                    "immutable": True,
                    "infer": False,
                },
            )
            self.assertEqual(pinned.status_code, 201, pinned.text)
            pinned_data = pinned.json()
            self.memory_ids.append(UUID(pinned_data["id"]))
            if pinned_data["conceptId"]:
                self.concept_ids.append(UUID(pinned_data["conceptId"]))

            self.assertEqual(client.patch(f"/v2/memories/{pinned_data['id']}", json={"content": "Nope"}).status_code, 403)
            self.assertEqual(client.delete(f"/v2/memories/{pinned_data['id']}").status_code, 403)

            found = client.get("/v2/memories/search", params={"q": "ZEBRA991"})
            self.assertEqual(found.status_code, 200, found.text)
            self.assertEqual(found.json()["hits"][0]["id"], pinned_data["id"])
            self.assertEqual(found.json()["hits"][0]["sourceItemId"], str(self.item_id))
