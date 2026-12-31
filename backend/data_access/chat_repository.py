from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

from backend.data_access import database, enrichment_repository


def ensure_session(chat_id, title=None):
    with database.connect() as conn:
        return conn.execute("""
            INSERT INTO curio.chat_session (id, title) VALUES (%s, %s)
            ON CONFLICT (id) DO UPDATE SET updated_at = clock_timestamp()
            RETURNING id, title, created_at, updated_at
        """, (chat_id, title)).fetchone()


def save_message(chat_id, role, content, *, message_id=None, scope=None, parts=None, citations=None):
    message_id = message_id or uuid4()
    with database.connect() as conn:
        inserted = conn.execute("""
            INSERT INTO curio.chat_message (id, chat_id, role, content, scope_json, parts_json, citations_json)
            VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (id) DO NOTHING RETURNING id
        """, (message_id, chat_id, role, content, Jsonb(scope), Jsonb(parts), Jsonb(citations))).fetchone()
        if inserted:
            conn.execute("UPDATE curio.chat_session SET updated_at = clock_timestamp() WHERE id = %s", (chat_id,))
        elif not conn.execute("""
            SELECT 1 FROM curio.chat_message WHERE id = %s AND chat_id = %s AND role = %s AND content = %s
        """, (message_id, chat_id, role, content)).fetchone():
            raise ValueError("Message ID is already in use")
    return message_id


def list_messages(chat_id, limit=30):
    with database.connect() as conn:
        return list(reversed(conn.execute("""
            SELECT id, role, content, scope_json, parts_json, citations_json, created_at
            FROM curio.chat_message WHERE chat_id = %s ORDER BY created_at DESC, id DESC LIMIT %s
        """, (chat_id, limit)).fetchall()))


def put_pending(chat_id, call_id, name, args, description):
    with database.connect() as conn:
        conn.execute("""
            INSERT INTO curio.pending_tool_call (chat_id, call_id, name, args_json, status, description)
            VALUES (%s, %s, %s, %s, 'needs_confirmation', %s) ON CONFLICT (call_id) DO NOTHING
        """, (chat_id, call_id, name, Jsonb(args), description))
        row = conn.execute("""
            SELECT * FROM curio.pending_tool_call WHERE chat_id = %s AND call_id = %s
        """, (chat_id, call_id)).fetchone()
        if row is None or row["name"] != name or row["args_json"] != args:
            raise ValueError("Tool call ID is already in use")
        return row


def get_tool_call(chat_id, call_id):
    with database.connect() as conn:
        return conn.execute("""
            SELECT * FROM curio.pending_tool_call WHERE chat_id = %s AND call_id = %s
        """, (chat_id, call_id)).fetchone()


def get_tool_call_by_id(call_id):
    with database.connect() as conn:
        return conn.execute("""
            SELECT * FROM curio.pending_tool_call WHERE call_id = %s
        """, (call_id,)).fetchone()


def decide_tool_call(chat_id, call_id, decision, execute):
    if decision not in {"approve", "reject"}:
        raise ValueError("Choose approve or reject")
    with database.connect() as conn:
        row = conn.execute("""
            SELECT * FROM curio.pending_tool_call WHERE chat_id = %s AND call_id = %s FOR UPDATE
        """, (chat_id, call_id)).fetchone()
        if row is None:
            raise ValueError("Tool call does not belong to this chat")
        if row["status"] in ("completed", "failed", "rejected"):
            return row
        if row["status"] != "needs_confirmation":
            raise ValueError("Tool call is not awaiting confirmation")

        result = None
        status = "rejected"
        if decision == "approve":
            conn.execute("UPDATE curio.pending_tool_call SET status = 'approved' WHERE call_id = %s", (call_id,))
            try:
                with conn.transaction():
                    result = execute(conn, row["name"], row["args_json"])
                status = "completed"
            except ValueError as error:
                status, result = "failed", {"error": str(error)}
        return conn.execute("""
            UPDATE curio.pending_tool_call SET status = %s, result_json = %s WHERE call_id = %s RETURNING *
        """, (status, Jsonb(result), call_id)).fetchone()


