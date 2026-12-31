"use client";

import Link from "next/link";
import { useState } from "react";
import { sourceTitle } from "../browse";
import { mediaLabels } from "../library";
import { request, useResource } from "../resources";
import { askSourcesPath, MAX_ATTACHED, queryPassages, resetAskScope, toggleAttachment } from "./sources.mjs";

export default function Ask() {
  const [scope, setScope] = useState("");
  const [after, setAfter] = useState("");
  const [attached, setAttached] = useState([]);
  const [turns, setTurns] = useState([]);
  const [selected, setSelected] = useState(null);
  const [pending, setPending] = useState(false);
  const [askError, setAskError] = useState("");
  const [failedQuestion, setFailedQuestion] = useState("");
  const sources = useResource(askSourcesPath(scope, after));
  const facets = useResource("/saved-items/facets");
  const categories = facets.data?.categories ?? [];
  const scoped = sources.data?.items ?? [];
  const cited = selected && turns[selected.turn]?.matches[selected.citation];
  const lastTurn = turns.at(-1);

  async function submitQuestion(question, form = null) {
    if (!question || pending) return;
    setPending(true);
    setAskError("");
    setFailedQuestion("");
    try {
      const matches = await queryPassages(request, { question, scope, attached });
      setSelected(matches.length ? { turn: turns.length, citation: 0 } : null);
      setTurns((current) => [...current, { question, matches, scope }]);
      form?.reset();
    } catch (error) {
      setAskError(error.message);
      setFailedQuestion(question);
    } finally {
      setPending(false);
    }
  }

  function ask(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const question = new FormData(form).get("question").trim();
    return submitQuestion(question, form);
  }

  return (
    <section className="ask-screen">
      <div className="ask-reading">
        <header className="ask-scope">
          <h1>Ask</h1>
          <label>Scope <select value={scope} disabled={pending} onChange={(event) => {
            const next = resetAskScope(event.target.value);
            setScope(next.scope);
            setAfter(next.after);
            setAttached(next.attached);
          }}>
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
                <ol>{turn.matches.map(({ text, title, saved_item_id: id }, citation) => (
                  <li key={id}>
                    <p>{text}</p>
                    <button className="secondary citation-button" type="button" onClick={() => setSelected({ turn: index, citation })} aria-label={`Preview citation ${citation + 1} from ${title}`}>[{citation + 1}]</button>
                    <Link href={`/items/${id}?from=ask`}>{title}</Link>
                  </li>
                ))}</ol>
              </> : <p>No matching passages. Try a more specific term or a broader scope.</p>}
            </div>
          </article>
        ))}
        <form className="ask-composer" onSubmit={ask}>
          <input name="question" aria-label="Question" maxLength={1000} required disabled={pending} placeholder={turns.length ? "Ask a follow-up…" : "Ask about your sources…"} />
          <button type="submit" disabled={pending}>{pending ? "Searching…" : "Send"}</button>
        </form>
        {askError && (
          <p className="feedback" role="alert">
            {askError}{" "}
            {failedQuestion && (
              <button type="button" className="secondary" disabled={pending} onClick={() => submitQuestion(failedQuestion)}>
                Retry
              </button>
            )}
          </p>
        )}
      </div>
      <aside className="panel ask-sources" aria-labelledby="ask-sources-heading">
        <header><h2 id="ask-sources-heading">Sources</h2><span className="status-chip">{attached.length} attached</span></header>
        <p>{scope || "All sources"}</p>
        {sources.data && !scoped.length && <p>Capture a source to include it here.</p>}
        <ul>
          {scoped.map((item) => {
            const citation = lastTurn?.matches.findIndex((entry) => entry.saved_item_id === item.saved_item_id) ?? -1;
            return <li key={item.saved_item_id}><label>
              <input type="checkbox" checked={attached.includes(item.saved_item_id)} disabled={pending || (attached.length >= MAX_ATTACHED && !attached.includes(item.saved_item_id))} onChange={(event) => {
                const checked = event.target.checked;
                setAttached((current) => toggleAttachment(current, item.saved_item_id, checked));
              }} />
              <span><strong>{sourceTitle(item)}</strong><small>{mediaLabels[item.media_type] || item.kind}</small></span>
              {citation >= 0 && <span>[{citation + 1}]</span>}
            </label></li>;
          })}
        </ul>
        {(after || sources.data?.next_cursor) && <nav className="actions" aria-label="Source pages">
          {after && <button type="button" onClick={() => setAfter("")}>First page</button>}
          {sources.data?.next_cursor && <button type="button" onClick={() => setAfter(sources.data.next_cursor)}>Next page</button>}
        </nav>}
        {cited && <div className="citation-preview"><h3>Citation preview</h3><p>{cited.text}</p><Link href={`/items/${cited.saved_item_id}?from=ask`}>Open source</Link></div>}
      </aside>
    </section>
  );
}
