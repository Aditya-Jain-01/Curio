"use client";

import Link from "next/link";
import { useCallback, useReducer, useRef } from "react";
import { apiBase, chatReducer, citationHref, initialChatState, readNdjson } from "./chat-stream.mjs";

async function postJson(path, body, signal) {
  const response = await fetch(`${apiBase()}${path}`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
    cache: "no-store",
    signal,
  });
  if (!response.ok) {
    const data = await response.json().catch(() => null);
    const detail = data?.detail;
    throw new Error(typeof detail === "string" ? detail : `Request failed (${response.status}).`);
  }
  return response;
}

export function useChatStream({ onMutated } = {}) {
  const [state, dispatch] = useReducer(chatReducer, initialChatState);
  const controllerRef = useRef(null);

  const runStream = useCallback(async (body) => {
    controllerRef.current?.abort();
    const controller = new AbortController();
    controllerRef.current = controller;
    try {
      const response = await postJson("/v2/chatbot", body, controller.signal);
      if (!response.body) throw new Error("Streaming is unavailable in this browser.");
      for await (const event of readNdjson(response.body)) {
        dispatch(event);
      }
    } catch (error) {
      if (error.name !== "AbortError") dispatch({ type: "error", detail: error.message });
    }
  }, []);

  const sendMessage = useCallback(
    (text, scope) => {
      const trimmed = text.trim();
      if (!trimmed || state.streaming) return;
      const history = [
        ...state.messages
          .filter((msg) => (msg.role === "user" || msg.role === "assistant") && msg.content.trim())
          .map(({ role, content }) => ({ role, content })),
        { role: "user", content: trimmed },
      ].slice(-30);
      dispatch({
        type: "send",
        userLocalId: `local-${crypto.randomUUID()}`,
        assistantLocalId: `local-${crypto.randomUUID()}`,
        text: trimmed,
      });
      return runStream({ chatId: state.chatId, history, scope });
    },
    [runStream, state.chatId, state.messages, state.streaming],
  );

  const continueStream = useCallback(
    (scope) => {
      if (!state.chatId || state.streaming) return;
      return runStream({ chatId: state.chatId, scope, continue: true });
    },
    [runStream, state.chatId, state.streaming],
  );

  const decideTool = useCallback(
    async (callId, decision) => {
      try {
        const res = await postJson("/v2/chatbot/tools/call", {
          callId,
          decision,
          chatId: state.chatId,
        });
        const data = await res.json();
        dispatch({ type: "approval_resolved", ...data });
        if (data.status === "completed") onMutated?.();
      } catch (error) {
        dispatch({ type: "error", detail: error.message });
      }
    },
    [onMutated, state.chatId],
  );

  const revertSnapshot = useCallback(
    async (itemId, snapshotId) => {
      try {
        const res = await postJson(`/v2/notepads/${encodeURIComponent(itemId)}/snapshots/${encodeURIComponent(snapshotId)}/revert`, {});
        await res.json();
        dispatch({ type: "reverted" });
        onMutated?.();
      } catch (error) {
        dispatch({ type: "error", detail: error.message });
      }
    },
    [onMutated],
  );

  const reset = useCallback(() => {
    controllerRef.current?.abort();
    dispatch({ type: "reset" });
  }, []);

  return { state, sendMessage, continueStream, decideTool, revertSnapshot, reset };
}

export function ChatThread({ state, onDecide, onContinue, onRevert, onCite, activeItemId = "", from = "ask" }) {
  const approval = state.pendingApproval;
  return (
    <div aria-live="polite">
      {state.messages.map((msg) => (
        <article key={msg.id} className="ask-turn">
          {msg.role === "user" ? (
            <h2>{msg.content}</h2>
          ) : (
            <div className="panel ask-answer">
              {msg.tools?.length > 0 && (
                <div className="actions">
                  {msg.tools.map((tool) => (
                    <details key={tool.callId}>
                      <summary>
                        {tool.name} · {tool.status}
                        {typeof tool.count === "number" ? ` (${tool.count})` : ""}
                      </summary>
                      {tool.error && <p role="alert">{tool.error}</p>}
                      {tool.description && <p>{tool.description}</p>}
                    </details>
                  ))}
                </div>
              )}
              {msg.content ? <p>{msg.content}</p> : state.streaming ? <p role="status">Thinking…</p> : null}
              {msg.citations?.length > 0 && (
                <ol>
                  {msg.citations.map((citation, index) => {
                    const localOcr =
                      onCite &&
                      activeItemId &&
                      citation.itemId === activeItemId &&
                      citation.sourceKind === "ocr" &&
                      citation.segmentId;
                    return (
                      <li key={`${citation.itemId}:${citation.segmentId || index}`}>
                        {localOcr ? (
                          <button type="button" className="secondary citation-button" onClick={() => onCite(citation.segmentId)}>
                            [{index + 1}] OCR region
                          </button>
                        ) : (
                          <Link href={citationHref(citation, from)}>
                            [{index + 1}] {citation.sourceKind || "Source"}
                          </Link>
                        )}
                      </li>
                    );
                  })}
                </ol>
              )}
            </div>
          )}
        </article>
      ))}

      {approval && (
        <section className="panel" aria-label="Approval required">
          <h3>Approval required: {approval.name}</h3>
          {approval.description && <p>{approval.description}</p>}
          {approval.name === "edit_note" && approval.preview?.changes?.map((change, index) => (
            <pre key={index}>
              {`- ${change.search}\n+ ${change.replace}`}
            </pre>
          ))}
          {approval.name !== "edit_note" && approval.preview && (
            <pre>{JSON.stringify(approval.preview, null, 2)}</pre>
          )}
          <div className="actions">
            <button type="button" onClick={() => onDecide(approval.callId, "approve")}>Approve</button>
            <button type="button" className="secondary" onClick={() => onDecide(approval.callId, "reject")}>Reject</button>
          </div>
        </section>
      )}

      {state.lastSnapshot && (
        <div className="actions">
          <button
            type="button"
            className="secondary"
            onClick={() => onRevert(state.lastSnapshot.itemId, state.lastSnapshot.snapshotId)}
          >
            Revert note edit
          </button>
        </div>
      )}

      {state.error && (
        <p className="feedback" role="alert">
          {state.error}{" "}
          {state.canContinue && (
            <button type="button" className="secondary" onClick={onContinue}>Continue stream</button>
          )}
        </p>
      )}
    </div>
  );
}