def _lock_note(conn, item_id):
    row = conn.execute("""
        SELECT note FROM curio.saved_content WHERE id = %s AND kind = 'note' FOR UPDATE
    """, (item_id,)).fetchone()
    if row is None:
        raise ValueError("Saved note not found")
    return row["note"] or ""


def _replace_note(conn, item_id, previous, updated):
    snapshot_id = uuid4()
    conn.execute("""
        INSERT INTO curio.note_snapshot (id, saved_content_id, snapshot_number, content)
        SELECT %s, %s, COALESCE(max(snapshot_number), 0) + 1, %s
        FROM curio.note_snapshot WHERE saved_content_id = %s
    """, (snapshot_id, item_id, previous, item_id))
    conn.execute("UPDATE curio.saved_content SET note = %s WHERE id = %s", (updated, item_id))
    enrichment_repository.enqueue_embed_stage(conn, item_id)
    # A new segment ID prevents an in-flight embed for the previous text from indexing the edit.
    conn.execute("DELETE FROM curio.evidence_segment WHERE saved_content_id = %s AND source_kind = 'note'", (item_id,))
    if updated.strip():
        conn.execute("""
            INSERT INTO curio.evidence_segment (id, saved_content_id, raw_text, source_kind)
            VALUES (%s, %s, %s, 'note')
        """, (uuid4(), item_id, updated))
    return {"itemId": UUID(str(item_id)).hex, "snapshotId": str(snapshot_id)}


def replace_note(conn, item_id, expected, updated):
    current = _lock_note(conn, item_id)
    if current != expected:
        raise ValueError("The note changed after the preview. Request a new edit.")
    if updated == current:
        raise ValueError("The edit makes no changes")
    return _replace_note(conn, item_id, current, updated)


def revert_snapshot(item_id, snapshot_id):
    with database.connect() as conn:
        current = _lock_note(conn, item_id)
        snapshot = conn.execute("""
            SELECT content FROM curio.note_snapshot WHERE id = %s AND saved_content_id = %s
        """, (snapshot_id, item_id)).fetchone()
        if snapshot is None:
            raise ValueError("Snapshot does not belong to this note")
        if snapshot["content"] == current:
            return {"itemId": UUID(str(item_id)).hex, "snapshotId": None}
        return _replace_note(conn, item_id, current, snapshot["content"])


_SCOPE = """
    item.trashed_at IS NULL
    AND (%(items)s::uuid[] IS NULL OR item.id = ANY(%(items)s::uuid[]))
    AND (%(scope_folder)s::uuid IS NULL OR EXISTS (
        SELECT 1 FROM curio.folder_item AS member
        WHERE member.saved_item_id = item.id AND member.folder_id = %(scope_folder)s::uuid
    ))
"""


def _scope_params(scope):
    return {"items": scope.get("itemIds") or None, "scope_folder": scope.get("folderId")}


def validate_scope(scope):
    with database.connect() as conn:
        if scope.get("folderId") and not conn.execute("SELECT 1 FROM curio.folder WHERE id = %s", (scope["folderId"],)).fetchone():
            raise ValueError("Scope folder not found")
        if scope.get("itemIds"):
            row = conn.execute(
                "SELECT count(*) AS total FROM curio.saved_content WHERE id = ANY(%s::uuid[]) AND trashed_at IS NULL",
                (scope["itemIds"],),
            ).fetchone()
            if row["total"] != len(scope["itemIds"]):
                raise ValueError("A scoped item was not found")


