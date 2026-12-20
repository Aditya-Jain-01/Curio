"use client";

import { useState } from "react";
import { findItemEvidence } from "./item-evidence.mjs";

export default function ItemAssistant({ item, extractedText, onCite }) {
  const [turns, setTurns] = useState([]);
  const waiting = item.kind === "image" && !extractedText.error &&
    (!extractedText.data || (!extractedText.data.length && ["pending", "processing"].includes(item.enrichment_status)));

  function ask(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const question = new FormData(form).get("question").trim();
    if (!question) return;
    const evidence = findItemEvidence(question, item, extractedText.data ?? []);
    setTurns((previous) => [...previous, { question, evidence }]);
    form.reset();
  }

  return (
    <section className="item-assistant" aria-labelledby="item-assistant-heading">
      <h2 id="item-assistant-heading">Ask about this item</h2>
      <p className="item-assistant-scope">Current item only</p>
      {waiting && <p role="status">Loading source text…</p>}
      {extractedText.error && <p role="alert">Could not load extracted text. <button type="button" className="secondary" onClick={extractedText.reload}>Retry</button></p>}
      {!turns.length && <p>Enter a term or question to find a passage in this item.</p>}
      <div className="item-assistant-turns" aria-live="polite">
        {turns.map(({ question, evidence }, index) => (
          <article key={index} className="item-assistant-turn">
            <h3>{question}</h3>
            {evidence.length ? <ul>{evidence.map((match, position) => (
              <li key={position}>
                <blockquote>{match.text}</blockquote>
                {match.source === "note" ? <a href="#item-original-note">Open saved note</a> :
                  <a href={`#item-image-${match.position}`} onClick={() => onCite(match.regionId)}>Open image evidence</a>}
              </li>
            ))}</ul> : <p>I couldn’t find a passage in this item that answers that question.</p>}
          </article>
        ))}
      </div>
      <form className="item-assistant-form" onSubmit={ask}>
        <label>Question<input name="question" placeholder="Ask about this item" maxLength={500} required /></label>
        <button type="submit" disabled={(waiting || Boolean(extractedText.error)) && !item.note}>Ask</button>
      </form>
    </section>
  );
}
