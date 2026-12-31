import json
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints


Text = Annotated[str, StringConstraints(min_length=1, max_length=10_000, pattern=r"^[^\x00]*$")]
Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80, pattern=r"^[^,\x00]*$")]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500, pattern=r"^[^\x00]*$")]


class ToolArgs(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SearchLibrary(ToolArgs):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000, pattern=r"^[^\x00]*$")]


class GetItem(ToolArgs):
    itemId: UUID


class ListFolder(ToolArgs):
    folderId: UUID


class SearchMemories(ToolArgs):
    query: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000, pattern=r"^[^\x00]*$")]
    expandQueries: bool = False
    limit: int = Field(default=6, ge=1, le=20)


class ApplyTags(GetItem):
    tags: list[Tag] = Field(min_length=1, max_length=50)


class MoveToFolder(GetItem, ListFolder):
    pass


class CreateNote(ToolArgs):
    title: Title
    text: Text


class Change(ToolArgs):
    mode: Literal["replace"] = "replace"
    search: Text
    replace: Annotated[str, StringConstraints(max_length=10_000, pattern=r"^[^\x00]*$")]
    location: int | None = Field(default=None, ge=0)


class EditNote(GetItem):
    changes: list[Change] = Field(min_length=1, max_length=12)


READ = {
    "search_library": (SearchLibrary, "Find evidence in the selected scope."),
    "get_item_detail": (GetItem, "Read an item and a bounded set of evidence in scope."),
    "list_folder": (ListFolder, "List items in a folder within the selected scope."),
    "search_memories": (SearchMemories, "Search long-term memories with optional query expansion and source links."),
}
WRITE = {
    "apply_tags": (ApplyTags, "Propose adding tags to a saved item."),
    "move_to_folder": (MoveToFolder, "Propose filing an item in a folder. In folder scope, move it from that folder."),
    "create_note": (CreateNote, "Propose creating a note in workspace or folder scope."),
    "edit_note": (EditNote, "Propose exact text replacements in an existing note."),
}


def tool_definitions(registry):
    return [
        {"type": "function", "function": {"name": name, "description": description,
         "parameters": schema.model_json_schema()}}
        for name, (schema, description) in registry.items()
    ]


def untrusted_data(data):
    # JSON escaping prevents saved content from closing the data delimiter.
    content = json.dumps(data, ensure_ascii=False, default=str).replace("<", "\\u003c").replace(">", "\\u003e")
    return f"<curio_untrusted_data>\n{content}\n</curio_untrusted_data>"


def read_tool(repo, search, scope, name, args, *, memory_search=None):
    if name == "search_memories":
        from backend.business_logic import memories

        finder = memory_search or memories.search_memories
        hits = finder(
            args["query"],
            expand_queries=args.get("expandQueries", False),
            limit=args.get("limit", 6),
        )["hits"]
        return [
            {
                "memoryId": hit["id"],
                "conceptName": hit.get("conceptName"),
                "content": hit["content"][:900],
                "inferred": hit.get("inferred", True),
                "immutable": hit.get("immutable", False),
                "sourceItemId": hit.get("sourceItemId"),
                "sourceSegmentId": hit.get("sourceSegmentId"),
                "score": hit.get("score"),
            }
            for hit in hits
        ]
    if name == "search_library":
        result = search({"query": args["query"], "limit": 8, "_item_ids": scope.get("itemIds", []),
                         "parentIds": [scope["folderId"]] if scope.get("folderId") else []})["hits"]
    elif name == "get_item_detail":
        item = repo.item_detail(scope, args["itemId"])
        result = [{**item, "note": (item["note"] or "")[:1800]}]
    else:
        result = repo.list_folder(scope, args["folderId"])
    return [{**item, "chunks": [
        {**chunk, "text": chunk["text"][:900]} for chunk in item.get("chunks", [])[:5]
    ]} for item in result]


def write_preview(repo, scope, name, args):
    if name == "create_note":
        if scope.get("itemIds"):
            raise ValueError("Open workspace or folder scope to create a note")
        return args, "Create a note", {"title": args["title"], "text": args["text"], "folderId": scope.get("folderId")}

    item = repo.item_detail(scope, args["itemId"])
    if name == "edit_note":
        if item["kind"] != "note":
            raise ValueError("Only saved notes can be edited by this tool")
        before = after = item["note"] or ""
        diff = []
        for change in args["changes"]:
            search, replacement, location = change["search"], change["replace"], change["location"]
            if location is None:
                location = after.find(search)
                if location < 0 or after.find(search, location + 1) >= 0:
                    raise ValueError("Each replacement must match exactly once or specify a location")
            if not after.startswith(search, location):
                raise ValueError("The proposed replacement does not match the note")
            after = after[:location] + replacement + after[location + len(search):]
            diff.append({**change, "location": location})
        if after == before or len(after) > max(10_000, len(before)):
            raise ValueError("Edit must change the note within its size limit")
        return {"itemId": args["itemId"], "before": before, "after": after, "changes": diff}, "Edit a saved note", {
            "itemId": args["itemId"], "title": item["title"], "changes": diff,
        }
    if name == "apply_tags":
        tags = [" ".join(tag.split()) for tag in args["tags"]]
        args = {**args, "tags": tags}
        return args, "Add tags to a saved item", {**args, "title": item["title"]}
    folder = repo.folder_name(args["folderId"])
    description = "Move item to another folder" if scope.get("folderId") else "Add item to a folder"
    return args, description, {**args, "folderName": folder, "sourceFolderId": scope.get("folderId"), "title": item["title"]}
