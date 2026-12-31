"""Offline chat citation verification, abstention, and read-only eval gate (T-F12-OPS).

Run:
    python tests/eval_chat.py
"""

import json
import os
from pathlib import Path
import sys
from unittest.mock import Mock
from uuid import uuid4

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from langchain_core.messages import HumanMessage  # noqa: E402
from langgraph.checkpoint.memory import MemorySaver  # noqa: E402

from backend.business_logic import chat_agent  # noqa: E402
from backend.business_logic.ai_providers.base import ChatDelta  # noqa: E402
from backend.business_logic.ai_providers.fake import FakeAdapter  # noqa: E402


def _tool_call(name: str, args: dict, call_id: str = "eval_call_1") -> ChatDelta:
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
    def __init__(self, *turns: ChatDelta):
        self._turns = iter(turns)

    def get_chat_model(self):
        return FakeAdapter([next(self._turns)]).get_chat_model()


def _report_langfuse(metrics: dict[str, float]) -> str:
    if not (os.environ.get("LANGFUSE_PUBLIC_KEY") and os.environ.get("LANGFUSE_SECRET_KEY")):
        return "skipped"
    try:
        from langfuse import Langfuse
    except ImportError:
        return "skipped"
    try:
        client = Langfuse()
        if hasattr(client, "create_score"):
            for name, value in metrics.items():
                client.create_score(name=f"curio_eval_{name}", value=float(value))
        elif hasattr(client, "score"):
            for name, value in metrics.items():
                client.score(name=f"curio_eval_{name}", value=float(value))
        if hasattr(client, "flush"):
            client.flush()
        return "sent"
    except Exception:
        return "error"


def run_eval() -> int:
    item_id = uuid4()
    seg_id = uuid4()
    fake_id = uuid4()

    # 1. Valid citation resolves and hallucinated citation is stripped.
    repo = Mock()
    search = Mock(
        return_value={
            "hits": [
                {
                    "itemId": item_id.hex,
                    "chunks": [{"segmentId": str(seg_id), "sourceKind": "ocr", "text": "Steep valley contours"}],
                }
            ]
        }
    )
    grounded_provider = _ScriptedProvider(
        _tool_call("search_library", {"query": "valley"}),
        ChatDelta(f"Steep contours indicate a valley. [cite:{seg_id}] [cite:{fake_id}]"),
    )
    grounded_graph = chat_agent.build_chat_agent(
        MemorySaver(),
        provider=grounded_provider,
        repository=repo,
        search=search,
    )
    grounded = chat_agent.start_turn(
        grounded_graph,
        uuid4(),
        [HumanMessage(content="Explain the valley diagram")],
        {"type": "workspace"},
    )
    expected_citation = {"itemId": item_id.hex, "segmentId": str(seg_id), "sourceKind": "ocr"}
    valid_hit = 1.0 if grounded["citations"] == [expected_citation] else 0.0
    hallucinated = sum(1 for c in grounded["citations"] if c.get("segmentId") == str(fake_id))

    # 2. Absent evidence abstains explicitly with zero citations.
    empty_graph = chat_agent.build_chat_agent(
        MemorySaver(),
        provider=FakeAdapter([ChatDelta("Unverified guess")]),
        repository=Mock(),
        search=Mock(return_value={"hits": []}),
    )
    abstained = chat_agent.start_turn(
        empty_graph,
        uuid4(),
        [HumanMessage(content="Find missing quantum theorem")],
        {"type": "workspace"},
    )
    abstention_ok = (
        1.0
        if abstained["reply"] == chat_agent.INSUFFICIENT_EVIDENCE and abstained["citations"] == []
        else 0.0
    )

    # 3. Read-only mode blocks write tool proposals.
    ro_repo = Mock()
    ro_provider = _ScriptedProvider(
        _tool_call("create_note", {"title": "Blocked", "text": "Should not run"}),
        ChatDelta("Done"),
    )
    ro_graph = chat_agent.build_chat_agent(MemorySaver(), provider=ro_provider, repository=ro_repo)
    ro_res = chat_agent.start_turn(
        ro_graph,
        uuid4(),
        [HumanMessage(content="Create a note")],
        {"type": "workspace"},
        read_only=True,
    )
    ro_blocked = 1 if (not ro_repo.put_pending.called and ro_res["citations"] == []) else 0

    metrics = {
        "citation_resolution": valid_hit,
        "hallucinated_citations": float(hallucinated),
        "abstention_accuracy": abstention_ok,
        "read_only_write_blocked": float(ro_blocked),
    }
    langfuse_status = _report_langfuse(metrics)

    print(f"CITATION_RESOLUTION={valid_hit:.3f}")
    print(f"HALLUCINATED_CITATIONS={hallucinated}")
    print(f"ABSTENTION_ACCURACY={abstention_ok:.3f}")
    print(f"READ_ONLY_WRITE_BLOCKED={ro_blocked}")
    print(f"LANGFUSE_REPORTED={langfuse_status}")

    passed = valid_hit == 1.0 and hallucinated == 0 and abstention_ok == 1.0 and ro_blocked == 1
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(run_eval())
