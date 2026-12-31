"use client";

import Link from "next/link";
import { useState } from "react";
import { captureFile } from "./direct-upload.mjs";
import { request, useResource } from "./library";

function hasPendingEntries(batch) {
  return batch.entries.some((entry) => !entry.saved_item_id || ["pending", "processing"].includes(entry.processing_state));
}

function BatchEntry({ batchId, entry, refresh }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const item = entry.saved_item_id;
  const title = entry.label || "Saved item";
  const failed = entry.processing_state === "failed";
  const processing = ["pending", "processing"].includes(entry.processing_state);
  const status = !item ? "Waiting for file" : failed ? "Text processing failed" :
    processing ? "Saved · Reading text" : entry.duplicate ? "Already saved" : "Saved";

  async function recover(event) {
    event.preventDefault();
    const file = item ? null : new FormData(event.currentTarget).get("image");
    if (!item && (file?.name !== entry.filename || file.size !== entry.expected_bytes)) {
      setError(`Select the original ${entry.filename}.`);
      return;
    }
    setBusy(true);
    setError("");
    try {
      if (item) await request(`/capture-batches/${batchId}/entries/${entry.id}/retry-text`, { method: "POST" });
      else await captureFile(request, batchId, entry.id, file);
      window.dispatchEvent(new Event("curio:saved-items-changed"));
    } catch (error) {
      setError(error.message);
    } finally {
      refresh();
      setBusy(false);
    }
  }

  return (
    <li>
      <div>
        {item ? <Link href={`/items/${item}?from=library&category=inbox&batch=${batchId}`}>{title}</Link> : <strong>{title}</strong>}
        <p role="status">{status}</p>
        {error && <p role="alert">{error}</p>}
        {(!item || (failed && entry.filename)) && (
          <form onSubmit={recover}>
            {!item && <label>Reselect {title}<input name="image" type="file" accept="image/png,image/jpeg,image/webp,image/gif" required /></label>}
            <button type="submit" className="secondary" disabled={busy}>
              {busy ? "Retrying…" : item ? "Retry text" : "Retry upload"}
            </button>
          </form>
        )}
      </div>
    </li>
  );
}

export default function InboxBatch({ batchId }) {
  const { data, error, reload } = useResource(`/capture-batches/${batchId || "recent"}`, hasPendingEntries);
  if (data && !data.entries.length) return null;
  return (
    <section className="panel capture-queue" aria-labelledby="inbox-capture-heading">
      <h2 id="inbox-capture-heading">Capture activity</h2>
      {error && <p role="alert">{error} <button className="secondary" onClick={reload}>Reload batch</button></p>}
      {!data && !error && <p role="status">Loading capture activity…</p>}
      {data && <ul>{data.entries.map((entry) => (
        <BatchEntry key={entry.id} batchId={data.id} entry={entry} refresh={reload} />
      ))}</ul>}
    </section>
  );
}
