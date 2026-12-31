import assert from "node:assert/strict";
import test from "node:test";
import {
  buildChatScope,
  chatReducer,
  citationHref,
  initialChatState,
  readNdjson,
} from "../app/chat-stream.mjs";

function streamFromChunks(chunks) {
  const encoder = new TextEncoder();
  return new ReadableStream({
    start(controller) {
      for (const chunk of chunks) controller.enqueue(encoder.encode(chunk));
      controller.close();
    },
  });
}

test("readNdjson buffers split chunks, handles tail line, and skips ping", async () => {
  const stream = streamFromChunks([
    '{"type":"start","chatId":"c1"}\n{"type":"pi',
    'ng"}\n{"type":"text","content":"Café"}\n',
    '{"type":"end","status":"completed"}',
  ]);
  const events = [];
  for await (const event of readNdjson(stream)) events.push(event);
  assert.deepEqual(events, [
    { type: "start", chatId: "c1" },
    { type: "text", content: "Café" },
    { type: "end", status: "completed" },
  ]);
});

test("chatReducer reconciles optimistic IDs, tools, citations, and approval snapshot", () => {
  let state = chatReducer(initialChatState, {
    type: "send",
    userLocalId: "local-u1",
    assistantLocalId: "local-a1",
    text: "Edit my note",
  });
  state = chatReducer(state, {
    type: "start",
    chatId: "chat-1",
    userMessageId: "srv-u1",
    assistantMessageId: "srv-a1",
  });
  assert.equal(state.chatId, "chat-1");
  assert.deepEqual(state.messages.map((m) => m.id), ["srv-u1", "srv-a1"]);

  state = chatReducer(state, { type: "tool-call", callId: "t1", name: "search_library", status: "running" });
  state = chatReducer(state, { type: "tool-result", callId: "t1", status: "completed", result: { items: [{}, {}] } });
  assert.equal(state.messages[1].tools[0].count, 2);

  state = chatReducer(state, {
    type: "tool-call",
    callId: "w1",
    name: "edit_note",
    status: "needs_confirmation",
    description: "Edit a saved note",
    preview: { itemId: "item-1", changes: [{ mode: "replace", search: "old", replace: "new" }] },
  });
  assert.equal(state.pendingApproval.callId, "w1");

  state = chatReducer(state, {
    type: "approval_resolved",
    callId: "w1",
    name: "edit_note",
    status: "completed",
    result: { itemId: "item-1", snapshotId: "snap-1" },
    reply: "Edit note completed",
    citations: [{ itemId: "item-1", segmentId: "seg-1", sourceKind: "ocr" }],
  });
  assert.equal(state.pendingApproval, null);
  assert.deepEqual(state.lastSnapshot, { itemId: "item-1", snapshotId: "snap-1" });
  assert.equal(state.messages[1].content, "Edit note completed");
  assert.equal(state.messages[1].citations[0].segmentId, "seg-1");

  // Replaying completed text does not double-append.
  state = chatReducer(state, { type: "text", content: "Edit note completed" });
  assert.equal(state.messages[1].content, "Edit note completed");

  state = chatReducer(state, { type: "reverted" });
  assert.equal(state.lastSnapshot, null);

  state = chatReducer(state, { type: "error", detail: "Drop" });
  assert.equal(state.canContinue, true);
});

test("buildChatScope handles all modes and caps items at 50", () => {
  assert.deepEqual(buildChatScope({ mode: "workspace" }), { type: "workspace" });
  assert.deepEqual(buildChatScope({ mode: "folder", folderId: "f1" }), { type: "folder", folderId: "f1" });
  assert.deepEqual(buildChatScope({ mode: "item", itemId: "i1" }), { type: "item", itemId: "i1" });
  assert.deepEqual(buildChatScope({ mode: "items", attachedIds: ["i1"] }), { type: "item", itemId: "i1" });
  const many = Array.from({ length: 60 }, (_, idx) => `id-${idx}`);
  assert.equal(buildChatScope({ mode: "items", attachedIds: many }).itemIds.length, 50);
});

test("citationHref includes OCR region only for OCR segments", () => {
  assert.equal(
    citationHref({ itemId: "i1", segmentId: "s1", sourceKind: "ocr" }, "ask"),
    "/items/i1?from=ask&region=s1",
  );
  assert.equal(
    citationHref({ itemId: "i1", segmentId: "s2", sourceKind: "note" }, "library"),
    "/items/i1?from=library",
  );
});
