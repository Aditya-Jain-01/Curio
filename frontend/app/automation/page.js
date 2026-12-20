"use client";

import Link from "next/link";
import { useState } from "react";
import { request, useResource } from "../resources";

function RuleEditor({ savedRule }) {
  const [form, setForm] = useState(savedRule ?? { phrase: "", tag: "", enabled: false });
  const [preview, setPreview] = useState(null);
  const [busy, setBusy] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const canEnable = preview !== null || (
    savedRule?.enabled && savedRule.phrase === form.phrase && savedRule.tag === form.tag
  );

  function edit(event) {
    const { name, value } = event.target;
    setForm({ ...form, [name]: value, enabled: false });
    setPreview(null);
    setFeedback(null);
  }

  async function submit(event) {
    event.preventDefault();
    const testing = event.nativeEvent.submitter?.value !== "save";
    setBusy(true);
    setFeedback(null);
    try {
      const data = await request(testing ? "/automation/preview" : "/automation/rule", {
        method: testing ? "POST" : "PUT",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(form),
      });
      if (testing) setPreview(data);
      else {
        setForm(data);
        setFeedback({ text: data.enabled ? "Rule enabled." : "Rule saved and disabled." });
      }
    } catch (error) {
      setFeedback({ text: error.message, error: true });
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <form className="panel" onSubmit={submit}>
        <label>Source phrase<input name="phrase" value={form.phrase} onChange={edit} maxLength={160} required disabled={busy} /></label>
        <label>Suggested tag<input name="tag" value={form.tag} onChange={edit} maxLength={80} required disabled={busy} /></label>
        <label className="automation-toggle">
          <input type="checkbox" checked={form.enabled} disabled={busy || !canEnable}
            onChange={(event) => setForm({ ...form, enabled: event.target.checked })} />
          Enable for new captures
        </label>
        <div className="actions">
          <button type="submit" value="preview" className="secondary" disabled={busy}>Preview matches</button>
          <button type="submit" value="save" disabled={busy}>Save rule</button>
        </div>
        {feedback && <p className="feedback" role={feedback.error ? "alert" : "status"}>{feedback.text}</p>}
      </form>
      {preview !== null && (
        <section className="panel automation-results" aria-labelledby="automation-preview">
          <h2 id="automation-preview">Preview</h2>
          {!preview.length ? <p>No eligible items match this phrase.</p> : (
            <ul>{preview.map(({ item_id, title, tag, excerpt }) => (
              <li key={item_id}>
                <Link href={`/items/${item_id}`}>{title}</Link>
                <p>{excerpt}</p>
                <p>Suggested tag: {tag}</p>
              </li>
            ))}</ul>
          )}
        </section>
      )}
    </>
  );
}

export default function AutomationPage() {
  const { data, error, reload } = useResource("/automation/rule");
  return (
    <section className="browse-shell automation-screen">
      <Link href="/library?review=tags">Back to tag review</Link>
      <h1>Automation rule</h1>
      <p>When a new note or screenshot contains your phrase, suggest a tag for review. Preview the rule on existing items before enabling it. Previewing leaves those items unchanged.</p>
      {error && <p role="alert">{error} <button className="secondary" onClick={reload}>Retry</button></p>}
      {!data && !error && <p role="status">Loading rule…</p>}
      {data && <RuleEditor savedRule={data.rule} />}
    </section>
  );
}