def item_detail(scope, item_id):
    with database.connect() as conn:
        item = conn.execute(f"""
            SELECT replace(item.id::text, '-', '') AS "itemId", item.kind, item.title, item.note, item.tags,
                   COALESCE((SELECT jsonb_agg(segment) FROM (
                       SELECT evidence.id AS "segmentId", evidence.source_kind AS "sourceKind", left(evidence.raw_text, 900) AS text
                       FROM curio.evidence_segment AS evidence
                       LEFT JOIN curio.asset_access AS access ON access.id = evidence.media_asset_id
                       WHERE evidence.saved_content_id = item.id AND
                             (evidence.media_asset_id IS NULL OR access.state = 'ready')
                       ORDER BY evidence.id LIMIT 6
                   ) AS segment), '[]'::jsonb) AS chunks
            FROM curio.saved_content AS item WHERE item.id = %(id)s AND {_SCOPE}
        """, {**_scope_params(scope), "id": item_id}).fetchone()
    if item is None:
        raise ValueError("Item not found in the current scope")
    return item


def list_folder(scope, folder_id):
    if scope.get("folderId") and UUID(scope["folderId"]) != UUID(str(folder_id)):
        raise ValueError("Folder is outside the current scope")
    with database.connect() as conn:
        return conn.execute(f"""
            SELECT replace(item.id::text, '-', '') AS "itemId", item.kind, item.title
            FROM curio.saved_content AS item JOIN curio.folder_item AS member ON member.saved_item_id = item.id
            WHERE member.folder_id = %(folder)s AND {_SCOPE}
            ORDER BY item.created_at DESC, item.id DESC LIMIT 20
        """, {**_scope_params(scope), "folder": folder_id}).fetchall()


def folder_name(folder_id):
    with database.connect() as conn:
        row = conn.execute("SELECT name FROM curio.folder WHERE id = %s", (folder_id,)).fetchone()
    if row is None:
        raise ValueError("Destination folder not found")
    return row["name"]


def apply_write(conn, scope, name, args):
    if name == "create_note":
        item_id = uuid4()
        database.insert_item(conn, item_id, args["text"], kind="note", title=args["title"])
        if scope.get("folderId"):
            conn.execute("INSERT INTO curio.folder_item (folder_id, saved_item_id) VALUES (%s, %s)",
                         (scope["folderId"], item_id))
        return {"itemId": item_id.hex}

    item_id = args["itemId"]
    row = conn.execute(f"""
        SELECT item.tags FROM curio.saved_content AS item WHERE item.id = %(id)s AND {_SCOPE} FOR UPDATE
    """, {**_scope_params(scope), "id": item_id}).fetchone()
    if row is None:
        raise ValueError("Item not found in the current scope")
    if name == "edit_note":
        return replace_note(conn, item_id, args["before"], args["after"])
    if name == "apply_tags":
        labels = {}
        for tag in (*row["tags"], *args["tags"]):
            labels.setdefault(" ".join(tag.split()).casefold(), tag)
        tags = list(labels.values())
        if len(tags) > 50:
            raise ValueError("An item can have at most 50 tags")
        conn.execute("UPDATE curio.saved_content SET tags = %s WHERE id = %s", (tags, item_id))
        return {"itemId": UUID(item_id).hex, "tags": tags}
    if name == "move_to_folder":
        target = args["folderId"]
        if not conn.execute("SELECT 1 FROM curio.folder WHERE id = %s FOR KEY SHARE", (target,)).fetchone():
            raise ValueError("Destination folder no longer exists")
        conn.execute("""
            INSERT INTO curio.folder_item (folder_id, saved_item_id) VALUES (%s, %s) ON CONFLICT DO NOTHING
        """, (target, item_id))
        if scope.get("folderId") and scope["folderId"] != target:
            conn.execute("DELETE FROM curio.folder_item WHERE folder_id = %s AND saved_item_id = %s",
                         (scope["folderId"], item_id))
        return {"itemId": UUID(item_id).hex, "folderId": target}
    raise ValueError("Unknown write tool")
