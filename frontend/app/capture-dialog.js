"use client";

import Link from "next/link";
import { useRef, useState } from "react";
import { request } from "./library";
import { saveLink, saveNote, stageFiles } from "./capture-entry.mjs";
import { ACCEPTED_TYPES, captureFile, MAX_BYTES } from "./direct-upload.mjs";

const modes = [["files", "Pick files"], ["link", "Paste link"], ["note", "Write note"]];

export default function CaptureDialog({ onSaved }) {
  const dialog = useRef(null);
  const [mode, setMode] = useState("files");
  const [queue, setQueue] = useState([]);
  const [validation, setValidation] = useState("");
  const [batchId, setBatchId] = useState("");
  const [draft, setDraft] = useState(null);
  const [staging, setStaging] = useState(false);
  const [stagedFiles, setStagedFiles] = useState([]);

  function addFiles(files) {
    const additions = Array.from(files);
    if (additions.some((file) => !ACCEPTED_TYPES.includes(file.type) || !file.size || file.size > MAX_BYTES)) {
      setValidation("Choose nonempty PNG, JPEG, WebP, or GIF images up to 256 MiB.");
      return;
    }
    if (stagedFiles.length + additions.length > 10) {
      setValidation("Choose up to ten images.");
      return;
    }
    setStagedFiles([...stagedFiles, ...additions]);
    setValidation("");
  }

  async function send(row) {
    setQueue((current) => current.map((entry) => entry.id === row.id ? { ...entry, state: "Saving", error: "" } : entry));
    try {
      let saved;
      if (row.mode === "files") saved = await captureFile(request, row.batchId, row.id, row.file);
      else if (row.mode === "note") saved = await saveNote(request, row.note, row.id);
      else saved = await saveLink(request, row.url, row.id);
      setQueue((current) => current.map((entry) => entry.id === row.id ? {
        id: row.id, title: row.title, mode: row.mode, state: saved.duplicate ? "Already saved" : "Saved", savedId: saved.saved_item_id,
      } : entry));
      onSaved(saved);
    } catch (error) {
      const savedId = error.detail?.saved_item_id;
      const retryable = !savedId && (!error.status || error.status >= 500 || error.status === 408 || error.status === 429);
      setQueue((current) => current.map((entry) => entry.id === row.id ? {
        ...entry, state: "Failed", error: error.message, savedId, retryable,
        url: retryable ? entry.url : undefined, file: retryable ? entry.file : undefined,
        note: retryable ? entry.note : undefined,
      } : entry));
      if (savedId) onSaved({ saved_item_id: savedId });
    }
  }

  async function stage(draft) {
    setDraft(draft);
    setStaging(true);
    setValidation("");
    try {
      const batch = await stageFiles(request, draft.files, draft.note, draft.id);
      const rows = batch.entries.map((entry) => {
        const file = entry.filename ? draft.files[Number(entry.client_entry_id.slice(5))] : null;
        return {
          id: entry.id, batchId: batch.id, file, mode: file ? "files" : "note",
          title: entry.filename || draft.note.trim().split("\n")[0].slice(0, 75),
          state: entry.duplicate ? "Already saved" : entry.saved_item_id ? "Saved" : "Saving",
          savedId: entry.saved_item_id,
        };
      });
      setQueue((current) => [...rows, ...current.filter((row) => row.batchId !== batch.id)]);
      setBatchId(batch.id);
      setDraft(null);
      onSaved();
      for (const row of rows) {
        if (!row.savedId && row.file) send(row);
      }
    } catch (error) {
      setValidation(error.message);
    } finally {
      setStaging(false);
    }
  }

  function capture(event) {
    event.preventDefault();
    const form = event.currentTarget;
    const fields = new FormData(form);
    const files = stagedFiles;
    const note = fields.get("note") ?? "";
    const url = (fields.get("url") ?? "").trim();
    if ((mode === "files" && !files.length) || (mode === "note" && !note.trim()) || (mode === "link" && !url)) {
      setValidation(mode === "files" ? "Choose an image." : mode === "link" ? "Enter a link." : "Write a note.");
      return;
    }
    setValidation("");
    if (mode === "files") {
      stage({ files, note, id: crypto.randomUUID() });
      setStagedFiles([]);
      form.reset();
      return;
    }
    const title = url || note.trim().split("\n")[0].slice(0, 75);
    const row = { id: crypto.randomUUID(), mode, title, state: "Saving", note, url };
    setQueue((current) => [row, ...current]);
    form.reset();
    send(row);
  }

  return (
    <>
      <button className="capture-link" type="button" onClick={() => dialog.current.showModal()}><span aria-hidden="true">+</span> Create</button>
      <dialog ref={dialog} className="capture-dialog" aria-labelledby="capture-heading">
        <header className="capture-heading">
          <h2 id="capture-heading">{mode === "files" ? "Upload to Inbox" : mode === "note" ? "Write a note in Inbox" : "Save a link to Inbox"}</h2>
          <button type="button" className="secondary" aria-label="Close capture" onClick={() => dialog.current.close()}>×</button>
        </header>
        <form onSubmit={capture}>
          <div className="capture-tools">
            <div className="workspace-nav" role="group" aria-label="Capture method">
              {modes.map(([key, label]) => (
                <button key={key} type="button" className={mode === key ? "" : "secondary"} aria-pressed={mode === key} onClick={() => { setMode(key); setValidation(""); }}>{label}</button>
              ))}
            </div>
            <span>Destination: Inbox</span>
          </div>
          <div className="capture-fields">
            {mode === "files" && (
              <>
                <div className="capture-drop"
                  onDragOver={(event) => event.preventDefault()}
                  onDrop={(event) => { event.preventDefault(); addFiles(event.dataTransfer.files); }}>
                  <label>Drop images here or choose files
                    <input type="file" accept="image/png,image/jpeg,image/webp,image/gif" multiple onChange={(event) => {
                      addFiles(event.currentTarget.files);
                      event.currentTarget.value = "";
                    }} />
                  </label>
                </div>
                {stagedFiles.length > 0 && <ul className="capture-staged">
                  {stagedFiles.map((file, index) => (
                    <li key={index}>
                      <span>{file.name}</span>
                      <button type="button" className="secondary" aria-label={`Remove ${file.name}`}
                        onClick={() => setStagedFiles((files) => files.filter((_, position) => position !== index))}>Remove</button>
                    </li>
                  ))}
                </ul>}
                <label>Separate note (optional)<textarea name="note" rows={3} maxLength={10_000} /></label>
              </>
            )}
            {mode === "link" && <label>Link<input name="url" type="url" placeholder="https://example.com/" required /></label>}
            {mode === "note" && <label>Note<textarea name="note" rows={6} maxLength={10_000} required /></label>}
            <button type="submit" disabled={staging || Boolean(draft) || (mode === "files" && !stagedFiles.length)}>
              {mode === "files" ? "Save to Inbox" : "Save item"}
            </button>
            {draft && !staging && <button type="button" className="secondary" onClick={() => stage(draft)}>Retry batch</button>}
            {draft && !staging && <button type="button" className="secondary" onClick={() => { setDraft(null); setValidation(""); }}>Discard draft</button>}
            {validation && <p className="feedback" role="alert">{validation}</p>}
          </div>
        </form>
        {queue.length > 0 && <section className="capture-queue" aria-labelledby="queue-heading">
          <h3 id="queue-heading">Capture queue ({queue.length})</h3>
          <ul aria-live="polite">
            {queue.map((row) => (
              <li key={row.id}>
                <div>
                  {row.savedId ? <Link href={`/items/${row.savedId}`} onClick={() => dialog.current.close()}>{row.title}</Link> : <strong>{row.title}</strong>}
                  {row.error && <p className="feedback">{row.error}</p>}
                </div>
                <span className="status-chip" data-status={row.state}>{row.state}</span>
                {row.state === "Failed" && row.retryable && <button type="button" className="secondary" onClick={() => send(row)}>{row.mode === "files" ? "Retry upload" : "Retry"}</button>}
              </li>
            ))}
          </ul>
        </section>}
        <footer className="capture-footer">
          <Link href={`/library?category=inbox${batchId ? `&batch=${batchId}` : ""}`} onClick={() => dialog.current.close()}>View Inbox</Link>
          <button className="secondary" type="button" onClick={() => dialog.current.close()}>Dismiss</button>
        </footer>
      </dialog>
    </>
  );
}
