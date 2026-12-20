"use client";

import Link from "next/link";
import { useState } from "react";
import { sourceTitle } from "../browse";
import { mediaLabels, useResource } from "../library";

const commonWords = new Set("about and any are can came could did for from had have how its of our see tell that the their there these they this those up was were what when where which who will with would you your".split(" "));

function findPassages(question, sources) {
  const terms = [...new Set(question.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? [])]
    .filter((term) => term.length > 1 && !commonWords.has(term));
  if (!terms.length) return [];
  return sources.flatMap((item) => {
    const passages = [item.description, item.note, item.title].filter(Boolean)
      .flatMap((text) => text.split(/(?<=[.!?])\s+|\n+/).filter(Boolean));
    const matches = passages.map((text) => {
      const words = new Set(text.toLowerCase().match(/[\p{L}\p{N}]+/gu) ?? []);
      return { text, score: terms.filter((term) => words.has(term)).length };
    }).sort((a, b) => b.score - a.score);
    return matches[0]?.score ? [{ ...matches[0], item }] : [];
  }).sort((a, b) => b.score - a.score).slice(0, 3);
}

export default function Ask() {
  const sources = useResource("/saved-items");
  const [scope, setScope] = useState("");
  const [attached, setAttached] = useState([]);
  const [turns, setTurns] = useState([]);
  const [selected, setSelected] = useState(null);
  const categories = [...new Set((sources.data ?? []).map((item) => item.category).filter(Boolean))].sort();
  const scoped = (sources.data ?? []).filter((item) => !scope || item.category === scope);
  const sourceIds = new Set(scoped.map((item) => item.saved_item_id));
  const activeAttachments = attached.filter((id) => sourceIds.has(id));
  const cited = selected && turns[selected.turn]?.matches[selected.citation];
  const lastTurn = turns.at(-1);

  function ask(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const question = new FormData(form).get("question").trim();
    if (!question) return;
    const pool = activeAttachments.length ? scoped.filter((item) => activeAttachments.includes(item.saved_item_id)) : scoped;
    const matches = findPassages(question, pool);
    setSelected(matches.length ? { turn: turns.length, citation: 0 } : null);
    setTurns((current) => [...current, { question, matches, scope }]);
    form.reset();
  }

  return (
    <section className="ask-screen">
      <div className="ask-reading">
        <header className="ask-scope">
          <h1>Ask</h1>
          <label>Scope <select value={scope} onChange={(event) => setScope(event.target.value)}>
            <option value="">All sources</option>{categories.map((category) => <option key={category}>{category}</option>)}
          </select></label>
        </header>
        {sources.error && <p className="feedback" role="alert">{sources.error} <button className="secondary" onClick={sources.reload}>Retry</button></p>}
        {!sources.data && !sources.error && <p role="status">Loading sources…</p>}
        {sources.data && !turns.length && <p className="panel">Ask a question to find passages in your saved sources.</p>}
        {turns.map((turn, index) => (
          <article key={index} className="ask-turn">
            <h2>{turn.question}</h2>
            <div className="panel ask-answer">
              {turn.matches.length ? <>
                <h3>Matching passages</h3>
                <ol>{turn.matches.map(({ text, item }, citation) => (
                  <li key={item.saved_item_id}>
                    <p>{text}</p>
                    <button className="secondary citation-button" type="button" onClick={() => setSelected({ turn: index, citation })} aria-label={`Preview citation ${citation + 1} from ${sourceTitle(item)}`}>[{citation + 1}]</button>
                    <Link href={`/items/${item.saved_item_id}?from=ask`}>{sourceTitle(item)}</Link>
                  </li>
                ))}</ol>
              </> : <p>No matching passages. Try a more specific term or a broader scope.</p>}
            </div>
          </article>
        ))}
        <form className="ask-composer" onSubmit={ask}>
          <input name="question" aria-label="Question" required placeholder={turns.length ? "Ask a follow-up…" : "Ask about your sources…"} />
          <button type="submit" disabled={!sources.data}>Send</button>
        </form>
      </div>
      <aside className="panel ask-sources" aria-labelledby="ask-sources-heading">
        <header><h2 id="ask-sources-heading">Sources</h2><span className="status-chip">{activeAttachments.length} attached</span></header>
        <p>{scope || "All sources"}</p>
        {sources.data && !scoped.length && <p>Capture a source to include it here.</p>}
        <ul>
          {scoped.map((item) => {
            const citation = lastTurn?.matches.findIndex((entry) => entry.item.saved_item_id === item.saved_item_id) ?? -1;
            return <li key={item.saved_item_id}><label>
              <input type="checkbox" checked={attached.includes(item.saved_item_id)} onChange={(event) => {
                const checked = event.target.checked;
                setAttached((current) => checked ? [...current, item.saved_item_id] : current.filter((id) => id !== item.saved_item_id));
              }} />
              <span><strong>{sourceTitle(item)}</strong><small>{mediaLabels[item.media_type] || item.kind}</small></span>
              {citation >= 0 && <span>[{citation + 1}]</span>}
            </label></li>;
          })}
        </ul>
        {cited && <div className="citation-preview"><h3>Citation preview</h3><p>{cited.text}</p><Link href={`/items/${cited.item.saved_item_id}?from=ask`}>Open source</Link></div>}
      </aside>
    </section>
  );
}
