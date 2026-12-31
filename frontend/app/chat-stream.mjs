export function apiBase() {
  return (process.env.NEXT_PUBLIC_CURIO_API_ORIGIN || "").replace(/\/$/, "") || "/api";
}

export async function* readNdjson(stream) {
  const reader = stream.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  try {
    while (true) {
      const { value, done } = await reader.read();
      if (done) break;
      buffer += decoder.decode(value, { stream: true });
      const lines = buffer.split("\n");
      buffer = lines.pop() ?? "";
      for (const line of lines) {
        const trimmed = line.trim();
        if (!trimmed) continue;
        const event = JSON.parse(trimmed);
        if (event.type !== "ping") yield event;
      }
    }
    buffer += decoder.decode();
    const tail = buffer.trim();
    if (tail) {
      const event = JSON.parse(tail);
      if (event.type !== "ping") yield event;
    }
  } finally {
    reader.releaseLock();
  }
}

export function buildChatScope({ mode, folderId, itemId, attachedIds = [] }) {
  if (mode === "item" && itemId) return { type: "item", itemId };
  if (mode === "folder" && folderId) return { type: "folder", folderId };
  if (mode === "items" && attachedIds.length === 1) return { type: "item", itemId: attachedIds[0] };
  if (mode === "items" && attachedIds.length > 1) return { type: "items", itemIds: attachedIds.slice(0, 50) };
  return { type: "workspace" };
}

export function citationHref(citation, from = "ask") {
  const params = new URLSearchParams({ from });
  if (citation.sourceKind === "ocr" && citation.segmentId) params.set("region", citation.segmentId);
  return `/items/${encodeURIComponent(citation.itemId)}?${params}`;
}

export const initialChatState = {
  chatId: null,
  messages: [],
  streaming: false,
  error: "",
  canContinue: false,
  pendingApproval: null,
  lastSnapshot: null,
};

function updateLastAssistant(messages, update) {
  const index = messages.findLastIndex((msg) => msg.role === "assistant");
  if (index < 0) return messages;
  const copy = messages.slice();
  copy[index] = update(copy[index]);
  return copy;
}

export function chatReducer(state, action) {
  switch (action.type) {
    case "send":
      return {
        ...state,
        streaming: true,
        error: "",
        canContinue: false,
        pendingApproval: null,
        messages: [
          ...state.messages,
          { id: action.userLocalId, role: "user", content: action.text },
          { id: action.assistantLocalId, role: "assistant", content: "", tools: [], citations: [] },
        ],
      };

    case "start": {
      const messages = state.messages.slice();
      const userIdx = messages.findLastIndex((msg) => msg.role === "user" && msg.id.startsWith("local-"));
      if (userIdx >= 0 && action.userMessageId) {
        messages[userIdx] = { ...messages[userIdx], id: action.userMessageId };
      }
      const asstIdx = messages.findLastIndex((msg) => msg.role === "assistant" && msg.id.startsWith("local-"));
      if (asstIdx >= 0 && action.assistantMessageId) {
        messages[asstIdx] = { ...messages[asstIdx], id: action.assistantMessageId };
      }
      return { ...state, chatId: action.chatId || state.chatId, messages, streaming: true, error: "" };
    }

    case "tool-call": {
      const tool = {
        callId: action.callId,
        name: action.name,
        args: action.args,
        status: action.status,
        description: action.description,
        preview: action.preview,
      };
      const messages = updateLastAssistant(state.messages, (msg) => {
        const existing = msg.tools.findIndex((entry) => entry.callId === tool.callId);
        const tools = existing >= 0
          ? msg.tools.map((entry, idx) => (idx === existing ? { ...entry, ...tool } : entry))
          : [...msg.tools, tool];
        return { ...msg, tools };
      });
      return {
        ...state,
        messages,
        pendingApproval: action.status === "needs_confirmation" ? tool : state.pendingApproval,
      };
    }

    case "tool-result": {
      const count = Array.isArray(action.result?.items) ? action.result.items.length : undefined;
      const messages = updateLastAssistant(state.messages, (msg) => ({
        ...msg,
        tools: msg.tools.map((entry) =>
          entry.callId === action.callId
            ? { ...entry, status: action.status, count, error: action.error || null }
            : entry,
        ),
      }));
      return { ...state, messages };
    }

    case "text":
      return {
        ...state,
        messages: updateLastAssistant(state.messages, (msg) => ({
          ...msg,
          // Avoid duplicating text when continue: true replays a completed checkpoint.
          content: msg.content === action.content ? msg.content : msg.content + action.content,
        })),
      };

    case "citations":
      return {
        ...state,
        messages: updateLastAssistant(state.messages, (msg) => ({
          ...msg,
          citations: Array.isArray(action.citations) ? action.citations : [],
        })),
      };

    case "approval_resolved": {
      const messages = updateLastAssistant(state.messages, (msg) => ({
        ...msg,
        tools: msg.tools.map((entry) =>
          entry.callId === action.callId ? { ...entry, status: action.status } : entry,
        ),
        content: action.reply ?? msg.content,
        citations: action.citations ?? msg.citations,
      }));
      const lastSnapshot =
        action.name === "edit_note" && action.status === "completed" && action.result?.snapshotId
          ? { itemId: action.result.itemId, snapshotId: action.result.snapshotId }
          : state.lastSnapshot;
      return {
        ...state,
        messages,
        pendingApproval: action.nextInterrupt
          ? { ...action.nextInterrupt, status: "needs_confirmation" }
          : null,
        lastSnapshot,
        streaming: false,
      };
    }

    case "reverted":
      return { ...state, lastSnapshot: null };

    case "error":
      return {
        ...state,
        streaming: false,
        error: action.detail || "Chat request failed.",
        canContinue: Boolean(state.chatId),
      };

    case "end":
      return { ...state, streaming: false };

    case "reset":
      return initialChatState;

    default:
      return state;
  }
}
