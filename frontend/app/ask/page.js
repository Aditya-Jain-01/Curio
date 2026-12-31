"use client";

import { useState } from "react";
import { sourceTitle } from "../browse";
import { buildChatScope } from "../chat-stream.mjs";
import { mediaLabels } from "../library";
import { useResource } from "../resources";
import { ChatThread, useChatStream } from "../use-chat-stream";
import { askSourcesPath, MAX_ATTACHED, resetAskScope, toggleAttachment } from "./sources.mjs";

const notifyChanged = () => window.dispatchEvent(new Event("curio:saved-items-changed"));

export default function Ask() {
  const [mode, setMode] = useState("workspace");
  const [folderId, setFolderId] = useState("");
  const [category, setCategory] = useState("");
  const [after, setAfter] = useState("");
  const [attached, setAttached] = useState([]);
  const sources = useResource(askSourcesPath(category, after));
  const facets = useResource("/saved-items/facets");
  const folders = useResource("/folders");
  const chat = useChatStream({ onMutated: notifyChanged });
  const categories = facets.data?.categories ?? [];
  const folderList = folders.data ?? [];
  const scoped = sources.data?.items ?? [];
  const effectiveMode = attached.length ? "items" : mode;
  const activeScope = buildChatScope({ mode: effectiveMode, folderId, attachedIds: attached });

  function changeMode(nextMode) {
    setMode(nextMode);
    if (nextMode !== "items") setAttached([]);
    chat.reset();
  }

  function ask(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const question = new FormData(form).get("question").trim();
    if (!question || chat.state.streaming) return;
    chat.sendMessage(question, activeScope);
    form.reset();
  }

  return (
    <section className="ask-screen">
      <div className="ask-reading">
        <header className="ask-scope">
          <h1>Ask</h1>
          <label>Scope{" "}
            <select value={effectiveMode} disabled={chat.state.streaming} onChange={(event) => changeMode(event.target.value)}>
              <option value="workspace">Workspace</option>
              <option value="folder">Folder</option>
              {attached.length > 0 && <option value="items">Selected items ({attached.length})</option>}
            </select>
          </label>
          {effectiveMode === "folder" && (
            <label>Folder{" "}
              <select value={folderId} disabled={chat.state.streaming} onChange={(event) => { setFolderId(event.target.value); chat.reset(); }}>
                <option value="">Choose folder</option>
                {folderList.map((folder) => <option key={folder.id} value={folder.id}>{folder.name}</option>)}
              </select>
            </label>
          )}
        </header>
        {sources.error && <p className="feedback" role="alert">{sources.error} <button className="secondary" onClick={sources.reload}>Retry</button></p>}
        {!chat.state.messages.length && (
          <p className="panel">Ask a question across your workspace, a folder, or selected items.</p>
        )}
        <ChatThread
          state={chat.state}
          onDecide={chat.decideTool}
          onContinue={() => chat.continueStream(activeScope)}
          onRevert={chat.revertSnapshot}
          from="ask"
        />
        <form className="ask-composer" onSubmit={ask}>
          <input
            name="question"
            aria-label="Question"
            maxLength={1000}
            required
            disabled={chat.state.streaming}
            placeholder={chat.state.messages.length ? "Ask a follow-up…" : "Ask about your sources…"}
          />
          <button type="submit" disabled={chat.state.streaming}>
            {chat.state.streaming ? "Thinking…" : "Send"}
          </button>
        </form>
      </div>
      <aside className="panel ask-sources" aria-labelledby="ask-sources-heading">
        <header><h2 id="ask-sources-heading">Sources</h2><span className="status-chip">{attached.length} attached</span></header>
        <label>Filter{" "}
          <select value={category} disabled={chat.state.streaming} onChange={(event) => {
            const next = resetAskScope(event.target.value);
            setCategory(next.scope);
            setAfter(next.after);
            setAttached(next.attached);
            chat.reset();
          }}>
            <option value="">All sources</option>
            {categories.map((label) => <option key={label}>{label}</option>)}
          </select>
        </label>
        {sources.data && !scoped.length && <p>Capture a source to include it here.</p>}
        <ul>
          {scoped.map((item) => (
            <li key={item.saved_item_id}>
              <label>
                <input
                  type="checkbox"
                  checked={attached.includes(item.saved_item_id)}
                  disabled={chat.state.streaming || (attached.length >= MAX_ATTACHED && !attached.includes(item.saved_item_id))}
                  onChange={(event) => setAttached((current) => toggleAttachment(current, item.saved_item_id, event.target.checked))}
                />
                <span><strong>{sourceTitle(item)}</strong><small>{mediaLabels[item.media_type] || item.kind}</small></span>
              </label>
            </li>
          ))}
        </ul>
        {(after || sources.data?.next_cursor) && (
          <nav className="actions" aria-label="Source pages">
            {after && <button type="button" onClick={() => setAfter("")}>First page</button>}
            {sources.data?.next_cursor && <button type="button" onClick={() => setAfter(sources.data.next_cursor)}>Next page</button>}
          </nav>
        )}
      </aside>
    </section>
  );
}
