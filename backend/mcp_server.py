from argparse import ArgumentParser
from uuid import UUID, uuid4

from langchain_core.messages import HumanMessage

from backend.business_logic import chat_agent, folders, memories, retrieval, saved_items
from backend.data_access import database


READ_ONLY_TOOLS = ("search_curio", "get_item", "ask_curio", "search_memories")


def _require_query(value: str, label: str = "query") -> str:
    cleaned = " ".join((value or "").split())
    if not cleaned:
        raise ValueError(f"Provide a non-empty {label}")
    return cleaned


def _validate_limit(limit: int) -> int:
    value = int(limit)
    if not 1 <= value <= 50:
        raise ValueError("limit must be between 1 and 50")
    return value


def _validate_color(color: list[int] | None) -> tuple[int, int, int] | None:
    if color is None:
        return None
    if len(color) != 3 or any(not 0 <= int(channel) <= 255 for channel in color):
        raise ValueError("color must contain 3 RGB integers between 0 and 255")
    return int(color[0]), int(color[1]), int(color[2])


def search_curio(
    query: str,
    kinds: list[str] | None = None,
    folder_id: str | None = None,
    tag_ids: list[str] | None = None,
    color: list[int] | None = None,
    limit: int = 10,
) -> dict:
    """Search Curio's saved library using the shared hybrid retrieval engine."""
    params: dict = {
        "query": _require_query(query),
        "limit": _validate_limit(limit),
    }
    if kinds:
        params["kinds"] = list(kinds)
    if folder_id:
        resolved = folders.resolve_folder_ref(folder_id)
        params["parentIds"] = [str(resolved)]
    if tag_ids:
        params["tagIds"] = list(tag_ids)
    rgb = _validate_color(color)
    if rgb is not None:
        params["color"] = rgb

    result = retrieval.search(params)
    return {
        "total": result["total"],
        "hasMore": result["hasMore"],
        "hits": [
            {
                "itemId": hit["itemId"],
                "kind": hit["kind"],
                "title": hit.get("title"),
                "mediaType": hit.get("mediaType"),
                "category": hit.get("category"),
                "score": hit["score"],
                "matchReason": hit["matchReason"],
                "chunks": [
                    {
                        "segmentId": chunk["segmentId"],
                        "sourceKind": chunk["sourceKind"],
                        "text": chunk["text"],
                        "boundingBox": chunk.get("boundingBox"),
                        "pageNumber": chunk.get("pageNumber"),
                        "timeStart": chunk.get("timeStart"),
                        "timeEnd": chunk.get("timeEnd"),
                        "score": chunk.get("score"),
                    }
                    for chunk in hit.get("chunks", [])
                ],
            }
            for hit in result["hits"]
        ],
    }


def get_item(item_id: str) -> dict:
    """Read a saved item and its raw OCR evidence without exposing storage internals."""
    try:
        item_uuid = UUID(str(item_id))
    except ValueError as error:
        raise ValueError("Invalid item_id") from error

    item = saved_items.get_item(item_uuid)
    if item is None:
        return {"found": False, "itemId": item_uuid.hex}

    evidence = saved_items.list_extracted_text(item_uuid) or []
    return {
        "found": True,
        "itemId": item["saved_item_id"],
        "kind": item.get("kind", "image"),
        "title": item.get("title"),
        "description": item.get("description"),
        "category": item.get("category"),
        "note": item.get("note"),
        "url": item.get("url"),
        "tags": list(item.get("tags") or []),
        "images": [
            {
                "position": image.get("position", 0),
                "originalFilename": image.get("original_filename"),
                "width": image.get("width"),
                "height": image.get("height"),
                "accessState": image.get("access_state"),
            }
            for image in (item.get("images") or [])
        ],
        "ocrEvidence": [
            {
                "segmentId": str(row["id"]),
                "rawText": row["raw_text"],
                "position": row["position"],
                "boundingBox": row.get("bounding_box"),
            }
            for row in evidence
        ],
    }


def ask_curio(question: str, scope: dict | None = None) -> dict:
    """Ask Curio's agent a read-only question grounded in verified evidence citations."""
    prompt = _require_query(question, label="question")
    raw_scope = scope or {"type": "workspace"}
    chat_agent.normalize_scope(raw_scope)
    with chat_agent.open_chat_agent() as graph:
        result = chat_agent.start_turn(
            graph,
            uuid4(),
            [HumanMessage(content=prompt)],
            raw_scope,
            read_only=True,
        )
    return {
        "answer": result["reply"],
        "citations": result.get("citations", []),
        "readOnly": True,
    }


def search_memories(query: str, expand_queries: bool = False, limit: int = 10) -> dict:
    """Search Curio's long-term memory tree with optional query expansion."""
    result = memories.search_memories(
        _require_query(query),
        expand_queries=bool(expand_queries),
        limit=_validate_limit(limit),
    )
    return {
        "queries": result["queries"],
        "total": result["total"],
        "hits": result["hits"],
    }


def create_mcp_server(*, fastmcp_cls=None):
    """Build a read-only FastMCP server exposing Curio's four retrieval tools."""
    if fastmcp_cls is None:
        try:
            from mcp.server.fastmcp import FastMCP as fastmcp_cls
        except ImportError as error:
            raise RuntimeError("Install the optional mcp extra first: uv sync --extra mcp") from error

    server = fastmcp_cls("Curio")
    for tool_fn in (search_curio, get_item, ask_curio, search_memories):
        server.tool()(tool_fn)
    return server


def main() -> None:
    parser = ArgumentParser(description="Run Curio's read-only MCP server")
    parser.add_argument(
        "--transport",
        choices=("stdio", "sse", "streamable-http"),
        default="stdio",
    )
    args = parser.parse_args()
    server = create_mcp_server()
    database.init_pool()
    try:
        server.run(transport=args.transport)
    finally:
        database.close_pool()


if __name__ == "__main__":
    main()
