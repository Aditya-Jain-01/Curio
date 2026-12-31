"use client";

import { buildChatScope } from "./chat-stream.mjs";
import { ChatThread, useChatStream } from "./use-chat-stream";

const notifyChanged = () => window.dispatchEvent(new Event("curio:saved-items-changed"));

export default function ItemAssistant({ item, onCite }) {
  const scope = buildChatScope({ mode: "item", itemId: item.saved_item_id });
  const chat = useChatStream({ onMutated: notifyChanged });

  function ask(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const question = new FormData(form).get("question").trim();
    if (!question || chat.state.streaming) return;
    chat.sendMessage(question, scope);
    form.reset();
  }

  return (
    <section className="item-assistant" aria-labelledby="item-assistant-heading">
      <h2 id="item-assistant-heading">Ask about this item</h2>
      <p className="item-assistant-scope">Scoped to this item</p>
      {!chat.state.messages.length && <p>Ask a question or propose an edit for this item.</p>}
      <ChatThread
        state={chat.state}
        onDecide={chat.decideTool}
        onContinue={() => chat.continueStream(scope)}
        onRevert={chat.revertSnapshot}
        onCite={onCite}
        activeItemId={item.saved_item_id}
        from="library"
      />
      <form className="item-assistant-form" onSubmit={ask}>
        <label>Question<input name="question" placeholder="Ask about this item" maxLength={500} required disabled={chat.state.streaming} /></label>
        <button type="submit" disabled={chat.state.streaming}>{chat.state.streaming ? "Thinking…" : "Ask"}</button>
      </form>
    </section>
  );
}
