CREATE TABLE IF NOT EXISTS curio.chat_session (
    id uuid PRIMARY KEY,
    title text,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS curio.chat_message (
    id uuid PRIMARY KEY,
    chat_id uuid NOT NULL REFERENCES curio.chat_session(id) ON DELETE CASCADE,
    role text NOT NULL CHECK (role IN ('user', 'assistant', 'tool')),
    content text NOT NULL,
    scope_json jsonb,
    parts_json jsonb,
    citations_json jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_chat_message_history ON curio.chat_message (chat_id, created_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS curio.pending_tool_call (
    call_id text PRIMARY KEY,
    chat_id uuid NOT NULL REFERENCES curio.chat_session(id) ON DELETE CASCADE,
    name text NOT NULL,
    args_json jsonb NOT NULL,
    status text NOT NULL CHECK (status IN ('pending','needs_confirmation','approved','rejected','completed','failed')),
    description text,
    result_json jsonb,
    created_at timestamptz NOT NULL DEFAULT now()
);

CREATE INDEX IF NOT EXISTS idx_pending_tool_call_chat ON curio.pending_tool_call (chat_id, created_at);

CREATE TABLE IF NOT EXISTS curio.note_snapshot (
    id uuid PRIMARY KEY,
    saved_content_id uuid NOT NULL REFERENCES curio.saved_content(id) ON DELETE CASCADE,
    snapshot_number int NOT NULL CHECK (snapshot_number > 0),
    content text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    UNIQUE (saved_content_id, snapshot_number)
);
